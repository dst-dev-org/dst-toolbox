"""Static atlas diagnostics and all-or-nothing texture batches."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from test_texture import BACKEND, ConversionCase

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from dst_toolbox.errors import Problem


@unittest.skipUnless(BACKEND, "requires ktech")
class Static(ConversionCase):
    def setUp(self):
        super().setUp()
        from PIL import Image

        self.root = self.cwd / "images"
        self.root.mkdir()
        Image.new("RGBA", (7, 3), "blue").save(self.root / "b.png")
        Image.new("RGBA", (1, 9), "red").save(self.root / "a.png")

    def batch(self, source="images", to="tex", out="tex", status=0):
        flags = ["--compression", "rgba"] if to == "tex" else []
        return self.call("assets", "batch", source, "--to", to, "--out", out, *flags, status=status)

    def test_deterministic_roundtrip(self):
        from PIL import Image

        report = self.batch()
        self.assertEqual([i["input"] for i in report["data"]["items"]], ["a.png", "b.png"])
        self.batch("tex", "png", "back")
        for path in self.root.iterdir():
            with Image.open(path) as before, Image.open(self.cwd / "back" / path.name) as after:
                self.assertEqual(before.size, after.size)
                self.assertEqual(before.tobytes(), after.tobytes())
        self.batch(status=2)

    def test_failure_rolls_back_good_items(self):
        (self.root / "bad.png").write_bytes(b"bad")
        report = self.batch(status=1)
        self.assertEqual(report["code"], "batch_failed")
        self.assertEqual([item["code"] for item in report["data"]["items"]], ["ok", "ok", "invalid_png"])
        self.assertFalse((self.cwd / "tex").exists())

    def test_preview(self):
        from PIL import Image

        self.call("assets", "atlas", "pack", "images", "--name", "icons", "--out", "packed")
        for i, policy in enumerate(["auto", "klei-half"]):
            target = f"sheet-{i}.png"
            data = self.call("assets", "atlas", "preview", "packed/icons.xml",
                             "--uv-policy", policy, "--out", target)["data"]
            self.assertEqual(data["policies"], ["klei-half"])
            self.assertEqual(len(data["elements"]), 2)
            with Image.open(self.cwd / target) as preview:
                self.assertEqual(preview.size, (data["width"], data["height"]))

    def test_budget_stops_remaining_reads(self):
        from dst_toolbox.assets import batch

        target = self.cwd / "result"
        options = SimpleNamespace(file=self.root, to="tex", out=target, compression="rgba",
                                  no_mipmaps=False, timeout=60)
        for budget, reads in (("MAX_BYTES", 0), ("MAX_PIXELS", 1)):
            with (patch.object(batch, budget, 1), patch.object(batch, "read_bytes", wraps=batch.read_bytes) as read,
                  self.assertRaises(Problem) as error):
                batch.run(options, None)
            self.assertEqual(read.call_count, reads)
            self.assertEqual([i["code"] for i in error.exception.context["items"]], ["limit_exceeded", "skipped"])
            self.assertFalse(target.exists())

    def test_case_collision_on_any_filesystem(self):
        from dst_toolbox.assets import batch

        other = self.cwd / "A.PNG"
        other.touch()
        with patch.object(Path, "iterdir", return_value=[self.root / "a.png", other]), self.assertRaises(Problem) as error:
            batch.plan(self.root, "tex")
        self.assertEqual(error.exception.code, "duplicate_output")

    def test_full_atlas_and_non_ascii_legend(self):
        from PIL import Image
        from dst_toolbox.assets.atlas import xmlio

        Image.new("RGBA", (80, 80), "blue").save(self.cwd / "large.png")
        self.call("assets", "tex", "pack", "large.png", "--out", "large.tex")
        entries = [{"name": f"{i}.tex", "box": [i % 32, i // 32, i % 32 + 1, i // 32 + 1]} for i in range(512)]
        legends = []
        for i, title in enumerate(("图标.tex", "示例.tex")):
            entries[0]["name"] = title
            xmlio.write(self.cwd / "large.xml", "large.tex", (80, 80), entries, "klei-half")
            data = self.call("assets", "atlas", "preview", "large.xml", "--out", f"sheet-{i}.png")["data"]
            self.assertEqual(data["elements"][0]["name"], title)
            self.assertLessEqual(data["height"], 8192)
            with Image.open(self.cwd / f"sheet-{i}.png") as sheet:
                legends.append(sheet.crop((0, 675, 300, 696)).tobytes())
        self.assertNotEqual(*legends)
