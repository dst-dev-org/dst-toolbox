# Mimic Automake's silent compile rule, including the outer shell before ';'.
top_builddir = .
LIBTOOL = $(SHELL) $(top_builddir)/libtool
.PHONY: check
check:
	@test -n "$$BASH_VERSION" && test "$$BASH" -ef "$$DST_EXPECTED_SH" && printf '%s\n' git_shell_ok
	@set -C; printf '%s\n' 'test "$$BASH" -ef "$$DST_EXPECTED_SH" && test "$$1" = --mode=compile && echo git_libtool_ok' > ./libtool
	@echo '  CC  probe'; $(LIBTOOL) --mode=compile
