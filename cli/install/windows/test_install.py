"""Offline lifecycle and failure tests. Never write PATH or execute fixture binaries."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent

# Exercise real staging, validation and activation with only the Windows
# subprocess and registry boundaries mocked, including on macOS pwsh.
HARNESS = r"""
$ErrorActionPreference = 'Stop'
. ./install.ps1 -Action $env:ACTION -Root $env:TEST_ROOT -Package $env:PACKAGE_URI -Sha256 $env:EXPECTED -NoPath
function Invoke-CheckedProcess($File, $Arguments, $Work) {
    if ($Arguments -like '*check-vc.ps1*') {
        if ($env:SCENARIO -eq 'blocked') { throw 'Script execution disabled.' }
        if ($env:SCENARIO -in 'vc_missing','vc_outdated','vc_architecture') {
            return @{passed=$false; code=$env:SCENARIO}
        }
        return @{passed=$true; code='ok'}
    }
    $cmd = $Arguments.Split(' ')[1]
    $version = [IO.File]::ReadAllText($File)
    $d = @{
        system='Windows'; machine='AMD64'; available=$true; platform='Windows'
        actions=@('selftest','doctor','assets.audit','assets.anim.pack','assets.anim.unpack')
        checks=@('texture','dxt5','lua','local_atlas','local-demo-roundtrip','local-rig-roundtrip','replace','render')
    }
    if ($cmd -eq 'doctor' -and $env:SCENARIO -eq 'doctor') { $d.system='Darwin' }
    if ($cmd -eq 'selftest') {
        switch ($env:SCENARIO) {
            'selftest' { $d.checks=@('lua') }
            'write_previous' { [IO.File]::WriteAllText("$env:TEST_ROOT/previous/user.txt", "mine") }
            'write_current' { [IO.File]::WriteAllText("$env:TEST_ROOT/current/user.txt", "mine") }
            'change_owner' {
                $state = "$env:TEST_ROOT/install.json"
                $new = [IO.File]::ReadAllText($state).Replace('dst-toolbox/windows-x64/v1','other')
                [IO.File]::WriteAllText($state, $new)
            }
        }
    }
    return @{passed=$true; code='ok'; report_version=1; cli_version=$version; command=$cmd; data=$d}
}
function Get-UserPath {
    if ($NoPath) { throw 'unexpected PATH read' }
    if ($env:SCENARIO -eq 'uninstall_write') {
        [IO.File]::WriteAllText("$env:TEST_ROOT/current/user.txt", "mine")
    }
    return [IO.File]::ReadAllText($env:PATH_FIXTURE)
}
function Set-UserPath($Before, $After) {
    if ($NoPath -or $env:SCENARIO -eq 'activation') { throw 'PATH write failed' }
    [IO.File]::WriteAllText($env:PATH_FIXTURE,$After)
}
if ($env:PATH_FIXTURE) { $NoPath=$false }
try {
    Invoke-DstInstall | ConvertTo-Json -Depth 6 -Compress
} catch {
    [ordered]@{code=$script:FailureCode; message=$_.Exception.Message} | ConvertTo-Json -Compress
    exit 2
}
"""


@unittest.skipUnless(shutil.which("pwsh"), "pwsh required for installer simulations")
class Installer(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.base / "Test root, [中文]"
        self.zip = self.base / "test.zip"

    def archive(self, version, tag="fixture", extra=None):
        files = {"dst-toolbox.exe": version, "check-vc.ps1": "exit 0", "README.md": tag,
                 "licenses/components.json": json.dumps({"runtime": {"external": {"MSVC": {
                     "probe": "check-vc.ps1", "architecture": "x64",
                     "dlls": ["vcruntime140.dll", "vcruntime140_1.dll"]}}}})}
        for tool in ("ktech", "krane", "klei-scml-stage", "fullmoon-dst"):
            files[f"backend/{tool}.exe"] = "backend"
        manifest = {"cli_version": version, "platform": "windows-x64", "channel": "local-preview",
                    "files": {k: hashlib.sha256(v.encode()).hexdigest() for k, v in files.items()},
                    "components": "licenses/components.json", "links": {}}
        with ZipFile(self.zip, "w") as z:
            z.writestr("dst-toolbox/", "")
            z.writestr("dst-toolbox/manifest.json", json.dumps(manifest))
            for name, value in files.items():
                z.writestr("dst-toolbox/" + name, value)
            if extra:
                z.writestr("dst-toolbox/" + extra, "unexpected")
        self.sha = hashlib.sha256(self.zip.read_bytes()).hexdigest()

    def call(self, action, fail=False, scenario="", sha=None, package=None, path_fixture=""):
        use_package = action in ("install", "update")
        env = dict(os.environ, ACTION=action, TEST_ROOT=str(self.root), SCENARIO=scenario,
                   PATH_FIXTURE=str(path_fixture),
                   PACKAGE_URI=(package or str(self.zip)) if use_package else "",
                   EXPECTED=(self.sha if sha is None else sha) if use_package else "")
        run = subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-Command", HARNESS],
                             cwd=HERE, env=env, capture_output=True, text=True, timeout=30)
        if fail:
            self.assertEqual(run.returncode, 2, run.stderr + run.stdout)
            if isinstance(fail, str):
                self.assertEqual(json.loads(run.stdout)["code"], fail, run.stdout)
            return json.loads(run.stdout)
        self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
        self.assertTrue(json.loads(run.stdout)["passed"])
        return json.loads(run.stdout)

    def test_lifecycle(self):
        self.call("status", fail="not_installed")
        self.assertFalse(self.call("uninstall")["changed"])
        self.assertFalse(self.root.exists())
        self.archive("0.6.0")
        self.assertTrue(self.call("install")["changed"])
        self.assertFalse(self.call("install")["changed"])
        self.assertFalse((self.root / "previous").exists())
        self.archive("0.7.0")
        self.call("update")
        self.assertEqual(self.call("status")["previous"], "0.6.0")
        self.archive("0.5.0")
        self.call("update", fail="downgrade")
        self.assertEqual((self.root / "current/dst-toolbox.exe").read_text(), "0.7.0")
        self.call("rollback")
        self.assertEqual((self.root / "current/dst-toolbox.exe").read_text(), "0.6.0")
        self.archive("0.6.0", "changed")
        self.call("install", fail=True)
        self.call("update")
        user = self.root / "settings.json"
        user.write_text("preserve")
        self.call("uninstall")
        self.assertEqual(list(self.root.iterdir()), [user])

    def test_failed_upgrade_does_not_replace_current(self):
        self.archive("0.6.0")
        self.call("install")
        self.archive("0.7.0")
        for case in ("doctor", "selftest"):
            self.call("update", fail=case + "_failed", scenario=case)
        for case in ("vc_missing", "vc_outdated", "vc_architecture", "blocked"):
            code = "vc_probe_failed" if case == "blocked" else case
            result = self.call("update", fail=code, scenario=case)
            self.assertEqual("aka.ms/" in result["message"], case in ("vc_missing", "vc_outdated"))
        self.assertEqual((self.root / "current/dst-toolbox.exe").read_text(), "0.6.0")
        unknown = self.root / "current/user.txt"
        unknown.write_text("preserve")
        self.call("uninstall", fail="modified_install")
        self.assertTrue(unknown.exists())

    def test_changes_during_preflight_restore_both_slots_and_preserve_user_files(self):
        self.archive("0.6.0")
        self.call("install")
        self.archive("0.7.0")
        self.call("update")
        receipt = self.root / "install.json"
        original = receipt.read_bytes()
        path = self.base / "mock-path.txt"
        path.write_text("unchanged")
        self.archive("0.8.0")
        for action, scenario, slot in (("update", "write_previous", "previous"),
                                       ("update", "write_current", "current"),
                                       ("uninstall", "uninstall_write", "current")):
            with self.subTest(action=action, scenario=scenario):
                self.call(action, fail="modified_install", scenario=scenario, path_fixture=path)
                user = self.root / slot / "user.txt"
                self.assertEqual(user.read_text(), "mine")
                self.assertEqual(receipt.read_bytes(), original)
                self.assertEqual((self.root / "current/dst-toolbox.exe").read_text(), "0.7.0")
                self.assertEqual((self.root / "previous/dst-toolbox.exe").read_text(), "0.6.0")
                user.unlink()
        self.call("update", fail="modified_install", scenario="change_owner", path_fixture=path)
        self.assertEqual(json.loads(receipt.read_bytes())["owner"], "other")
        self.assertEqual(path.read_text(), "unchanged")
        self.assertFalse(list(self.root.glob(".stage-*")))

    def test_checksum_and_input_rules(self):
        self.archive("0.6.0")
        self.call("install", fail="checksum_mismatch", sha="0"*64)
        self.call("install", fail="checksum_required", sha="")
        self.call("install", fail="checksum_required", sha="", package="https://example.invalid/test.zip")
        self.call("install", fail=True, package="http://example.invalid/test.zip")
        sums = self.base / "SHA256SUMS"
        line = f"{self.sha}  {self.zip.name}\n"
        sums.write_text(line * 2)
        self.call("install", fail="checksum_required", sha="")
        sums.write_text(line)
        self.call("install", sha="")

    def test_zip_and_ownership(self):
        for extra in ("../escape", "out.txt", "README.MD", "AUX.txt", "alt:stream", "a\\bad"):
            self.archive("0.6.0", extra=extra)
            self.call("install", fail="invalid_archive")
            self.assertFalse((self.root / "current").exists())
        self.root.mkdir(exist_ok=True)
        user = self.root / "user.txt"
        user.write_text("preserve")
        self.archive("0.6.0")
        self.call("install", fail=True)
        self.assertEqual(user.read_text(), "preserve")

    def test_path_ownership_and_rollback_after_switch_failure(self):
        path = self.base / "mock-path.txt"
        value = r"C:\tools;%USERPROFILE%\bin"
        path.write_text(value)
        self.archive("0.6.0")
        self.call("install", scenario="activation", path_fixture=path, fail="activation_failed")
        self.assertFalse((self.root / "current").exists())
        self.call("install")
        self.archive("0.7.0")
        self.call("update", path_fixture=path)
        self.call("rollback", path_fixture=path)
        self.assertEqual(path.read_text(), value)
        self.assertEqual(self.call("status")["version"], "0.6.0")
        self.call("uninstall")
        self.call("install", path_fixture=path)
        self.call("uninstall", scenario="activation", path_fixture=path, fail="activation_failed")
        self.assertEqual(self.call("status")["version"], "0.7.0")
        self.call("uninstall", fail="path_registered")
        entry = value + ";" + str(self.root / "current")
        self.assertEqual(path.read_text(), entry)
        path.write_text(entry + ";custom")
        self.call("uninstall", path_fixture=path)
        self.assertEqual(path.read_text(), value + ";custom")
        path.write_text(entry)
        self.call("install", path_fixture=path)
        self.call("uninstall", path_fixture=path)
        self.assertEqual(path.read_text(), entry)

    def test_linked_parent(self):
        linked = self.base / "link"
        try:
            linked.symlink_to(self.base, target_is_directory=True)
        except OSError:
            self.skipTest("directory link unavailable")
        self.root = linked / "target"
        self.archive("0.6.0")
        self.call("install", fail=True)
        self.assertFalse(self.root.exists())


if __name__ == "__main__":
    unittest.main()
