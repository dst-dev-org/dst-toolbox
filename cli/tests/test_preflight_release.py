"""Standalone checks may skip absent tools, never failed package prerequisites."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from test_preflight_m646 import PACKAGE, windows_make_shell


class StandalonePreflight(unittest.TestCase):
    def test_missing_make_or_shell_only_skips_standalone(self):
        with tempfile.TemporaryDirectory() as tmp:
            make = Path(tmp) / "bin/mingw32-make.exe"
            make.parent.mkdir()
            for missing in ("make", "shell"):
                if missing == "shell":
                    make.touch()
                for required in (False, True):
                    env = dict(MINGW_ROOT=tmp, DST_TEST_STUB="stub" if required else "",
                               DST_TEST_BACKEND="")
                    with self.subTest(missing=missing, required=required), patch.dict(os.environ, env), \
                            patch("shutil.which", return_value="pwsh"), \
                            patch.object(subprocess, "check_output", return_value=b""):
                        with self.assertRaises(RuntimeError if required else unittest.SkipTest):
                            windows_make_shell()

    def test_unexpected_resolver_failure_is_not_a_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            make = Path(tmp) / "bin/mingw32-make.exe"
            make.parent.mkdir()
            make.touch()
            with patch.dict(os.environ, MINGW_ROOT=tmp), patch("shutil.which", return_value="pwsh"), \
                    patch.object(subprocess, "check_output", side_effect=subprocess.CalledProcessError(1, "pwsh")):
                with self.assertRaises(subprocess.CalledProcessError):
                    windows_make_shell()

    def test_junction_probe_uses_mount_point_tag_even_on_python311(self):
        src = (PACKAGE / "check-junction.ps1").read_text(encoding="utf-8")
        probe = src.split("$probe = @'", 1)[1].split("'@", 1)[0]
        self.assertNotIn(".is_junction()", probe)
        compile(probe, "check-junction.ps1", "exec")
        self.assertIn("stat.IO_REPARSE_TAG_MOUNT_POINT", probe)
