#!/usr/bin/env bash
set -euo pipefail
out=$1
export TERM=xterm-256color MOLE_TEST_NO_AUTH=1 GOTOOLCHAIN=local
export GOMODCACHE="$(go env GOMODCACHE)"
export HOME="$(mktemp -d)" TMPDIR="$(mktemp -d)"
unset XDG_CONFIG_HOME XDG_CACHE_HOME XDG_DATA_HOME XDG_STATE_HOME
mkdir -p "$out"
{ uname -sm; go version; git rev-parse HEAD^^^; } > "$out/platform.txt"
failed=0
step() {
    local label=$1 code=0
    shift
    timeout --kill-after=5s 360s "$@" >"$out/$label.log" 2>&1 || code=$?
    printf '%s\n' "$code" >"$out/$label.rc"
    if ((code)); then failed=1; fi
}
step build make "GOARCH=$(go env GOHOSTARCH)" build
cp .validation/analyze-filter-surge.go cmd/analyze/plan_filter_test.go
cp .validation/analyze-navigation-heap.go cmd/analyze/plan_heap_test.go
cp .validation/analyze-vanished.go cmd/analyze/plan_vanished_test.go
step vanished go test -v -count=3 -run '^TestPlanFoldedDirectoryVanishesAfterEnumeration$' ./cmd/analyze
step filter go test -v -count=3 -run '^TestPlanWideLiveFilterAndStaleResult$' ./cmd/analyze
step heap go test -v -count=3 -run '^TestPlanNavigationHeapPlateau$' ./cmd/analyze
step resource-check bash -c 'ulimit -Sn 64; go test -v -count=3 -run "Test.*(ScanPathConcurrentWarmsChildCache|LiveScanCancellationStops.*Folded|FoldedDirectoryFallbackCounts)" ./cmd/analyze'
step cache go test -v -count=3 -run 'Test.*(OverviewSnapshotAcrossProcesses|LoadCacheFromDisk|LoadStaleCacheFromDisk|DirectoryVersion|Cache.*Mtime)' ./cmd/analyze
step cache-cross-process python3 .validation/analyze_cross_process_cache.py "$PWD"
step pty-matrix python3 .validation/real_pty_matrix.py .validation/interactive_pty.py "$PWD"
step pty-wide python3 .validation/real_pty_matrix.py .validation/interactive_pty.py "$PWD" 50000
step overlap python3 .validation/terminal_sustained_overlap.py .validation/interactive_pty.py "$PWD"
step unicode-analyze python3 .validation/unicode_analyze_pty.py "$PWD" .validation/interactive_pty.py
exit "$failed"
