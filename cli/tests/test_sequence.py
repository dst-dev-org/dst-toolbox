"""Frame exports are checked against the independent single-frame command."""

import unittest
from pathlib import Path

from test_texture import BACKEND, ConversionCase

ART = Path(__file__).resolve().parents[1] / "examples"


@unittest.skipUnless(BACKEND, "requires ktech")
class Exports(ConversionCase):
    def setUp(self):
        super().setUp()
        self.call("assets", "anim", "pack", ART / "animation/crystal.json", "--out", "a.zip")
        self.args = ("assets", "anim", "render", "a.zip", "--bank", "crystal",
                     "--animation", "idle", "--facing", "down")

    def test_sequence_keeps_duplicate_ticks(self):
        result = self.call(*self.args, "--out", "frames")
        self.assertEqual(len(result["artifacts"]), 18)
        for i in [0, 11, 12, 17]:
            path = f"{i}.png"
            self.call(*self.args, "--frame", str(i), "--out", path)
            self.assertEqual((self.cwd / path).read_bytes(),
                             (self.cwd / f"frames/{i:04}.png").read_bytes())
        self.call(*self.args, "--out", "frames", status=2)
        self.call(*self.args, "--out", "x.png", status=2)
        self.assertFalse((self.cwd / "x.png").exists())

    def test_gif_30fps_and_sheet(self):
        from PIL import Image

        report = self.call(*self.args, "--out", "a.gif")
        self.assertIn("gif_palette_and_binary_alpha", report["warnings"])
        with Image.open(self.cwd / "a.gif") as gif:
            self.assertEqual((gif.info["loop"], gif.n_frames), (0, 18))
            elapsed = 0
            for i in range(18):
                gif.seek(i)
                elapsed += gif.info["duration"]
                self.assertLessEqual(abs(elapsed - (i + 1) * 1000 / 30), 5)
        sheet = self.call(*self.args, "--sheet", "--out", "a.png")["data"]
        self.assertEqual((sheet["frames"][0], sheet["frames"][-1]), (0, 17))
        with Image.open(self.cwd / "a.png") as image:
            self.assertEqual(image.size, (sheet["width"], sheet["height"]))
        self.call(*self.args, "--sheet", "--frame", "0", "--out", "bad.png", status=2)

    def test_overview_lists_all_actions(self):
        data = self.call("assets", "anim", "render", "a.zip", "--sheet", "--out", "all.png")["data"]
        self.assertEqual([a["animation"] for a in data["tiles"]], ["idle", "show"])
        self.call("assets", "anim", "render", "a.zip", "--bank", "crystal", "--sheet",
                  "--out", "bad.png", status=2)
