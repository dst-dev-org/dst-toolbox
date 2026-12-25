# Windows x64 prerequisite check. Never load the DLLs or install any software.
function Get-DstVcFileInfo([string] $Path) {
    if (-not [IO.File]::Exists($Path)) { return $null }
    $reader = [IO.BinaryReader]::new([IO.File]::OpenRead($Path))
    try {
        if ($reader.ReadUInt16() -ne 0x5a4d) { throw 'Invalid DOS header' }
        $reader.BaseStream.Position = 0x3c
        $reader.BaseStream.Position = $reader.ReadUInt32()
        if ($reader.ReadUInt32() -ne 0x4550) { throw 'Invalid PE header' }
        $machine = $reader.ReadUInt16()
        $reader.BaseStream.Position += 18  # remainder of the COFF file header
        $magic = $reader.ReadUInt16()
    }
    finally { $reader.Dispose() }
    $v = [Diagnostics.FileVersionInfo]::GetVersionInfo($Path)
    return @{
        Machine = $machine
        Magic = $magic
        Version = [version]::new($v.FileMajorPart, $v.FileMinorPart, $v.FileBuildPart, $v.FilePrivatePart)
    }
}

function Test-DstVcRuntime([string] $SystemDirectory) {
    $minimum = [version]'14.44.35211.0'
    $status = [ordered]@{
        passed = $false
        code = 'vc_architecture'
        minimum = $minimum.ToString()
        download = 'https://aka.ms/vc14/vc_redist.x64.exe'
    }
    if (-not $SystemDirectory -or -not [Environment]::Is64BitProcess) { return $status }
    foreach ($name in 'vcruntime140.dll', 'vcruntime140_1.dll') {
        $status.file = $name
        try { $info = Get-DstVcFileInfo ([IO.Path]::Combine($SystemDirectory, $name)) }
        catch { $status.code = 'vc_unreadable'; return $status }
        if (-not $info) { $status.code = 'vc_missing'; return $status }
        if ($info.Machine -ne 0x8664 -or $info.Magic -ne 0x20b) { return $status }
        if ($info.Version -lt $minimum) {
            $status.code = 'vc_outdated'
            $status.found = $info.Version.ToString()
            return $status
        }
    }
    $status.Remove('file')
    $status.passed = $true
    $status.code = 'ok'
    return $status
}

if ($MyInvocation.InvocationName -ne '.') {
    $ErrorActionPreference = 'Stop'
    $dir = if ([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT) {
        [Environment]::SystemDirectory
    }
    $result = Test-DstVcRuntime $dir
    $result | ConvertTo-Json -Compress
    if (-not $result.passed) { exit 2 }
    exit 0
}
