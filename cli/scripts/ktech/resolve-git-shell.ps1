#Requires -Version 7.0
[CmdletBinding()]
param([string]$GitBash = $env:GIT_BASH, [switch]$Optional)
$ErrorActionPreference = 'Stop'
if (-not $GitBash) {
    foreach ($name in 'ProgramFiles', 'ProgramFiles(x86)') {
        $base = [Environment]::GetEnvironmentVariable($name)
        if (-not $base) { continue }
        $candidate = Join-Path $base 'Git\bin\bash.exe'
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { $GitBash = $candidate; break }
    }
}
if (-not $GitBash -or -not (Test-Path -LiteralPath $GitBash -PathType Leaf)) {
    if ($Optional) { return }
    throw 'Set GIT_BASH to Git for Windows bash.exe.'
}
$bash = (Resolve-Path -LiteralPath $GitBash).Path
# Both bin/bash.exe and usr/bin/bash.exe must select usr/bin/sh.exe.
# The launcher in bin/sh.exe cannot stand in for the MSYS executable.
$parent = Split-Path (Split-Path $bash -Parent) -Parent
$usr = if ((Split-Path $parent -Leaf) -eq 'usr') { $parent } else { Join-Path $parent 'usr' }
$shell = Join-Path $usr 'bin\sh.exe'
if (-not (Test-Path -LiteralPath $shell -PathType Leaf)) {
    if ($Optional) { return }
    throw 'Git usr/bin/sh.exe was not found.'
}
return [PSCustomObject]@{ Bash = $bash; Shell = $shell }
