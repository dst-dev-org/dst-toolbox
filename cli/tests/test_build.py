"""Hand-packed BILD v6, two independent triangles and uncompressed, bottom-up KTEX."""

import json
import unittest
from struct import pack, pack_into
from zipfile import ZipFile

from samples import BLADE, PAGE, anim, archive, names, string
from test_texture import BACKEND, ConversionCase


def sample(*, actions=True, table=True, mirror=False, empty=False):
    # The original 5x3 canvas has only a 3x2 mesh. Solid magenta outside must not leak.
    rows = [[(255, 0, 255, 255)] * 8 for _ in range(4)]
    rows[1][2:5] = [(255, 0, 0, 255), (0, 255, 0, 255), (0, 0, 255, 255)]
    rows[2][2:5] = [(255, 255, 0, 255), (0, 0, 0, 0), (0, 255, 255, 255)]
    tex = pack("<4sIHHHI", b"KTEX", 0xFFFC2240, 8, 4, 32, 128)
    tex += b"".join(bytes(pixel) for row in reversed(rows) for pixel in row)
    header = (
        pack("<4sIII", b"BILD", 6, 1, 1) + string(b"asymmetric") + pack("<I", 1) + string(PAGE.encode())
    )
    count = 0 if empty else 6
    build = header + pack("<IIII4fIII", BLADE, 1, 0, 2, 1, -1.75, 5, 3, 0, count, count)
    if count:
        for x, y in [(0, 0), (3, 0), (0, 2), (3, 0), (3, 2), (0, 2)]:
            build += pack(
                "<6f", x - 0.5, y - 3.25, 0, ((5 - x) if mirror else (2 + x)) / 8, (3 - y) / 4, 0
            )
    if table:
        build += names([(BLADE, b"blade")])
    content = {"build.bin": build, PAGE: tex}
    if actions:
        event = bytearray(anim())
        pack_into("<4f", event, 45, 0, 0, 32, 32)
        content["anim.bin"] = bytes(event)
    return content


@unittest.skipUnless(BACKEND, "set DST_TEST_BACKEND for Build conversions")
class Build(ConversionCase):
    def unpack(self, content, folder="edit", status=0):
        source = self.cwd / (folder + ".zip")
        source.write_bytes(archive(content))
        return self.call("assets", "build", "unpack", source, "--out", folder, status=status)

    def pack(self, name, *args, status=0):
        return self.call(
            "assets",
            "build",
            "pack",
            "edit/build.json",
            "--out",
            name,
            "--compression",
            "rgba",
            *args,
            status=status,
        )

    def edit(self):
        return json.loads((self.cwd / "edit/build.json").read_bytes())

    def test_combined_roundtrip_and_skin(self):
        from PIL import Image

        source = sample()
        self.unpack(source)
        doc = self.edit()
        frame = doc["symbols"][0]["frames"][0]
        self.assertEqual((frame["framenum"], frame["duration"], frame["pivot_px"]), (0, 2, [1.5, 3.25]))
        path = self.cwd / "edit" / frame["file"]
        with Image.open(path) as image:
            self.assertEqual(image.size, (5, 3))
            self.assertEqual(image.getpixel((1, 0)), (255, 0, 0, 255))
            self.assertEqual(image.getpixel((3, 1)), (0, 255, 255, 255))
            self.assertEqual(image.getpixel((0, 2)), (0, 0, 0, 0))
            new = image.copy()
        result = self.pack("plain.zip", "--strict")
        self.assertTrue(result["data"]["anim_preserved"])
        self.assertEqual(result["data"]["bbox"]["checked_frames"], 1)
        new.putpixel((0, 2), (255, 255, 255, 255))
        new.save(path)
        edited = self.pack("changed.zip", "--strict")
        self.assertTrue(edited["data"]["edits"][0]["image_changed"])
        for stem in ("plain", "changed"):
            with ZipFile(self.cwd / f"{stem}.zip") as z:
                self.assertEqual(z.read("anim.bin"), source["anim.bin"])
            self.call("assets", "validate", stem + ".zip")
            self.call("assets", "build", "unpack", stem + ".zip", "--out", stem)
            with Image.open(self.cwd / stem / path.name) as tile:
                self.assertEqual(tile.getpixel((0, 2))[3], 0 if stem == "plain" else 255)
                self.assertEqual(tile.getpixel((1, 0)), (255, 0, 0, 255))

    def test_pure_build_with_unknown_name(self):
        self.unpack(sample(actions=False, table=False))
        self.assertIsNone(self.edit()["symbols"][0]["name"])
        result = self.pack("pure.zip")
        self.assertEqual(result["data"]["bbox"]["status"], "not_checked")
        with ZipFile(self.cwd / "pure.zip") as z:
            self.assertNotIn("anim.bin", z.namelist())
        obj = self.call("assets", "inspect", "pure.zip")
        self.assertEqual(obj["data"]["build"]["symbols"][0]["id"], BLADE)
        self.assertIn("unresolved_names", obj["warnings"])

    def test_existing_overflow_and_rounded_pivot(self):
        parts = sample()
        parts["anim.bin"] = anim()
        self.unpack(parts)
        result = self.pack("unchanged.zip", "--strict")
        self.assertIn("bbox_preexisting", result["warnings"])
        self.assertEqual(result["data"]["bbox"]["changed_frames"], 0)
        doc = self.edit()
        doc["symbols"][0]["frames"][0]["pivot_px"] = [65536.0032, -131072]
        (self.cwd / "edit/build.json").write_text(json.dumps(doc))
        result = self.pack("moved.zip")
        self.assertIn("pivot_rounded", result["warnings"])
        self.assertIn("bbox_changed", result["warnings"])
        self.call("assets", "build", "unpack", "moved.zip", "--out", "again")

    def test_strict_pivot_and_resize(self):
        from PIL import Image

        self.unpack(sample())
        doc = self.edit()
        frame = doc["symbols"][0]["frames"][0]
        frame["pivot_px"] = [100, 80]
        (self.cwd / "edit/build.json").write_text(json.dumps(doc))
        self.assertEqual(self.pack("bad.zip", "--strict", status=1)["code"], "bbox_changed")
        self.assertFalse((self.cwd / "bad.zip").exists())
        Image.new("RGBA", (8, 9), "green").save(self.cwd / "edit" / frame["file"])
        self.assertEqual(self.pack("bad.zip", status=1)["code"], "size_mismatch")
        result = self.pack("ok.zip", "--allow-resize")
        self.assertIn("bbox_changed", result["warnings"])
        self.assertTrue(result["data"]["edits"][0]["resized"])
        b = self.call("assets", "inspect", "ok.zip", "--details")["data"]["build"]
        self.assertEqual(b["symbols"][0]["frames"][0]["x"], -96)

    def test_untrusted_changes(self):
        self.unpack(sample())
        manifest = self.cwd / "edit/build.json"
        original = manifest.read_bytes()
        for field, value in [
            ("file", "../victim.png"),
            ("duration", 7),
            ("framenum", 1),
            ("pivot_px", [None, 0]),
        ]:
            doc = json.loads(original)
            doc["symbols"][0]["frames"][0][field] = value
            manifest.write_text(json.dumps(doc))
            self.assertEqual(self.pack("bad.zip", status=1)["code"], "manifest_mismatch")
        manifest.write_bytes(original)
        (self.cwd / "edit/anim.bin").write_bytes(anim())
        self.assertEqual(self.pack("bad.zip", status=1)["code"], "manifest_mismatch")
        self.assertFalse((self.cwd / "bad.zip").exists())

    def test_bad_inputs_never_publish(self):
        for i, content in enumerate([sample(mirror=True), sample(empty=True)]):
            obj = self.unpack(content, str(i), 2)
            self.assertEqual(obj["code"], "unsupported_mesh")
            self.assertFalse((self.cwd / str(i)).exists())
        raw = sample()
        raw["anim.bin"] = anim(2)
        self.assertEqual(self.unpack(raw, "mismatch", 1)["code"], "missing_frame")
        raw = sample()
        del raw[PAGE]
        self.assertEqual(self.unpack(raw, "missing", 2)["code"], "missing_texture")
        self.assertEqual(
            self.unpack({**sample(), "other": b"kept?"}, "extras", 2)["code"], "unsupported_members"
        )
