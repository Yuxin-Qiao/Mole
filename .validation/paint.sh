#!/usr/bin/env bash
set -euo pipefail
out=$1
mkdir -p "$out"
export TERM=xterm-256color MOLE_TEST_NO_AUTH=1 GOTOOLCHAIN=local
export GOMODCACHE="$(go env GOMODCACHE)"
export HOME="$(mktemp -d)" TMPDIR="$(mktemp -d)"
unset XDG_CONFIG_HOME XDG_CACHE_HOME XDG_DATA_HOME XDG_STATE_HOME
{ uname -sm; go version; git rev-parse cf8f9f8; } > "$out/platform.txt"
cp .validation/status-meter.go cmd/status/plan_paint_meter.go
python3 - <<'PY'
from pathlib import Path
p=Path('cmd/status/main.go')
s=p.read_text()
anchor='func (m model) View() tea.View {\n'
assert s.count(anchor)==1
s=s.replace(anchor,anchor+'''	if planPaintEnabled {
		started := time.Now()
		defer func() {
			ns := time.Since(started).Nanoseconds()
			planPaintFrames++
			planPaintNs += ns
			planPaintPeakNs = max(planPaintPeakNs, ns)
		}()
	}
''')
anchor='func main() {\n'
assert s.count(anchor)==1
s=s.replace(anchor,anchor+'	if planPaintEnabled { defer planSavePaintReceipt() }\n')
p.write_text(s)
PY
make "GOARCH=$(go env GOHOSTARCH)" build >"$out/build.log" 2>&1
code=0
python3 .validation/status_fixed_paint_pty.py "$PWD" .validation/interactive_pty.py bin - 12 >"$out/paint.log" 2>&1 || code=$?
printf '%s\n' "$code" > "$out/paint.rc"
exit "$code"
