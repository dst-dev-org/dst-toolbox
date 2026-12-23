"""Limits, frame pivots and a real page split. Uses only synthetic shapes."""

import json
import sys
import unittest
from pathlib import Path
from struct import pack
from zipfile import ZipFile

from samples import BLADE, PAGE, archive, names, string
from test_build import sample
from test_texture import BACKEND, ConversionCase

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from dst_toolbox.assets.symbols.bounds import compare, extent, padded
from dst_toolbox.assets.validation import FrameIndex


class FrameTransform(unittest.TestCase):
    def test_foreground_moves_inside_static_background(self):
        def build(x):
            def symbol(key, center, size):
                frame = {"x": center, "y": 0, "w": size, "h": size, "framenum": 0, "duration": 1}
                return {"id": key, "frames": [frame]}

            return {"symbols": [symbol(1, 0, 100), symbol(2, x, 10)]}

        items = [{"symbol_id": i, "frame": 0, "matrix": [0, 1, -1, 0, 0, 0]} for i in (1, 2)]
        frame = {"elements": items, "bounds": [0, 0, 110, 110]}
        report = compare({"animations": [{"frames": [frame]}]}, build(-35), build(35))
        self.assertEqual(report["changed_frames"], 1)
        self.assertEqual(report["examples"][0]["element"], 1)
        self.assertEqual(report["examples"][0]["element_delta_px"], 70)
        self.assertFalse(report["examples"][0]["outside"])

    def test_shear_rotate_and_duration(self):
        frame = {"w": 5, "h": 3, "x": 1, "y": -2, "framenum": 2, "duration": 4}
        index = FrameIndex({"symbols": [{"id": BLADE, "frames": [frame]}]})
        item = {"symbol_id": BLADE, "frame": 5, "matrix": [0, -1, 1, 0.5, 8, 3]}
        # World x = y+8, y = -x + y/2 + 3. Axis-aligned extents become 3 and 6.5.
        box = extent([item], index)
        self.assertEqual(box, (6, 1, 3, 6.5))
        self.assertEqual(padded(box), [6, 1, 4, 8])
        self.assertEqual(padded([0, 0, 100, 50]), [0, 0, 110, 55])


@unittest.skipUnless(BACKEND, "set DST_TEST_BACKEND for real page encoding")
class Rebuild(ConversionCase):
    def setUp(self):
        super().setUp()
        self.source = self.cwd / "two.zip"
        self.folder = self.cwd / "edit"
        self.manifest = self.folder / "build.json"
        elements = sample(actions=False)
        # Two disjoint frame intervals share the same original texture region.
        header = (
            pack("<4sIII", b"BILD", 6, 1, 2) + string(b"two") + pack("<I", 1) + string(PAGE.encode())
        )
        records = b"".join(pack("<II4fII", n, 2, 1, -1.75, 5, 3, 0, 6) for n in (0, 3))
        lookup = names([(BLADE, b"blade")])
        table = elements["build.bin"][-(148 + len(lookup)) :]
        elements["build.bin"] = header + pack("<II", BLADE, 2) + records + table
        self.source.write_bytes(archive(elements))
        self.call("assets", "build", "unpack", self.source, "--out", self.folder)
        self.doc = json.loads(self.manifest.read_bytes())
        self.frames = self.doc["symbols"][0]["frames"]
        self.images = [self.folder / fr["file"] for fr in self.frames]
        self.args = ["assets", "build", "pack", self.manifest, "--compression", "rgba"]

    def test_changed_frame_rebuilds_odd_quadrants(self):
        from PIL import Image

        # A translucent upper-right quadrant and two opaque left quadrants.
        image = Image.new("RGBA", (63, 61))
        image.paste("red", (0, 0, 31, 61))
        image.paste((0, 0, 255, 128), (31, 0, 63, 30))
        image.save(self.images[1])
        result = self.call(*self.args, "--allow-resize", "--out", "odd.zip")
        self.assertEqual([edit["frame"] for edit in result["data"]["edits"]], [3])
        self.call("assets", "build", "unpack", "odd.zip", "--out", "odd")
        manifest = json.loads((self.cwd / "odd/build.json").read_bytes())
        frames = manifest["symbols"][0]["frames"]
        self.assertEqual([r["box"] for r in frames[1]["rectangles"]], [[31, 0, 63, 30], [0, 0, 31, 61]])
        for original in self.images:
            with Image.open(original) as a, Image.open(self.cwd / "odd" / original.name) as b:
                self.assertEqual(a.tobytes(), b.tobytes())

    def test_split_pages_and_recover(self):
        from PIL import Image

        Image.new("RGBA", (2048, 1025), "red").save(self.images[0])
        Image.new("RGBA", (4, 1024), "blue").save(self.images[1])
        result = self.call(*self.args, "--allow-resize", "--no-mipmaps", "--out", "split.zip")
        pages = result["data"]["pages"]
        self.assertEqual([(p["width"], p["height"]) for p in pages], [(2048, 2048), (4, 1024)])
        self.call("assets", "build", "unpack", "split.zip", "--out", "after")
        for path, rgb in zip(self.images, [(255, 0, 0), (0, 0, 255)]):
            with Image.open(self.cwd / "after" / path.name) as image:
                self.assertEqual(image.getpixel((0, 0))[:3], rgb)
                self.assertEqual(image.getpixel((image.width - 1, image.height - 1))[:3], rgb)
        with ZipFile(self.cwd / "split.zip") as z:
            self.assertNotIn("anim.bin", z.namelist())

    def test_reject_missing_or_unregistered_or_transparent(self):
        from PIL import Image

        self.images[0].rename(self.folder / "rogue.png")
        self.call(*self.args, "--out", "bad.zip", status=1)
        (self.folder / "rogue.png").unlink()
        self.call(*self.args, "--out", "bad.zip", status=2)
        Image.new("RGBA", (5, 3)).save(self.images[0])
        self.assertEqual(self.call(*self.args, "--out", "bad.zip", status=2)["code"], "unsupported_mesh")
        self.assertFalse((self.cwd / "bad.zip").exists())

    def test_stable_output_and_preserved_gaps(self):
        for name in ("first.zip", "second.zip"):
            self.call(*self.args, "--out", name)
        self.assertEqual((self.cwd / "first.zip").read_bytes(), (self.cwd / "second.zip").read_bytes())
        data = self.call("assets", "inspect", "first.zip", "--details")["data"]
        frames = data["build"]["symbols"][0]["frames"]
        self.assertEqual([(fr["framenum"], fr["duration"]) for fr in frames], [(0, 2), (3, 2)])

    def test_tampered_metadata(self):
        self.doc["source_sha256"] = "0" * 64
        self.manifest.write_text(json.dumps(self.doc))
        self.assertEqual(
            self.call(*self.args, "--out", "bad.zip", status=1)["code"], "manifest_mismatch"
        )

    def test_reject_implicit_numeric_coercion(self):
        for record, key, value in [
            (self.doc, "version", True),
            (self.doc["symbols"][0], "id", float(BLADE)),
            (self.frames[0], "duration", 2.0),
            (self.frames[0], "framenum", False),
            (self.frames[0]["rectangles"][0], "page", False),
        ]:
            with self.subTest(field=key):
                original = record[key]
                record[key] = value
                self.manifest.write_text(json.dumps(self.doc))
                self.call(*self.args, "--out", "bad.zip", status=2 if key == "version" else 1)
                self.assertFalse((self.cwd / "bad.zip").exists())
                record[key] = original
