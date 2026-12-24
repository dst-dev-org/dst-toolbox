#requires -Version 7.0
<#
Build klei-scml-stage.exe from the lock-verified ds_mod_tools subset.
The build directory must be a new absolute path without whitespace or commas.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Run,
    [string]$MingwRoot = $env:MINGW_ROOT,
    [string]$Cmake = $env:CMAKE,
    [string]$Ninja = $env:NINJA,
    [string]$Python = $env:DST_PYTHON,
    [int]$Jobs = 8
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
if (-not [Environment]::Is64BitOperatingSystem) { throw 'Windows x64 is required.' }
if (-not [IO.Path]::IsPathFullyQualified($Run)) { throw 'Supply an absolute build directory.' }
$Run = [IO.Path]::GetFullPath($Run)
if ($Run -match '[\s,]') { throw 'Use a build path without whitespace or commas.' }
if (-not (Test-Path -LiteralPath $Run -PathType Container)) { New-Item -ItemType Directory -Path $Run | Out-Null }
$sampler = Join-Path $Run 'sampler'
if (Test-Path -LiteralPath $sampler) { throw 'Use a fresh build directory: sampler already exists.' }
foreach ($part in 'logs', 'tmp', 'backend') { New-Item -ItemType Directory -Force -Path (Join-Path $Run $part) | Out-Null }
New-Item -ItemType Directory -Force -Path $sampler | Out-Null
$logs = Join-Path $Run 'logs'
if (-not $Python) { $Python = Join-Path $Run 'env\Scripts\python.exe' }
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { throw 'Python 3.13 environment not found; pass -Python or create $Run/env first.' }
$Python = (Resolve-Path -LiteralPath $Python).Path
if (-not $MingwRoot) {
    $gcc = Get-Command gcc.exe -ErrorAction SilentlyContinue
    if ($gcc) { $MingwRoot = Split-Path (Split-Path $gcc.Source -Parent) -Parent }
}
if (-not $MingwRoot -or -not (Test-Path -LiteralPath (Join-Path $MingwRoot 'bin\gcc.exe'))) { throw 'Set MINGW_ROOT to a WinLibs MinGW-w64 x64 UCRT toolchain.' }
$MingwRoot = (Resolve-Path -LiteralPath $MingwRoot).Path
$mingwBin = Join-Path $MingwRoot 'bin'
if (-not $Cmake) { $command = Get-Command cmake.exe -ErrorAction SilentlyContinue; if ($command) { $Cmake = $command.Source } }
if (-not $Ninja) { $command = Get-Command ninja.exe -ErrorAction SilentlyContinue; if ($command) { $Ninja = $command.Source } }
if (-not $Cmake -or -not (Test-Path -LiteralPath $Cmake -PathType Leaf)) { throw 'CMake was not found; pass -Cmake or put it on PATH.' }
if (-not $Ninja -or -not (Test-Path -LiteralPath $Ninja -PathType Leaf)) { throw 'Ninja was not found; pass -Ninja or put it on PATH.' }
$Cmake = (Resolve-Path -LiteralPath $Cmake).Path
$Ninja = (Resolve-Path -LiteralPath $Ninja).Path
$env:TEMP = Join-Path $Run 'tmp'
$env:TMP = $env:TEMP
$env:TMPDIR = $env:TEMP
$env:PATH = "$mingwBin;$env:PATH"

foreach ($file in 'stage.cpp', 'CMakeLists.txt', 'sampler.patch', 'bbox-control.patch', 'animation.patch') {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot $file) -Destination (Join-Path $sampler $file) -Force
}
Copy-Item -LiteralPath (Join-Path $PSScriptRoot '..\..\scripts\package\apply_patch.py') -Destination (Join-Path $sampler 'apply_patch.py') -Force
& $Python (Join-Path $PSScriptRoot 'fetch.py') (Join-Path $sampler 'upstream')
if ($LASTEXITCODE -ne 0) { throw 'Fetching locked ds_mod_tools files failed.' }
$prefix = Join-Path $sampler ''
foreach ($line in Get-Content -LiteralPath (Join-Path $PSScriptRoot 'upstream.sha256')) {
    if ($line -notmatch '^([0-9a-f]{64})  (.+)$') { throw 'Invalid upstream.sha256 line.' }
    $expected = $Matches[1]; $relative = $Matches[2]
    $path = Join-Path $sampler ($relative.Replace('/', '\'))
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Missing locked file: $relative" }
    $actual = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $expected) { throw "SHA-256 mismatch for $relative" }
}
Write-Host 'Verified 16 locked ds_mod_tools files.'
& $Python (Join-Path $sampler 'apply_patch.py') $sampler (Join-Path $PSScriptRoot 'animation.patch')
if ($LASTEXITCODE -ne 0) { throw 'Applying animation.patch failed.' }
$cmakeArgs = @(
    "-DCMAKE_CXX_FLAGS=-ffile-prefix-map=$Run=winbuild",
    '-S', $sampler, '-B', (Join-Path $Run 'scml-build'), '-G', 'Ninja', '-DCMAKE_BUILD_TYPE=Release',
    "-DCMAKE_C_COMPILER=$mingwBin\gcc.exe", "-DCMAKE_CXX_COMPILER=$mingwBin\g++.exe",
    "-DCMAKE_MAKE_PROGRAM=$Ninja", '-DCMAKE_EXE_LINKER_FLAGS=-static', "-DPython3_EXECUTABLE=$Python"
)
& $Cmake @cmakeArgs *> (Join-Path $logs 'scml-configure.log')
if ($LASTEXITCODE -ne 0) { Get-Content -LiteralPath (Join-Path $logs 'scml-configure.log') -Tail 80; throw 'klei-scml-stage configure failed.' }
& $Cmake --build (Join-Path $Run 'scml-build') --parallel $Jobs *> (Join-Path $logs 'scml-build.log')
if ($LASTEXITCODE -ne 0) { Get-Content -LiteralPath (Join-Path $logs 'scml-build.log') -Tail 100; throw 'klei-scml-stage build failed.' }
$built = Join-Path $Run 'scml-build\klei-scml-stage.exe'
$objdump = Join-Path $mingwBin 'objdump.exe'
$format = @(& $objdump -f $built)
if ($LASTEXITCODE -ne 0 -or -not ($format -match 'file format pei-x86-64')) { throw 'klei-scml-stage.exe is not an x64 Windows PE.' }
$imports = @(& $objdump -p $built | Select-String -Pattern 'DLL Name:\s*(\S+)' | ForEach-Object { $_.Matches[0].Groups[1].Value })
if ($LASTEXITCODE -ne 0 -or $imports.Count -eq 0) { throw "Cannot read PE imports: $built" }
$allowed = '^(KERNEL32|KERNELBASE|api-ms-win-[a-z0-9-]+|ucrtbase|msvcrt)\.dll$'
foreach ($dll in $imports) { if ($dll -notmatch $allowed) { throw "Unexpected runtime DLL $dll in klei-scml-stage.exe" } }
Copy-Item -LiteralPath $built -Destination (Join-Path $Run 'backend\klei-scml-stage.exe') -Force
Write-Host "Built backend/klei-scml-stage.exe in $Run"
