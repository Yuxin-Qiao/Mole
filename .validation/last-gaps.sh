#!/usr/bin/env bash
set -euo pipefail
out=$1
export TERM=xterm-256color MOLE_TEST_NO_AUTH=1 GOTOOLCHAIN=local
export GOMODCACHE="$(go env GOMODCACHE)"
export HOME="$(mktemp -d)" TMPDIR="$(mktemp -d)"
unset XDG_CONFIG_HOME XDG_CACHE_HOME XDG_DATA_HOME XDG_STATE_HOME
mkdir -p "$out"
{ uname -sm; go version; git rev-parse cf8f9f8; } > "$out/platform.txt"
failed=0
step() {
    local label=$1 code=0
    shift
    timeout --kill-after=5s 320s "$@" >"$out/$label.log" 2>&1 || code=$?
    printf '%s\n' "$code" >"$out/$label.rc"
    if ((code)); then failed=1; fi
}
cp .validation/analyze-navigation-heap.go cmd/analyze/plan_navigation_heap_test.go
step heap go test -v -count=3 -run '^TestPlanNavigationHeapPlateau$' ./cmd/analyze
step preflight-fault bash -c 'ulimit -Sn 64; exec bash .validation/linux_shell_gap.sh'
step tools-without-tty env TERM=dumb LC_ALL=C bats -f 'without uv nothing happens|help and --help name|fallback covers every executable' tests/{clean,update,uninstall}.bats
step tools-invalid-locale env TERM=dumb LC_ALL=zz_ZZ.bogus bats -f 'without uv nothing happens|help and --help name|fallback covers every executable' tests/{clean,update,uninstall}.bats
exit "$failed"
