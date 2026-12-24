"""Regression checks for ambiguous command input and unexpected backend products."""

import os
import subprocess
import sys
import unittest

from test_cli import ENTRY
from test_texture import BACKEND, ConversionCase
from windows_support import install_stub, stub_env


class PublicContract(ConversionCase):
    def test_repeated_global_options(self):
        report = self.call("--json", "doctor", backend=None)
        self.assertEqual(report["command"], "doctor")
        result = subprocess.run(
            [sys.executable, "-B", ENTRY, "--backend-root", "a", "--backend-root", "b", "doctor"],
            capture_output=True,
            check=False,
            timeout=5,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_unexpected_output_alias(self):
        if not BACKEND:
            self.skipTest("set DST_TEST_BACKEND for native texture creation")
        from PIL import Image

        Image.new("RGBA", (4, 4), "red").save(self.cwd / "data.png")
        self.call("assets", "tex", "pack", "data.png", "--out", "data.tex")
        sentinel = self.cwd / "keep"
        sentinel.write_bytes(b"sentinel")
        if os.name == "nt":
            folder = self.cwd / "fake"
            folder.mkdir()
            install_stub(folder, "ktech", self)
            self.call(
                "assets", "tex", "unpack", "data.tex", "--out", "decoded.png",
                backend=folder, status=1, env=stub_env("hardlink_alias"),
            )
            self.assertEqual(sentinel.read_bytes(), b"sentinel")
            self.assertFalse((self.cwd / "decoded.png").exists())
            return
        fake = self.cwd / "ktech"
        for link in ("ln -s", "ln"):
            fake.write_text(f"#!/bin/sh\ncp ../data.png result.png\n{link} ../keep image.png\n")
            fake.chmod(0o700)
            self.call(
                "assets", "tex", "unpack", "data.tex", "--out", "decoded.png", backend=self.cwd, status=1
            )
            self.assertEqual(sentinel.read_bytes(), b"sentinel")
            self.assertFalse((self.cwd / "decoded.png").exists())
