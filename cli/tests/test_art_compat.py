"""Independent BC1/BC2 blocks, transparent Build frames and atlas mip regressions."""

from io import BytesIO
import json
from pathlib import Path
from struct import pack
import subprocess
import sys
from types import SimpleNamespace
import unittest
from zipfile import ZIP_DEFLATED, ZipFile

from samples import PAGE, archive
from test_build import sample
from test_texture import BACKEND, ConversionCase
from windows_support import tool_name

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from dst_toolbox.assets import archive as zip_reader
from dst_toolbox.errors import Problem


def red_tex(compression):
    # 5x3 and 2x1. Each 4x4 block selects red in RGB565. BC2 has explicit alpha.
    block = b"\xff" * (8 if compression == 1 else 0) + pack("<HHI", 0xf800, 0, 0)
    stride = len(block)
    return (
        pack("<4sI", b"KTEX", 0xFFFC4200 | (compression << 4))
        + pack("<HHHI", 5, 3, 2 * stride, 2 * stride)
        + pack("<HHHI", 2, 1, stride, stride)
        + block * 3
    )


class ContainerTests(ConversionCase):
    def test_block_stride_and_size(self):
        source = self.cwd / "block.tex"
        for code, name, stride in ((0, "DXT1", 8), (1, "DXT3", 16)):
            with self.subTest(name=name):
                raw = red_tex(code)
                source.write_bytes(raw)
                info = self.call("assets", "validate", source, backend=None)["data"]["ktex"]
                self.assertEqual(info["format"], name)
                self.assertEqual([m["pitch"] for m in info["mips"]], [2 * stride, stride])
                for offset in (12, 14, 22, 24):
                    source.write_bytes(raw[:offset] + b"\x00" + raw[offset + 1:])
                    result = self.call("assets", "validate", source, backend=None, status=1)
                    self.assertEqual(result["code"], "invalid_mip_layout")

    def test_highly_compressible_page(self):
        # Standard DEFLATE can exceed 1024:1 on a mostly empty 2048-square RGBA page.
        tex = pack("<4sIHHHI", b"KTEX", 0xFFFC2240, 2048, 2048, 8192, 2**24)
        tex += b"\xff" * 4 + bytes(2**24 - 4)
        data = BytesIO()
        with ZipFile(data, "w", compression=ZIP_DEFLATED, compresslevel=6) as z:
            z.writestr(PAGE, tex)
        self.assertEqual(dict(zip_reader.members(data.getvalue()))[PAGE], tex)

    def test_expansion_caps(self):
        def entry(name, size, compressed):
            return SimpleNamespace(filename=name, orig_filename=name, header_offset=0,
                                   file_size=size, compress_size=compressed, compress_type=ZIP_DEFLATED,
                                   is_dir=lambda: False, external_attr=0, flag_bits=0, extra=b"")

        for field, entries in (
            ("compression_ratio", [entry("x", 4096, 1)]),
            ("member_bytes", [entry("x", 64 * 2**20 + 1, 2**20)]),
            ("expanded_bytes", [entry(n, 48 * 2**20, 2**20) for n in "abc"]),
        ):
            with self.subTest(field=field), self.assertRaises(Problem) as caught:
                zip_reader.check_members(entries, 4 * 2**20)
            self.assertEqual(caught.exception.context["field"], field)


@unittest.skipUnless(BACKEND, "requires native texture backend")
class Artwork(ConversionCase):
    def test_dxt_decode_and_atlas(self):
        from PIL import Image

        (self.cwd / "a.xml").write_text(
            '<Atlas><Texture filename="a.tex"/><Elements><Element name="red.tex" '
            'u1="0" v1="0" u2="1" v2="1"/></Elements></Atlas>', encoding="utf-8"
        )
        for code, name in ((0, "DXT1"), (1, "DXT3")):
            with self.subTest(name=name):
                (self.cwd / "a.tex").write_bytes(red_tex(code))
                result = self.call("assets", "tex", "unpack", "a.tex", "--out", name + ".png")
                self.assertEqual(result["data"]["format"], name)
                self.call("assets", "atlas", "unpack", "a.xml", "--out", name)
                for path in (self.cwd / (name + ".png"), self.cwd / name / "red.png"):
                    with Image.open(path) as image:
                        self.assertEqual(image.size, (5, 3))
                        self.assertEqual(image.getcolors(), [(15, (255, 0, 0, 255))])

    def test_transparent_skin_has_a_real_quad(self):
        from PIL import Image

        source = sample()
        (self.cwd / "base.zip").write_bytes(archive(source))
        self.call("assets", "build", "unpack", "base.zip", "--out", "edit")

        def frame(folder):
            return json.loads((self.cwd / folder / "build.json").read_bytes())["symbols"][0]["frames"][0]

        before = frame("edit")
        Image.new("RGBA", (5, 3), (255, 255, 0, 0)).save(self.cwd / "edit" / before["file"])
        for fmt in ("dxt5", "rgba"):
            with self.subTest(fmt=fmt):
                self.call("assets", "build", "pack", "edit/build.json", "--strict",
                          "--compression", fmt, "--out", fmt + ".zip")
                with ZipFile(self.cwd / (fmt + ".zip")) as z:
                    self.assertEqual(z.read("anim.bin"), source["anim.bin"])
                self.call("assets", "build", "unpack", fmt + ".zip", "--out", fmt)
                after = frame(fmt)
                self.assertEqual(after["vertex_count"], 6)
                self.assertEqual(after["rectangles"][0]["box"], [0, 0, 5, 3])
                self.assertEqual(after["pivot_px"], before["pivot_px"])
                with Image.open(self.cwd / fmt / after["file"]) as restored:
                    self.assertEqual(restored.getchannel("A").getextrema(), (0, 0))

    def test_thin_mips_and_shared_tail(self):
        from PIL import Image
        from dst_toolbox.assets.atlas import layout

        for size in ((1, 1), (256, 4), (1, 63)):
            entries = [{"name": "a", "image": Image.new("RGBA", size, "red")}]
            levels = layout.mip_chain(entries, layout.arrange(entries), False)
            self.assertEqual(levels[-1].size, (1, 1))
            self.assertTrue(all(image.getbbox() for image in levels))
        # Two sprites eventually share a texel. Neither should overwrite the other.
        entries = [{"name": name, "image": Image.new("RGBA", (4, 4), name)} for name in ("red", "blue")]
        tail = layout.mip_chain(entries, layout.arrange(entries), False)[-1]
        r, g, b, a = tail.getpixel((0, 0))
        self.assertEqual((r, g, a), (b, 0, 255))
        self.assertGreater(r, 120)

    def test_isolated_first_dxt_mip(self):
        from PIL import Image

        folder = self.cwd / "icons"
        folder.mkdir()
        for i, color in enumerate(("red", "lime", "blue", "white")):
            Image.new("RGBA", (4, 4), color).save(folder / f"{i}.png")
        tool = Path(BACKEND) / tool_name("ktech")
        args = ("assets", "atlas", "pack", folder, "--name", "icons", "--isolate-mips")
        data = self.call(*args, "--out", "out")["data"]
        self.assertEqual(data["alignment_px"], 8)
        for element in data["elements"]:
            self.assertTrue(all(x % 8 == 0 for x in element["box"][:2]))
        subprocess.run([tool, "-q", "out/icons.tex", "m%02d.png"], cwd=self.cwd,
                       capture_output=True, check=True, timeout=15)
        with Image.open(self.cwd / "m01.png") as image:
            r, g, b, a = image.convert("RGBA").getpixel((0, 0))
            self.assertGreater(min(r, a), 220)
            self.assertLess(max(g, b), 20)
        error = self.call(*args, "--no-mipmaps", "--out", "invalid", status=2)
        self.assertEqual(error["code"], "invalid_arguments")
        self.assertFalse((self.cwd / "invalid").exists())

    def test_ignore_directory_with_png_suffix(self):
        from PIL import Image

        folder = self.cwd / "images"
        folder.mkdir()
        (folder / "folder.png").mkdir()
        Image.new("RGBA", (4, 4), "blue").save(folder / "blue.png")
        data = self.call("assets", "atlas", "pack", folder, "--name", "x", "--out", "page")["data"]
        self.assertEqual([e["name"] for e in data["elements"]], ["blue.tex"])
