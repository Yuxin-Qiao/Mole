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
    timeout --kill-after=5s 300s "$@" >"$out/$label.log" 2>&1 || code=$?
    printf '%s\n' "$code" >"$out/$label.rc"
    if ((code)); then failed=1; fi
}
step build make "GOARCH=$(go env GOHOSTARCH)" build
for count in stock two; do
    mkdir "$TMPDIR/$count"
    cp .validation/analyze-pool-overlap-fixture.go "$TMPDIR/$count/"
    params=()
    if [[ $count == two ]]; then params=(2); fi
    python3 .validation/prepare_analyze_pool_overlay.py "$PWD" "$TMPDIR/$count" "${params[@]}"
done
stock="$TMPDIR/stock/analyze-pool-overlay.json"
two="$TMPDIR/two/analyze-pool-overlay.json"
pattern='^TestPlanAnalyzePoolOverlap$'
step pool-stock go test -v -overlay "$stock" -count=3 -run "$pattern" ./cmd/analyze
step pool-one env GOMAXPROCS=1 go test -v -overlay "$stock" -count=3 -run "$pattern" ./cmd/analyze
step pool-fd64 bash -c 'ulimit -Sn 64; exec go test -v -overlay "$1" -count=3 -run "$2" ./cmd/analyze' _ "$stock" "$pattern"
step pool-two go test -v -overlay "$two" -count=3 -run "$pattern" ./cmd/analyze
step pool-flat-stock env MOLE_PLAN_BROWSE_SHAPE=flat MOLE_PLAN_NO_OVERVIEW=1 go test -v -overlay "$stock" -count=3 -run '^TestPlanAnalyzePoolOverlap$/native' ./cmd/analyze
step pool-flat-two env MOLE_PLAN_BROWSE_SHAPE=flat MOLE_PLAN_NO_OVERVIEW=1 go test -v -overlay "$two" -count=3 -run '^TestPlanAnalyzePoolOverlap$/native' ./cmd/analyze
step status-tui python3 .validation/status_tui_90.py .validation/interactive_pty.py "$PWD"
exit "$failed"
