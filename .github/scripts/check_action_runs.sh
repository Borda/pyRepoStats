#!/usr/bin/env bash
# Check the outcomes and outputs that `ci_action.yml` passes in, and the files that its runs left behind.
set -eo pipefail
test "$FIRST" = true
test "$FIRST_PATH" = out/stats.svg
test -s out/stats.svg
test "$SECOND" = false
test "$ROLLOVER" = true
test "$HOSTILE_PATH" = '$(touch pwned).svg'
test -f '$(touch pwned).svg'
test ! -e pwned
test ! -e shadow-marker
test "$REFUSED" = failure
test ! -e out/refused.svg
test "$BADCOLORS" = failure
test ! -e out/badcolors.svg
test "$NOSTARS" = failure
test "$NOSTARS_CHANGED" != true
cmp stats-before.svg out/stats.svg
