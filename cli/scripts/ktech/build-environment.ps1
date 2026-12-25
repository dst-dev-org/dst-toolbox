#Requires -Version 7.0
# Environment variables are process-wide even when an entry point is invoked with &.
function Invoke-InBuildEnvironment {
    param([scriptblock]$Action)
    $flags = 'MAKEFLAGS', 'GNUMAKEFLAGS', 'MFLAGS', 'MAKEFILES', 'MAKE', 'CONFIG_SITE', 'BASH_ENV',
             'CC', 'CXX', 'CFLAGS', 'CXXFLAGS', 'CPPFLAGS', 'LDFLAGS', 'AR', 'RANLIB'
    $saved = @{}
    foreach ($name in $flags + @('PATH', 'TEMP', 'TMP', 'TMPDIR', 'DST_PYTHON', 'PYTHONIOENCODING',
                                  'DST_TEST_STUB', 'DST_TEST_BACKEND')) {
        $saved[$name] = [Environment]::GetEnvironmentVariable($name)
    }
    try {
        foreach ($name in $flags) { Set-Item -LiteralPath "Env:$name" -Value $null }
        & $Action
    } finally {
        foreach ($name in $saved.Keys) { Set-Item -LiteralPath "Env:$name" -Value $saved[$name] }
    }
}
