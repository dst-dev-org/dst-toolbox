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
$created = $false
try {
    # Comparing all matches with -ne would reject a harmless later PATH entry.
    $selected = Get-Command $ShellArg -CommandType Application -TotalCount 1
    if ($selected.Source -ne $GitShell) {
        throw 'The selected Git sh.exe is shadowed on PATH.'
    }
    $env:DST_EXPECTED_SH = $GitShell.Replace('\', '/')
    New-Item -ItemType Directory -Path $ProbeDir | Out-Null
    $created = $true
    $recipe = Join-Path $PSScriptRoot 'check-shell.mk'
    # MinGW Make expands SHELL to an absolute path. Keep the nested
    # Automake command on the verified basename, even under Program Files.
    $libtoolArg = "LIBTOOL=$ShellArg " + '$(top_builddir)/libtool'
    $result = & $Make --no-print-directory -C $ProbeDir -f $recipe "SHELL=$ShellArg" $libtoolArg check
    if ($result -cnotcontains 'git_shell_ok') {
        throw 'MinGW Make could not run the selected Git sh.exe.'
    }
    if ($LASTEXITCODE -ne 0 -or $result -cnotcontains 'git_libtool_ok') {
        throw 'The nested libtool command did not run the selected Git sh.exe.'
    }
    Write-Host 'git_shell_ok'
    Write-Host 'git_libtool_ok'
    return $libtoolArg
} finally {
    $env:DST_EXPECTED_SH = $previousShell
    if ($created) {
        [IO.File]::Delete((Join-Path $ProbeDir 'libtool'))
        [IO.Directory]::Delete($ProbeDir)
    }
}
