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
SHELL = os.environ.get("DST_INSTALL_SHELL", "pwsh")
NO_CONSOLE = getattr(subprocess, "CREATE_NO_WINDOW", 0)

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
    if ([IO.File]::Exists($env:PATH_FIXTURE)) { return [IO.File]::ReadAllText($env:PATH_FIXTURE) }
}
function Set-UserPath($Before, $After) {
    if ($env:SCENARIO -eq 'late_note') {
        [IO.File]::WriteAllText("$env:TEST_ROOT/current/late-note","keep")
        throw 'Late activation failure'
    }
    if ($env:SCENARIO -eq 'restore') {
        [IO.File]::WriteAllText("$work/new-state","conflict")
        throw 'Original activation failure'
    }
    if ($NoPath -or $env:SCENARIO -eq 'activation') { throw 'PATH write failed' }
    if ($null -eq $After) { [IO.File]::Delete($env:PATH_FIXTURE) }
    else { [IO.File]::WriteAllText($env:PATH_FIXTURE,$After) }
}
function Send-PathChanged {
    if ($NoPath) { throw 'Unexpected PATH broadcast' }
    if ($env:SCENARIO -eq 'cleanup') { throw 'broadcast failed' }
    [IO.File]::AppendAllText("$env:PATH_FIXTURE.events","!")
}
if ($env:SCENARIO -eq 'cleanup') {
    function Remove-Stage($Directory) {
        [IO.File]::AppendAllText("$env:TEST_ROOT/attempts","!")
        throw [IO.IOException]::new('busy')
    }
}
if ($env:PATH_FIXTURE) { $NoPath=$false }
try {
    $result = Invoke-DstInstall
    ConvertTo-AsciiJson $result
} catch {
    ConvertTo-AsciiJson (Get-InstallFailure $_.Exception.Message)
    exit 2
}
"""


@unittest.skipUnless(shutil.which(SHELL), f"{SHELL} required for installer simulations")
class Installer(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.base / "Test root, [中文]"
        self.zip = self.base / "test.zip"

    def archive(self, version, tag="fixture", extra=None, dlls=None, payload=None):
        files = {"dst-toolbox.exe": version, "check-vc.ps1": "exit 0", "README.md": tag,
                 "_internal/python313.dll": "python",
                 "licenses/components.json": json.dumps({"runtime": {"external": {"MSVC": {
                     "probe": "check-vc.ps1", "architecture": "x64", "minimum": "14.44.35211.0",
                     "dlls": dlls or ["vcruntime140.dll", "vcruntime140_1.dll"]}}}})}
        for tool in ("ktech", "krane", "klei-scml-stage", "fullmoon-dst"):
            files[f"backend/{tool}.exe"] = "backend"
        if payload:
            files[payload] = "unexpected"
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
        run = subprocess.run([SHELL, "-NoProfile", "-NonInteractive", "-Command", HARNESS],
                             cwd=HERE, env=env, capture_output=True, encoding="utf-8", creationflags=NO_CONSOLE, timeout=30)
        self.assertEqual(run.stderr, "")
        self.assertTrue(run.stdout.isascii())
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
            self.assertEqual("aka.ms/" in result["error"], case in ("vc_missing", "vc_outdated"))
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
        self.assertEqual(path.read_text(encoding="utf-8"), "unchanged")
        self.assertFalse(list(self.root.glob(".stage-*")))

    def test_checksum_and_input_rules(self):
        self.archive("0.6.0")
        self.call("install", fail="checksum_mismatch", sha="0"*64)
        self.call("install", fail="checksum_required", sha="")
        self.call("install", fail="checksum_required", sha="", package="https://example.invalid/test.zip")
        self.call("install", fail="https_required", package="http://example.invalid/test.zip")
        self.call("install", fail="package_missing", package=str(self.base / "missing.zip"))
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
        self.assertEqual(path.read_text(encoding="utf-8"), value)
        self.assertEqual(self.call("status")["version"], "0.6.0")
        self.call("uninstall")
        self.call("install", path_fixture=path)
        self.call("uninstall", scenario="activation", path_fixture=path, fail="activation_failed")
        self.assertEqual(self.call("status")["version"], "0.7.0")
        self.call("uninstall", fail="path_registered")
        entry = value + ";" + str(self.root / "current")
        self.assertEqual(path.read_text(encoding="utf-8"), entry)
        path.write_text(entry + ";custom", encoding="utf-8")
        self.call("uninstall", path_fixture=path)
        self.assertEqual(path.read_text(encoding="utf-8"), value + ";custom")
        path.write_text(entry, encoding="utf-8")
        self.call("install", path_fixture=path)
        self.call("uninstall", path_fixture=path)
        self.assertEqual(path.read_text(encoding="utf-8"), entry)

    def test_crash_and_cleanup(self):
        self.archive("0.6.0")
        stale = self.root / (".stage-" + "1"*32)
        stale.mkdir(parents=True)
        keep = stale / "user.txt"
        keep.write_text("preserve")
        (self.root / ".install.lock").touch()
        report = self.call("install", scenario="cleanup")
        self.assertIn("cleanup_pending", report["warnings"])
        self.assertEqual((self.root / "attempts").read_text(), "!!!")
        self.assertFalse(self.call("install")["changed"])
        (self.root / "attempts").unlink()
        self.call("uninstall", scenario="cleanup")
        (self.root / "attempts").unlink()
        self.call("install")
        self.assertEqual(keep.read_text(), "preserve")
        (stale / "pending.json").write_text("{}")
        self.assertEqual(Path(self.call("status", fail="recovery_required")["recovery"]), stale)

    def test_failed_undo_reports_original_failure_and_location(self):
        self.archive("0.6.0")
        failure = self.call("install", scenario="restore", fail="restore_failed",
                            path_fixture=self.base / "path")
        self.assertIn("Original activation failure", failure["error"])
        recovery = Path(failure["recovery"])
        self.assertEqual((recovery / "new-state").read_text(), "conflict")
        self.assertEqual(Path(self.call("install", fail="recovery_required")["recovery"]), recovery)

    def test_uninstall_preserves_user_aliases(self):
        self.archive("0.6.0")
        path = self.base / "path"
        self.call("install", path_fixture=path)
        owned = path.read_text(encoding="utf-8")
        alias = "%TEST_ROOT%" + os.sep + "current"
        user = f'{alias};"{owned}";{owned.upper()}'
        path.write_text(f"{user};{owned}", encoding="utf-8")
        self.call("uninstall", path_fixture=path)
        self.assertEqual(path.read_text(encoding="utf-8"), user)

    def test_path_roundtrip(self):
        self.archive("0.6.0")
        path = self.base / "path"
        for raw in (None, "", "C:\\Data;;C:\\Tools;"):
            if raw is not None:
                path.write_text(raw, encoding="utf-8")
            self.call("install", path_fixture=path)
            stored = path.read_text(encoding="utf-8")
            self.assertEqual(stored, (raw or "") + str(self.root / "current"))
            path.write_text(stored.replace("current", "CURRENT"), encoding="utf-8")
            self.call("uninstall", path_fixture=path)
            self.assertEqual(path.read_text(encoding="utf-8") if path.exists() else None, raw)
        self.assertEqual((self.base / "path.events").read_text(), "!!!!!!")

    def test_user_files_in_briefly_active_tree_survive_undo(self):
        self.archive("0.6.0")
        path = self.base / "path"
        path.write_text("untouched")
        result = self.call("install", fail="activation_failed", scenario="late_note", path_fixture=path)
        self.assertTrue(result["recovery"], result)
        self.assertEqual((Path(result["recovery"]) / "new/late-note").read_text(), "keep")
        self.assertEqual(path.read_text(encoding="utf-8"), "untouched")
        self.assertFalse((self.root / "current").exists())
        self.call("install")

    def test_direct_entry_utf8(self):
        self.root = self.base / "用户 test 🐉"
        for bad in (["-Action", "invalid"], ["-Action", "status", "-unknown"]):
            run = subprocess.run([SHELL, "-NoProfile", "-NonInteractive", "-File", "./install.ps1",
                                  "-Root", self.root, "-NoPath", *bad], cwd=HERE, capture_output=True,
                                 creationflags=NO_CONSOLE, timeout=15)
            self.assertEqual(run.returncode, 2, run.stderr)
            self.assertEqual(run.stderr, b"")
            self.assertTrue(run.stdout.isascii(), run.stdout)
            self.assertEqual(len(run.stdout.splitlines()), 1)
            report = json.loads(run.stdout)
            self.assertEqual(report["root"], str(self.root))
            self.assertEqual(report["code"], "invalid_arguments")

    def test_output_is_capturable_in_pipeline(self):
        command = r"""
        $text = & ./install.ps1 -Action invalid -Root $env:TEST_ROOT -NoPath
        if (($text | ConvertFrom-Json).root -cne $env:TEST_ROOT) { throw 'Pipeline lost data' }
        $text
        """
        root = str(self.base / "中文 🐉")
        run = subprocess.run([SHELL, "-NoProfile", "-NonInteractive", "-Command", command], cwd=HERE,
                             env=dict(os.environ, TEST_ROOT=root), capture_output=True,
                             creationflags=NO_CONSOLE, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stderr, b"")
        self.assertTrue(run.stdout.isascii(), run.stdout)
        self.assertEqual(json.loads(run.stdout)["root"], root)

    def test_cleanup_report_preserves_failure_and_other_warnings(self):
        self.archive("0.6.0")
        failed = self.call("install", fail="checksum_mismatch", sha="0"*64, scenario="cleanup")
        self.assertEqual(failed["warnings"], ["cleanup_pending"])
        self.assertEqual(Path(failed["cleanup"]).parent, self.root)
        (self.root / "attempts").unlink()
        ok = self.call("install", scenario="cleanup", path_fixture=self.base / "path")
        self.assertEqual(ok["warnings"], ["path_notification_failed", "cleanup_pending"])

    def test_lock_ownership(self):
        self.archive("0.6.0")
        self.root.mkdir()
        lock = self.root / ".install.lock"
        lock.write_bytes(b"keep")
        self.call("uninstall", fail="unmanaged_root")
        self.assertEqual(lock.read_bytes(), b"keep")
        lock.unlink()
        self.call("install")
        lock.touch()
        result = self.call("uninstall")
        if os.name == "nt":
            self.assertFalse(lock.exists())
        else:
            self.assertIn("lock_retained", result["warnings"])
            self.assertEqual(lock.read_bytes(), b"")

    def test_install_lock_constructor_and_delete_on_close(self):
        script = r"""
        $ErrorActionPreference = 'Stop'
        . ./install.ps1 -Action install -Root $env:TEST_ROOT -NoPath
        [IO.Directory]::CreateDirectory($env:TEST_ROOT) | Out-Null
        $path = Join-Path $env:TEST_ROOT '.install.lock'
        $legacy = $null
        $guard = Open-InstallLock $path ([ref]$legacy)
        try {
            if ($guard -isnot [IO.FileStream] -or $guard.Length -ne 0 -or $null -ne $legacy) {
                throw 'Unexpected new lock handle.'
            }
            if (-not [IO.File]::Exists($path)) { throw 'New lock is not present while held.' }
            $blocked = $false
            try {
                $other = [IO.File]::Open($path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
                $other.Dispose()
            } catch [IO.IOException] { $blocked = $true }
            if (-not $blocked) { throw 'New lock is not exclusive.' }
        } finally {
            $guard.Dispose()
        }
        if ([IO.File]::Exists($path)) { throw 'DeleteOnClose did not remove the new lock.' }
        """
        run = subprocess.run([SHELL, "-NoProfile", "-NonInteractive", "-Command", script], cwd=HERE,
                             env=dict(os.environ, TEST_ROOT=str(self.root)), capture_output=True,
                             encoding="utf-8", timeout=15, creationflags=NO_CONSOLE)
        self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
        self.assertEqual(run.stderr, "")

    def test_non_contention_lock_error_is_not_reported_as_busy(self):
        self.archive("0.6.0")
        self.root.mkdir()
        (self.root / ".install.lock").mkdir()
        self.call("install", fail="lock_failed")

    def test_linked_lock_is_preserved(self):
        self.root.mkdir()
        lock = self.root / ".install.lock"
        user = self.base / "empty"
        user.touch()
        try:
            lock.symlink_to(user)
        except OSError:
            self.skipTest("file link unavailable")
        self.call("uninstall", fail=True)
        self.assertTrue(lock.is_symlink())
        self.assertTrue(user.exists())

    def test_busy_lock_and_release(self):
        self.archive("0.6.0")
        self.root.mkdir()
        command = r"""
        $lock = [IO.File]::Open("$env:TEST_ROOT/.install.lock", 'CreateNew', 'Write', 'None')
        try { & ./install.ps1 -Action invalid -NoPath; [void][Console]::Out.Flush(); [void][Console]::ReadLine() }
        finally { $lock.Dispose() }
        """
        env = dict(os.environ, LOCALAPPDATA=str(self.base / "中文"), TEST_ROOT=str(self.root))
        with subprocess.Popen([SHELL, "-NoProfile", "-NonInteractive", "-Command", command], cwd=HERE,
                              env=env, stdout=subprocess.PIPE, stdin=subprocess.PIPE, encoding="utf-8") as lock:
            try:
                report = json.loads(lock.stdout.readline())
                self.assertEqual(Path(report["root"]), self.base / "中文/dst-toolbox")
                self.call("install", fail="install_busy")
                self.call("status", fail="install_busy")
            finally:
                lock.communicate("\n", timeout=15)
        self.call("install")

    def test_redirect_rules_offline(self):
        script = r"""
        $ErrorActionPreference = 'Stop'
        . ./install.ps1 -NoPath
        $base = [Uri]'https://example.invalid/test.zip'
        foreach ($location in $null,'','http://example.invalid/file','https://user@example.invalid/') {
            try { $null = Resolve-Redirect $base $location }
            catch { continue }
            throw 'Invalid redirect accepted'
        }
        (Resolve-Redirect $base './next').AbsoluteUri
        """
        run = subprocess.run([SHELL, "-NoProfile", "-NonInteractive", "-Command", script],
                             cwd=HERE, capture_output=True, encoding="utf-8", timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stdout.strip(), "https://example.invalid/next")

    def test_archive_metadata_and_arguments(self):
        self.archive("0.6.0", dlls=["unexpected.dll"])
        self.call("install", fail="invalid_archive")
        self.archive("0.6.0", extra="bad/")
        self.call("install", fail="invalid_archive")
        self.call("unknown", fail="invalid_arguments")

    def test_unexpected_runtime_payload(self):
        for name in ("_internal/concrt140.dll", "tools.msm", "install.msu", "files.cab",
                     "extra.exe", "module.pyd"):
            with self.subTest(payload=name):
                self.archive("0.6.0", payload=name)
                self.call("install", fail="invalid_archive")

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
