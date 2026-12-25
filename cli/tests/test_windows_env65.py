"""Check Windows build helpers with local PowerShell fixtures on either host."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


CLI = Path(__file__).resolve().parents[1]
KTECH = CLI / "scripts/ktech"
PACKAGE = CLI / "scripts/package"


@unittest.skipUnless(os.name == "nt" or shutil.which("pwsh"), "requires PowerShell 7")
class WindowsEnvironment(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()

    def pwsh(self, command, **variables):
        result = subprocess.run(
            ["pwsh", "-NoProfile", "-NonInteractive", "-Command",
             "$ErrorActionPreference='Stop'; & {" + command + "}\nexit 0"],
            cwd=self.root, env=dict(os.environ, KTECH=str(KTECH), PACKAGE=str(PACKAGE), **variables),
            capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_resolve_mingw(self):
        for name in ("mingw", "Min GW", "Min,GW", "missing-gxx"):
            folder = self.root / name / "bin"
            folder.mkdir(parents=True)
            (folder / "gcc.exe").touch()
            if name != "missing-gxx":
                (folder / "g++.exe").touch()
        self.pwsh(r"""
            $resolve = Join-Path $env:KTECH 'resolve-mingw.ps1'
            # Package-only runs may set TEMP to a path with spaces.
            $badRoots = 'Min GW', 'Min,GW'
            if ($PWD.Path -notmatch '[\s,]') {
                if ((& $resolve) -ne (Resolve-Path mingw).Path) { throw 'wrong toolchain' }
                $badRoots += 'missing-gxx'
            }
            foreach ($bad in $badRoots) {
                try { & $resolve -MingwRoot $bad }
                catch {
                    if ($_.Exception.Message -notmatch 'whitespace|g\+\+') { throw }
                    continue
                }
                throw "accepted $bad"
            }
        """, MINGW_ROOT="mingw")

    def test_git_for_windows_launcher_and_direct_bash(self):
        git = self.root / "Program Files/Git"
        for name in ("bin/bash.exe", "bin/sh.exe", "usr/bin/bash.exe", "usr/bin/sh.exe"):
            file = git / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.touch()
        self.pwsh(r"""
            $env:ProgramFiles = (Resolve-Path 'Program Files').Path
            $resolve = Join-Path $env:KTECH 'resolve-git-shell.ps1'
            $usr = (Resolve-Path 'Program Files/Git/usr/bin/sh.exe').Path
            if ((& $resolve).Shell -ne $usr) { throw 'wrong default sh' }
            foreach ($bash in 'bin/bash.exe', 'usr/bin/bash.exe') {
                $env:GIT_BASH = (Resolve-Path "Program Files/Git/$bash").Path
                $git = & $resolve
                if ($git.Shell -ne $usr -or $git.Bash -ne $env:GIT_BASH) { throw 'wrong Git shell' }
            }
            Remove-Item -LiteralPath $usr
            if (& $resolve -Optional) { throw 'optional sh returned a launcher' }
            try { & $resolve -GitBash 'Program Files/Git/bin/bash.exe' }
            catch { if ($_.Exception.Message -notmatch 'sh\.exe') { throw }; return }
            throw 'selected the Git launcher'
        """, GIT_BASH="")

    def test_driver_restores_environment_and_removes_private_stub(self):
        backend = self.root / "backend"
        backend.mkdir()
        for name in ("ktech.exe", "krane.exe", "klei-scml-stage.exe", "fullmoon-dst.exe"):
            (backend / name).touch()
        (self.root / "compiler.ps1").write_text(
            "[IO.File]::WriteAllText($args[-2], 'stub')\nexit 0\n", encoding="utf-8")
        (self.root / "runner.ps1").write_text(
            "if ($env:MAKEFLAGS -or -not (Test-Path -LiteralPath $env:DST_TEST_STUB)) { throw 'bad env' }\n"
            "exit ([int]$env:RESULT)\n", encoding="utf-8")
        self.pwsh(r"""
            $PSNativeCommandUseErrorActionPreference = $true
            $env:MAKEFLAGS = '-n'
            $env:PYTHONIOENCODING = 'latin-1'
            $keys = 'TMP', 'TEMP', 'TMPDIR', 'PATH', 'DST_TEST_BACKEND', 'DST_TEST_STUB',
                    'PYTHONIOENCODING', 'MAKEFLAGS'
            $before = @{}
            foreach ($key in $keys) { $before[$key] = [Environment]::GetEnvironmentVariable($key) }
            $keepTmp = $false
            foreach ($outcome in '0', '3', '0') {
                $env:RESULT = $outcome
                $failed = $false
                try {
                    & (Join-Path $env:PACKAGE 'test-windows.ps1') -Backend (Resolve-Path backend).Path `
                        -Gxx ./compiler.ps1 -Python ./runner.ps1
                } catch {
                    if ($_.Exception.Message -notmatch 'suite failed with exit code 3') { throw }
                    $failed = $true
                }
                if ($failed -ne ($outcome -eq '3') -or $LASTEXITCODE -ne [int]$outcome) { throw 'wrong status' }
                if ((Test-Path ./tmp) -ne $keepTmp) { throw 'wrong tmp ownership' }
                if ($failed) {
                    New-Item -ItemType Directory -Path ./tmp | Out-Null
                    $keepTmp = $true
                }
                if (-not $PSNativeCommandUseErrorActionPreference) { throw 'changed native handling' }
                foreach ($key in $keys) {
                    if ($before[$key] -cne [Environment]::GetEnvironmentVariable($key)) { throw "leaked $key" }
                }
                if (Get-ChildItem . -Recurse -File -Filter '*.exe' | Where-Object DirectoryName -ne (Resolve-Path backend).Path) {
                    throw 'left a stub behind'
                }
            }
        """)
