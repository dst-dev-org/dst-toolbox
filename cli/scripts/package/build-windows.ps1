#Requires -Version 7.0
<#
.SYNOPSIS
Build, test and package the Windows x64 CLI in a new directory.
.DESCRIPTION
Use -NativeRun to reuse a trusted ktech, krane and SCML build of this revision.
The Lua parser, locked Python environment and runtime are always built afresh.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Run,
    [string]$NativeRun = $env:DST_NATIVE_RUN,
    [string]$Uv = $env:UV,
    [string]$Python = $env:PYTHON,
    [string]$SourceCache = $env:DST_SOURCE_CACHE
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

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
if (-not [IO.Path]::IsPathFullyQualified($Run)) { throw 'Supply an absolute build directory.' }
$Run = [IO.Path]::GetFullPath($Run)
if (Test-Path -LiteralPath $Run) { throw "Run directory already exists: $Run" }
if (-not $NativeRun -and $Run -match '[\s,]') { throw 'Use a native build path without spaces or commas.' }
if (-not $Uv) { $Uv = (Get-Command uv.exe).Source }
if (-not $Python) { $Python = '3.13' }
$cli = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
$ktech = Join-Path $cli 'scripts\ktech'
$null = Get-Command cargo.exe

New-Item -ItemType Directory -Path $Run | Out-Null
$env:TEMP = Join-Path $Run 'tmp'
New-Item -ItemType Directory -Path $env:TEMP | Out-Null
$env:TMP = $env:TEMP
$env:TMPDIR = $env:TEMP
if (-not $env:UV_CACHE_DIR) { $env:UV_CACHE_DIR = Join-Path $Run 'uv-cache' }
$env:UV_NO_CONFIG = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYINSTALLER_CONFIG_DIR = Join-Path $Run 'pyinstaller'
$envDir = Join-Path $Run 'env'
Invoke-Checked $Uv @('venv', '--python', $Python, $envDir)
$venvPython = Join-Path $envDir 'Scripts\python.exe'
Invoke-Checked $venvPython @('-c', 'import sys; sys.exit(sys.version_info[:2] != (3, 13) or sys.maxsize < 2**32)')
Invoke-Checked $Uv @(
    'pip', 'install', '--python', $venvPython, '--only-binary', ':all:', '--require-hashes',
    '-r', (Join-Path $PSScriptRoot 'requirements-windows.txt')
)
$backend = Join-Path $Run 'backend'
if ($NativeRun) {
    $native = (Resolve-Path -LiteralPath $NativeRun).Path
    New-Item -ItemType Directory -Path $backend | Out-Null
    foreach ($name in 'ktech.exe', 'krane.exe', 'klei-scml-stage.exe') {
        Copy-Item -LiteralPath (Join-Path $native "backend\$name") -Destination $backend
    }
    foreach ($name in 'src', 'sampler') {
        New-Item -ItemType Junction -Path (Join-Path $Run $name) -Target (Join-Path $native $name) | Out-Null
    }
} else {
    $native = $Run
    if ($SourceCache) { $env:DST_SOURCE_CACHE = $SourceCache }
    & (Join-Path $ktech 'build-windows.ps1') -Run $Run -Python $venvPython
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
if ($env:MINGW_ROOT) { $env:PATH = "$env:MINGW_ROOT\bin;$env:PATH" }
Invoke-Checked $venvPython @((Join-Path $PSScriptRoot 'build_fullmoon.py'), $Run)
Invoke-Checked $venvPython @((Join-Path $ktech 'check_mips.py'), (Join-Path $backend 'ktech.exe'))
Invoke-Checked $venvPython @((Join-Path $ktech 'check_atlas.py'), $Run)
& (Join-Path $PSScriptRoot 'test-windows.ps1') -Backend $backend -Python $venvPython
Invoke-Checked $venvPython @((Join-Path $PSScriptRoot 'qa_windows.py'), $backend, (Join-Path $Run 'qa.json'))
$outputDir = Join-Path $Run 'output'
Invoke-Checked $venvPython @((Join-Path $PSScriptRoot 'bundle.py'), $Run, $outputDir)
Invoke-Checked $venvPython @((Join-Path $PSScriptRoot 'verify.py'), $outputDir, (Join-Path $Run 'verify'))
