#!/usr/bin/env bash
set -euo pipefail
source_root=$PWD
isolated=$(mktemp -d)
export HOME="$isolated/home" TMPDIR="$isolated/tmp"
export MOLE_TEST_MODE=1 MOLE_SKIP_MAIN=1 MOLE_TEST_NO_AUTH=1
export LC_ALL=C TERM=dumb
unset XDG_CONFIG_HOME XDG_CACHE_HOME XDG_DATA_HOME XDG_STATE_HOME
mkdir -p "$HOME/.cache" "$HOME/.local/share" "$TMPDIR" "$isolated/bin"
real_mktemp=$(command -v mktemp)
export PLAN_REAL_MKTEMP="$real_mktemp" PLAN_AUDIT="$isolated/mktemp.calls"
cat > "$isolated/bin/mktemp" <<'STUB'
#!/bin/bash
case "${!#}" in
    */.mole-write-check.*)
        printf '%s\n' "${PLAN_SCENARIO:-normal}" >> "$PLAN_AUDIT"
        case "${PLAN_SCENARIO:-normal}" in
            no-space) printf '%s\n' 'mktemp: No space left on device' >&2; exit 1 ;;
            denied) printf '%s\n' 'mktemp: Permission denied' >&2; exit 1 ;;
        esac ;;
esac
exec "$PLAN_REAL_MKTEMP" "$@"
STUB
chmod 700 "$isolated/bin/mktemp"
export PATH="$isolated/bin:$PATH"
for scenario in normal no-space denied retry; do
    export PLAN_SCENARIO=$scenario
    if PLAN_SOURCE="$source_root" bash -c '
        source "$PLAN_SOURCE/bin/clean.sh"
        DRY_RUN=false
        refuse_cleanup_without_write_access
    ' > "$isolated/check.out" 2> "$isolated/check.err"; then status=0; else status=$?; fi
    printf 'preflight=%s exit=%s\n' "$scenario" "$status"
    if [[ "$scenario" == denied ]]; then
        test "$status" = 1
        grep -q 'was refused.*Permission denied' "$isolated/check.out"
        grep -q 'Nothing was removed' "$isolated/check.out"
    else
        test "$status" = 0
        test ! -s "$isolated/check.err"
    fi
    test -z "$(find "$HOME" -name '.mole-write-check.*' -print -quit)"
done
test "$(grep -c '^no-space$' "$PLAN_AUDIT")" = 1
test "$(grep -c '^denied$' "$PLAN_AUDIT")" = 2
