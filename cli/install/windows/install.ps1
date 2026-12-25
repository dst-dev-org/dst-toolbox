# DST Toolbox Windows x64 installer. Run with Windows PowerShell 5.1 or PowerShell 7.
[CmdletBinding()]
param(
    [ValidateSet('install','update','rollback','uninstall','status')]
    [string] $Action = 'install',
    [string] $Package,
    [string] $Sha256,
    [string] $Root,
    [switch] $NoPath
)

$script:FailureCode = 'invalid_arguments'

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

function Save-HttpsArchive([Uri] $Uri, [string] $Destination) {
    Add-Type -AssemblyName System.Net.Http
    $handler = [Net.Http.HttpClientHandler]::new()
    $handler.AllowAutoRedirect = $false
    $client = [Net.Http.HttpClient]::new($handler)
    try {
        $client.MaxResponseContentBufferSize = 128MB
        for ($n=0; $n -le 5; $n++) {
            if ($Uri.Scheme -ne 'https' -or $Uri.UserInfo) { throw 'Only HTTPS downloads are supported.' }
            $response = $client.GetAsync($Uri).GetAwaiter().GetResult()
            try {
                if ([int]$response.StatusCode -in 301,302,303,307,308) {
                    $Uri = [Uri]::new($Uri, $response.Headers.Location)
                    continue
                }
                [void]$response.EnsureSuccessStatusCode()
                [IO.File]::WriteAllBytes($Destination, $response.Content.ReadAsByteArrayAsync().GetAwaiter().GetResult())
                return
            } finally { $response.Dispose() }
        }
        throw 'Too many redirects.'
    } finally { $client.Dispose() }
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
        if ($Package -notmatch '\.zip$' -or $Package -match '^[a-z]+://|^[\\/]{2}') { throw 'Expected local ZIP or HTTPS URL.' }
        $source = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Package)
        Assert-PlainPath $source
        if (-not $expected) {
            $sums = [IO.Path]::Combine([IO.Path]::GetDirectoryName($source), 'SHA256SUMS')
            Assert-PlainPath $sums
            $pattern = '^([a-fA-F0-9]{64}) [ *]' + [regex]::Escape([IO.Path]::GetFileName($source)) + '$'
            $entries = @([IO.File]::ReadAllLines($sums) -cmatch $pattern)
            if ($entries.Count -ne 1) { throw 'Expected exactly one SHA256SUMS record for this ZIP.' }
            $expected = $entries[0].Substring(0,64)
        }
        [IO.File]::Copy($source, $Destination)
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
        foreach ($entry in $zip.Entries) {
            $name = $entry.FullName
            $total += $entry.Length
            $type = ($entry.ExternalAttributes -shr 16) -band 0xf000
            if ($total -gt 512MB -or $name -cnotmatch '^dst-toolbox/' -or $seen.ContainsKey($name) -or
                $name -match '[\\:\x00-\x1f"<>|?*]|//|[. ](/|$)|/(CON|AUX|NUL|PRN|COM\d|LPT\d)([./]|$)' -or
                ($entry.ExternalAttributes -band 0x400) -or $type -notin 0,0x4000,0x8000) {
                throw 'Invalid or oversized ZIP entry.'
            }
            $seen[$name]=$true
            if ($name.EndsWith('/')) { continue }
            $target = [IO.Path]::Combine($Destination, $name.Substring('dst-toolbox/'.Length))
            [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($target))
            [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $target, $false)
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
    if ($m.platform -cne 'windows-x64' -or $m.channel -notin 'local-preview','release' -or
        $m.cli_version -notmatch '^(?:0|[1-9][0-9]{0,7})(?:\.(?:0|[1-9][0-9]{0,7})){2}\z' -or $m.components -cne 'licenses/components.json' -or
        @($m.links.PSObject.Properties).Count -or ($Receipt -and $m.cli_version -cne $Receipt.version)) {
        throw 'Unexpected package platform, version or format.'
    }

    # Reconstruct the inventory from disk. Never use a manifest key as a deletion path.
    $names = @{}
    $dirs = @{}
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
                if ($key -match '(^|/)(vcruntime|msvcp|vc_?redist).*\.(dll|exe|msi)$') { throw 'Unexpected bundled VC component.' }
                $names[$key]=Get-Sha $file
            }
        }
    }
    foreach ($key in @('dst-toolbox.exe','check-vc.ps1','licenses/components.json','backend/ktech.exe',
                       'backend/krane.exe','backend/klei-scml-stage.exe','backend/fullmoon-dst.exe')) {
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
    if ($vc.architecture -ne 'x64' -or $vc.probe -cne 'check-vc.ps1') { throw 'Expected external x64 VC runtime.' }
    return [pscustomobject]@{version=$m.cli_version; manifest=$digest}
}

function Invoke-CheckedProcess($File, $Arguments, $Work, [switch] $VcProbe) {
    $start = [Diagnostics.ProcessStartInfo]::new($File, $Arguments)
    $start.WorkingDirectory = $Work
    $start.UseShellExecute = $false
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
        $stdout = $proc.StandardOutput.ReadToEndAsync()
        $stderr = $proc.StandardError.ReadToEndAsync()
        if (-not $proc.WaitForExit(180000)) { $proc.Kill(); throw 'Preflight timeout.' }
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
    try { return $key.GetValue('Path', $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames) }
    finally { $key.Dispose() }
}

function Set-UserPath($Before, $After) {
    $key = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Environment', $true)
    try {
        if ((Get-UserPath) -cne $Before) { throw 'User PATH changed during installation.' }
        if ($null -eq $After) { $key.DeleteValue('Path'); return }
        $kind = if ($null -eq $Before) { [Microsoft.Win32.RegistryValueKind]::ExpandString } else { $key.GetValueKind('Path') }
        $key.SetValue('Path',$After,$kind)
    } finally { $key.Dispose() }
}

function Move-Tracked($From, $To, $Undo) {
    if ([IO.File]::Exists($From)) { [IO.File]::Move($From, $To) }
    else { [IO.Directory]::Move($From, $To) }
    if ($null -ne $Undo) { $Undo.Push(@($To,$From)) }
}

function Invoke-DstInstall {
    Set-StrictMode -Version Latest
    $ErrorActionPreference = 'Stop'
    $script:FailureCode = 'invalid_arguments'
    $base = Get-InstallRoot
    $current = [IO.Path]::Combine($base,'current')
    $previous = [IO.Path]::Combine($base,'previous')
    $state = [IO.Path]::Combine($base,'install.json')
    $report = [ordered]@{passed=$true; code='ok'; action=$Action; root=$base; changed=$false}
    if ($Action -in 'install','update') {
        if (-not $Package) { throw 'Specify -Package with an explicit ZIP.' }
    } elseif ($Package -or $Sha256) { throw 'This action does not accept a ZIP or checksum.' }
    if (-not [IO.Directory]::Exists($base)) {
        if ($Action -eq 'uninstall') { return $report }
        $script:FailureCode = 'not_installed'
        if ($Action -ne 'install') { throw 'No managed installation.' }
        [void][IO.Directory]::CreateDirectory($base)
    }
    $lock = [IO.Path]::Combine($base,'.install.lock')
    $work = [IO.Path]::Combine($base,'.stage-'+[guid]::NewGuid().ToString('N'))
    $undo = [Collections.Stack]::new()
    $script:FailureCode = 'install_busy'
    $guard = $null
    if ($Action -eq 'status') {
        if (Test-Path -LiteralPath $lock) { throw 'Another install is in progress.' }
    } else {
        $guard = [IO.File]::Open($lock, 'CreateNew', 'Write', 'None')
    }
    try {
        $script:FailureCode = 'unmanaged_root'
        foreach ($file in $current,$previous,$state) { Assert-PlainPath $file }
        $old = $null
        $backup = $null
        $pathAdded = $false
        if ([IO.File]::Exists($state)) {
            $receiptDigest = Get-Sha $state
            $record = Read-JsonFile $state
            if ($record.owner -cne 'dst-toolbox/windows-x64/v1' -or $record.root -ine $base -or
                $record.pathAdded -isnot [bool] -or -not $record.current) { throw 'Invalid installation receipt.' }
            $script:FailureCode = 'modified_install'
            $old = $record.current
            $backup = $record.previous
            $pathAdded = $record.pathAdded
            $null = Test-ToolboxTree $current $old
            if ($backup) { $null = Test-ToolboxTree $previous $backup }
            elseif (Test-Path -LiteralPath $previous) { throw 'Unmanaged previous directory.' }
            $report.version = $old.version
            $report.sha256 = $old.sha256
            $report.previous = if ($backup) { $backup.version }
        } else {
            if (@([IO.Directory]::GetFileSystemEntries($base) | Where-Object { $_ -ne $lock }).Count) {
                throw 'Refusing nonempty unmanaged root.'
            }
            if ($Action -eq 'uninstall') { return $report }
            $script:FailureCode = 'not_installed'
            if ($Action -ne 'install') { throw 'No managed installation.' }
        }
        if ($Action -eq 'status') { return $report }
        [void][IO.Directory]::CreateDirectory($work)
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
            $entries = if ($null -ne $before) { $before.Split(';') }
            if ($Action -eq 'uninstall') {
                if ($pathAdded -and $entries -ccontains $current) {
                    $items = [Collections.Generic.List[string]]::new()
                    $items.AddRange([string[]]@($entries))
                    $items.RemoveAt($items.IndexOf($current))
                    $after = if ($items.Count) { $items -join ';' }
                    $changePath = $true
                }
            } elseif (-not (@($entries | Where-Object { [Environment]::ExpandEnvironmentVariables([string]$_).TrimEnd('\') -ieq $current }).Count)) {
                $after = if ($before) { $before+';'+$current } else { $current }
                $pathAdded = $true
                $changePath = $true
            }
        }

        # All moves stay on one volume. Leave a recovery directory if rollback itself fails.
        if ($backup) { Move-Tracked $previous "$work/old-backup" $undo }
        if ($Action -eq 'uninstall') {
            Move-Tracked $current "$work/old-current" $undo
            Move-Tracked $state "$work/old-state" $undo
            $report = [ordered]@{passed=$true; code='ok'; action=$Action; root=$base; changed=$false}
        } else {
            if ($Action -eq 'rollback') { $incoming = "$work/old-backup" }
            if ($old) { Move-Tracked $current $previous $undo }
            Move-Tracked $incoming $current $undo
            $newState = [ordered]@{owner='dst-toolbox/windows-x64/v1'; root=$base; current=$next; previous=$old; pathAdded=$pathAdded}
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
        if ($changePath) { Set-UserPath $before $after }
        $report.changed = $true
        $undo.Clear()
        return $report
    } catch {
        $failure = $_
        while ($undo.Count) {
            $move = $undo.Peek()
            Move-Tracked $move[0] $move[1] $null
            [void]$undo.Pop()
        }
        throw $failure
    } finally {
        try {
            if (-not $undo.Count -and [IO.Directory]::Exists($work)) { [IO.Directory]::Delete($work,$true) }
        } finally {
            if ($guard) {
                $guard.Dispose()
                [IO.File]::Delete($lock)
            }
        }
    }
}

if ($MyInvocation.InvocationName -ne '.') {
    try {
        if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT -or -not [Environment]::Is64BitProcess) {
            $script:FailureCode = 'unsupported_platform'
            throw 'Use 64-bit Windows PowerShell on Windows x64.'
        }
        Invoke-DstInstall | ConvertTo-Json -Depth 6 -Compress
        exit 0
    } catch {
        [ordered]@{passed=$false; code=$script:FailureCode; action=$Action; root=$Root; error=$_.Exception.Message} | ConvertTo-Json -Compress
        exit 2
    }
}
