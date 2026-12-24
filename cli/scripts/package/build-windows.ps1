#Requires -Version 5.1
<#
.SYNOPSIS
Package and verify the Windows x64 preview from an existing native build.
.DESCRIPTION
Creates a new isolated build directory, installs the hash-locked Python
requirements, and runs bundle.py followed by verify.py. Native artifacts come
from -NativeRun (or DST_NATIVE_RUN, or the only prepared build under
..\builds). The build directory must be a new absolute path.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Run,
    [string]$NativeRun = "",
    [string]$Uv = "",
    [string]$Python = "",
    [string]$SourceCache = ""
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Invoke-Checked {
    param([string]$FilePath, [string[]]$Arguments)
    & $FilePath @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed with exit code ${LASTEXITCODE}: $FilePath"
    }
}

if (-not [System.IO.Path]::IsPathRooted($Run)) {
    throw "Run must be an absolute path: $Run"
}
$runPath = [System.IO.Path]::GetFullPath($Run)
if (Test-Path -LiteralPath $runPath) {
    throw "Run directory already exists: $runPath"
}

$packageDir = $PSScriptRoot
$cliRoot = (Resolve-Path -LiteralPath (Join-Path $packageDir "..\..")).Path
$repoRoot = (Resolve-Path -LiteralPath (Join-Path $cliRoot "..")).Path
$workspaceRoot = (Resolve-Path -LiteralPath (Join-Path $repoRoot "..")).Path
$bundle = Join-Path $packageDir "bundle.py"
$verify = Join-Path $packageDir "verify.py"
$requirements = Join-Path $packageDir "requirements-windows.txt"
foreach ($file in @($bundle, $verify, $requirements)) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
        throw "Missing required file: $file"
    }
}

$uvPath = $null
foreach ($candidate in @($Uv, $env:UV, (Join-Path $workspaceRoot "dependencies\tools\uv.exe"))) {
    if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
        $uvPath = (Resolve-Path -LiteralPath $candidate).Path
        break
    }
}
if (-not $uvPath) {
    foreach ($name in @("uv.exe", "uv")) {
        $command = Get-Command $name -ErrorAction SilentlyContinue
        if ($command) {
            $uvPath = $command.Source
            break
        }
    }
}
if (-not $uvPath) {
    throw "uv was not found. Supply -Uv or set UV."
}

$pythonArg = $Python
if (-not $pythonArg -and $env:PYTHON) {
    $pythonArg = $env:PYTHON
}
if (-not $pythonArg) {
    $bundledPython = Join-Path $workspaceRoot "dependencies\tools-env\Scripts\python.exe"
    if (Test-Path -LiteralPath $bundledPython -PathType Leaf) {
        $pythonArg = (Resolve-Path -LiteralPath $bundledPython).Path
    } else {
        $pythonArg = "3.13"
    }
}

$uvCache = $env:UV_CACHE_DIR
if (-not $uvCache) {
    foreach ($candidate in @(
        (Join-Path $workspaceRoot "uv-cache"),
        (Join-Path $workspaceRoot "dependencies\uv-cache")
    )) {
        if (Test-Path -LiteralPath $candidate -PathType Container) {
            $uvCache = (Resolve-Path -LiteralPath $candidate).Path
            break
        }
    }
}
if (-not $uvCache) {
    $uvCache = Join-Path $workspaceRoot "uv-cache"
}
$uvCache = [System.IO.Path]::GetFullPath($uvCache)
New-Item -ItemType Directory -Force -Path $uvCache | Out-Null

$nativePath = $NativeRun
if (-not $nativePath -and $env:DST_NATIVE_RUN) {
    $nativePath = $env:DST_NATIVE_RUN
}
if (-not $nativePath) {
    $buildsRoot = Join-Path $workspaceRoot "builds"
    if (Test-Path -LiteralPath $buildsRoot -PathType Container) {
        $candidates = @(Get-ChildItem -LiteralPath $buildsRoot -Directory | Where-Object {
            (Test-Path -LiteralPath (Join-Path $_.FullName "backend\ktech.exe") -PathType Leaf) -and
            (Test-Path -LiteralPath (Join-Path $_.FullName "src") -PathType Container)
        })
        if ($candidates.Count -eq 1) {
            $nativePath = $candidates[0].FullName
        }
    }
}
if (-not $nativePath) {
    throw "Supply -NativeRun (or set DST_NATIVE_RUN) to an existing native build directory."
}
$nativePath = (Resolve-Path -LiteralPath $nativePath).Path

New-Item -ItemType Directory -Path $runPath | Out-Null
$tmpDir = Join-Path $runPath "tmp"
New-Item -ItemType Directory -Path $tmpDir | Out-Null
$env:UV_CACHE_DIR = $uvCache
$env:UV_NO_CONFIG = "1"
$env:PYTHONDONTWRITEBYTECODE = "1"
$env:PYINSTALLER_CONFIG_DIR = Join-Path $runPath "pyinstaller"
$env:TEMP = $tmpDir
$env:TMP = $tmpDir
$env:TMPDIR = $tmpDir

foreach ($name in @("backend", "src", "sampler", "tools")) {
    $sourceDir = Join-Path $nativePath $name
    if (Test-Path -LiteralPath $sourceDir -PathType Container) {
        New-Item -ItemType Junction -Path (Join-Path $runPath $name) -Target $sourceDir | Out-Null
    }
}
$tarballs = @(Get-ChildItem -LiteralPath $nativePath -Filter "*.tar.gz" -File -ErrorAction SilentlyContinue)
$cacheDir = $SourceCache
if (-not $cacheDir -and $env:DST_SOURCE_CACHE) {
    $cacheDir = $env:DST_SOURCE_CACHE
}
if (-not $cacheDir) {
    foreach ($candidate in @((Join-Path $nativePath "source-cache"), (Join-Path $workspaceRoot "dependencies\source-cache"))) {
        if (Test-Path -LiteralPath $candidate -PathType Container) {
            $cacheDir = $candidate
            break
        }
    }
}
if ($cacheDir) {
    if (-not (Test-Path -LiteralPath $cacheDir -PathType Container)) {
        throw "Source cache directory not found: $cacheDir"
    }
    $tarballs += @(Get-ChildItem -LiteralPath $cacheDir -Filter "*.tar.gz" -File)
}
foreach ($file in $tarballs) {
    Copy-Item -LiteralPath $file.FullName -Destination (Join-Path $runPath $file.Name)
}

$envDir = Join-Path $runPath "env"
Invoke-Checked $uvPath @("venv", "--python", $pythonArg, $envDir)
$venvPython = Join-Path $envDir "Scripts\python.exe"
if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
    throw "Virtual environment interpreter missing: $venvPython"
}
$pyVersion = (& $venvPython -c "import sys; print('%d.%d' % sys.version_info[:2])").Trim()
if ($LASTEXITCODE -ne 0 -or $pyVersion -ne "3.13") {
    throw "CPython 3.13 is required, found $pyVersion"
}
Invoke-Checked $uvPath @(
    "pip", "install", "--python", $venvPython,
    "--only-binary", ":all:", "--require-hashes", "-r", $requirements
)

$outputDir = Join-Path $runPath "output"
$verifyDir = Join-Path $runPath "verify"
Invoke-Checked $venvPython @("-B", $bundle, $runPath, $outputDir)
Invoke-Checked $venvPython @("-B", $verify, $outputDir, $verifyDir)

$archive = @(Get-ChildItem -LiteralPath $outputDir -Filter "*.zip" -File)[0].FullName
Write-Host "Archive: $archive"
Write-Host "Verification: $(Join-Path $verifyDir 'verified.json')"
