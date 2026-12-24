"""Manifest to ZIP, binary spot checks and an independent M3 round trip."""

import json
import os
import unittest
from struct import unpack_from
from zipfile import ZipFile

from test_texture import BACKEND, ConversionCase
from windows_support import make_directory_link


def action(name="idle", facing=None):
    result = {"name": name, "fps": 30, "frames": [{"symbol": "body", "frame": 0, "duration_ticks": 1}]}
    if facing is not None:
        result["facing"] = facing
    return result


@unittest.skipUnless(BACKEND, "set DST_TEST_BACKEND for animation creation")
class AnimPack(ConversionCase):
    def setUp(self):
        super().setUp()
        from PIL import Image

        self.folder = self.cwd / "素材"
        self.folder.mkdir()
        self.source = self.folder / "item.json"
        self.doc = {
            "build": "test_item",
            "symbols": [
                {
                    "name": "body",
                    "frames": [
                        {"image": "a.png", "pivot_px": [3, 7]},
                        {"image": "b.png", "pivot_px": [-0.25, 12.75]},
                    ],
                },
                {"name": "swap_item", "frames": [{"image": "手持, 图.png", "pivot_px": [16, 60]}]},
            ],
            "bank": "item_bank",
            "animations": [action(facing="down")],
        }
        for name, size, color in [
            ("a.png", (32, 48), "red"),
            ("b.png", (13, 17), "green"),
            ("手持, 图.png", (32, 48), "blue"),
        ]:
            image = Image.new("RGBA", size, color)
            image.putpixel((1, 2), (255, 255, 0, 255))
            image.save(self.folder / name)

    def pack(self, output="result.zip", *, status=0, compression="rgba"):
        self.source.write_text(json.dumps(self.doc))
        result = self.call(
            "assets",
            "anim",
            "pack",
            self.source,
            "--out",
            output,
            "--compression",
            compression,
            status=status,
        )
        self.assertEqual(result["command"], "assets.anim.pack")
        if status:
            self.assertFalse((self.cwd / output).exists())
        return result

    def inspect(self, filename="result.zip"):
        self.call("assets", "validate", filename)
        return self.call("assets", "inspect", filename, "--details")["data"]

    def test_single_tick_binary(self):
        result = self.pack()["data"]
        self.assertEqual(result["kind"], "combined")
        self.assertEqual(result["animations"][0]["frame_count"], 1)
        with ZipFile(self.cwd / "result.zip") as z:
            raw = z.read("anim.bin")
        self.assertEqual(unpack_from("<4s5I", raw), (b"ANIM", 4, 1, 1, 0, 1))
        length, name, mask, bank, fps, count = unpack_from("<I4sBIfI", raw, 24)
        self.assertEqual((length, name, mask, fps, count), (4, b"idle", 8, 30, 1))
        self.assertEqual(unpack_from("<4fII", raw, 45), (13, 17, 36, 53, 0, 1))
        symbol, n, layer, *matrix = unpack_from("<III7f", raw, 69)
        self.assertEqual((bank, symbol, n, layer), (2649628552, 111721250, 0, 111721250))
        self.assertEqual(matrix, [1, 0, 0, 1, 0, 0, -5])
        data = self.inspect()
        self.assertEqual(data["anim"]["names"][str(bank)], "item_bank")
        self.assertEqual(data["anim"]["names"][str(symbol)], "body")
        by_name = {s["name"]: s["frames"] for s in data["build"]["symbols"]}
        self.assertEqual([(f["x"], f["y"]) for f in by_name["body"]], [(13, 17), (6.75, -4.25)])
        self.assertEqual(by_name["swap_item"][0]["y"], -36)

    def test_pure_build(self):
        del self.doc["bank"], self.doc["animations"]
        result = self.pack()["data"]
        self.assertEqual(result["kind"], "build")
        self.assertEqual(result["animations"], [])
        self.assertIsNone(result["anim_sha256"])
        self.assertNotIn("anim", self.inspect())
        self.call("assets", "build", "unpack", "result.zip", "--out", "edit")
        self.call("assets", "build", "pack", "edit/build.json", "--out", "back.zip", "--strict")
        with ZipFile(self.cwd / "back.zip") as z:
            self.assertEqual(set(z.namelist()), {"atlas-0.tex", "build.bin"})

    def test_tick_order_and_rebuild(self):
        from PIL import Image

        anim = self.doc["animations"][0]
        anim["frames"][0]["duration_ticks"] = 2
        anim["frames"].append({"symbol": "body", "frame": 1, "duration_ticks": 3})
        self.doc["animations"].append(action(facing="up"))
        self.pack()
        original = self.inspect()
        first, second = original["anim"]["animations"]
        self.assertEqual([first["facing"], second["facing"]], [8, 2])
        self.assertEqual([f["elements"][0]["frame"] for f in first["frames"]], [0, 0, 1, 1, 1])
        self.assertEqual(first["frames"][2]["bounds"], [6.75, -4.25, 15, 19])
        self.assertEqual(first["frame_count"] / first["fps"], 5 / 30)
        self.call("assets", "build", "unpack", "result.zip", "--out", "edit")
        manifest = json.loads((self.cwd / "edit/build.json").read_bytes())
        for symbol in manifest["symbols"]:
            source = next(s for s in self.doc["symbols"] if s["name"] == symbol["name"])
            for item, frame in zip(source["frames"], symbol["frames"], strict=True):
                self.assertEqual(item["pivot_px"], frame["pivot_px"])
                self.assertEqual(frame["duration"], 1)
                with (
                    Image.open(self.folder / item["image"]) as a,
                    Image.open(self.cwd / "edit" / frame["file"]) as b,
                ):
                    self.assertEqual(a.tobytes(), b.tobytes())
        self.call("assets", "build", "pack", "edit/build.json", "--out", "back.zip", "--strict")
        self.assertEqual(original["anim"], self.inspect("back.zip")["anim"])
        with ZipFile(self.cwd / "result.zip") as a, ZipFile(self.cwd / "back.zip") as b:
            self.assertEqual(a.read("anim.bin"), b.read("anim.bin"))

    def test_all_directions_and_dxt5(self):
        names = [
            None,
            "right",
            "up",
            "left",
            "down",
            "upright",
            "upleft",
            "downright",
            "downleft",
            "side",
            "upside",
            "downside",
            "45s",
            "90s",
        ]
        self.doc["animations"] = [action(f"act{i}", n) for i, n in enumerate(names)]
        self.pack(compression="dxt5")
        data = self.inspect()
        self.assertEqual(data["textures"]["atlas-0.tex"]["format"], "DXT5")
        self.assertEqual(
            [a["facing"] for a in data["anim"]["animations"]],
            [255, 1, 2, 4, 8, 16, 32, 64, 128, 5, 48, 192, 240, 15],
        )

    def test_bad_references_and_directions(self):
        a = self.doc["animations"][0]
        f = a["frames"][0]
        for node, key, value, code in [
            (a, "facing", "south", "invalid_facing"),
            (f, "symbol", "missing", "missing_symbol"),
            (f, "frame", 2, "missing_frame"),
            (self.doc["symbols"][1], "name", "BODY", "duplicate_symbol"),
            (self.doc, "bank", "BODY", "name_collision"),
        ]:
            with self.subTest(field=key):
                old = node[key]
                node[key] = value
                self.assertEqual(self.pack(status=1)["code"], code)
                node[key] = old
        self.doc["animations"].append(action(facing="90s"))
        self.assertEqual(self.pack(status=1)["code"], "overlapping_facing")

    def test_bad_numbers_and_fields(self):
        a = self.doc["animations"][0]
        f = a["frames"][0]
        pic = self.doc["symbols"][0]["frames"][0]
        for node, key, values in [
            (f, "frame", [False, 1.0, -1]),
            (f, "duration_ticks", [0, True, -1, 1.5]),
            (a, "fps", [False, 0, -5, 30.1, 10**50]),
            (a, "frames", [None, []]),
            (pic, "pivot_px", [[True, 2], [1], [float("nan"), 0], [0, float("inf")]]),
            (self.doc, "animations", [None, []]),
        ]:
            for value in values:
                with self.subTest(field=key, value=value):
                    old = node[key]
                    node[key] = value
                    self.pack(status=1)
                    node[key] = old
        f["duration_ticks"] = 25001
        self.assertEqual(self.pack(status=2)["code"], "limit_exceeded")
        f["duration_ticks"] = 1
        f["duration"] = 1
        self.pack(status=1)
        del self.doc["animations"]
        self.pack(status=1)

    def test_image_boundary(self):
        pic = self.doc["symbols"][0]["frames"][0]
        link = self.folder / "link.png"
        if os.name == "nt":
            # File symlinks need a privilege this test cannot assume. A junction
            # with the same .png name exercises the same link rejection path.
            make_directory_link(link, self.folder)
        else:
            link.symlink_to(self.folder / "a.png")
        for name, status in [("../a.png", 1), ("con.png", 1), ("link.png", 1), ("absent.png", 2)]:
            with self.subTest(name=name):
                pic["image"] = name
                self.pack(status=status)

    def test_deterministic_and_no_overwrite(self):
        self.pack("a.zip")
        self.pack("b.zip")
        before = (self.cwd / "a.zip").read_bytes()
        self.assertEqual(before, (self.cwd / "b.zip").read_bytes())
        self.call("assets", "anim", "pack", self.source, "--out", "a.zip", status=2)
        self.assertEqual(before, (self.cwd / "a.zip").read_bytes())

    def test_reuse_png_and_switch_symbols(self):
        self.doc["symbols"][1]["frames"][0]["image"] = "a.png"
        self.doc["animations"] = [action()]
        self.doc["animations"][0]["frames"].append(
            {"symbol": "swap_item", "frame": 0, "duration_ticks": 1}
        )
        self.pack()
        data = self.inspect()
        anim = data["anim"]["animations"][0]
        self.assertEqual([f["bounds"][:2] for f in anim["frames"]], [[13, 17], [0, -36]])
        keys = [f["elements"][0]["symbol_id"] for f in anim["frames"]]
        self.assertEqual([data["anim"]["names"][str(k)] for k in keys], ["body", "swap_item"])

    def test_cumulative_budget(self):
        self.doc["animations"][0]["frames"][0]["duration_ticks"] = 25000
        self.doc["animations"].append(action("long"))
        self.assertEqual(self.pack(status=2)["code"], "limit_exceeded")

    def test_manifest_contract(self):
        self.assertIn("assets.anim.pack", self.call("capabilities")["data"]["actions"])
        self.call("doctor", "--for", "assets.anim.pack")
        self.source.write_text('{"build":"a","build":"b","symbols":[]}')
        result = self.call("assets", "anim", "pack", self.source, "--out", "bad.zip", status=1)
        self.assertEqual(result["code"], "invalid_manifest")
        self.assertFalse((self.cwd / "bad.zip").exists())
        self.pack()
        self.call("assets", "build", "unpack", "result.zip", "--out", "edit")
        self.call("assets", "anim", "pack", "edit/build.json", "--out", "bad.zip", status=1)
        self.assertFalse((self.cwd / "bad.zip").exists())

    def test_huge_duration_keeps_json_report(self):
        step = {"symbol": "body", "frame": 1, "duration_ticks": 10**4300 - 1}
        self.doc["animations"][0]["frames"].append(step)
        result = self.pack(status=2)
        self.assertEqual(result["code"], "limit_exceeded")
        self.assertEqual(result["data"]["step"], 1)

    def test_remote_fractional_pivot(self):
        self.doc["symbols"][0]["frames"][0]["pivot_px"] = [65536.1, -65535.004]
        self.assertIn("pivot_rounded", self.pack()["warnings"])
        data = self.inspect()
        body = next(s for s in data["build"]["symbols"] if s["name"] == "body")
        frame = body["frames"][0]
        self.assertAlmostEqual(frame["x"], 16 - 65536.1, delta=0.005)
        self.assertAlmostEqual(frame["y"], 24 + 65535.004, delta=0.005)
        self.assertEqual(
            data["anim"]["animations"][0]["frames"][0]["bounds"][:2], [frame["x"], frame["y"]]
        )
        self.call("assets", "build", "unpack", "result.zip", "--out", "edit")
        self.call("assets", "build", "pack", "edit/build.json", "--out", "back.zip", "--strict")
