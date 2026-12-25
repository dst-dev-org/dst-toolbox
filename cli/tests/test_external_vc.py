"""Windows VC stays outside the frozen distribution, including in offline verification."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

PACKAGE = Path(__file__).resolve().parents[1] / "scripts/package"
sys.path.insert(0, str(PACKAGE))
import bundle
import runtime_notices as runtime


class ExternalVC(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.lib = self.root / "_internal"
        self.lib.mkdir()

    def test_only_expected_staged_dlls_removed(self):
        for name in ("VCRUNTIME140.dll", "vcruntime140_1.DLL", "python313.dll"):
            (self.lib / name).touch()
        bundle.remove_staged_vc(self.root)
        self.assertEqual(list(self.lib.iterdir()), [self.lib / "python313.dll"])

    def test_archive_cannot_contain_vc_or_installers(self):
        for name in ("VCRUNTIME140.dll", "_internal/vcruntime140_1.DLL", "_internal/msvcp140.dll",
                     "backend/vc_redist.x64.exe", "VCREDIST_x64.exe", "_internal/PIL/vcruntime140.dll",
                     "other.msi", "licenses/VC_redist.x64.exe", "distribution.msm"):
            with self.subTest(name=name), patch.object(bundle, "check_pe"):
                path = self.root / name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.touch()
                with self.assertRaises(ValueError):
                    bundle.check_windows_runtime(self.root)
                path.unlink()

    def test_static_and_delay_imports_limited_to_declared_consumers(self):
        for name in ("dst-toolbox.exe", "backend/krane.exe", "_internal/python313.dll",
                     "_internal/python3.dll", "_internal/other.pyd", "_internal/_wmi.pyd",
                     "_internal/PIL/_imaging.cp313-win_amd64.pyd"):
            path = self.root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.touch()
        with patch.object(bundle, "check_pe") as pe:
            bundle.check_windows_runtime(self.root)
        allowed = {p.relative_to(self.root).as_posix(): imports & set(runtime.VC_DLLS)
                   for (p, imports), _ in pe.call_args_list}
        for name in ("dst-toolbox.exe", "backend/krane.exe", "_internal/python3.dll", "_internal/other.pyd"):
            self.assertEqual(allowed[name], set())
        self.assertEqual(allowed["_internal/python313.dll"], {"vcruntime140.dll"})
        self.assertEqual(allowed["_internal/PIL/_imaging.cp313-win_amd64.pyd"], {"vcruntime140.dll"})
        self.assertEqual(allowed["_internal/_wmi.pyd"], set(runtime.VC_DLLS))
        for dll in runtime.VC_DLLS:
            self.assertFalse(bundle._is_system_dll(dll))

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell is required to exercise the VC probe")
    def test_probe_missing_old_wrong_architecture_and_ready(self):
        # Stub the read-only metadata provider; no writes to system DLLs or the registry.
        script = """
        $ErrorActionPreference = 'Stop'
        . ./check-vc.ps1
        function Get-DstVcFileInfo($Path) {
            if ($Path -like '*_1.dll') {
                if ($case -eq 'missing') { return $null }
                if ($case -eq 'corrupt') { throw 'invalid PE header' }
                if ($case -eq 'old') { return @{Machine=0x8664; Magic=0x20b; Version=[version]'14.43.0.0'} }
                if ($case -eq 'wrong') { return @{Machine=0x14c; Magic=0x10b; Version=[version]'14.45.0.0'} }
            }
            return @{Machine=0x8664; Magic=0x20b; Version=[version]'14.44.35211.0'}
        }
        foreach ($case in 'missing','old','wrong','corrupt','ready') {
            Test-DstVcRuntime . | ConvertTo-Json -Compress
        }
        """
        proc = subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-Command", script], cwd=PACKAGE,
                              capture_output=True, text=True, timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rows = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual([r["code"] for r in rows],
                         ["vc_missing", "vc_outdated", "vc_architecture", "vc_unreadable", "ok"])
        self.assertEqual([r["passed"] for r in rows], [False, False, False, False, True])
        self.assertTrue(all(r["minimum"] == runtime.VC_MINIMUM for r in rows))
