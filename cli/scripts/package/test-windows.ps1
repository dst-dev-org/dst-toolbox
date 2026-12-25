#requires -Version 7.0
<#
Compile the native Windows test double and run the complete CLI regression suite
against a native build directory. The build directory is not modified.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Backend,
    [string]$Python = $env:DST_PYTHON,
    [string]$Gxx = $env:CXX,
    [string]$Stub = ''
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
if (-not [IO.Path]::IsPathFullyQualified($Backend)) { throw 'Backend must be an absolute directory.' }
$Backend = (Resolve-Path -LiteralPath $Backend).Path
foreach ($tool in 'ktech.exe', 'krane.exe', 'klei-scml-stage.exe', 'fullmoon-dst.exe') {
    if (-not (Test-Path -LiteralPath (Join-Path $Backend $tool) -PathType Leaf)) { throw "Missing backend executable: $tool" }
}
$Cli = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
if (-not $Python) { $envCandidate = $env:DST_PYTHON; if ($envCandidate) { $Python = $envCandidate } }
if (-not $Python) {
    $venvPython = Join-Path $Backend '..\env\Scripts\python.exe'
    if (Test-Path -LiteralPath $venvPython) { $Python = $venvPython }
}
if (-not $Python -or -not (Test-Path -LiteralPath $Python -PathType Leaf)) { throw 'Pass -Python to the isolated Python 3.13 environment.' }
$Python = (Resolve-Path -LiteralPath $Python).Path
if (-not $Gxx) {
    if ($env:MINGW_ROOT) { $Gxx = Join-Path $env:MINGW_ROOT 'bin\g++.exe' }
    else { $command = Get-Command g++.exe -ErrorAction SilentlyContinue; if ($command) { $Gxx = $command.Source } }
}
if (-not $Gxx -or -not (Test-Path -LiteralPath $Gxx -PathType Leaf)) { throw 'Pass -Gxx or set MINGW_ROOT to the WinLibs MinGW-w64 toolchain.' }
$Gxx = (Resolve-Path -LiteralPath $Gxx).Path
$tmp = Join-Path (Split-Path $Backend -Parent) 'tmp'
$privateStub = -not $Stub
if ($privateStub) { $Stub = Join-Path $tmp "stub-$([guid]::NewGuid().ToString('N')).exe" }
$Stub = [IO.Path]::GetFullPath($Stub)
if ((Test-Path -LiteralPath $Stub) -or (Split-Path $Stub -Parent) -eq $Backend) {
    throw 'Use a new stub file outside the backend directory.'
}
$createdTmp = -not (Test-Path -LiteralPath $tmp)
if ($createdTmp) { New-Item -ItemType Directory -Path $tmp | Out-Null }
if (-not $privateStub) {
    New-Item -ItemType Directory -Force -Path (Split-Path $Stub -Parent) | Out-Null
}
. (Join-Path $PSScriptRoot '..\ktech\build-environment.ps1')
Invoke-InBuildEnvironment {
    $env:TEMP = $tmp
    $env:TMP = $tmp
    $env:TMPDIR = $tmp
    $env:PYTHONIOENCODING = 'utf-8'
    Push-Location -LiteralPath $Cli
    try {
        & $Gxx -std=c++17 -O2 -static (Join-Path $Cli 'tests\windows_stub.cpp') -o $Stub -lshell32
        if ($LASTEXITCODE -ne 0) { throw 'Compiling the Windows test double failed.' }
        $env:DST_TEST_BACKEND = $Backend
        $env:DST_TEST_STUB = $Stub
        & $Python -B -m unittest discover -s tests --verbose
        if ($LASTEXITCODE -ne 0) { throw "Windows regression suite failed with exit code $LASTEXITCODE" }
    } finally {
        Pop-Location
        if ($privateStub) { [IO.File]::Delete($Stub) }
        if ($createdTmp -and [IO.Directory]::Exists($tmp) -and
            -not ([IO.File]::GetAttributes($tmp) -band [IO.FileAttributes]::ReparsePoint) -and
            [IO.Directory]::GetFileSystemEntries($tmp).Length -eq 0) {
            [IO.Directory]::Delete($tmp)
        }
    }
}
