"""Reindexing BILD records must not recompress any KTEX page."""

import json
import unittest
from zipfile import ZipFile

from test_sequence import ART
from test_texture import BACKEND, ConversionCase


@unittest.skipUnless(BACKEND, "requires ktech to create fixtures")
class BuildEdit(ConversionCase):
    def setUp(self):
        super().setUp()
        self.call("assets", "anim", "pack", ART / "animation/crystal.json", "--out", "a.zip")

    def edit(self, operation, *args, out="b.zip", status=0):
        return self.call("assets", "build", operation, "a.zip", *args, "--out", out,
                         status=status, backend=None)

    def members(self, name):
        with ZipFile(self.cwd / name) as z:
            return {n: z.read(n) for n in z.namelist()}

    def test_split_merge(self):
        for symbol in ("body", "swap_crystal"):
            self.edit("split", "--symbol", symbol, out=symbol + ".zip")
            self.assertNotIn("anim.bin", self.members(symbol + ".zip"))
        self.call("assets", "build", "merge", "body.zip", "swap_crystal.zip", "--name", "joined",
                  "--out", "b.zip", backend=None)
        data = self.call("assets", "inspect", "b.zip", "--details")["data"]["build"]
        self.assertEqual(data["name"], "joined")
        self.assertEqual({s["name"] for s in data["symbols"]}, {"body", "swap_crystal"})
        self.assertEqual(self.members("b.zip")["atlas-0.tex"], self.members("a.zip")["atlas-0.tex"])
        self.edit("merge", "body.zip", "--name", "bad", status=1, out="bad.zip")
        self.edit("split", "--symbol", "absent", status=2, out="bad.zip")
        self.assertFalse((self.cwd / "bad.zip").exists())

    def test_merge_reindexes_different_pages(self):
        self.call("assets", "anim", "pack", ART / "scml/rig.scml", "--out", "rig.zip")
        self.call("assets", "anim", "pack", ART / "animation/swap_crystal.json", "--out", "swap.zip")
        self.call("assets", "build", "merge", "rig.zip", "swap.zip", "--name", "joined",
                  "--out", "b.zip", backend=None)
        parts = self.members("b.zip")
        self.assertEqual(parts["anim.bin"], self.members("rig.zip")["anim.bin"])
        self.assertNotEqual(parts["atlas-0.tex"], parts["atlas-1.tex"])
        self.assertEqual(parts["atlas-1.tex"], self.members("swap.zip")["atlas-0.tex"])
        data = self.call("assets", "inspect", "b.zip", "--details")["data"]["build"]
        symbol = next(s for s in data["symbols"] if s["name"] == "swap_crystal")
        frame = symbol["frames"][0]
        start = frame["vertex_start"]
        self.assertEqual({v[5] for v in data["vertices"][start:start + frame["vertex_count"]]}, {1})
        for name in ("swap", "b"):
            self.call("assets", "build", "unpack", name + ".zip", "--out", name)
        png = next((self.cwd / "swap").glob("*.png"))
        self.assertEqual(png.read_bytes(), (self.cwd / "b" / png.name).read_bytes())

    def test_replace_does_not_change_anim_or_other_symbol(self):
        self.edit("replace", "--override", "swap_crystal=a.zip:body")
        self.assertEqual(self.members("a.zip")["anim.bin"], self.members("b.zip")["anim.bin"])
        self.call("assets", "build", "unpack", "b.zip", "--out", "edit")
        data = json.loads((self.cwd / "edit/build.json").read_bytes())
        frames = [s["frames"] for s in data["symbols"]]
        self.assertEqual(len(frames), 2)
        self.assertEqual([f["sha256"] for f in frames[0]], [f["sha256"] for f in frames[1]])
        self.edit("replace", "--override", "body=a.zip:swap_crystal", status=1, out="bad.zip")
        self.assertFalse((self.cwd / "bad.zip").exists())
