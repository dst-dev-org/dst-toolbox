"""Exercise the platform build entry point without installing wheels or building native tools."""

import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest


PACKAGE = Path(__file__).resolve().parents[1] / "scripts/package"
MAC = sys.platform == "darwin" and platform.machine() == "arm64"
WINDOWS = os.name == "nt" and platform.machine().lower() in {"amd64", "x86_64"}
UV = os.environ.get("UV") or shutil.which("uv")


@unittest.skipUnless(MAC or WINDOWS, "requires a supported build platform")
class BuildPreflight(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="dstprobe-")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()

    def probe(self, target, *, uv=UV, python=sys.executable, failure=None):
        if WINDOWS:
            command = ["pwsh", "-NoProfile", "-NonInteractive", "-File", PACKAGE / "build-windows.ps1",
                       "-Run", target, "-PreflightOnly"]
            if any(c.isspace() or c == "," for c in str(target)):
                command.extend(["-NativeRun", self.root])
        else:
            command = ["/bin/bash", PACKAGE / "build-macos.sh", target, "--preflight-only"]
        env = {**os.environ, "UV": uv or "uv", "PYTHON": str(python), "UV_OFFLINE": "1",
               "UV_PYTHON_DOWNLOADS": "never", "CMAKE": "missing-cmake", "NO_COLOR": "1"}
        env.pop("DST_NATIVE_RUN", None)
        env.pop("UV_CACHE_DIR", None)
        result = subprocess.run(command, cwd=self.root, env=env, capture_output=True, timeout=30)
        if failure:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(failure, result.stderr)
            self.assertNotIn(b"preflight_ok", result.stdout)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(b"preflight_ok", result.stdout)

    @unittest.skipUnless(UV and sys.version_info[:2] == (3, 13), "requires uv and Python 3.13")
    def test_real_environment_and_no_reuse(self):
        run = self.root / "run"
        self.probe(run)
        python = run / ("env/Scripts/python.exe" if WINDOWS else "env/bin/python")
        self.assertTrue(python.is_file())
        self.assertFalse(list((run / "tmp").glob("write-probe*")))
        self.assertFalse((run / "backend").exists())
        before = (run / "env/pyvenv.cfg").read_bytes()
        self.probe(run, failure=b"preflight_directory_failed")
        self.assertEqual((run / "env/pyvenv.cfg").read_bytes(), before)

    def test_directory_error_before_uv(self):
        blocked = self.root / "file"
        blocked.write_bytes(b"original")
        self.probe(blocked / "child", uv="missing-uv", failure=b"preflight_directory_failed")
        self.assertEqual(blocked.read_bytes(), b"original")

    def test_link_parent(self):
        real, alias = self.root / "real", self.root / "alias"
        real.mkdir()
        if WINDOWS:
            subprocess.run(["pwsh", "-NoProfile", "-Command",
                            "New-Item -ItemType Junction -Path alias -Target (Resolve-Path real).Path "
                            "| Out-Null"],
                           cwd=self.root, check=True, timeout=15)
        else:
            alias.symlink_to(real, target_is_directory=True)
        self.probe(alias / "child", uv="missing-uv", failure=b"preflight_directory_failed")
        self.assertEqual(list(real.iterdir()), [])

    def test_uv_failure_keeps_directory(self):
        run = self.root / "uv-failed"
        self.probe(run, uv=str(self.root / "missing-uv"), failure=b"preflight_uv_failed")
        self.assertTrue((run / "tmp").is_dir())
        self.assertFalse((run / "backend").exists())
