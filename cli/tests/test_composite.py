"""Composition sources, overrides and visual diagnostics."""

import struct
import unittest
from zipfile import ZipFile

from samples import archive
from test_sequence import ART
from test_texture import BACKEND, ConversionCase


@unittest.skipUnless(BACKEND, "requires ktech")
class Composite(ConversionCase):
    def setUp(self):
        super().setUp()
        for name in ("crystal", "swap_crystal"):
            self.call("assets", "anim", "pack", ART / f"animation/{name}.json", "--out", name + ".zip")
        with ZipFile(self.cwd / "crystal.zip") as z:
            parts = {name: z.read(name) for name in z.namelist()}
        self.anim = parts.pop("anim.bin")
        (self.cwd / "anim.bin").write_bytes(self.anim)
        (self.cwd / "split.zip").write_bytes(archive({"anim.bin": self.anim}))
        (self.cwd / "base.zip").write_bytes(archive(parts))

    def run_render(self, *args, source="crystal.zip", out="result.png", status=0):
        return self.call("assets", "anim", "render", source, "--bank", "crystal", "--animation",
                         "idle", "--facing", "right", "--frame", "0", *args, "--out", out, status=status)

    def test_split_and_overrides(self):
        self.run_render(out="base.png")
        for source in ("split.zip", "anim.bin"):
            out = source + ".png"
            self.run_render("--build", "base.zip", source=source, out=out)
            self.assertEqual((self.cwd / out).read_bytes(), (self.cwd / "base.png").read_bytes())
        result = self.run_render("--build", "base.zip", source="crystal.zip", status=2)
        self.assertEqual(result["code"], "ambiguous_symbol")
        target = "body=crystal.zip:body"
        data = self.run_render("--build", "base.zip", "--override", target)["data"]
        self.assertTrue(data["sources"][0]["override"])
        self.assertEqual((self.cwd / "result.png").read_bytes(), (self.cwd / "base.png").read_bytes())

    def test_override_requires_all_referenced_frame_numbers(self):
        # The original has frames 0 and 1, the replacement only has frame 0.
        self.assertEqual(self.run_render("--override", "body=swap_crystal.zip:swap_crystal",
                                         status=1)["code"], "missing_frame")
        self.run_render("--override", "unknown=base.zip:body", status=2)
        self.run_render("--override", "body=base.zip:body", "--override", "body=base.zip:body", status=2)
        self.assertFalse((self.cwd / "result.png").exists())

    def test_inverted_stored_bounds(self):
        for axis in (0, 1):
            raw = bytearray(self.anim)
            struct.pack_into("<f", raw, 24 + 4 + len("idle") + 13 + 8 + axis * 4, -5)
            (self.cwd / "anim.bin").write_bytes(raw)
            result = self.run_render("--build", "base.zip", "--show-bounds", source="anim.bin", status=1)
            self.assertEqual(result["code"], "invalid_bounds")

    def test_debug_overlay(self):
        self.run_render(out="plain.png")
        data = self.run_render("--show-bounds", "--show-layers", "--show-pivots")["data"]
        layer = data["layers"][0]
        self.assertEqual((layer["layer"], layer["pivot"]), ("body", [0, 0]))
        self.assertEqual(data["computed_bounds"], [0, -24, 32, 48])
        self.assertNotEqual(data["stored_bounds"], data["computed_bounds"])
        self.assertNotEqual((self.cwd / "result.png").read_bytes(), (self.cwd / "plain.png").read_bytes())
