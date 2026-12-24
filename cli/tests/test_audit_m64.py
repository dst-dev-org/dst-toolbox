"""Resource audit regressions using synthetic Lua, game archives and atlases."""

from pathlib import Path
import sys
import unittest

from samples import anim, archive, complete, tex
from test_texture import BACKEND, ConversionCase
from test_workflows import PARSER

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from dst_toolbox.assets import catalog


ATLAS = ('<Atlas><Texture filename="icon.tex"/><Elements><Element name="icon.tex" '
         'u1="0" v1="0" u2="1" v2="1"/></Elements></Atlas>')


class AtlasBudget(ConversionCase):
    def test_charge_one_read_per_xml_and_page(self):
        xml = self.cwd / "icon.xml"
        xml.write_bytes(ATLAS.encode())
        (self.cwd / "icon.tex").write_bytes(tex())
        budget = catalog.Budget()
        info, warnings = catalog.summarize(xml, budget)
        self.assertEqual(info["policy"], "edges")
        self.assertEqual(warnings, [])
        self.assertEqual(budget.bytes, len(ATLAS) + len(tex()))


@unittest.skipUnless(BACKEND and (Path(BACKEND) / PARSER).is_file(), "requires fullmoon-dst")
class Audit(ConversionCase):
    def setUp(self):
        super().setUp()
        self.mod = self.cwd / "mod"
        self.mod.mkdir()

    def audit(self, lua, *args, status=0):
        (self.mod / "modmain.lua").write_text(lua, encoding="utf-8")
        return self.call("assets", "audit", self.mod, "--strict-local", *args, status=status)

    def test_empty_extra_is_not_cwd(self):
        (self.cwd / "other.zip").write_bytes(complete())
        result = self.audit('Asset("ANIM", "other.zip")', "--extra-mod", "", status=2)
        self.assertEqual(result["code"], "invalid_arguments")

    def test_duplicate_extra_is_one_source(self):
        (self.cwd / "other").mkdir()
        data = self.audit("", "--extra-mod", "other", "--extra-mod", "./other", status=0)["data"]
        self.assertEqual(len(data["sources"]), 2)

    def test_override_build_literal_and_dynamic(self):
        (self.mod / "blade.zip").write_bytes(complete())
        report = self.audit('inst.AnimState:AddOverrideBuild("sword")\n'
                            'inst.AnimState:AddOverrideBuild("missing")\n'
                            'inst.AnimState:AddOverrideBuild(dynamic)', status=1)["data"]
        self.assertEqual(report["calls"], 3)
        self.assertEqual(report["unused_candidates"], [])
        self.assertEqual([(i["code"], i["line"]) for i in report["issues"]],
                         [("missing_build", 2), ("dynamic_reference", 3)])

    def test_extra_build_conflict(self):
        for mod in ("one", "two"):
            (self.cwd / mod).mkdir()
            (self.cwd / mod / "blade.zip").write_bytes(complete())
        data = self.audit('inst.AnimState:SetBuild("sword")', "--extra-mod", "one",
                          "--extra-mod", "two")["data"]
        self.assertEqual([i["code"] for i in data["issues"]], ["ambiguous_reference"])

    def test_case_and_hash_only_bank_extensions(self):
        (self.mod / "base.zip").write_bytes(complete())
        (self.mod / "ext.zip").write_bytes(archive({"anim.bin": anim(table=False).replace(b"idle", b"show")}))
        for name in ("hero", "Hero"):
            with self.subTest(name=name):
                data = self.audit(f'inst.AnimState:SetBankAndPlayAnimation("{name}", "idle")\n'
                                  'inst.AnimState:PlayAnimation("show")')["data"]
                self.assertEqual(data["unused_count"], 0)
                self.assertEqual(data["sources"][0]["hits"], 1)

    def test_atlas_requires_xml(self):
        (self.mod / "icon.tex").write_bytes(tex())
        data = self.audit('Asset("ATLAS", "icon.tex")', status=1)["data"]
        self.assertEqual(data["issues"][0]["code"], "unverified_atlas")

    def test_atlas_spelling_marks_actual_page_used(self):
        (self.mod / "Icon.tex").write_bytes(tex())
        (self.mod / "icon.xml").write_text(ATLAS)
        data = self.audit('Asset("ATLAS", "icon.xml")', status=1)["data"]
        issue = next(i for i in data["issues"] if i["code"] == "case_mismatch")
        self.assertEqual(issue.get("actual"), "Icon.tex")
        self.assertEqual(data["unused_count"], 0)

    def test_local_resolver_does_not_hide_global_in_other_scope(self):
        data = self.audit('local function a() local function resolvefilepath(x) return x end\n'
                          'Asset("ANIM",resolvefilepath("dynamic.zip")) end\n'
                          'local function b() Asset("ANIM",resolvefilepath("global.zip")) end',
                          status=1)["data"]
        self.assertEqual([(i["code"], i["line"]) for i in data["issues"]],
                         [("missing_asset", 3), ("dynamic_reference", 2)])

    def test_resolver_binding_changes_within_one_function(self):
        data = self.audit('Asset("ANIM",resolvefilepath("global.zip"))\n'
                          'local function resolvefilepath(x) return x end\n'
                          'Asset("ANIM",resolvefilepath("dynamic.zip"))',
                          status=1)["data"]
        self.assertEqual([(i["code"], i["line"]) for i in data["issues"]],
                         [("missing_asset", 1), ("dynamic_reference", 3)])

    def test_ambiguous_calls_are_not_static(self):
        data = self.audit('local function a(x) return x end\nlocal function b(x) return x end\n'
                          'local Asset = a\nlocal resolvefilepath = a\n'
                          'if x then Asset = b resolvefilepath = b end\n'
                          'Asset("ATLAS", "third.xml")\n'
                          'GLOBAL.Asset("ANIM",resolvefilepath("four.zip"))')["data"]
        self.assertEqual([(i["code"], i["line"]) for i in data["issues"]],
                         [("dynamic_reference", 6), ("dynamic_reference", 7)])

    def test_modinfo_local_icon_is_not_public_icon(self):
        (self.mod / "icon.xml").write_text(ATLAS)
        (self.mod / "icon.tex").write_bytes(tex())
        (self.mod / "modinfo.lua").write_text('local icon = "private.tex"\nicon_atlas = "icon.xml"')
        self.assertEqual(self.audit("")["data"]["issues"], [])
