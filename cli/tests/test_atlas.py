"""Atlas projections, real pack/unpack, editable manifests and publication races."""

import json
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor

from test_cli import ENTRY
from test_texture import BACKEND, ConversionCase


@unittest.skipUnless(BACKEND, "set DST_TEST_BACKEND for atlas integration")
class Atlas(ConversionCase):
    def setUp(self):
        super().setUp()
        from PIL import Image

        self.source = self.cwd / "输入"
        self.source.mkdir()
        for name, dimensions, color in [
            ("blue", (7, 5), "blue"),
            ("红, 色", (1, 3), "red"),
            ("dot", (1, 1), "yellow"),
        ]:
            Image.new("RGBA", dimensions, color).save(self.source / (name + ".png"))
        self.xml = self.cwd / "manual.xml"

    def manual(self, uv=(0.1875, 0.625, 0.4375, 0.875), name="gem.tex", page="sheet.tex"):
        u1, v1, u2, v2 = uv
        self.xml.write_text(
            f'<Atlas><Texture filename="{page}"/><Elements>'
            f'<Element name="{name}" u1="{u1}" v1="{v1}" u2="{u2}" v2="{v2}"/>'
            "</Elements></Atlas>",
            encoding="utf-8",
        )

    def sheet(self):
        from PIL import Image

        im = Image.new("RGBA", (8, 4), "blue")
        im.paste("red", (1, 0, 4, 2))
        im.save(self.cwd / "base.png")
        self.call("assets", "tex", "pack", "base.png", "--out", "sheet.tex", "--compression", "rgba")

    def test_hand_computed_uv(self):
        from PIL import Image

        self.sheet()
        for policy, coords in [
            ("klei-half", (0.1875, 0.625, 0.4375, 0.875)),
            ("edges", (0.125, 0.5, 0.5, 1)),
        ]:
            self.manual(coords)
            obj = self.call("assets", "atlas", "inspect", self.xml, backend=None)
            self.assertEqual(self.call("assets", "inspect", self.xml, backend=None)["data"], obj["data"])
            self.assertEqual(obj["data"]["detected_policy"], policy)
            self.assertEqual(obj["data"]["candidates"][policy]["boxes"][0]["box"], [1, 0, 4, 2])
            self.call("assets", "atlas", "unpack", self.xml, "--out", policy)
            with Image.open(self.cwd / policy / "gem.png") as im:
                self.assertEqual(im.size, (3, 2))
                self.assertEqual(im.getcolors(), [(6, (255, 0, 0, 255))])

    def test_unknown_policy_and_missing_page(self):
        self.manual((0.2, 0.6, 0.43, 0.875))
        data = self.call("assets", "atlas", "inspect", self.xml)["data"]
        self.assertEqual(data["candidates"], {})
        args = ["assets", "atlas", "unpack", self.xml, "--out", "out"]
        self.assertEqual(self.call(*args, status=2)["code"], "missing_texture")
        self.sheet()
        obj = self.call("assets", "atlas", "inspect", self.xml)
        self.assertEqual(obj["data"]["detected_policy"], "uncertain")
        self.assertEqual(set(obj["data"]["candidates"]), {"klei-half", "edges"})
        self.assertIn("uv_policy_unknown", obj["warnings"])
        self.assertEqual(self.call(*args, status=2)["code"], "uv_policy_unknown")
        self.assertFalse((self.cwd / "out").exists())
        self.assertIn("uv_rounded", self.call(*args, "--uv-policy", "klei-half")["warnings"])

    def test_invalid_xml(self):
        for raw in ["<!DOCTYPE Atlas><Atlas/>", '<!DOCTYPE Atlas [<!ENTITY x "text">]><Atlas/>', "<"]:
            self.xml.write_text(raw, encoding="utf-8")
            self.assertEqual(self.call("assets", "inspect", self.xml, status=1)["code"], "invalid_xml")
        for args in [
            {"page": "../escape.tex"},
            {"name": "aux.tex"},
            {"uv": ("nan", 0, 1, 1)},
            {"uv": (0, 1, 1, 0)},
            {"uv": (0, 0, 1.1, 1)},
        ]:
            self.manual(**args)
            self.call("assets", "inspect", self.xml, status=1)
        self.sheet()
        self.manual((0.1875, 0.625, 0.1875, 0.875))
        self.call(
            "assets", "atlas", "unpack", self.xml, "--uv-policy", "edges", "--out", "bad", status=1
        )

    def test_edit_one_and_repack(self):
        from PIL import Image

        for fmt in ("rgba", "dxt5"):
            name = "icons"
            self.call(
                "assets",
                "atlas",
                "pack",
                self.source,
                "--name",
                name,
                "--out",
                fmt,
                "--compression",
                fmt,
            )
            editable = self.cwd / ("edit-" + fmt)
            self.call("assets", "atlas", "unpack", f"{fmt}/icons.xml", "--out", editable)
            table = editable / "atlas.json"
            config = json.loads(table.read_bytes())
            files = {item["file"]: item for item in config["elements"]}
            self.assertEqual(set(files), {"blue.png", "红, 色.png", "dot.png"})
            files["blue.png"]["name"] = "original.tex"
            table.write_text(json.dumps(config), encoding="utf-8")
            Image.new("RGBA", (1, 1), "lime").save(editable / "dot.png")
            second = "repack-" + fmt
            out = self.cwd / ("final-" + fmt)
            self.call(
                "assets",
                "atlas",
                "pack",
                editable,
                "--name",
                name,
                "--out",
                second,
                "--compression",
                fmt,
            )
            self.call("assets", "atlas", "unpack", f"{second}/icons.xml", "--out", out)
            for filename, size, color in [
                ("original.png", (7, 5), (0, 0, 255, 255)),
                ("红, 色.png", (1, 3), (255, 0, 0, 255)),
                ("dot.png", (1, 1), (0, 255, 0, 255)),
            ]:
                with Image.open(out / filename) as tile:
                    self.assertEqual(tile.size, size)
                    self.assertEqual(tile.getcolors(), [(tile.width * tile.height, color)])

    def test_manifest_rejects_collisions_and_escape(self):
        manifest = self.source / "atlas.json"
        args = ("assets", "atlas", "pack", self.source, "--out", "bad", "--name", "ui")
        for filename, box in [
            ("blue.png", [0, 0, 9, 4]),
            ("../blue.png", [0, 0, 7, 5]),
            ("absent.png", [0, 0, 7, 5]),
            ("blue.png", [0, 0, 7, 5]),
        ]:
            record = {
                "version": 1,
                "size": [8, 8],
                "uv_policy": "edges",
                "elements": [
                    {"file": filename, "name": "blue.tex", "box": box},
                    {
                        "file": "dot.png",
                        "name": "BLUE.TEX" if filename == "blue.png" else "dot.tex",
                        "box": [7, 7, 8, 8],
                    },
                ],
            }
            manifest.write_text(json.dumps(record), encoding="utf-8")
            self.call(*args, status=1)
        self.assertFalse((self.cwd / "bad").exists())

    def test_single_and_overflow(self):
        from PIL import Image

        self.call(
            "assets",
            "atlas",
            "pack",
            self.source / "dot.png",
            "--out",
            "single",
            "--name",
            "gem",
            "--uv-policy",
            "edges",
        )
        info = self.call("assets", "inspect", "single/gem.xml")["data"]
        self.assertEqual(info["detected_policy"], "edges")
        Image.new("RGBA", (2049, 1)).save(self.source / "big.png")
        self.call("assets", "atlas", "pack", self.source, "--out", "large", "--name", "huge", status=2)
        self.assertFalse((self.cwd / "large").exists())

    def test_competing_writers(self):
        def compete():
            return subprocess.run(
                [
                    sys.executable,
                    "-B",
                    ENTRY,
                    "--json",
                    "--backend-root",
                    BACKEND,
                    "assets",
                    "atlas",
                    "pack",
                    self.source,
                    "--out",
                    "winner",
                    "--name",
                    "ui",
                ],
                cwd=self.cwd,
                capture_output=True,
                check=False,
                timeout=15,
            )

        with ThreadPoolExecutor(2) as executor:
            results = list(executor.map(lambda _: compete(), range(2)))
        self.assertEqual(sorted(r.returncode for r in results), [0, 2])
        self.assertEqual({json.loads(r.stdout)["code"] for r in results}, {"ok", "output_exists"})
        self.assertEqual({p.name for p in (self.cwd / "winner").iterdir()}, {"ui.xml", "ui.tex"})
        self.assertFalse(list(self.cwd.glob(".dst-*")))

    def test_png_element_keeps_one_extension(self):
        self.sheet()
        self.manual(name="map.png")
        self.call("assets", "atlas", "unpack", self.xml, "--out", "edit")
        self.assertTrue((self.cwd / "edit/map.png").exists())
        data = self.call("assets", "atlas", "pack", "edit", "--name", "ui", "--out", "new")["data"]
        self.assertEqual(data["elements"][0]["name"], "map.png")
