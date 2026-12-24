"""Compare portable evidence and refuse damaged reference packages."""

import unittest

from test_texture import BACKEND, ConversionCase


@unittest.skipUnless(BACKEND, "requires native tools")
class Selftest(ConversionCase):
    def test_exchange(self):
        result = self.call("selftest", "--out", "first")
        self.assertTrue({"dxt5", "lua"} <= set(result["data"]["checks"]))
        result = self.call("selftest", "--compare", "first")
        self.assertTrue(result["data"]["matched"])
        (self.cwd / "first/rig.zip").write_bytes(b"bad")
        self.call("selftest", "--compare", "first", "--out", "second", status=1)
        self.assertFalse((self.cwd / "second").exists())

    def test_empty_paths(self):
        for option in ("--out", "--compare"):
            self.call("selftest", option, "", status=2)
