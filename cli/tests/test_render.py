"""Black-box animation previews. Expected placements come from the source art."""

import json
import struct
import unittest
from pathlib import Path
from zipfile import ZipFile

from samples import BLADE, HERO, archive, names, string
from test_texture import BACKEND, ConversionCase
from windows_support import tool_name

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
IDENTITY = (1, 0, 0, 1, 0, 0)


@unittest.skipUnless(BACKEND, "requires ktech")
class Render(ConversionCase):
    def preview(self, frame=0, *, source="a.zip", bank="hero", action="idle", facing="down",
                out="frame.png", status=0):
        report = self.call(
            "assets", "anim", "render", source, "--bank", bank, "--animation", action,
            "--facing", facing, "--frame", str(frame), "--out", out, status=status,
        )
        self.assertEqual(report["command"], "assets.anim.render")
        return report

    def package(self, frames, masks=(8,)):
        """One asymmetric Symbol with a top-left pivot. Supply ANIM independently."""
        from PIL import Image

        if not (self.cwd / "build.zip").exists():
            image = Image.new("RGBA", (3, 2), "blue")
            image.putpixel((0, 0), (255, 0, 0, 128))
            image.putpixel((2, 1), (0, 255, 0, 255))
            image.save(self.cwd / "blade.png")
            symbol = {"name": "blade", "frames": [{"image": "blade.png", "pivot_px": [0, 0]}]}
            (self.cwd / "build.json").write_text(json.dumps({"build": "test", "symbols": [symbol]}))
            self.call("assets", "anim", "pack", "build.json", "--compression", "rgba", "--out", "build.zip")
        with ZipFile(self.cwd / "build.zip") as z:
            members = {key: z.read(key) for key in z.namelist()}
        count = len(masks)
        raw = struct.pack("<4s5I", b"ANIM", 4, sum(map(len, frames))*count, len(frames)*count, 0, count)
        for mask in masks:
            raw += string(b"idle") + struct.pack("<BIfI", mask, HERO, 30, len(frames))
            for elements in frames:
                raw += struct.pack("<4fII", 0, 0, 1, 1, 0, len(elements))
                for matrix, z in elements:
                    raw += struct.pack("<III7f", BLADE, 0, BLADE, *matrix, z)
        members["anim.bin"] = raw + names([(HERO, b"hero"), (BLADE, b"blade")])
        (self.cwd / "a.zip").write_bytes(archive(members))

    def test_discovery_and_exclusive_output(self):
        deps = self.call("capabilities")["data"]["dependencies"]
        self.assertEqual(deps.get("assets.anim.render"), ["Pillow", "ktech"])
        self.call("doctor", "--for", "assets.anim.render")
        self.package([[(IDENTITY, 0)]])
        path = self.cwd / "frame.png"
        path.write_bytes(b"original")
        self.assertEqual(self.preview(status=2)["code"], "output_exists")
        self.assertEqual(path.read_bytes(), b"original")

    def test_z_ties_and_translucent_foreground(self):
        from PIL import Image

        flip = (-1, 0, 0, 1, 3, 0)
        self.package([[(flip, 1), (IDENTITY, 0)], [(flip, 0), (IDENTITY, 0)], []], masks=(5,))
        for i, expected in enumerate([(128, 0, 127, 255), (0, 0, 255, 255), (0, 0, 0, 0)]):
            self.preview(i, facing="left", out=f"{i}.png")
            with Image.open(self.cwd / f"{i}.png") as image:
                self.assertEqual(image.mode, "RGBA")
                self.assertEqual(image.size, (3, 2))
                self.assertEqual(image.getpixel((0, 0)), expected)

    def test_integer_shear_samples_between_pixel_centers(self):
        from PIL import Image

        self.package([[((1, 0, 1, 1, 0, 0), 0)]])
        self.preview()
        with Image.open(self.cwd / "frame.png") as image:
            self.assertEqual(image.size, (5, 2))
            # Pixel center (1.5, 0.5) maps halfway between translucent red and opaque blue.
            for channel, expected in zip(image.getpixel((1, 0)), (85, 0, 170, 191)):
                self.assertAlmostEqual(channel, expected, delta=1)

    def test_blank_frame_requires_a_nonzero_canvas(self):
        self.package([[], [((1, 0, 0, 0, 0, 0), 0)]])
        self.assertEqual(self.preview()["data"]["width"], 1)
        (self.cwd / "frame.png").unlink()
        self.package([[]])
        self.assertEqual(self.preview(status=2)["code"], "empty_animation")
        self.assertFalse((self.cwd / "frame.png").exists())

    def test_explicit_zero_columns_only(self):
        visible = (IDENTITY, 0)
        for i, linear in enumerate(((0, 0, -2, 3), (4, -1, 0, 0), (0, 0, 0, 0))):
            hidden = ((*linear, 100000, 100000), 1)
            self.package([[visible, hidden], [hidden]])
            report = self.preview(out=f"shown{i}.png")
            self.assertIn("zero_scale_layer", report["warnings"])
            self.assertEqual((report["data"]["width"], report["data"]["height"]), (3, 2))
            self.call("assets", "anim", "edit", "a.zip", "--animation", "idle", "--translate",
                      "2", "0", "--out", f"edit{i}.zip")
            frames = self.call("assets", "inspect", f"edit{i}.zip", "--details")["data"]["anim"]["animations"][0]["frames"]
            self.assertEqual(frames[0]["bounds"], [3.5, 1, 4, 3])
            self.assertEqual(frames[1]["bounds"], [0, 0, 0, 0])
            self.assertEqual(len(frames[0]["elements"]), 2)
            (self.cwd / "a.zip").rename(self.cwd / f"mixed{i}.zip")
            self.package([[visible], []])
            diff = self.call("assets", "anim", "diff", f"mixed{i}.zip", "a.zip", "--out", f"delta{i}")["data"]
            self.assertEqual(diff["changed_pixels"], 0)
            self.assertFalse(diff["equal"])

    def test_overlay_inclusive_last_pixel(self):
        from PIL import Image

        self.package([[(IDENTITY, 0)]])
        data = self.call("assets", "anim", "render", "a.zip", "--bank", "hero", "--animation",
                         "idle", "--facing", "down", "--frame", "0", "--show-bounds", "--out", "box.png")["data"]
        x, y = data["origin_px"]
        with Image.open(self.cwd / "box.png") as image:
            self.assertEqual(image.getpixel((x + 2, y + 1))[:3], (54, 243, 193))
            self.assertEqual(image.getpixel((x + 3, y + 1))[3], 0)

    def test_quarter_turn_around_external_origin(self):
        from PIL import Image

        self.package([[((0, -1, 1, 0, 7, -14), 0)]])
        result = self.preview()["data"]
        self.assertEqual(result["origin_px"], [-7, 17])
        with Image.open(self.cwd / "frame.png") as image:
            self.assertEqual(image.size, (2, 3))
            self.assertEqual(image.getpixel((1, 0)), (0, 255, 0, 255))
            self.assertEqual(image.getpixel((0, 2)), (255, 0, 0, 128))

    def test_selection_and_boundaries(self):
        self.package([[(IDENTITY, 0)]])
        for args, code in [
            ({"frame": -1}, "frame_out_of_range"), ({"frame": 1}, "frame_out_of_range"),
            ({"bank": "other"}, "animation_not_found"), ({"action": "other"}, "animation_not_found"),
            ({"facing": "up"}, "animation_not_found"), ({"out": "bad.gif"}, "invalid_output"),
            ({"source": "build.zip"}, "missing_anim"),
        ]:
            with self.subTest(args=args):
                self.assertEqual(self.preview(status=2, **args)["code"], code)
        self.package([[(IDENTITY, 0)]], masks=(255, 8))
        self.assertEqual(self.preview(status=2)["code"], "ambiguous_animation")
        with ZipFile(self.cwd / "a.zip") as z:
            (self.cwd / "only.zip").write_bytes(archive({"anim.bin": z.read("anim.bin")}))
        missing = self.preview(source="only.zip", status=2)
        self.assertEqual(missing["code"], "missing_build")
        self.assertIn("--build", missing["message"])  # split packages now accept --build
        self.assertFalse((self.cwd / "frame.png").exists())
        self.assertFalse((self.cwd / "bad.gif").exists())

    def test_unsupported_geometry_does_not_publish(self):
        for matrix, code in [((1, 2, 2, 4, 0, 0), "singular_transform"),
                             ((1, 0, 0, 1e-12, 0, 0), "singular_transform"),
                             ((1, 0, 1, 0, 0, 0), "singular_transform"),
                             ((1e6, 0, 0, 1, 0, 0), "limit_exceeded")]:
            self.package([[(matrix, 0)]])
            self.assertEqual(self.preview(status=2)["code"], code)
            self.assertFalse((self.cwd / "frame.png").exists())

    @unittest.skipUnless(BACKEND and (Path(BACKEND) / tool_name("klei-scml-stage")).is_file(), "requires sampler")
    def test_demo_uses_shared_canvas_and_keeps_glow_in_front(self):
        from PIL import Image

        self.call("assets", "anim", "pack", EXAMPLES / "scml/demo.scml", "--compression", "rgba",
                  "--out", "a.zip")
        self.call("assets", "build", "unpack", "a.zip", "--out", "edit")
        edit = self.cwd / "edit"
        symbols = json.loads((edit / "build.json").read_bytes())["symbols"]
        art = {}
        for s in symbols:
            with Image.open(edit / s["frames"][0]["file"]) as image:
                art[s["name"]] = image.copy()
        for i, position in enumerate([(13, 5), (20, 0)]):
            data = self.preview(i, bank="demo_bank", out=f"{i}.png")["data"]
            self.assertEqual((data["origin_px"], data["frame_count"], data["frame"]), ([19, 20], 2, i))
            expected = Image.new("RGBA", (52, 53))
            expected.alpha_composite(art["body"], position)
            expected.alpha_composite(art["spark"], (0, 5))
            with Image.open(self.cwd / f"{i}.png") as image:
                self.assertEqual(image.size, expected.size)
                self.assertEqual(image.tobytes(), expected.tobytes())
