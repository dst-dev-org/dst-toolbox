#Requires -Version 7.0
[CmdletBinding()]
param([string]$MingwRoot = $env:MINGW_ROOT)
$ErrorActionPreference = 'Stop'
if (-not $MingwRoot) {
    $gcc = Get-Command gcc.exe -CommandType Application -TotalCount 1 -ErrorAction SilentlyContinue
    if (-not $gcc) { throw 'Set MINGW_ROOT to a WinLibs MinGW-w64 x64 UCRT toolchain.' }
    $MingwRoot = Split-Path (Split-Path $gcc.Source -Parent) -Parent
}
$MingwRoot = (Resolve-Path -LiteralPath $MingwRoot).Path
# Autoconf and Make embed CC, AR and MAKE in recipes without quoting paths.
if ($MingwRoot -match '[\s,]') { throw 'Use a MINGW_ROOT without whitespace or commas.' }
foreach ($tool in 'gcc.exe', 'g++.exe') {
    if (-not (Test-Path -LiteralPath (Join-Path $MingwRoot "bin\$tool") -PathType Leaf)) {
        throw "Missing MinGW tool: $tool"
    }
}
return $MingwRoot
