"""Asset comparison ignores ZIP metadata and compares world-aligned frames."""

import json
import struct
import unittest
from zipfile import ZipFile

from samples import archive
from test_sequence import ART
from test_texture import BACKEND, ConversionCase


@unittest.skipUnless(BACKEND, "requires ktech")
class AnimationDiff(ConversionCase):
    def setUp(self):
        super().setUp()
        self.call("assets", "anim", "pack", ART / "animation/crystal.json", "--out", "a.zip")
        with ZipFile(self.cwd / "a.zip") as z:
            self.members = {name: z.read(name) for name in reversed(z.namelist())}

    def compare(self):
        (self.cwd / "b.zip").write_bytes(archive(self.members))
        result = self.call("assets", "anim", "diff", "a.zip", "b.zip", "--out", "diff")
        self.assertEqual(json.loads((self.cwd / "diff/report.json").read_bytes()), result["data"])
        return result["data"]

    def test_reordered_zip(self):
        data = self.compare()
        self.assertTrue(data["equal"])
        self.assertTrue(data["anim_preserved"])
        self.assertEqual(data["compared_frames"], 19)
        self.call("assets", "anim", "diff", "a.zip", "b.zip", "--out", "diff", status=2)

    def test_fps_only(self):
        raw = bytearray(self.members["anim.bin"])
        struct.pack_into("<f", raw, 24 + 4 + len("idle") + 5, 40)
        self.members["anim.bin"] = raw
        data = self.compare()
        self.assertFalse(data["equal"])
        self.assertEqual(data["changed_pixels"], 0)
        self.assertIn("fps", data["tracks"][0]["changes"])

    def test_truncated_track_reports_first_removed_frame(self):
        raw = bytearray(self.members["anim.bin"])
        # Two single-layer tracks, 18 + 1 ticks, no events.
        struct.pack_into("<II", raw, 8, 18, 18)
        start = 24 + 4 + len("idle") + 13
        struct.pack_into("<I", raw, start - 4, 17)
        del raw[start + 17 * 64:start + 18 * 64]
        self.members["anim.bin"] = raw
        first = self.compare()["first_difference"]
        self.assertEqual((first["frame"], first["changes"][0]), (17, "removed"))

    def test_translation_moves_pixels(self):
        before = struct.pack("<6f", 1, 0, 0, 1, 0, 0)
        after = struct.pack("<6f", 1, 0, 0, 1, 1, 0)
        self.members["anim.bin"] = self.members["anim.bin"].replace(before, after)
        data = self.compare()
        self.assertGreater(data["changed_pixels"], 0)
        self.assertIn("matrix", data["first_difference"]["changes"])
        self.assertTrue((self.cwd / "diff" / data["first_difference"]["image"]).is_file())
