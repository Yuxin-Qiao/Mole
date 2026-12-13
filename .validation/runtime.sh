#!/usr/bin/env bash
set -euo pipefail
out=$1
export TERM=xterm-256color MOLE_TEST_NO_AUTH=1 GOTOOLCHAIN=local
export GOMODCACHE="$(go env GOMODCACHE)"
export HOME="$(mktemp -d)" TMPDIR="$(mktemp -d)"
unset XDG_CONFIG_HOME XDG_CACHE_HOME XDG_DATA_HOME XDG_STATE_HOME
mkdir -p "$out"
{ uname -sm; go version; git rev-parse HEAD^; } > "$out/platform.txt"
failed=0
step() {
    local label=$1 code=0
    shift
    timeout --kill-after=5s 240s "$@" >"$out/$label.log" 2>&1 || code=$?
    printf '%s\n' "$code" >"$out/$label.rc"
    if ((code)); then failed=1; fi
}
step build make "GOARCH=$(go env GOHOSTARCH)" build
cp .validation/network_test.go cmd/status/plan_network_test.go
cp .validation/process_test.go cmd/status/plan_process_test.go
step network go test -v -run '^TestPlanNetworkSameTimestamp$' -bench '^BenchmarkPlanNetworkScale$' -benchmem -benchtime=150ms -count=3 ./cmd/status
step process go test -v -run '^TestPlanProcessScale$' -bench '^BenchmarkPlanProcessScale$' -benchmem -benchtime=150ms -count=3 ./cmd/status
step startup python3 .validation/linux_startup.py
step status-headless python3 .validation/headless_status_resources.py bin/status-go --duration 90
step status-headless-one env GOMAXPROCS=1 python3 .validation/headless_status_resources.py bin/status-go --duration 90
step status-schedule go test -v -count=3 -run 'Test(CollectionSchedule|FullCollection|CollectionRecovery|JSONMode|WriteJSONSnapshot)' ./cmd/status
step terminal-basic python3 .validation/tui_terminal_replay.py "$PWD"
step terminal-rate python3 .validation/terminal_rate_limited_resize.py "$PWD" .validation/interactive_pty.py
step terminal-theme python3 .validation/terminal_theme_replies.py "$PWD" .validation/interactive_pty.py
step unicode-shell python3 .validation/unicode_shell_columns.py "$PWD"
exit "$failed"
