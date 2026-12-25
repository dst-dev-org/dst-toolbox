#Requires -Version 7.0
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Make,
    [Parameter(Mandatory)][string]$ProbeDir,
    [Parameter(Mandatory)][string]$GitShell,
    [Parameter(Mandatory)][string]$ShellArg
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$previousShell = $env:DST_EXPECTED_SH
try {
    # Comparing all matches with -ne would reject a harmless later PATH entry.
    $selected = Get-Command $ShellArg -CommandType Application -TotalCount 1
    if ($selected.Source -ne $GitShell) {
        throw 'The selected Git sh.exe is shadowed on PATH.'
    }
    $env:DST_EXPECTED_SH = $GitShell.Replace('\', '/')
    New-Item -ItemType Directory -Path $ProbeDir | Out-Null
    $recipe = Join-Path $PSScriptRoot 'check-shell.mk'
    $result = & $Make --no-print-directory -C $ProbeDir -f $recipe "SHELL=$ShellArg" check
    if ($LASTEXITCODE -ne 0 -or $result -cnotcontains 'git_shell_ok') {
        throw 'MinGW Make could not run the selected Git sh.exe.'
    }
    Write-Output 'git_shell_ok'
} finally {
    $env:DST_EXPECTED_SH = $previousShell
}
