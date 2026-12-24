"""Black-box workflow tests. Synthetic data only, no client, Steam or live mods."""

import json
import os
from pathlib import Path
import unittest
from zipfile import ZipFile

from test_build import sample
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
        data = self.call("assets", "audit", self.mod, "--strict-local", status=1)["data"]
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
        data = self.call("assets", "audit", self.mod, "--strict-local", status=1)["data"]
        self.assertEqual([i["code"] for i in data["issues"]], ["missing_asset","lua_partial"])
        self.assertIn("fullmoon-dst", self.call("assets", "audit", self.mod, status=2, backend=None)["message"])


    def test_catalog_skips_unrelated_xml_and_per_file_limits(self):
        (self.mod / "build.xml").write_text("<Build/>")
        (self.mod / "broken.xml").write_text("<Atlas/>")
        (self.mod / "large.xml").write_bytes(b" " * (1024 * 1024 + 1))
        data = self.call("assets", "catalog", self.mod)["data"]
        self.assertEqual(data["scanned"], 3)
        issues = {i["path"]: i for i in data["issues"]}
        self.assertEqual(issues["build.xml"]["code"], "non_atlas_xml")
        self.assertEqual(issues["build.xml"]["severity"], "warning")
        self.assertEqual(issues["broken.xml"]["code"], "invalid_atlas")
        self.assertEqual(issues["broken.xml"]["severity"], "error")
        self.assertEqual(issues["large.xml"]["code"], "limit_exceeded")
        self.assertEqual(issues["large.xml"]["field"], "input_bytes")

    @unittest.skipUnless(BACKEND and (Path(BACKEND) / PARSER).is_file(), "requires fullmoon-dst")
    def test_partial_diagnostics_and_icon(self):
        (self.mod / "modinfo.lua").write_text('icon_atlas = "icon.xml"\nicon = "bad.tex"')
        (self.mod / "modmain.lua").write_text(
            'inst.components.foo = obj\n'
            'inst.AnimState:OverrideSymbol("hand","sword","absent")\n'
            'inst.AnimState:SetBankAndPlayAnimation("hero", "idle")\n'
            'inst.components.inventoryitem.atlasname = resolvefilepath("icon.xml")\n'
            'inst.components.inventoryitem.imagename = "missing"\n'
            'RegisterInventoryItemAtlas(GLOBAL.resolvefilepath("icon.xml"), "gear.tex")')
        data = self.call("assets", "audit", self.mod, status=1)["data"]
        self.assertEqual(data["calls"], 3)
        self.assertEqual(data["errors"], 3)
        self.assertEqual({i["target"] for i in data["issues"] if "target" in i},
                         {"absent", "missing.tex", "bad.tex"})
        partial = next(i for i in data["issues"] if i["code"] == "lua_partial")
        self.assertIn({"code": "direct-component-write", "line": 1}, partial["diagnostics"])

    @unittest.skipUnless(BACKEND and (Path(BACKEND) / PARSER).is_file(), "requires fullmoon-dst")
    def test_external_open_bank_and_strict_mode(self):
        (self.mod / "modmain.lua").write_text(
            'env.Asset("ANIM", resolvefilepath("anim/base.zip"))\n'
            'inst.AnimState:SetBankAndPlayAnimation("hero", "vanilla_idle")\n'
            'inst.AnimState:PlayAnimation("idle")\n'
            'inst.AnimState:SetBuild("swap_spear")\n'
            'inst.AnimState:SetBank("wilson")\n'
            'RegisterInventoryItemAtlas("images/items.xml", "spear.tex")')
        args = ("assets", "audit", self.mod)
        default = self.call(*args)["data"]
        self.assertEqual(default["issue_count"], 5)
        self.assertEqual({i["code"] for i in default["issues"]}, {"external_or_unknown"})
        strict = self.call(*args, "--strict-local", status=1)["data"]
        self.assertTrue(strict["strict_local"])
        self.assertEqual(strict["errors"], 5)
        self.assertEqual({i["code"] for i in strict["issues"]},
                         {"missing_asset", "missing_animation", "missing_bank", "missing_build"})
        (self.cwd / "base.json").write_text(json.dumps({
            "version": 1, "paths": ["anim/base.zip"], "banks": {"hero": ["vanilla_idle"], "wilson": ["idle"]},
            "builds": {"swap_spear": ["swap_spear"]}, "atlases": {"images/items.xml": ["spear.tex"]}}))
        resolved = self.call(*args, "--strict-local", "--vanilla-manifest", "base.json")["data"]
        self.assertEqual(resolved["issues"], [])
        self.assertEqual(resolved["sources"][1]["source"], "vanilla")
        self.assertEqual(resolved["sources"][1]["hits"], 5)

    @unittest.skipUnless(BACKEND and (Path(BACKEND) / PARSER).is_file(), "requires fullmoon-dst")
    def test_extra_mod_is_explicit_and_local_wins(self):
        for name in ("one", "two"):
            (self.cwd / name).mkdir()
        (self.cwd / "one" / "other.zip").write_bytes(complete())
        (self.cwd / "one" / "modmain.lua").write_text('Asset("ANIM","absent.zip")')
        (self.cwd / "two" / "extra.tex").write_bytes(tex())
        (self.cwd / "two" / "icon.xml").write_text((self.mod / "icon.xml").read_text()
            .replace("gear.tex", "extra.tex").replace("icon.tex", "extra.tex"))
        (self.mod / "modmain.lua").write_text(
            'GLOBAL.Asset("ANIM", "other.zip")\nAsset("IMAGE", "extra.tex")\n'
            'RegisterInventoryItemAtlas("icon.xml", "extra.tex")')
        args = ("assets", "audit", self.mod, "--strict-local")
        self.assertEqual(self.call(*args, status=1)["data"]["errors"], 3)
        data = self.call(*args, "--extra-mod", "one", "--extra-mod", "two", status=1)["data"]
        self.assertEqual([i["code"] for i in data["issues"]], ["missing_element"])
        self.assertEqual(data["issues"][0]["source"], "local")
        self.assertEqual([(s["source"], s["hits"]) for s in data["sources"]],
                         [("local", 1), ("extra-mod:1", 1), ("extra-mod:2", 1)])
        self.assertEqual(data["lua_files"], 1)

    @unittest.skipUnless(BACKEND and (Path(BACKEND) / PARSER).is_file(), "requires fullmoon-dst")
    def test_manifest_validation_and_dynamic_wrapper(self):
        args = ("assets", "audit", self.mod, "--strict-local")
        (self.mod / "modmain.lua").write_text(
            'local function resolvefilepath(x) return "icon.xml" end\n'
            'Asset("ATLAS",resolvefilepath("fake.xml"))\n'
            'Asset("ATLAS",GLOBAL.resolvefilepath(prefix .. "x.xml"))')
        self.assertEqual(self.call(*args)["warnings"], ["dynamic_reference"])
        for raw in ('{"version":1,"paths":["../x"]}', '{"version":1,"banks":{"a":"bad"}}',
                    '{"version":1,"version":1}', '{"version":true}', '{"version":1,"typo":1}'):
            with self.subTest(raw=raw):
                (self.cwd / "invalid.json").write_text(raw)
                result = self.call(*args, "--vanilla-manifest", "invalid.json", status=2)
                self.assertEqual(result["code"], "invalid_manifest")

    @unittest.skipUnless(BACKEND and (Path(BACKEND) / PARSER).is_file(), "requires fullmoon-dst")
    def test_referenced_non_atlas_and_large_lua(self):
        (self.mod / "build.xml").write_text("<Build/>")
        (self.mod / "large.lua").write_bytes(b" " * (2 * 1024 * 1024 + 1))
        (self.mod / "modmain.lua").write_text('Asset("ATLAS","build.xml")')
        data = self.call("assets", "audit", self.mod, status=1)["data"]
        self.assertEqual(data["errors"], 1)
        self.assertEqual(data["issues"][0]["code"], "unverified_atlas")
        self.assertEqual({i["code"] for i in data["issues"]}, {"limit_exceeded", "non_atlas_xml", "unverified_atlas"})


class Pictures(ConversionCase):
    def test_trim_ignores_fully_transparent_rgb(self):
        from PIL import Image

        image = Image.new("RGBA", (5, 3), (0, 255, 0, 0))
        image.putpixel((1, 1), (255, 0, 0, 255))
        image.save(self.cwd / "hidden.png")
        self.call("assets", "image", "hidden.png", "--size", "4x4", "--trim", "--out", "out.png")
        with Image.open(self.cwd / "out.png") as output:
            self.assertEqual(output.getchannel("A").getextrema(), (255, 255))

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
        (self.cwd / "a.zip").write_bytes(archive(sample(actions=False)))
        self.call("assets","anim","edit","a.zip","--pivot","blade","2","6","--out","b.zip")
        data = self.call("assets","inspect","b.zip","--details")["data"]["build"]
        frame = data["symbols"][0]["frames"][0]
        self.assertEqual([frame["x"],frame["y"]],[0.5,-4.5])
        self.assertEqual(data["vertices"][0][:2], [-1, -6])

    def test_edit_checks_serialized_mesh_and_range(self):
        source = self.cwd / "source.zip"
        source.write_bytes(archive(sample(actions=False)))
        args = ("assets", "anim", "edit", source, "--pivot", "blade")
        for x in ("131073", "-131073", "16777216", "nan"):
            self.assertEqual(self.call(*args, x, "0", "--out", "bad.zip", status=2)["code"], "invalid_edit")
        result = self.call(*args, "65536.0032", "-65535.997", "--out", "ok.zip", backend=None)
        self.assertIn("pivot_rounded", result["warnings"])
        source.write_bytes(archive(sample(actions=False, mirror=True)))
        self.assertEqual(self.call(*args, "1", "1", "--out", "bad.zip", status=2)["code"], "unsupported_mesh")
        self.assertFalse((self.cwd / "bad.zip").exists())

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
