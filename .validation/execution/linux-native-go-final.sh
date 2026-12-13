#!/usr/bin/env bash
set -euo pipefail
pack_dir=$(cd "$(dirname "$0")" && pwd)
repo=$1
out=$2
baseline=bdfcab4cbc690835d84572e6f83e7f05d6dca554
[[ $(uname -s) == Linux && $EUID -ne 0 ]]
cache=$(go env GOMODCACHE)
arch=$(go env GOHOSTARCH)
mkdir -p "$out"
# Keep the source outside /tmp for the destructive-path guard tests.
# Per-test scratch remains under a short /tmp path for Unix sockets.
source_dir=$(mktemp -d "${RUNNER_TEMP:?}/mole-local-src.XXXXXXXX")
git -C "$repo" archive "$baseline" | tar -x -C "$source_dir"
sandbox=$(mktemp -d /tmp/mole-local-home.XXXXXXXX)
mkdir -p "$sandbox/home" "$sandbox/tmp" "$sandbox/tools"
export HOME="$sandbox/home" TMPDIR="$sandbox/tmp" TERM=xterm-256color MOLE_TEST_NO_AUTH=1
export BATS_TMPDIR="$sandbox/tmp" GOMODCACHE="$cache" GOPROXY=off GOTOOLCHAIN=local GOENV=off
unset XDG_CONFIG_HOME XDG_CACHE_HOME XDG_STATE_HOME XDG_DATA_HOME
printf '#!/bin/sh\nexit 126\n' >"$sandbox/tools/sudo"
chmod 700 "$sandbox/tools/sudo"
export PATH="$sandbox/tools:$PATH"
cd "$source_dir"
printf '%s\n' "$baseline" >"$out/commit"
{ uname -sm; go version; go env GOOS GOARCH; shellcheck --version; } >"$out/platform.txt"
overall=0
step() {
    local name=$1 rc=0 budget=$2
    shift 2
    timeout --kill-after=10s "$budget" "$@" >"$out/$name.log" 2>&1 || rc=$?
    printf '%s\n' "$rc" >"$out/$name.rc"
    [[ $rc == 0 ]] || overall=1
}
step go 600s go test ./cmd/... ./internal/...
cp "$pack_dir/linux-folded-holdout-fixture.go" cmd/analyze/zz_plan_linux_folded_test.go
git apply --check "$pack_dir/linux-folded-fallback-candidate.patch"
git apply "$pack_dir/linux-folded-fallback-candidate.patch"
step folded-candidate 120s go test -v -count=3 -run '^TestPlanLinuxFoldedMixedIO$' ./cmd/analyze
step candidate-go 600s go test ./cmd/... ./internal/...
exit "$overall"
