"""Build capabilities must be measured before the expensive Windows build."""

import os
from pathlib import Path
import shutil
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
        self.assertIn("check-shell.ps1", script)
        self.assertIn("check-shell.mk", (KTECH / "check-shell.ps1").read_text(encoding="utf-8"))

    @unittest.skipUnless(os.name == "nt" or shutil.which("pwsh"), "requires PowerShell 7")
    def test_git_shell_path_order(self):
        with tempfile.TemporaryDirectory(prefix="Git test ") as root:
            base = Path(root).resolve()
            if os.name == "nt":
                # Standalone tests may have only GIT_BASH and MINGW_ROOT set.
                git = os.environ.get("GIT_BASH")
                mingw = os.environ.get("MINGW_ROOT")
                make = (Path(mingw) / "bin/mingw32-make.exe" if mingw
                        else shutil.which("mingw32-make.exe"))
                shell = (Path(git).parents[1] / "usr/bin/sh.exe" if git else None)
                if not shell or not shell.is_file():
                    shell = shutil.which("sh.exe")
                self.assertTrue(make and shell, "Git sh.exe and MinGW Make required")
                expected = Path(shell)
            else:
                make = "make"
                expected = base / "Git" / "sh.exe"
                expected.parent.mkdir()
                expected.symlink_to("/bin/bash")
            other = base / "other"
            other.mkdir()
            (other / "sh.exe").touch(mode=0o755)
            for first, second in ((expected.parent, other), (other, expected.parent)):
                with self.subTest(first=first):
                    probe = base / ("shadowed" if first == other else "selected")
                    path = os.pathsep.join((str(first), str(second), os.environ["PATH"]))
                    result = subprocess.run(
                        ["pwsh", "-NoProfile", "-NonInteractive", "-File", KTECH / "check-shell.ps1",
                         "-Make", make, "-ProbeDir", probe, "-GitShell", expected, "-ShellArg", "sh.exe"],
                        cwd=base, env=dict(os.environ, PATH=path), capture_output=True, timeout=30)
                    if first == other:
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn(b"shadowed", result.stderr)
                        self.assertFalse(probe.exists())
                    else:
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertIn(b"git_shell_ok", result.stdout)
                        self.assertIn(b"git_libtool_ok", result.stdout)
                        self.assertIn(b"LIBTOOL=sh.exe $(top_builddir)/libtool", result.stdout.splitlines())

    @unittest.skipUnless(sys.platform == "darwin", "exercise the make recipe with a Bash fixture")
    def test_recipe_verifies_actual_shell_with_spaces(self):
        with tempfile.TemporaryDirectory(prefix="Git test ") as root:
            cwd = Path(root)
            shell = cwd / "sh.exe"
            shell.symlink_to("/bin/bash")
            env = dict(os.environ, PATH=root + os.pathsep + os.environ["PATH"])
            # POSIX Make doesn't canonicalize SHELL as MinGW does. Reproduce
            # the unquoted expansion only in the nested libtool command.
            good = "LIBTOOL=sh.exe $(top_builddir)/libtool"
            broken = "LIBTOOL=$(DST_EXPECTED_SH) $(top_builddir)/libtool"
            for name, expected, arg, success in (
                ("valid", str(shell), good, True),
                ("wrong-shell", "/usr/bin/false", good, False),
                ("split-path", str(shell), broken, False),
                ("wrong-inner", str(shell), "LIBTOOL=/usr/bin/false", False),
            ):
                work = cwd / name
                work.mkdir()
                env["DST_EXPECTED_SH"] = expected
                result = subprocess.run(["make", "-f", KTECH / "check-shell.mk", "SHELL=sh.exe", arg],
                                        cwd=work, capture_output=True, env=env, timeout=10)
                self.assertEqual(result.returncode == 0, success, (name, result.stderr))
                if name == "split-path":
                    self.assertIn(b"git_shell_ok", result.stdout)
                    self.assertNotIn(b"git_libtool_ok", result.stdout)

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
