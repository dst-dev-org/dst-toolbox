"""Integration tests use the actual backend only when DST_TEST_BACKEND is set."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_cli import ENTRY
from windows_support import install_stub, stub_env

BACKEND = os.environ.get("DST_TEST_BACKEND")


class ConversionCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="测试, 资源 ")
        self.addCleanup(folder.cleanup)
        self.cwd = Path(folder.name)

    def call(self, *args, status=0, backend=BACKEND, env=None):
        flags = ["--backend-root", backend] if backend else []
        child_env = os.environ.copy()
        if env:
            child_env.update(env)
        result = subprocess.run(
            [sys.executable, "-B", ENTRY, "--json", *flags, *args],
            cwd=self.cwd,
            env=child_env,
            capture_output=True,
            check=False,
            timeout=15,
        )
        self.assertEqual(result.stderr, b"")
        self.assertEqual(result.stdout.count(b"\n"), 1)
        obj = json.loads(result.stdout)
        self.assertEqual(result.returncode, status, obj)
        self.assertEqual(obj["passed"], status == 0)
        self.assertNotIn(str(self.cwd), result.stdout.decode())
        if status:
            self.assertEqual(obj["artifacts"], [])
        for entry in obj["artifacts"]:
            data = (self.cwd / entry["path"]).read_bytes()
            self.assertEqual(entry["sha256"], hashlib.sha256(data).hexdigest())
            self.assertEqual(entry["bytes"], len(data))
        self.assertFalse(list(self.cwd.glob(".dst-*")))
        return obj


class Dependencies(ConversionCase):
    def test_requires_explicit_backend(self):
        self.call("doctor", "--for", "assets.tex.pack", status=2, backend=None)
        self.call("assets", "tex", "pack", "x.png", "--out", "out.tex", status=2, backend=".")
        self.assertEqual(list(self.cwd.iterdir()), [])


@unittest.skipUnless(BACKEND, "set DST_TEST_BACKEND for native ktech tests")
class Texture(ConversionCase):
    def setUp(self):
        super().setUp()
        from PIL import Image

        self.im = Image.new("RGBA", (7, 11), (35, 100, 175, 128))
        self.corners = {
            (0, 0): (255, 0, 0, 255),
            (6, 0): (0, 255, 0, 255),
            (0, 10): (0, 0, 255, 255),
            (6, 10): (255, 255, 0, 255),
        }
        for point, value in self.corners.items():
            self.im.putpixel(point, value)
        self.source = self.cwd / "原件, 图.png"
        self.im.save(self.source)

    def test_rgba(self):
        from PIL import Image

        original = self.source.read_bytes()
        self.call("doctor", "--for", "assets.tex.pack")
        self.call("assets", "tex", "pack", self.source, "--out", "图.tex", "--compression", "rgba")
        raw = (self.cwd / "图.tex").read_bytes()
        tex = self.call("assets", "validate", "图.tex")["data"]["ktex"]
        self.assertEqual(
            [(m["width"], m["height"]) for m in tex["mips"]], [(7, 11), (3, 5), (1, 2), (1, 1)]
        )
        start = tex["mips"][0]["offset"]
        self.assertEqual(tuple(raw[start : start + 4]), self.corners[0, 10])  # KTEX is bottom up.
        self.call("assets", "tex", "unpack", "图.tex", "--out", "还原.png")
        with Image.open(self.cwd / "还原.png") as decoded:
            for point, expected in self.corners.items():
                self.assertEqual(decoded.getpixel(point), expected)
            self.assertEqual(decoded.getpixel((1, 1))[3], 128)
        self.assertEqual(self.source.read_bytes(), original)

    def test_dxt_strips(self):
        from PIL import Image

        for i, size in enumerate(((1, 1), (1, 13), (15, 1), (3, 6))):
            Image.new("RGBA", size, (255, 0, 0, 255)).save(self.source)
            obj = self.call("assets", "tex", "pack", self.source, "--out", f"{i}.tex")
            self.assertEqual(obj["data"]["format"], "DXT5")
            self.call("assets", "tex", "unpack", f"{i}.tex", "--out", f"{i}.png")
            with Image.open(self.cwd / f"{i}.png") as decoded:
                self.assertEqual(decoded.size, size)
                self.assertEqual(decoded.getpixel((0, 0)), (255, 0, 0, 255))

    def test_existing_and_corrupt(self):
        args = ["assets", "tex", "pack", self.source, "--out", "new.tex", "--no-mipmaps"]
        self.assertEqual(self.call(*args)["data"]["mip_count"], 1)
        sentinel = (self.cwd / "new.tex").read_bytes()
        self.call(*args, status=2)
        self.assertEqual((self.cwd / "new.tex").read_bytes(), sentinel)
        self.source.write_bytes(b"bad input")
        self.call(*args[:5], "bad.tex", status=1)
        self.assertFalse((self.cwd / "bad.tex").exists())

    def test_failed_backends(self):
        if os.name == "nt":
            folder = self.cwd / "fake"
            folder.mkdir()
            install_stub(folder, "ktech", self)
            for mode, code in [
                ("noise_exit0", "backend_output_missing"),
                ("exit9", "backend_failed"),
                ("sleep5", "backend_timeout"),
            ]:
                with self.subTest(mode=mode):
                    obj = self.call(
                        "assets", "tex", "pack", self.source, "--out", "no.tex", "--timeout", "1",
                        backend=folder, status=2, env=stub_env(mode),
                    )
                    self.assertEqual(obj["code"], code)
                    self.assertFalse((self.cwd / "no.tex").exists())
            return
        fake = self.cwd / "ktech"
        for script, code in [
            ("echo noise; exit 0", "backend_output_missing"),
            ("exit 9", "backend_failed"),
            ("sleep 5", "backend_timeout"),
        ]:
            fake.write_text("#!/bin/sh\n" + script + "\n")
            fake.chmod(0o700)
            obj = self.call(
                "assets",
                "tex",
                "pack",
                self.source,
                "--out",
                "no.tex",
                "--timeout",
                "1",
                backend=self.cwd,
                status=2,
            )
            self.assertEqual(obj["code"], code)
            self.assertFalse((self.cwd / "no.tex").exists())

    def test_low_alpha_preserves_visible_energy(self):
        from PIL import Image, ImageChops

        source = Image.new("RGBA", (27, 1))
        for x in range(27):
            source.putpixel((x, 0), (255, 110, 50, x))
        source.save(self.source)
        self.call("assets", "tex", "pack", self.source, "--compression", "rgba", "--out", "low.tex")
        self.call("assets", "tex", "unpack", "low.tex", "--out", "low.png")
        with Image.open(self.cwd / "low.png") as actual:
            self.assertEqual(actual.getchannel("A").tobytes(), source.getchannel("A").tobytes())
            for bg in ("black", "white"):
                base = Image.new("RGBA", source.size, bg)
                before = Image.alpha_composite(base, source)
                after = Image.alpha_composite(base, actual)
                error = ImageChops.difference(before, after)
                self.assertLessEqual(max(hi for _, hi in error.getextrema()), 1)
