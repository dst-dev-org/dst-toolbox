"""Visibility of RGBA differences is independent of strict byte equality."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


class PixelFidelity(unittest.TestCase):
    def test_hidden_rgb_remains_a_strict_loss(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("requires Pillow")
        from dst_toolbox.assets.scml.fidelity import Comparison

        frame = {"framenum": 0, "duration": 1, "x": 0, "y": 0, "w": 1, "h": 1}
        build = {"name": "test", "names": {}, "symbols": [{"id": 1, "frames": [frame]}]}
        for alpha, code in ((0, "hidden_rgb"), (1, "image_pixels")):
            a = Image.new("RGBA", (1, 1), (8, 4, 24, alpha))
            b = Image.new("RGBA", (1, 1), (0, 0, 0, alpha))
            check = Comparison("test.scml")
            check.compare_build(build, build, {(1, 0): a}, {(1, 0): b})
            self.assertEqual(check.report()["status"], "lossy")
            self.assertEqual(list(check.losses), [code])
