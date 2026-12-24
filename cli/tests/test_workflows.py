"""Black-box workflow tests. Synthetic data only, no client, Steam or live mods."""

import json
import os
from pathlib import Path
import unittest
from zipfile import ZipFile

from samples import PAGE, archive, build, complete, tex
from test_texture import BACKEND, ConversionCase

PARSER = 'fullmoon-dst.exe' if os.name == 'nt' else 'fullmoon-dst'


class Catalog(ConversionCase):
    def setUp(self):
        super().setUp()
        self.mod = self.cwd / "模组"
        anim = self.mod / "anim"
        anim.mkdir(parents=True)
        (anim / "blade.zip").write_bytes(complete())
        (self.mod / "icon.tex").write_bytes(tex())
        (self.mod / "icon.xml").write_text(
            '<Atlas><Texture filename="icon.tex"/><Elements><Element name="gear.tex" '
            'u1="0" v1="0" u2="1" v2="1"/></Elements></Atlas>')

    def test_search(self):
        for term in ("sword", "BLADE", "hero", "Idle", "gear.tex"):
            data = self.call("assets", "catalog", self.mod, "--query", term)["data"]
            self.assertEqual(len(data["items"]), 1)
            self.assertFalse(data["issues"])
        self.assertEqual(len(self.call("assets", "catalog", self.mod, "--limit", "1")["data"]["items"]), 1)
        (self.mod / "bad.zip").write_bytes(b"bad")
        self.assertTrue(self.call("assets", "catalog", self.mod)["data"]["issues"])
        self.assertEqual(len(list(self.mod.iterdir())), 4)

    @unittest.skipUnless(BACKEND and (Path(BACKEND) / PARSER).is_file(), "requires fullmoon-dst")
    def test_static_references(self):
        main = self.mod / "modmain.lua"
        example = '''-- Asset("ANIM","anim/missing.zip")
local assets = { Asset("ANIM", "anim/blade.zip"), Asset("ATLAS","icon.xml") }
inst.AnimState:SetBank("hero")
inst.AnimState:SetBuild("sword")
inst.AnimState:PlayAnimation("idle", true)
inst.AnimState:OverrideSymbol("hand", "sword", "blade")
RegisterInventoryItemAtlas("icon.xml","gear.tex")
'''
        main.write_text(example)
        clean = self.call("assets", "audit", self.mod)["data"]
        self.assertEqual(clean["issues"], [])
        main.write_text(example.replace("idle","oops").replace('"blade"', '"bad"').replace("gear.tex","wrong.tex")
                        + 'Asset("ANIM","anim/absent.zip")\nAsset("ANIM","anim/BLADE.zip")')
        data = self.call("assets", "audit", self.mod, status=1)["data"]
        issues = {i["code"]: i["line"] for i in data["issues"]}
        self.assertEqual(issues["missing_asset"], 8)
        self.assertEqual(issues["missing_symbol"], 6)
        self.assertEqual(issues["missing_animation"], 5)
        self.assertEqual(issues["missing_element"], 7)
        self.assertEqual(issues["case_mismatch"], 9)
        main.write_text('inst.components.inventoryitem.atlasname = "icon.xml"\n'
                        'inst.components.inventoryitem.imagename = "absent"')
        data = self.call("assets", "audit", self.mod, status=1)["data"]
        self.assertEqual(data["issues"][0]["code"], "missing_element")
        main.write_text(example + 'inst.AnimState:SetBank(dynamic)\ninst.AnimState:PlayAnimation("external")')
        self.assertTrue(self.call("assets", "audit", self.mod)["warnings"])

    @unittest.skipUnless(BACKEND and (Path(BACKEND) / PARSER).is_file(), "requires fullmoon-dst")
    def test_unknown_and_shadowed(self):
        main = self.mod / "modmain.lua"
        main.write_text('local function Asset(a,b) end\nAsset("ANIM","fake.zip")\n'
                        'other.Asset("IMAGE","absent.tex")\nother:Asset("ANIM","missing.zip")\n'
                        'inst.components.inventoryitem.atlasname = "images/inventoryimages.xml"')
        report = self.call("assets", "audit", self.mod)
        self.assertIn("external_or_unknown", report["warnings"])
        main.write_text('Asset("ANIM","missing.zip")\ninst.components.foo = obj')
        data = self.call("assets", "audit", self.mod, status=1)["data"]
        self.assertEqual([i["code"] for i in data["issues"]], ["missing_asset","lua_partial"])
        self.assertIn("fullmoon-dst", self.call("assets", "audit", self.mod, status=2, backend=None)["message"])


class Pictures(ConversionCase):
    def test_image(self):
        from PIL import Image

        src = Image.new("RGBA", (4, 2), "red")
        src.putpixel((0, 0), (0, 0, 255, 255))
        src.save(self.cwd / "sample.png")
        args = ("assets", "image", "sample.png")
        self.call(*args, "--size", "6x6", "--padding", "1", "--flip-x", "--out", "a.png", backend=None)
        with Image.open(self.cwd / "a.png") as result:
            self.assertEqual(result.getbbox(), (1, 2, 5, 4))
            self.assertEqual(result.getpixel((4, 2)), (0, 0, 255, 255))
        result = self.call(*args, "--preset", "inventory", "--fit", "cover", "--out", "b.png")["data"]
        self.assertEqual((result["width"], result["height"]), (64, 64))
        for extra in [("--size",""), ("--size","0x2"), ("--size","1024x999999"), ("--preset","map","--padding","16")]:
            self.call(*args, *extra, "--out", "bad.png", status=2)


class Edits(ConversionCase):
    def test_edit(self):
        (self.cwd / "a.zip").write_bytes(complete())
        args = ("assets", "anim", "edit", "a.zip", "--animation", "idle")
        self.call(*args, "--rename", "show", "--translate", "2", "-1", "--scale", "2",
                  "--fps", "40", "--hide-layer", "glow", "--out", "b.zip", backend=None)
        orig, edit = [self.call("assets", "inspect", name, "--details")["data"]["anim"]["animations"][0]
                      for name in ("a.zip","b.zip")]
        self.assertEqual((edit["name"],edit["fps"]), ("show",40))
        frame = edit["frames"][0]
        self.assertEqual(len(frame["elements"]),1)
        item = frame["elements"][0]
        self.assertEqual(item["matrix"],[2,0,0,2,-4,7])
        self.assertEqual(item["z"],0.25)
        self.assertEqual(frame["events"],orig["frames"][0]["events"])
        self.assertEqual(frame["bounds"],[-2,3,11,7])
        with ZipFile(self.cwd / "a.zip") as old, ZipFile(self.cwd / "b.zip") as new:
            for key in ("build.bin", PAGE):
                self.assertEqual(old.read(key),new.read(key))
        for extra in [(), ("--scale","nan"), ("--fps","0"), ("--hide-layer","missing")]:
            self.call(*args, *extra, "--out", "bad.zip", status=2)

    def test_pivot(self):
        (self.cwd / "a.zip").write_bytes(archive({"build.bin":build(),PAGE:tex()}))
        self.call("assets","anim","edit","a.zip","--pivot","blade","2","6","--out","b.zip")
        data = self.call("assets","inspect","b.zip","--details")["data"]["build"]
        frame = data["symbols"][0]["frames"][0]
        self.assertEqual([frame["x"],frame["y"]],[0.5,-4.5])
        self.assertEqual(data["vertices"][0][:2],[-0.5,-2.5])

    def test_untouched_bounds(self):
        (self.cwd / "a.zip").write_bytes(complete())
        self.call("assets", "binary", "export", "a.zip", "--kind", "anim", "--out", "source.json")
        doc = json.loads((self.cwd / "source.json").read_bytes())
        frames = doc["animations"][0]["frames"]
        frames.append({**frames[0], "elements": frames[0]["elements"][:1]})
        (self.cwd / "extra.json").write_text(json.dumps(doc))
        self.call("assets", "binary", "import", "extra.json", "--base", "a.zip", "--out", "two.zip")
        report = self.call("assets", "anim", "edit", "two.zip", "--animation", "idle",
                           "--hide-layer", "glow", "--out", "changed.zip")
        self.assertEqual(report["data"]["bounds_updated"], 1)
        self.call("assets", "binary", "export", "changed.zip", "--kind", "anim", "--out", "edited.json")
        after = json.loads((self.cwd / "edited.json").read_bytes())
        self.assertEqual(after["animations"][0]["frames"][1], frames[1])
