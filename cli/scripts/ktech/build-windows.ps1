#requires -Version 7.0
<#
Build ktech.exe and krane.exe from the pinned sources with MinGW-w64 static libraries.
Run in a new, absolute build directory without whitespace or commas. The directory is
normally created by scripts/package/build-windows.ps1 with an isolated env/Scripts/python.exe.
No system-wide installs are performed.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Run,
    [string]$MingwRoot = $env:MINGW_ROOT,
    [string]$GitBash = $env:GIT_BASH,
    [string]$Cmake = $env:CMAKE,
    [string]$Ninja = $env:NINJA,
    [string]$Python = $env:DST_PYTHON,
    [int]$Jobs = 8
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false

if (-not [Environment]::Is64BitOperatingSystem) { throw 'Windows x64 is required.' }
if ($env:PROCESSOR_ARCHITECTURE -ne 'AMD64' -and $env:PROCESSOR_ARCHITEW6432 -ne 'AMD64') { throw 'The build requires x64 Windows.' }
if (-not [IO.Path]::IsPathFullyQualified($Run)) { throw 'Supply an absolute build directory.' }
$Run = [IO.Path]::GetFullPath($Run)
if ($Run -match '[\s,]') { throw 'Use a build path without whitespace or commas.' }
if (-not (Test-Path -LiteralPath $Run -PathType Container)) { New-Item -ItemType Directory -Path $Run | Out-Null }
foreach ($name in 'ktools', 'libpng', 'ImageMagick', 'zlib') {
    if (Test-Path -LiteralPath (Join-Path $Run "src\$name")) { throw 'Use a fresh build directory: native sources already exist.' }
}
foreach ($part in 'src', 'tools', 'logs', 'tmp', 'backend', 'bin') {
    New-Item -ItemType Directory -Force -Path (Join-Path $Run $part) | Out-Null
}
$logs = Join-Path $Run 'logs'
$srcRoot = Join-Path $Run 'src'
$tools = Join-Path $Run 'tools'
if (-not $Python) { $Python = Join-Path $Run 'env\Scripts\python.exe' }
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { throw 'Python 3.13 environment not found; pass -Python or create $Run/env first.' }
$Python = (Resolve-Path -LiteralPath $Python).Path
$env:DST_PYTHON = $Python
try {
    if (-not $MingwRoot) {
        $gcc = Get-Command gcc.exe -ErrorAction SilentlyContinue
        if ($gcc) { $MingwRoot = Split-Path (Split-Path $gcc.Source -Parent) -Parent }
    }
    if (-not $MingwRoot -or -not (Test-Path -LiteralPath (Join-Path $MingwRoot 'bin\gcc.exe'))) { throw 'Set MINGW_ROOT to a WinLibs MinGW-w64 x64 UCRT toolchain.' }
    $MingwRoot = (Resolve-Path -LiteralPath $MingwRoot).Path
    $mingwBin = Join-Path $MingwRoot 'bin'
    foreach ($tool in 'gcc.exe', 'g++.exe', 'ar.exe', 'ranlib.exe', 'mingw32-make.exe', 'objdump.exe', 'pkgconf.exe') {
        if (-not (Test-Path -LiteralPath (Join-Path $mingwBin $tool))) { throw "Missing MinGW tool: $tool" }
    }
    if (-not $GitBash) {
        $x86ProgramFiles = [Environment]::GetEnvironmentVariable('ProgramFiles(x86)')
        $candidates = @((Join-Path $env:ProgramFiles 'Git\bin\bash.exe'))
        if ($x86ProgramFiles) { $candidates += Join-Path $x86ProgramFiles 'Git\bin\bash.exe' }
        foreach ($candidate in $candidates) { if (Test-Path -LiteralPath $candidate) { $GitBash = $candidate; break } }
    }
    if (-not $GitBash -or -not (Test-Path -LiteralPath $GitBash -PathType Leaf)) { throw 'Set GIT_BASH to Git for Windows bash.exe.' }
    $GitBash = (Resolve-Path -LiteralPath $GitBash).Path
    if (-not $Cmake) { $command = Get-Command cmake.exe -ErrorAction SilentlyContinue; if ($command) { $Cmake = $command.Source } }
    if (-not $Ninja) { $command = Get-Command ninja.exe -ErrorAction SilentlyContinue; if ($command) { $Ninja = $command.Source } }
    if (-not $Cmake -or -not (Test-Path -LiteralPath $Cmake -PathType Leaf)) { throw 'CMake was not found; pass -Cmake or put it on PATH.' }
    if (-not $Ninja -or -not (Test-Path -LiteralPath $Ninja -PathType Leaf)) { throw 'Ninja was not found; pass -Ninja or put it on PATH.' }
    $Cmake = (Resolve-Path -LiteralPath $Cmake).Path
    $Ninja = (Resolve-Path -LiteralPath $Ninja).Path

    $env:TEMP = Join-Path $Run 'tmp'
    $env:TMP = $env:TEMP
    $env:TMPDIR = $env:TEMP
    $gitRoot = Split-Path (Split-Path $GitBash -Parent) -Parent
    $gitUsrBin = Join-Path $gitRoot 'usr\bin'
    if (-not (Test-Path -LiteralPath (Join-Path $gitUsrBin 'sh.exe'))) { $gitUsrBin = Split-Path $GitBash -Parent }
    $env:PATH = "$Run\bin;$mingwBin;$Run\env\Scripts;$gitUsrBin;$env:PATH"
    $make = Join-Path $mingwBin 'mingw32-make.exe'
    $objdump = Join-Path $mingwBin 'objdump.exe'
    $ar = Join-Path $mingwBin 'ar.exe'
    $ranlib = Join-Path $mingwBin 'ranlib.exe'
    $gitShell = Join-Path $gitUsrBin 'sh.exe'
    if (-not (Test-Path -LiteralPath $gitShell -PathType Leaf)) { throw 'Git sh.exe was not found.' }
} catch {
    [Console]::Error.WriteLine("preflight_toolchain_failed: $($_.Exception.Message)")
    exit 74
}
$pkgConfig = Join-Path $Run 'bin\pkg-config.exe'
if (-not (Test-Path -LiteralPath $pkgConfig)) { Copy-Item -LiteralPath (Join-Path $mingwBin 'pkgconf.exe') -Destination $pkgConfig }

# A basename keeps "Program Files" out of makefile expansion. Do not create
# a directory junction to the Git installation or accept a different sh.exe.
$shellArg = 'sh.exe'
$previousShell = $env:DST_EXPECTED_SH
try {
    if ((Get-Command $shellArg -CommandType Application).Source -ne $gitShell) {
        throw 'The selected Git sh.exe is shadowed on PATH.'
    }
    $env:DST_EXPECTED_SH = $gitShell.Replace('\', '/')
    $probeDir = Join-Path $Run 'tmp\make-shell'
    New-Item -ItemType Directory -Path $probeDir | Out-Null
    $recipe = Join-Path $PSScriptRoot 'check-shell.mk'
    $result = & $make --no-print-directory -C $probeDir -f $recipe "SHELL=$shellArg" check
    if ($LASTEXITCODE -ne 0 -or $result -cnotcontains 'git_shell_ok') {
        throw 'MinGW Make could not run the selected Git sh.exe.'
    }
    Write-Output 'git_shell_ok'
} catch {
    [Console]::Error.WriteLine("preflight_shell_failed: $($_.Exception.Message)")
    exit 75
} finally {
    $env:DST_EXPECTED_SH = $previousShell
}
$makeArg = $make.Replace('\', '/')
$runArg = $Run.Replace('\', '/')
$mingwArg = $MingwRoot.Replace('\', '/')

function To-MsysPath([string]$Path) {
    $value = $Path.Replace('\', '/')
    if ($value -match '^([A-Za-z]):/(.*)$') { return '/' + $matches[1].ToLowerInvariant() + '/' + $matches[2] }
    return $value
}
$helperScript = To-MsysPath (Join-Path $PSScriptRoot 'configure-windows-deps.sh')
function Invoke-ConfigureStep([string]$stage, [string]$label) {
    & $GitBash --noprofile --norc $helperScript $stage $runArg $mingwArg
    if ($LASTEXITCODE -ne 0) {
        $log = Join-Path $logs "$label-configure.log"
        if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log -Tail 80 }
        throw "$label configure failed with exit code $LASTEXITCODE"
    }
}
function Invoke-Logged([string]$label, [string]$exe, [string[]]$arguments, [string]$cwd, [string]$log) {
    Push-Location -LiteralPath $cwd
    try {
        & $exe @arguments *> $log
        if ($LASTEXITCODE -ne 0) { Get-Content -LiteralPath $log -Tail 100; throw "$label failed with exit code $LASTEXITCODE" }
    } finally { Pop-Location }
}
function Assert-SystemPe([string]$path) {
    $format = @(& $objdump -f $path)
    if ($LASTEXITCODE -ne 0 -or -not ($format -match 'file format pei-x86-64')) { throw "Not an x64 Windows PE: $path" }
    $imports = @(& $objdump -p $path | Select-String -Pattern 'DLL Name:\s*(\S+)' | ForEach-Object { $_.Matches[0].Groups[1].Value })
    if ($LASTEXITCODE -ne 0 -or $imports.Count -eq 0) { throw "Cannot read PE imports: $path" }
    $allowed = '^(KERNEL32|KERNELBASE|USER32|GDI32|ADVAPI32|SHELL32|COMDLG32|COMCTL32|ole32|OLEAUT32|WS2_32|WINMM|bcrypt|msvcrt|ucrtbase|urlmon|api-ms-win-[a-z0-9-]+)\.dll$'
    foreach ($dll in $imports) { if ($dll -notmatch $allowed) { throw "Unexpected runtime DLL $dll in $path" } }
}

$cache = if ($env:DST_SOURCE_CACHE) { [IO.Path]::GetFullPath($env:DST_SOURCE_CACHE) } else { Join-Path $Run 'source-cache' }
& $Python (Join-Path $PSScriptRoot 'fetch-windows-sources.py') $cache (Join-Path $PSScriptRoot 'windows-sources.lock.json') $srcRoot
if ($LASTEXITCODE -ne 0) { throw 'Fetching locked native sources failed.' }
& $Python (Join-Path $PSScriptRoot '..\package\apply_patch.py') (Join-Path $srcRoot 'ktools') (Join-Path $PSScriptRoot 'exact-mips.patch') (Join-Path $PSScriptRoot 'low-alpha.patch')
if ($LASTEXITCODE -ne 0) { throw 'Applying ktools patches failed.' }

Write-Host 'Configuring zlib'
Invoke-ConfigureStep 'zlib' 'zlib'
Invoke-Logged 'zlib build' $make @("MAKE=$makeArg", "SHELL=$shellArg", "-j$Jobs") (Join-Path $srcRoot 'zlib') (Join-Path $logs 'zlib-build.log')
New-Item -ItemType Directory -Force -Path (Join-Path $tools 'lib\pkgconfig'), (Join-Path $tools 'include') | Out-Null
Copy-Item -LiteralPath (Join-Path $srcRoot 'zlib\libz.a') -Destination (Join-Path $tools 'lib\libz.a') -Force
Copy-Item -LiteralPath (Join-Path $srcRoot 'zlib\zlib.h'), (Join-Path $srcRoot 'zlib\zconf.h') -Destination (Join-Path $tools 'include') -Force
Copy-Item -LiteralPath (Join-Path $srcRoot 'zlib\zlib.pc') -Destination (Join-Path $tools 'lib\pkgconfig\zlib.pc') -Force

Write-Host 'Configuring libpng'
Invoke-ConfigureStep 'libpng' 'libpng'
Invoke-Logged 'libpng build' $make @("MAKE=$makeArg", "SHELL=$shellArg", "-j$Jobs") (Join-Path $srcRoot 'libpng') (Join-Path $logs 'libpng-build.log')
Copy-Item -LiteralPath (Join-Path $srcRoot 'libpng\.libs\libpng16.a') -Destination (Join-Path $tools 'lib\libpng16.a') -Force
New-Item -ItemType Directory -Force -Path (Join-Path $tools 'include\libpng16') | Out-Null
foreach ($header in 'png.h', 'pngconf.h', 'pnglibconf.h') {
    Copy-Item -LiteralPath (Join-Path $srcRoot "libpng\$header") -Destination (Join-Path $tools 'include') -Force
    Copy-Item -LiteralPath (Join-Path $srcRoot "libpng\$header") -Destination (Join-Path $tools 'include\libpng16') -Force
}
Copy-Item -LiteralPath (Join-Path $srcRoot 'libpng\libpng.pc') -Destination (Join-Path $tools 'lib\pkgconfig\libpng.pc') -Force

Write-Host 'Configuring ImageMagick 7.1.2-18 (static Q16HDRI, PNG/zlib only)'
Invoke-ConfigureStep 'imagemagick' 'imagemagick'
& $Python (Join-Path $PSScriptRoot 'imagemagick-windows.py') header (Join-Path $srcRoot 'ImageMagick')
if ($LASTEXITCODE -ne 0) { throw 'Generating the embedded threshold header failed.' }
Push-Location -LiteralPath (Join-Path $srcRoot 'ImageMagick')
try {
    & $make "MAKE=$makeArg" "SHELL=$shellArg" "-j$Jobs" 'MagickCore/libMagickCore-7.Q16HDRI.la' 'MagickWand/libMagickWand-7.Q16HDRI.la' 'Magick++/lib/libMagick++-7.Q16HDRI.la' *> (Join-Path $logs 'imagemagick-build.log')
    if ($LASTEXITCODE -ne 0) { Get-Content -LiteralPath (Join-Path $logs 'imagemagick-build.log') -Tail 100; throw 'ImageMagick library build failed.' }
} finally { Pop-Location }
& $Python (Join-Path $PSScriptRoot 'imagemagick-windows.py') archive (Join-Path $srcRoot 'ImageMagick') $ar $ranlib
if ($LASTEXITCODE -ne 0) { throw 'Repairing the ImageMagick archive failed.' }
$im = Join-Path $srcRoot 'ImageMagick'
$inc = Join-Path $tools 'include\ImageMagick-7'
New-Item -ItemType Directory -Force -Path (Join-Path $inc 'MagickCore'), (Join-Path $inc 'MagickWand'), (Join-Path $inc 'Magick++') | Out-Null
foreach ($component in 'MagickCore', 'MagickWand', 'Magick++') {
    $source = if ($component -eq 'Magick++') { 'Magick++\lib\Magick++' } else { $component }
    foreach ($file in Get-ChildItem -LiteralPath (Join-Path $im $source) -File -Filter '*.h') {
        Copy-Item -LiteralPath $file.FullName -Destination (Join-Path $inc $component) -Force
    }
}
Copy-Item -LiteralPath (Join-Path $im 'Magick++\lib\Magick++.h') -Destination $inc -Force
Copy-Item -LiteralPath (Join-Path $im 'MagickCore\.libs\libMagickCore-7.Q16HDRI.a'), (Join-Path $im 'MagickWand\.libs\libMagickWand-7.Q16HDRI.a'), (Join-Path $im 'Magick++\lib\.libs\libMagick++-7.Q16HDRI.a') -Destination (Join-Path $tools 'lib') -Force

Write-Host 'Configuring ktools'
$stdLibs = @("$tools\lib\libpng16.a", "$tools\lib\libz.a", '-lm', '-lpthread', '-lurlmon', '-lws2_32', '-lgdi32', '-luser32', '-lole32', '-loleaut32', '-luuid', '-lbcrypt') -join ' '
# Native Ninja and MSYS paths can spell this directory with different separators.
$map = "-ffile-prefix-map=$runArg=winbuild -ffile-prefix-map=$Run=winbuild"
$cmakeArgs = @(
    '-S', (Join-Path $srcRoot 'ktools'), '-B', (Join-Path $Run 'ktools-build'), '-G', 'Ninja', '-DCMAKE_BUILD_TYPE=Release',
    "-DCMAKE_C_COMPILER=$mingwBin\gcc.exe", "-DCMAKE_CXX_COMPILER=$mingwBin\g++.exe", "-DCMAKE_MAKE_PROGRAM=$Ninja",
    '-DDISABLE_CPU_EXTENSIONS=ON', '-DBUNDLED_DEPENDENCIES=OFF',
    '-DBUILD_SQUISH_WITH_OPENMP=OFF', '-DBUILD_SQUISH_WITH_SSE2=OFF', '-DBUILD_SQUISH_WITH_ALTIVEC=OFF',
    "-DCMAKE_C_FLAGS=-D_LIB $map", "-DCMAKE_CXX_FLAGS=-D_LIB $map",
    "-DCMAKE_PREFIX_PATH=$tools", '-DCMAKE_DISABLE_FIND_PACKAGE_LibZip=ON',
    "-DImageMagick_INCLUDE_DIRS=$inc", "-DImageMagick_Magick++_INCLUDE_DIR=$inc", "-DImageMagick_MagickWand_INCLUDE_DIR=$inc", "-DImageMagick_MagickCore_INCLUDE_DIR=$inc",
    "-DImageMagick_Magick++_LIBRARY=$tools\lib\libMagick++-7.Q16HDRI.a", "-DImageMagick_MagickWand_LIBRARY=$tools\lib\libMagickWand-7.Q16HDRI.a", "-DImageMagick_MagickCore_LIBRARY=$tools\lib\libMagickCore-7.Q16HDRI.a",
    "-DCMAKE_CXX_STANDARD_LIBRARIES=$stdLibs", '-DCMAKE_EXE_LINKER_FLAGS=-static'
)
& $Cmake @cmakeArgs *> (Join-Path $logs 'ktools-configure.log')
if ($LASTEXITCODE -ne 0) { Get-Content -LiteralPath (Join-Path $logs 'ktools-configure.log') -Tail 100; throw 'ktools configure failed.' }
& $Cmake --build (Join-Path $Run 'ktools-build') --parallel $Jobs *> (Join-Path $logs 'ktools-build.log')
if ($LASTEXITCODE -ne 0) { Get-Content -LiteralPath (Join-Path $logs 'ktools-build.log') -Tail 100; throw 'ktools build failed.' }
foreach ($tool in 'ktech.exe', 'krane.exe') {
    $built = Join-Path $Run "ktools-build\$tool"
    Assert-SystemPe $built
    Copy-Item -LiteralPath $built -Destination (Join-Path $Run "backend\$tool") -Force
}
Write-Host "Built backend/ktech.exe and backend/krane.exe in $Run"
