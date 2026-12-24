"""Build capabilities must be measured before the expensive Windows build."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

CLI = Path(__file__).resolve().parents[1]
PACKAGE = CLI / "scripts/package"
KTECH = CLI / "scripts/ktech"
sys.path.insert(0, str(PACKAGE))
import handoff


class WindowsPreflight(unittest.TestCase):
    def test_local_diagnostics_do_not_publish_failures(self):
        for status, code in ((73, "preflight_junction_failed"), (74, "preflight_toolchain_failed"),
                             (75, "preflight_shell_failed")):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as root:
                self.assertNotIn(code, handoff.RUN_FAILURES)
                with patch.object(handoff.backend, "invoke", return_value=status):
                    with self.assertRaisesRegex(handoff.Failure, code):
                        handoff.build(Path(root), CLI, "windows")

    def test_git_shell_is_not_a_directory_link(self):
        script = (KTECH / "build-windows.ps1").read_text(encoding="utf-8")
        self.assertNotIn("gitbin", script)
        self.assertNotIn("ItemType Junction", script)
        self.assertIn("check-shell.mk", script)

    @unittest.skipUnless(sys.platform == "darwin", "exercise the make recipe with a Bash fixture")
    def test_recipe_verifies_actual_shell_with_spaces(self):
        with tempfile.TemporaryDirectory(prefix="Git test ") as root:
            cwd = Path(root)
            work = cwd / "make"
            work.mkdir()
            shell = cwd / "sh.exe"
            shell.symlink_to("/bin/bash")
            env = dict(os.environ, PATH=root + os.pathsep + os.environ["PATH"])
            for expected, success in ((str(shell), True), ("/usr/bin/false", False)):
                env["DST_EXPECTED_SH"] = expected
                result = subprocess.run(["make", "-f", KTECH / "check-shell.mk", "SHELL=sh.exe"],
                                        cwd=work, capture_output=True, env=env, timeout=10)
                self.assertEqual(result.returncode == 0, success, result.stderr)

    @unittest.skipUnless(os.name == "nt", "actual Windows Junction preflight")
    def test_both_processes_report_and_remove_junctions(self):
        with tempfile.TemporaryDirectory(prefix="预检 ") as root:
            result = subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-File",
                                     PACKAGE / "check-junction.ps1", "-Root", root, "-Python", sys.executable],
                                    capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            for host in ("pwsh", "python"):
                self.assertIn(f"junction_{host}=ok".encode(), result.stdout)
                self.assertRegex(result.stdout, rf"integrity_{host}=(S-1-16-[0-9]+|unknown)".encode())
            self.assertFalse(list(Path(root).iterdir()))
