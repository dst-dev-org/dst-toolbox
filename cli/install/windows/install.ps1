# DST Toolbox Windows x64 installer. Run with Windows PowerShell 5.1 or PowerShell 7.
param(
    [string] $Action = 'install',
    [string] $Package,
    [string] $Sha256,
    [string] $Root,
    [switch] $NoPath
)

$script:FailureCode = 'invalid_arguments'
$script:Recovery = $null
$script:Cleanup = $null
$script:UnexpectedArguments = $args.Count

function ConvertTo-AsciiJson($Value) {
    # Escape UTF-16 units (including surrogate pairs) before the host encodes
    # the pipeline. A background process may have no console at all.
    $json = $Value | ConvertTo-Json -Depth 6 -Compress
    return [regex]::Replace($json, '[^\x00-\x7f]', { param($m) '\u{0:x4}' -f [int][char]$m.Value })
}

function Get-InstallFailure($Message) {
    $failure = [ordered]@{passed=$false; code=$script:FailureCode; action=$Action; root=$Root; error=$Message}
    if ($script:Recovery) { $failure.recovery = $script:Recovery }
    if ($script:Cleanup) { $failure.cleanup = $script:Cleanup; $failure.warnings = @('cleanup_pending') }
    return $failure
}

function Assert-Arguments {
    if ($script:UnexpectedArguments -or $Action -notin 'install','update','rollback','uninstall','status') {
        throw 'Expected install, update, rollback, uninstall or status.'
    }
    if ($Action -in 'install','update') {
        if (-not $Package) { throw 'Specify -Package with an explicit ZIP.' }
    } elseif ($Package -or $Sha256) { throw 'This action does not accept a ZIP or checksum.' }
}

function Get-Sha([string] $Path) {
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Assert-PlainPath([string] $Path) {
    # Include existing ancestors even when the target does not yet exist.
    while ($Path) {
        try {
            if ([IO.File]::GetAttributes($Path) -band [IO.FileAttributes]::ReparsePoint) {
                throw "Refusing linked path: $Path"
            }
        } catch [IO.FileNotFoundException], [IO.DirectoryNotFoundException] {}
        $Path = [IO.Path]::GetDirectoryName($Path)
    }
}

function Get-InstallRoot {
    $path = $Root
    if (-not $path) { $path = [IO.Path]::Combine($env:LOCALAPPDATA, 'dst-toolbox') }
    if (-not [IO.Path]::IsPathRooted($path) -or $path -match '[;%"\x00-\x1f]|[. ]([\\/]|$)' -or
        ([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT -and $path -notmatch '^[A-Za-z]:[\\/][^:]+$')) {
        throw 'Root must be an absolute local directory, without dot components or PATH delimiters.'
    }
    $path = [IO.Path]::GetFullPath($path).TrimEnd([char[]]'\/')
    if (-not [IO.Path]::GetDirectoryName($path)) { throw 'Refusing filesystem root.' }
    Assert-PlainPath $path
    return $path
}

function Resolve-Redirect([Uri] $Uri, [Uri] $Location) {
    if (-not $Location -or [string]::IsNullOrWhiteSpace($Location.OriginalString)) {
        throw 'Missing redirect Location.'
    }
    $next = [Uri]::new($Uri, $Location)
    if ($next.Scheme -ne 'https' -or $next.UserInfo -or -not $next.Host) { throw 'Invalid HTTPS redirect.' }
    return $next
}

function Save-HttpsArchive([Uri] $Uri, [string] $Destination) {
    Add-Type -AssemblyName System.Net.Http
    $handler = [Net.Http.HttpClientHandler]::new()
    $handler.AllowAutoRedirect = $false
    $client = [Net.Http.HttpClient]::new($handler)
    $deadline = [Threading.CancellationTokenSource]::new(300000)
    try {
        $client.Timeout = [TimeSpan]::FromSeconds(300)
        $client.MaxResponseContentBufferSize = 128MB
        for ($n=0; $n -le 5; $n++) {
            if ($Uri.Scheme -ne 'https' -or $Uri.UserInfo) { throw 'Only HTTPS downloads are supported.' }
            $response = $client.GetAsync($Uri, $deadline.Token).GetAwaiter().GetResult()
            try {
                if ([int]$response.StatusCode -in 301,302,303,307,308) {
                    $Uri = Resolve-Redirect $Uri $response.Headers.Location
                    continue
                }
                [void]$response.EnsureSuccessStatusCode()
                [IO.File]::WriteAllBytes($Destination, $response.Content.ReadAsByteArrayAsync().GetAwaiter().GetResult())
                return
            } finally { $response.Dispose() }
        }
        throw 'Too many redirects.'
    } finally { $client.Dispose(); $deadline.Dispose() }
}

function Get-VerifiedZip([string] $Destination) {
    $script:FailureCode = 'checksum_required'
    $expected = $Sha256
    if ($expected -and $expected -notmatch '^[0-9a-f]{64}\z') { throw 'Invalid SHA-256.' }
    if ($Package -match '^https://') {
        if (-not $expected -or ([Uri]$Package).AbsolutePath -notmatch '\.zip$') {
            throw 'HTTPS ZIP requires an explicit trusted -Sha256.'
        }
        $script:FailureCode = 'download_failed'
        Save-HttpsArchive $Package $Destination
    } else {
        if ($Package -match '^[a-z][a-z0-9+.-]*://|^[\\/]{2}') {
            $script:FailureCode = 'https_required'
            throw 'Remote packages require HTTPS.'
        }
        $script:FailureCode = 'invalid_arguments'
        if ($Package -notmatch '\.zip\z') { throw 'Expected local ZIP or HTTPS URL.' }
        $source = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Package)
        Assert-PlainPath $source
        $script:FailureCode = 'package_missing'
        if (-not [IO.File]::Exists($source)) { throw 'Local ZIP not found.' }
        if (-not $expected) {
            $script:FailureCode = 'checksum_required'
            $sums = [IO.Path]::Combine([IO.Path]::GetDirectoryName($source), 'SHA256SUMS')
            Assert-PlainPath $sums
            $pattern = '^([a-fA-F0-9]{64}) [ *]' + [regex]::Escape([IO.Path]::GetFileName($source)) + '$'
            $entries = @([IO.File]::ReadAllLines($sums) -cmatch $pattern)
            if ($entries.Count -ne 1) { throw 'Expected exactly one SHA256SUMS record for this ZIP.' }
            $expected = $entries[0].Substring(0,64)
        }
        $script:FailureCode = 'invalid_archive'
        # Copy only bytes, never inherit or change the original file's read-only flag.
        $stream = [IO.File]::OpenRead($source)
        try {
            if ($stream.Length -gt 128MB) { throw 'ZIP exceeds 128 MiB.' }
            $copy = [IO.File]::Open($Destination,'CreateNew','Write','None')
            try { $stream.CopyTo($copy) } finally { $copy.Dispose() }
        } finally { $stream.Dispose() }
    }
    $script:FailureCode = 'checksum_mismatch'
    $actual = Get-Sha $Destination
    if ($actual -ne $expected) { throw 'Package SHA-256 mismatch.' }
    return $actual
}

function Expand-Toolbox([string] $Archive, [string] $Destination) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [IO.Compression.ZipFile]::OpenRead($Archive)
    try {
        if ($zip.Entries.Count -gt 4096) { throw 'Too many ZIP entries.' }
        $seen = @{}
        $total = 0L
        $buffer = [byte[]]::new(65536)
        foreach ($entry in $zip.Entries) {
            $name = $entry.FullName
            $type = ($entry.ExternalAttributes -shr 16) -band 0xf000
            if ($entry.Length -gt (512MB - $total) -or $name -cnotmatch '^dst-toolbox/' -or $seen.ContainsKey($name) -or
                $name -match '[\\:\x00-\x1f"<>|?*]|//|[. ](/|$)|/(CON|AUX|NUL|PRN|COM\d|LPT\d)([./]|$)' -or
                ($entry.ExternalAttributes -band 0x400) -or $type -notin 0,0x4000,0x8000) {
                throw 'Invalid or oversized ZIP entry.'
            }
            $seen[$name]=$true
            if ($name.EndsWith('/')) {
                if ($entry.Length -or $type -eq 0x8000) { throw 'Invalid ZIP directory.' }
                continue
            }
            if ($type -eq 0x4000) { throw 'Invalid ZIP file.' }
            $target = [IO.Path]::Combine($Destination, $name.Substring('dst-toolbox/'.Length))
            Assert-PlainPath $target
            [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($target))
            $source = $entry.Open()
            try {
                $output = [IO.File]::Open($target, 'CreateNew', 'Write', 'None')
                try {
                    $size = 0L
                    while (($count = $source.Read($buffer,0,$buffer.Length)) -gt 0) {
                        $size += $count
                        if ($size -gt $entry.Length) { throw 'ZIP member too large.' }
                        $output.Write($buffer,0,$count)
                    }
                    if ($size -ne $entry.Length) { throw 'ZIP member length mismatch.' }
                    $total += $size
                } finally { $output.Dispose() }
            } finally { $source.Dispose() }
        }
    } finally { $zip.Dispose() }
}

function Read-JsonFile($File) {
    return ([IO.File]::ReadAllText($File) | ConvertFrom-Json)
}

function Test-ToolboxTree($Dir, $Receipt) {
    Assert-PlainPath $Dir
    $manifest = [IO.Path]::Combine($Dir, 'manifest.json')
    Assert-PlainPath $manifest
    $digest = Get-Sha $manifest
    if ($Receipt -and ($Receipt.manifest -ne $digest -or $Receipt.sha256 -notmatch '^[0-9a-f]{64}$')) {
        throw 'Installed manifest differs from receipt.'
    }
    $m = Read-JsonFile $manifest
    if ($m.files -isnot [pscustomobject] -or $m.links -isnot [pscustomobject] -or
        $m.platform -cne 'windows-x64' -or $m.channel -cnotin 'local-preview','release' -or
        $m.cli_version -notmatch '^(?:0|[1-9][0-9]{0,7})(?:\.(?:0|[1-9][0-9]{0,7})){2}\z' -or $m.components -cne 'licenses/components.json' -or
        @($m.links.PSObject.Properties).Count -or ($Receipt -and $m.cli_version -cne $Receipt.version)) {
        throw 'Unexpected package platform, version or format.'
    }

    # Reconstruct the inventory from disk. Never use a manifest key as a deletion path.
    $names = @{}
    $dirs = @{}
    $executables = @('dst-toolbox.exe','backend/ktech.exe','backend/krane.exe',
                     'backend/klei-scml-stage.exe','backend/fullmoon-dst.exe')
    $queue = [Collections.Generic.Queue[string]]::new()
    $queue.Enqueue($Dir)
    while ($queue.Count) {
        $folder = $queue.Dequeue()
        foreach ($file in [IO.Directory]::EnumerateFileSystemEntries($folder)) {
            $attr = [IO.File]::GetAttributes($file)
            if ($attr -band [IO.FileAttributes]::ReparsePoint) { throw 'Linked entry in package.' }
            $key = $file.Substring($Dir.Length+1).Replace('\','/')
            if ($attr -band [IO.FileAttributes]::Directory) {
                $dirs[$key]=$true
                $queue.Enqueue($file)
            } elseif ($key -cne 'manifest.json') {
                # Mirror the Windows package inventory rules in bundle.py.
                if ($key -match '\.(msi|msm|cab|msu)\z' -or
                    ($key -match '\.exe\z' -and $key -cnotin $executables) -or
                    ($key -match '\.(dll|pyd)\z' -and $key -cnotmatch '^_internal/') -or
                    $key -match '(^|/)(vcruntime|msvcp|concrt|vc_?redist).*\.dll\z') {
                    throw "Unexpected Windows runtime payload: $key"
                }
                $names[$key]=Get-Sha $file
            }
        }
    }
    foreach ($key in ($executables + @('check-vc.ps1','licenses/components.json','_internal/python313.dll'))) {
        if (-not $names.ContainsKey($key)) { throw "Missing required file: $key" }
    }
    foreach ($item in $m.files.PSObject.Properties) {
        if (-not $names.ContainsKey($item.Name) -or $names[$item.Name] -cne $item.Value) {
            throw "File mismatch: $($item.Name)"
        }
        $names.Remove($item.Name)
        $path = $item.Name
        while ($path.Contains('/')) {
            $path = $path.Substring(0,$path.LastIndexOf('/'))
            $dirs.Remove($path)
        }
    }
    if ($names.Count -or $dirs.Count) { throw 'Unrecognized files or folders. Preserve them outside the managed installation first.' }
    $vc = (Read-JsonFile ([IO.Path]::Combine($Dir, $m.components))).runtime.external.MSVC
    if ($vc.architecture -ne 'x64' -or $vc.probe -cne 'check-vc.ps1' -or
        $vc.dlls -isnot [array] -or ($vc.dlls -join ',') -ine 'vcruntime140.dll,vcruntime140_1.dll' -or
        $vc.minimum -notmatch '^14\.\d+\.\d+\.\d+\z') { throw 'Expected external x64 VC runtime.' }
    return [pscustomobject]@{version=$m.cli_version; manifest=$digest}
}

function Invoke-CheckedProcess($File, $Arguments, $Work, [switch] $VcProbe) {
    $start = [Diagnostics.ProcessStartInfo]::new($File, $Arguments)
    $start.WorkingDirectory = $Work
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardInput = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $start.StandardOutputEncoding = [Text.Encoding]::UTF8
    $start.EnvironmentVariables.Clear()
    # Never alter the caller's process-scoped execution policy for the child shell.
    foreach ($key in 'SystemRoot','WINDIR','COMSPEC','PROCESSOR_ARCHITECTURE','NUMBER_OF_PROCESSORS','PSExecutionPolicyPreference') {
        $value = [Environment]::GetEnvironmentVariable($key)
        if ($null -ne $value) { $start.EnvironmentVariables[$key] = $value }
    }
    foreach ($key in 'HOME','TEMP','TMP','USERPROFILE','LOCALAPPDATA') { $start.EnvironmentVariables[$key]=$Work }
    $start.EnvironmentVariables['PATH'] = [Environment]::SystemDirectory
    $proc = [Diagnostics.Process]::Start($start)
    try {
        $proc.StandardInput.Close()
        $stdout = $proc.StandardOutput.ReadToEndAsync()
        $stderr = $proc.StandardError.ReadToEndAsync()
        $timer = [Diagnostics.Stopwatch]::StartNew()
        if (-not $proc.WaitForExit(180000)) {
            if ($PSVersionTable.PSVersion.Major -ge 7) { $proc.Kill($true) } else { $proc.Kill() }
            throw 'Preflight timeout.'
        }
        # A surviving child may still hold stdout or stderr open.
        $left = [Math]::Max(0, 180000 - [int]$timer.ElapsedMilliseconds)
        if (-not [Threading.Tasks.Task]::WaitAll([Threading.Tasks.Task[]]@($stdout,$stderr), $left)) {
            throw 'Preflight output timeout.'
        }
        if ($stderr.Result -or -not $stdout.Result) { throw "Preflight failed: $File" }
        if ($stdout.Result -notmatch '^[^\r\n]+\r?\n?\z') { throw 'Expected one JSON report.' }
        $report = $stdout.Result | ConvertFrom-Json
        if ($VcProbe -and $proc.ExitCode -eq 2 -and $report.passed -is [bool] -and -not $report.passed -and
            $report.code -cin 'vc_missing','vc_outdated','vc_architecture','vc_unreadable') {
            return $report
        }
        if ($proc.ExitCode -ne 0 -or $report.passed -isnot [bool] -or -not $report.passed -or $report.code -cne 'ok') {
            throw "Preflight failed: $($report.code)"
        }
        return $report
    } finally { $proc.Dispose() }
}

function Test-Probes($Dir, $Version, $Work) {
    [void][IO.Directory]::CreateDirectory($Work)
    $script:FailureCode = 'vc_probe_failed'
    $probe = [IO.Path]::Combine($Dir, 'check-vc.ps1')
    $shell = if ($PSVersionTable.PSVersion.Major -ge 6) { 'pwsh.exe' } else { 'powershell.exe' }
    $vc = Invoke-CheckedProcess ([IO.Path]::Combine($PSHOME,$shell)) ('-NoProfile -NonInteractive -File "'+$probe+'"') $Work -VcProbe
    if (-not $vc.passed) {
        $script:FailureCode = $vc.code
        if ($vc.code -in 'vc_missing','vc_outdated') {
            throw "Check x64 VC runtime: https://aka.ms/vc14/vc_redist.x64.exe"
        }
        throw "VC prerequisite check returned $($vc.code)."
    }
    $cli = [IO.Path]::Combine($Dir, 'dst-toolbox.exe')
    foreach ($name in 'capabilities','doctor','selftest') {
        $script:FailureCode = $name + '_failed'
        $result = Invoke-CheckedProcess $cli "--json $name" $Work
        if ($result.command -cne $name -or $result.report_version -ne 1 -or $result.cli_version -cne $Version) {
            throw "Unexpected $name report."
        }
        $data = $result.data
        switch ($name) {
            'capabilities' {
                foreach ($required in 'doctor','selftest','assets.audit','assets.anim.pack','assets.anim.unpack') {
                    if ($data.actions -cnotcontains $required) { throw "Missing action: $required" }
                }
            }
            'doctor' {
                if ($data.available -isnot [bool] -or -not $data.available -or $data.system -cne 'Windows' -or $data.machine -ine 'AMD64') {
                    throw 'Doctor did not confirm Windows x64.'
                }
            }
            'selftest' {
                if ($data.platform -cne 'Windows' -or $data.machine -ine 'AMD64') { throw 'Unexpected selftest platform.' }
                foreach ($check in 'texture','dxt5','lua','local_atlas','local-demo-roundtrip','local-rig-roundtrip','replace','render') {
                    if ($data.checks -cnotcontains $check) { throw "Missing selftest check: $check" }
                }
            }
        }
    }
}

# Preserve unrelated raw entries, expansion tokens and the user's registry value type.
function Get-UserPath {
    $key = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Environment')
    if ($null -eq $key) { return $null }
    try { return $key.GetValue('Path', $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames) }
    finally { $key.Dispose() }
}

function Set-UserPath($Before, $After) {
    $key = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey('Environment')
    try {
        if (-not [object]::Equals((Get-UserPath), $Before)) { throw 'User PATH changed during installation.' }
        if ($null -eq $After) { $key.DeleteValue('Path'); return }
        $kind = if ($null -eq $Before) { [Microsoft.Win32.RegistryValueKind]::ExpandString } else { $key.GetValueKind('Path') }
        $key.SetValue('Path',$After,$kind)
    } finally { $key.Dispose() }
}

function Send-PathChanged {
    if (-not ('DstInstall.Notify' -as [type])) {
        Add-Type -Namespace DstInstall -Name Notify -MemberDefinition @'
[System.Runtime.InteropServices.DllImport("user32.dll", CharSet=System.Runtime.InteropServices.CharSet.Unicode)]
public static extern IntPtr SendMessageTimeout(IntPtr hwnd, uint msg, UIntPtr wParam, string lParam,
    uint flags, uint timeout, out UIntPtr result);
'@
    }
    # WM_SETTINGCHANGE: tell the desktop to refresh its environment.
    $result = [UIntPtr]::Zero
    $sent = [DstInstall.Notify]::SendMessageTimeout([IntPtr]65535,26,[UIntPtr]::Zero,'Environment',2,2000,[ref]$result)
    if ($sent -eq [IntPtr]::Zero) { throw 'Environment notification failed.' }
}

function Find-PathEntry($Entries, $Current) {
    for ($i=0; $i -lt $Entries.Count; $i++) {
        $path = [Environment]::ExpandEnvironmentVariables($Entries[$i].Trim().Trim('"')).TrimEnd([char[]]'\/')
        if ($path -ieq $Current) { return $i }
    }
    return -1
}

# Installation can deduplicate expanded PATH entries. Removal must leave user
# aliases untouched and prefer the literal string added during installation.
function Find-OwnedEntry($Entries, $Current) {
    $match = -1
    for ($i=0; $i -lt $Entries.Count; $i++) {
        if ($Entries[$i] -ceq $Current) { return $i }
        if ($Entries[$i] -ieq $Current) { $match = $i }
    }
    return $match
}

function Remove-Stage($Directory) {
    # Never clean an earlier run, follow links or clear read-only flags.
    Assert-PlainPath $Directory
    $queue = [Collections.Generic.Queue[string]]::new()
    $queue.Enqueue($Directory)
    while ($queue.Count) {
        $folder = $queue.Dequeue()
        foreach ($path in [IO.Directory]::EnumerateFileSystemEntries($folder)) {
            if ($folder -eq $Directory -and [IO.Path]::GetFileName($path) -notin
                'smoke','new','package.zip','old-current','old-backup','old-state','new-state') {
                throw 'Unrecognized staging entry.'
            }
            $attr = [IO.File]::GetAttributes($path)
            if ($attr -band [IO.FileAttributes]::ReparsePoint) { throw 'Linked staging entry.' }
            if ($attr -band [IO.FileAttributes]::Directory) { $queue.Enqueue($path) }
        }
    }
    [IO.Directory]::Delete($Directory,$true)
}

function Move-Tracked($From, $To, $Undo) {
    if ([IO.File]::Exists($From)) { [IO.File]::Move($From, $To) }
    else { [IO.Directory]::Move($From, $To) }
    if ($null -ne $Undo) { $Undo.Push(@($To,$From)) }
}

function Test-InstallLockContention([int] $HResult, [switch] $Creating) {
    if ([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT) {
        return ($HResult -band 0xffff) -in 32, 33, 80, 183
    }
    # PowerShell on Unix reports errno directly. EEXIST only applies to
    # CreateNew; EWOULDBLOCK is 35 on macOS and 11 on Linux.
    if ($Creating -and $HResult -eq 17) { return $true }
    return ($IsMacOS -and $HResult -eq 35) -or ($IsLinux -and $HResult -eq 11)
}

function Open-InstallLock($Path, [ref]$Legacy) {
    Assert-PlainPath $Path
    # Uninstall may dispose of a legacy zero-byte lock only by the same
    # exclusive handle used for validation. Never delete a path after closing.
    if ($Action -eq 'uninstall' -and [Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT -and
        [IO.File]::Exists($Path)) {
        try {
            if (-not ('DstInstall.LegacyLock' -as [type])) {
                Add-Type -Namespace DstInstall -Name LegacyLock -MemberDefinition @'
[System.Runtime.InteropServices.DllImport("kernel32.dll", CharSet=System.Runtime.InteropServices.CharSet.Unicode)]
private static extern Microsoft.Win32.SafeHandles.SafeFileHandle CreateFile(string name, uint access, uint share,
    IntPtr security, uint mode, uint flags, IntPtr template);
[System.Runtime.InteropServices.DllImport("kernel32.dll")]
private static extern bool SetFileInformationByHandle(Microsoft.Win32.SafeHandles.SafeFileHandle file,
    int infoClass, ref byte deleteFile, uint size);
public static Microsoft.Win32.SafeHandles.SafeFileHandle Open(string path) {
    // GENERIC_READ | DELETE, share none, OPEN_EXISTING, OPEN_REPARSE_POINT.
    return CreateFile(path, 0x80010000u, 0, IntPtr.Zero, 3, 0x00200000u, IntPtr.Zero);
}
public static bool MarkDelete(Microsoft.Win32.SafeHandles.SafeFileHandle file) {
    byte flag = 1;
    return SetFileInformationByHandle(file, 4, ref flag, 1); // FileDispositionInfo
}
'@
            }
            $handle = [DstInstall.LegacyLock]::Open($Path)
            if (-not $handle.IsInvalid) {
                try { $stream = [IO.FileStream]::new($handle,[IO.FileAccess]::Read) }
                catch { $handle.Dispose(); throw }
                $Legacy.Value = 'native'
                return $stream
            }
            $handle.Dispose()
        } catch { } # If native access is unavailable, leave the legacy file alone.
    }
    try {
        $share = if ($Action -eq 'status') { [IO.FileShare]::Read } else { [IO.FileShare]::None }
        $stream = [IO.File]::Open($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, $share)
        $Legacy.Value = 'retain'
        return $stream
    } catch [IO.FileNotFoundException] {
        # Includes the previous owner's DeleteOnClose between lookup and open.
        if ($Action -ne 'status') {
            try {
                return [IO.FileStream]::new($Path, [IO.FileMode]::CreateNew, [IO.FileAccess]::ReadWrite,
                                              [IO.FileShare]::None, 4096, [IO.FileOptions]::DeleteOnClose)
            } catch [IO.IOException] {
                # CreateNew can lose the race to another installer.
                if (Test-InstallLockContention $_.Exception.HResult -Creating) {
                    $script:FailureCode = 'install_busy'
                }
                throw
            }
        }
    } catch [IO.IOException] {
        # Only real sharing/lock contention is install_busy; binding and other
        # setup failures keep the generic lock_failed classification.
        if (Test-InstallLockContention $_.Exception.HResult) {
            $script:FailureCode = 'install_busy'
        }
        throw
    }
}

function Invoke-DstInstall {
    Set-StrictMode -Version Latest
    $ErrorActionPreference = 'Stop'
    $script:FailureCode = 'invalid_arguments'
    $script:Recovery = $null
    $script:Cleanup = $null
    Assert-Arguments
    $base = Get-InstallRoot
    $current = [IO.Path]::Combine($base,'current')
    $previous = [IO.Path]::Combine($base,'previous')
    $state = [IO.Path]::Combine($base,'install.json')
    $report = [ordered]@{passed=$true; code='ok'; action=$Action; root=$base; changed=$false}
    if (-not [IO.Directory]::Exists($base)) {
        if ($Action -eq 'uninstall') { return $report }
        $script:FailureCode = 'not_installed'
        if ($Action -ne 'install') { throw 'No managed installation.' }
        $script:FailureCode = 'root_unavailable'
        [void][IO.Directory]::CreateDirectory($base)
    }
    $lock = [IO.Path]::Combine($base,'.install.lock')
    $work = [IO.Path]::Combine($base,'.stage-'+[guid]::NewGuid().ToString('N'))
    $undo = [Collections.Stack]::new()
    $script:FailureCode = 'lock_failed'
    $legacy = $null
    $uninstalled = $false
    $created = $false
    $published = $false
    $pending = [IO.Path]::Combine($work,'pending.json')
    $pathWritten = $false
    $guard = Open-InstallLock $lock ([ref]$legacy)
    try {
        $script:FailureCode = 'unmanaged_root'
        if ($legacy) { Assert-PlainPath $lock }
        if ($guard -and $guard.Length) { throw 'Unrecognized lock file.' }
        $installed = [IO.File]::Exists($state)
        $unmanaged = $false
        foreach ($path in [IO.Directory]::EnumerateFileSystemEntries($base)) {
            if ($path -eq $lock) { continue }
            if ([IO.Path]::GetFileName($path) -cmatch '^\.stage-[0-9a-f]{32}$' -and [IO.Directory]::Exists($path)) {
                Assert-PlainPath $path
                if ([IO.File]::Exists("$path/pending.json")) {
                    $script:FailureCode = 'recovery_required'
                    $script:Recovery = $path
                    throw "Interrupted switch. Inspect the installation and recovery directory: $path"
                }
                continue
            }
            $unmanaged = $true
        }
        if ($unmanaged -and -not $installed) { throw 'Refusing nonempty unmanaged root.' }
        foreach ($file in $current,$previous,$state) { Assert-PlainPath $file }
        $old = $null
        $backup = $null
        $pathAdded = $false
        $pathWasEmpty = $false
        $pathHadSeparator = $false
        if ($installed) {
            $receiptDigest = Get-Sha $state
            $record = Read-JsonFile $state
            if ($record.owner -cne 'dst-toolbox/windows-x64/v1' -or $record.root -ine $base -or
                $record.pathAdded -isnot [bool] -or -not $record.current) { throw 'Invalid installation receipt.' }
            $script:FailureCode = 'modified_install'
            $old = $record.current
            $backup = $record.previous
            $pathAdded = $record.pathAdded
            $pathWasEmpty = $record.PSObject.Properties['pathWasEmpty'] -and $record.pathWasEmpty
            $pathHadSeparator = $record.PSObject.Properties['pathHadSeparator'] -and $record.pathHadSeparator
            $null = Test-ToolboxTree $current $old
            if ($backup) { $null = Test-ToolboxTree $previous $backup }
            elseif (Test-Path -LiteralPath $previous) { throw 'Unmanaged previous directory.' }
            $report.version = $old.version
            $report.sha256 = $old.sha256
            $report.previous = if ($backup) { $backup.version }
        } else {
            if ($Action -eq 'uninstall') { $uninstalled = $true; return $report }
            $script:FailureCode = 'not_installed'
            if ($Action -ne 'install') { throw 'No managed installation.' }
        }
        if ($Action -eq 'status') { return $report }
        $script:FailureCode = 'root_unavailable'
        [void][IO.Directory]::CreateDirectory($work)
        $created = $true
        $incoming = [IO.Path]::Combine($work,'new')
        if ($Action -eq 'rollback') {
            $script:FailureCode = 'no_previous'
            if (-not $backup) { throw 'No previous version.' }
            $next = $backup
            $incoming = $previous
        } elseif ($Action -ne 'uninstall') {
            $zip = [IO.Path]::Combine($work,'package.zip')
            $sha = Get-VerifiedZip $zip
            if ($old -and $old.sha256 -eq $sha) { return $report }
            $script:FailureCode = 'use_update'
            if ($old -and $Action -ne 'update') { throw 'Already installed. Use -Action update for a different ZIP.' }
            $script:FailureCode = 'invalid_archive'
            Expand-Toolbox $zip $incoming
            $checked = Test-ToolboxTree $incoming $null
            $script:FailureCode = 'downgrade'
            if ($old -and [version]$checked.version -lt [version]$old.version) { throw 'Downgrade refused. Use rollback.' }
            $next = [ordered]@{version=$checked.version; sha256=$sha; manifest=$checked.manifest}
        }
        if ($Action -ne 'uninstall') {
            Test-Probes $incoming $next.version ([IO.Path]::Combine($work,'smoke'))
            $script:FailureCode = if ($Action -eq 'rollback') { 'modified_install' } else { 'invalid_archive' }
            $null = Test-ToolboxTree $incoming $next
        }

        $script:FailureCode = 'activation_failed'
        $changePath = $false
        if ($NoPath) {
            if ($Action -eq 'uninstall' -and $pathAdded) {
                $script:FailureCode = 'path_registered'
                throw 'Omit -NoPath to remove managed PATH entry.'
            }
        } elseif (-not $old -or $Action -eq 'uninstall') {
            # An update or rollback must preserve the initial opt-out from PATH.
            $before = Get-UserPath
            $entries = "$before".Split(';')
            if ($Action -eq 'uninstall') {
                $index = Find-OwnedEntry $entries ([IO.Path]::Combine($record.root, 'current'))
                if ($pathAdded -and $index -ge 0) {
                    $items = [Collections.Generic.List[string]]::new()
                    $items.AddRange($entries)
                    $items.RemoveAt($index)
                    $after = if ($items.Count -or $pathWasEmpty) { $items -join ';' }
                    if ($pathHadSeparator -and $index -gt 0 -and $index -eq $items.Count) { $after += ';' }
                    $changePath = $true
                }
            } elseif ((Find-PathEntry $entries $current) -lt 0) {
                $pathWasEmpty = $null -ne $before -and $before.Length -eq 0
                $pathHadSeparator = $before -and $before.EndsWith(';')
                $after = if ($before -and -not $pathHadSeparator) { "$before;$current" } else { "$before$current" }
                $pathAdded = $true
                $changePath = $true
            }
        }

        # All moves stay on one volume. Leave a recovery directory if rollback itself fails.
        $journal = @{action=$Action; root=$base; pathChange=$changePath}
        [IO.File]::WriteAllText($pending, ($journal | ConvertTo-Json -Compress))
        if ($backup) { Move-Tracked $previous "$work/old-backup" $undo }
        if ($Action -eq 'uninstall') {
            Move-Tracked $current "$work/old-current" $undo
            Move-Tracked $state "$work/old-state" $undo
            $report = [ordered]@{passed=$true; code='ok'; action=$Action; root=$base; changed=$false}
        } else {
            if ($Action -eq 'rollback') { $incoming = "$work/old-backup" }
            if ($old) { Move-Tracked $current $previous $undo }
            Move-Tracked $incoming $current $undo
            $published = $Action -ne 'rollback'
            $newState = [ordered]@{owner='dst-toolbox/windows-x64/v1'; root=$base; current=$next; previous=$old
                                  pathAdded=$pathAdded; pathWasEmpty=$pathWasEmpty; pathHadSeparator=$pathHadSeparator}
            [IO.File]::WriteAllText("$work/new-state", ($newState | ConvertTo-Json -Depth 5 -Compress))
            if ($old) { Move-Tracked $state "$work/old-state" $undo }
            Move-Tracked "$work/new-state" $state $undo
            $report.version = $next.version
            $report.sha256 = $next.sha256
            $report.previous = if ($old) { $old.version }
        }
        # A probe or download may have run for minutes. Recheck the actual
        # moved trees and the original receipt before discarding any of them.
        if ($old) {
            $script:FailureCode = 'modified_install'
            Assert-PlainPath "$work/old-state"
            if ((Get-Sha "$work/old-state") -cne $receiptDigest) { throw 'Installation receipt changed.' }
            $oldSlot = if ($Action -eq 'uninstall') { "$work/old-current" } else { $previous }
            $null = Test-ToolboxTree $oldSlot $old
            if ($backup) {
                $backupSlot = if ($Action -eq 'rollback') { $current } else { "$work/old-backup" }
                $null = Test-ToolboxTree $backupSlot $backup
            }
        }
        $script:FailureCode = 'activation_failed'
        if ($changePath) { Set-UserPath $before $after; $pathWritten = $true }
        [IO.File]::Delete($pending)
        $report.changed = $true
        $uninstalled = $Action -eq 'uninstall'
        $undo.Clear()
        if ($changePath) {
            try { Send-PathChanged }
            catch { $report.warnings = @('path_notification_failed') }
        }
        return $report
    } catch {
        $failure = $_
        try {
            if ($pathWritten) { Set-UserPath $after $before }
            while ($undo.Count) {
                $move = $undo.Peek()
                Move-Tracked $move[0] $move[1] $null
                [void]$undo.Pop()
            }
            if ($created -and [IO.File]::Exists($pending)) { [IO.File]::Delete($pending) }
        } catch {
            $script:FailureCode = 'restore_failed'
            $script:Recovery = $work
            throw "$($failure.Exception.Message) Restore failed: $($_.Exception.Message) Recovery directory: $work"
        }
        # A user may have saved a file in current before activation failed.
        if ($published) {
            try { $null = Test-ToolboxTree $incoming $next }
            catch { $script:Recovery = $work }
        }
        throw $failure
    } finally {
        try {
            if ($created -and -not $script:Recovery -and -not $undo.Count) {
                for ($attempt = 1; $attempt -le 3; $attempt++) {
                    try { Remove-Stage $work; break }
                    catch {
                        if ($attempt -lt 3) { Start-Sleep -Milliseconds 100; continue }
                        $report['warnings'] += @('cleanup_pending')
                        $report.cleanup = $work
                        $script:Cleanup = $work
                    }
                }
            }
            if ($legacy -and $uninstalled) {
                # FileDispositionInfo applies to the open object, never a replacement.
                try {
                    $removed = $legacy -eq 'native' -and $guard.Length -eq 0 -and
                        [DstInstall.LegacyLock]::MarkDelete($guard.SafeFileHandle)
                } catch { $removed = $false }
                if (-not $removed) { $report['warnings'] += @('lock_retained') }
            }
        } finally {
            if ($guard) { $guard.Dispose() }
        }
    }
}

if ($MyInvocation.InvocationName -ne '.') {
    try {
        if (-not $Root -and $env:LOCALAPPDATA) { $Root = [IO.Path]::Combine($env:LOCALAPPDATA, 'dst-toolbox') }
        Assert-Arguments
        if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT -or -not [Environment]::Is64BitProcess) {
            $script:FailureCode = 'unsupported_platform'
            throw 'Use 64-bit Windows PowerShell on Windows x64.'
        }
        $result = Invoke-DstInstall
        ConvertTo-AsciiJson $result
        exit 0
    } catch {
        ConvertTo-AsciiJson (Get-InstallFailure $_.Exception.Message)
        exit 2
    }
}
