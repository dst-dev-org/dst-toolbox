#Requires -Version 7.0
<#
.SYNOPSIS
Build, test and package the Windows x64 CLI in a new directory.
.DESCRIPTION
Use -NativeRun to reuse a trusted ktech, krane and SCML build of this revision.
The Lua parser, locked Python environment and runtime are always built afresh.
.PARAMETER PreflightOnly
Check directory operations, uv, external x64 Visual C++ runtime and junction support. The probe directory is
kept. Choose a different new path for the full build.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Run,
    [string]$NativeRun = $env:DST_NATIVE_RUN,
    [string]$Uv = $env:UV,
    [string]$Python = $env:PYTHON,
    [string]$SourceCache = $env:DST_SOURCE_CACHE,
    [switch]$PreflightOnly
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false

function Invoke-Checked {
    param([string]$FilePath, [string[]]$Arguments)
    & $FilePath @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed with exit code ${LASTEXITCODE}: $FilePath"
    }
}

if (-not $IsWindows -or [Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne 'X64') {
    throw 'Windows x64 is required.'
}
try {
    if (-not [IO.Path]::IsPathFullyQualified($Run)) { throw 'Supply an absolute build directory.' }
    if (($Run -split '[\\/]') -contains '..') { throw 'Parent traversal in build path.' }
    $Run = [IO.Path]::GetFullPath($Run)
    if (-not $NativeRun -and $Run -match '[\s,]') { throw 'Use a native build path without spaces or commas.' }
    if (Test-Path -LiteralPath $Run) { throw 'Use a new build directory.' }
    for ($dir = [IO.DirectoryInfo]::new($Run); $null -ne $dir; $dir = $dir.Parent) {
        $attributes = $dir.Attributes
        if ([int]$attributes -ne -1 -and ($attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw 'Build paths cannot contain links or junctions.'
        }
    }
    New-Item -ItemType Directory -Path $Run | Out-Null
    $tmp = Join-Path $Run 'tmp'
    New-Item -ItemType Directory -Path $tmp | Out-Null
    $probe = Join-Path $tmp 'write-probe'
    [IO.File]::WriteAllText($probe, 'writable')
    if ([IO.File]::ReadAllText($probe) -cne 'writable') { throw 'Read-back mismatch.' }
    [IO.File]::Move($probe, "$probe.moved")
    [IO.File]::Delete("$probe.moved")
} catch {
    [Console]::Error.WriteLine("preflight_directory_failed: $($_.Exception.Message)")
    exit 71
}

# Restore the caller's environment after either a probe or a full build.
$previous = @{}
foreach ($name in 'TEMP', 'TMP', 'TMPDIR', 'UV_CACHE_DIR', 'UV_NO_CONFIG', 'PYTHONDONTWRITEBYTECODE',
                  'PYINSTALLER_CONFIG_DIR', 'PYTHONUTF8', 'PYTHONIOENCODING', 'PATH', 'DST_SOURCE_CACHE', 'DST_PYTHON',
                  'DST_TEST_BACKEND', 'DST_TEST_STUB', 'MINGW_ROOT', 'PYTHONHOME', 'PYTHONPATH',
                  'PYTHONOPTIMIZE', 'PYTHONUSERBASE', 'VIRTUAL_ENV') {
    $previous[$name] = [Environment]::GetEnvironmentVariable($name)
}
try {
    foreach ($name in 'PYTHONHOME', 'PYTHONPATH', 'PYTHONOPTIMIZE', 'PYTHONUSERBASE', 'VIRTUAL_ENV') {
        Set-Item -LiteralPath "Env:$name" -Value $null
    }
    $env:TEMP = $tmp
    $env:TMP = $tmp
    $env:TMPDIR = $tmp
    if (-not $env:UV_CACHE_DIR) { $env:UV_CACHE_DIR = Join-Path $Run 'uv-cache' }
    $env:UV_NO_CONFIG = '1'
    $env:PYTHONUTF8 = '1'
    $env:PYTHONDONTWRITEBYTECODE = '1'
    $env:PYINSTALLER_CONFIG_DIR = Join-Path $Run 'pyinstaller'
    $envDir = Join-Path $Run $(if ($PreflightOnly) { 'env' } else { 'bootstrap' })
    $venvPython = Join-Path $envDir 'Scripts\python.exe'
    try {
        if (-not $Uv) { $Uv = (Get-Command uv.exe).Source }
        if (-not $Python) { $Python = '3.13' }
        Invoke-Checked $Uv @('venv', '--python', $Python, $envDir)
        $check = 'import os, sys; sys.exit(sys.version_info[:2] != (3, 13) or sys.maxsize < 2**32 or not os.path.samefile(sys.prefix, sys.argv[1]))'
        Invoke-Checked $venvPython @('-I', '-c', $check, $envDir)
    } catch {
        [Console]::Error.WriteLine("preflight_uv_failed: $($_.Exception.Message)")
        exit 72
    }
    # A missing external prerequisite must not publish a failed build to the peer.
    & (Join-Path $PSScriptRoot 'check-vc.ps1')
    if ($LASTEXITCODE -ne 0) { exit 76 }
    if (-not $PreflightOnly) {
        Invoke-Checked $venvPython @('-I', (Join-Path $PSScriptRoot 'python_source.py'), $Run)
        $envDir = Join-Path $Run 'env'
        Invoke-Checked $Uv @('venv', '--python', (Join-Path $Run 'interpreter/python/python.exe'), $envDir)
        $venvPython = Join-Path $envDir 'Scripts/python.exe'
    }
    try {
        & (Join-Path $PSScriptRoot 'check-junction.ps1') -Root $tmp -Python $venvPython
    } catch {
        [Console]::Error.WriteLine("preflight_junction_failed: $($_.Exception.Message)")
        exit 73
    }
    if ($PreflightOnly) {
        Write-Output 'preflight_ok: Kept the probe directory. Use a different new path for the full build.'
        return
    }

    $cli = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
    $ktech = Join-Path $cli 'scripts\ktech'
    $receipt = Join-Path $PSScriptRoot 'native_receipt.py'
    try {
        $env:MINGW_ROOT = & (Join-Path $ktech 'resolve-mingw.ps1')
        $env:PATH = "$env:MINGW_ROOT\bin;$env:PATH"
        Invoke-Checked $venvPython @((Join-Path $PSScriptRoot 'build_fullmoon.py'), '--probe-windows', $Run)
    } catch {
        [Console]::Error.WriteLine("preflight_toolchain_failed: $($_.Exception.Message)")
        exit 74
    }
    if ($NativeRun) {
        $native = [IO.Path]::GetFullPath($NativeRun)
        Invoke-Checked $venvPython @($receipt, 'reuse', $native, $Run)
    } else {
        $native = $Run
        $started = Invoke-Checked $venvPython @($receipt, 'identity')
    }
    Invoke-Checked $Uv @(
        'pip', 'install', '--python', $venvPython, '--only-binary', ':all:', '--require-hashes',
        '-r', (Join-Path $PSScriptRoot 'requirements-windows.txt')
    )
    $backend = Join-Path $Run 'backend'
    if (-not $NativeRun) {
        if ($SourceCache) { $env:DST_SOURCE_CACHE = $SourceCache }
        & (Join-Path $ktech 'build-windows.ps1') -Run $Run -Python $venvPython
        if ($LASTEXITCODE -in 74, 75) { exit $LASTEXITCODE }
        & (Join-Path $cli 'native\scml\build-windows.ps1') -Run $Run -Python $venvPython
    }

    $lock = Get-Content -LiteralPath (Join-Path $ktech 'windows-sources.lock.json') -Raw | ConvertFrom-Json
    foreach ($item in $lock.sources.PSObject.Properties) {
        $name = $item.Name + '.tar.gz'
        $dest = Join-Path $Run $name
        $found = $false
        foreach ($dir in @($native, $SourceCache, (Join-Path $native 'source-cache'))) {
            if (-not $dir) { continue }
            $file = Join-Path $dir $name
            if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { continue }
            if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $item.Value.sha256) {
                throw "Source checksum mismatch: $name"
            }
            if ([IO.Path]::GetFullPath($file) -ne $dest) { Copy-Item -LiteralPath $file -Destination $dest }
            $found = $true
            break
        }
        if (-not $found) { throw "Missing locked source: $name. Supply -SourceCache." }
    }
    if (-not $NativeRun) { Invoke-Checked $venvPython @($receipt, 'record', $Run, $started) }
    Invoke-Checked $venvPython @((Join-Path $PSScriptRoot 'build_fullmoon.py'), $Run)
    Invoke-Checked $venvPython @((Join-Path $ktech 'check_mips.py'), (Join-Path $backend 'ktech.exe'))
    Invoke-Checked $venvPython @((Join-Path $ktech 'check_atlas.py'), $Run)
    & (Join-Path $PSScriptRoot 'test-windows.ps1') -Backend $backend -Python $venvPython -Gxx "$env:MINGW_ROOT\bin\g++.exe"
    Invoke-Checked $venvPython @((Join-Path $PSScriptRoot 'qa_windows.py'), $backend, (Join-Path $Run 'qa.json'))
    $outputDir = Join-Path $Run 'output'
    Invoke-Checked $venvPython @((Join-Path $PSScriptRoot 'bundle.py'), $Run, $outputDir)
    Invoke-Checked $venvPython @((Join-Path $PSScriptRoot 'verify.py'), $outputDir, (Join-Path $Run 'verify'))
} finally {
    foreach ($name in $previous.Keys) {
        Set-Item -LiteralPath "Env:$name" -Value $previous[$name]
    }
}
