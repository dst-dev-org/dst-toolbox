# Exercise Make's recipe shell, not a shell launched separately by PowerShell.
check:
	@test -n "$$BASH_VERSION" && test "$$BASH" -ef "$$DST_EXPECTED_SH" && printf '%s\n' git_shell_ok
