#Requires -Version 7.0
# Run in the build PowerShell process and its actual Python 3.13 test environment.
# Only the integrity SID and probe outcomes belong in the local log.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Root,
    [Parameter(Mandatory)][string]$Python
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$whoami = Join-Path ([Environment]::SystemDirectory) 'whoami.exe'
$level = 'unknown'
try {
    $groups = (& $whoami /groups /fo csv /nh 2>$null) -join "`n"
    if ($groups -match '\bS-1-16-\d+\b') { $level = $Matches[0] }
} catch { $level = 'unknown' }
Write-Output "integrity_pwsh=$level"

$target = Join-Path $Root 'pwsh-target'
$link = Join-Path $Root 'pwsh-junction'
$marker = Join-Path $target 'marker'
$psOk = $false
try {
    New-Item -ItemType Directory -Path $target | Out-Null
    try {
        [IO.File]::WriteAllText($marker, 'ok')
        if (Test-Path -LiteralPath $link) { throw 'Probe path is in use' }
        $item = New-Item -ItemType Junction -Path $link -Target $target
        try {
            if ($item.LinkType -ne 'Junction' -or [IO.File]::ReadAllText((Join-Path $link 'marker')) -cne 'ok') {
                throw 'Junction readback failed'
            }
        } finally {
            # Never recursively remove a directory link.
            if ([IO.Directory]::Exists($link)) { [IO.Directory]::Delete($link) }
        }
        if ([IO.File]::ReadAllText($marker) -cne 'ok') { throw 'Target changed' }
    } finally {
        [IO.File]::Delete($marker)
        [IO.Directory]::Delete($target)
    }
    $psOk = $true
    Write-Output 'junction_pwsh=ok'
} catch {
    $cause = $_.Exception.GetBaseException()
    $code = if ($cause -is [ComponentModel.Win32Exception]) { $cause.NativeErrorCode } else { $cause.HResult }
    Write-Output "junction_pwsh=failed error=$code"
}

# Test both implementations even if the outer shell could not create a link.
$probe = @'
import _winapi
from pathlib import Path
import re, stat, subprocess, sys
try:
    groups = subprocess.check_output([sys.argv[2], "/groups", "/fo", "csv", "/nh"], stderr=subprocess.DEVNULL)
    sid = re.search(rb"\bS-1-16-\d+\b", groups)
except (OSError, subprocess.CalledProcessError):
    sid = None
print("integrity_python=" + (sid[0].decode("ascii") if sid else "unknown"))
# Path.is_junction was added in 3.12. Inspect the directory entry, not its target.
def is_junction(path):
    return path.lstat().st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT

root = Path(sys.argv[1])
target, link = root / "python-target", root / "python-junction"
marker = target / "marker"
try:
    target.mkdir()
    try:
        marker.write_bytes(b"ok")
        if link.exists():
            raise OSError("Probe path is in use")
        _winapi.CreateJunction(str(target), str(link))
        try:
            if not is_junction(link) or (link / "marker").read_bytes() != b"ok":
                raise OSError("Junction readback failed")
        finally:
            if is_junction(link):
                link.rmdir()
        if marker.read_bytes() != b"ok":
            raise OSError("Target changed")
    finally:
        marker.unlink(missing_ok=True)
        target.rmdir()
except OSError as exc:
    print("junction_python=failed error=" + str(getattr(exc, "winerror", None) or exc.errno))
    sys.exit(1)
print("junction_python=ok")
'@
# PowerShell 7.0-7.2 can strip embedded quotes when passing a script via -c.
$probe | & $Python -I - $Root $whoami
if (-not $psOk -or $LASTEXITCODE -ne 0) { throw 'Windows regression tests require working directory junctions.' }
