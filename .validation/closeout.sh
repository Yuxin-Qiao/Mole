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
step build make "GOARCH=$(go env GOHOSTARCH)" build
step analyze-phases python3 .validation/analyze_stage_run.py
step status-restricted bash .validation/restricted-proc.sh
cp .validation/status-render-fixture.go cmd/status/plan_view_test.go
step render-dark env 'COLORFGBG=15;0' go test -run '^$' -bench '^BenchmarkPlanStatusRender$' -benchmem -benchtime=130ms -count=3 ./cmd/status
step render-light env 'COLORFGBG=0;15' go test -run '^$' -bench '^BenchmarkPlanStatusRender$' -benchmem -benchtime=130ms -count=3 ./cmd/status
step status-tui python3 .validation/status_tui_90.py .validation/interactive_pty.py "$PWD"
step status-default env -u GOMAXPROCS python3 .validation/headless_status_resources.py bin/status-go --duration 90
exit "$failed"
