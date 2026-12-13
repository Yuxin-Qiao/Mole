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
    timeout --kill-after=5s 280s "$@" >"$out/$label.log" 2>&1 || code=$?
    printf '%s\n' "$code" >"$out/$label.rc"
    if ((code)); then failed=1; fi
}
step build make "GOARCH=$(go env GOHOSTARCH)" build
step startup python3 .validation/linux_startup.py
step terminal-rate python3 .validation/terminal_rate_limited_resize.py "$PWD" .validation/interactive_pty.py
step terminal-theme python3 .validation/terminal_theme_replies.py "$PWD" .validation/interactive_pty.py
step unicode-shell bats -f 'get_display_width matches the Go width table' tests/uninstall.bats
step unicode-analyze python3 .validation/unicode_analyze_pty.py "$PWD" .validation/interactive_pty.py
step pty-matrix python3 .validation/real_pty_matrix.py .validation/interactive_pty.py "$PWD"
step pty-wide python3 .validation/real_pty_matrix.py .validation/interactive_pty.py "$PWD" 50000
step overlap python3 .validation/terminal_sustained_overlap.py .validation/interactive_pty.py "$PWD"
for fixture in status-stages status-slow-probe status-watch-recovery; do
    cp ".validation/$fixture.go" "cmd/status/plan_${fixture//-/_}_test.go"
    step "$fixture" go test -v -count=2 -run '^TestPlan.*(Slow|Recovery)' ./cmd/status
    rm -- "cmd/status/plan_${fixture//-/_}_test.go"
done
step low-fd-clean bash -c 'ulimit -Sn 64; exec bats -f "explicit refusal counts|mo clean refuses a shell|mo clean carries on|dry-run writes no probe" tests/clean.bats'
exit "$failed"
