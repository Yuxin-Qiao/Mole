#!/usr/bin/env bash
set -euo pipefail
out=$1
origin=$PWD
mkdir -p "$out"
tmp=$(mktemp -d /tmp/mole-folded-ci.XXXXXX)
mkdir "$tmp/home" "$tmp/scratch" "$tmp/bin"
module_cache=$(go env GOMODCACHE)
export GOMODCACHE="$module_cache"
export HOME="$tmp/home" TMPDIR="$tmp/scratch" BATS_TMPDIR="$tmp/scratch"
export TERM=xterm-256color MOLE_TEST_NO_AUTH=1 GOTOOLCHAIN=local GOPROXY=off
unset XDG_CONFIG_HOME XDG_CACHE_HOME XDG_DATA_HOME XDG_STATE_HOME
# Package preparation and the optional loop mount use the runner's sudo.
# Mole and the test harness run without authorization.
sudo_path=$(command -v sudo)
printf '#!/bin/sh\nexit 126\n' >"$tmp/bin/sudo"
chmod 700 "$tmp/bin/sudo"
export PATH="$tmp/bin:$PATH"
{ uname -sm; go version; go env GOOS GOARCH; git rev-parse cf8f9f8b642e381fa4b341ac7d84d4e216b9003a bd988ac6c3cd0bbb73b3cb788a93d5a537ea96cf; } > "$out/platform.txt"
rc=0
step() {
    local name=$1 code=0
    shift
    timeout --kill-after=10s 20m "$@" >"$out/$name.log" 2>&1 || code=$?
    printf '%s\n' "$code" >"$out/$name.rc"
    if [[ "$code" != 0 ]]; then rc=1; fi
}
base=$(mktemp -d "${RUNNER_TEMP:?}/mole-folded-base.XXXXXX")
git archive bd988ac6c3cd0bbb73b3cb788a93d5a537ea96cf | tar -x -C "$base"
cp cmd/analyze/folded_fallback_test.go "$base/cmd/analyze/"
if (cd "$base" && go test -count=3 -run '^TestFoldedDirectoryFallbackCountsOnlyScannedContent$' ./cmd/analyze) >"$out/baseline.log" 2>&1; then
    printf '1\n' >"$out/baseline.rc"
    rc=1
elif [[ $(grep -c 'live=false: got state=complete files=2' "$out/baseline.log") == 3 ]] &&
     [[ $(grep -c 'progress got 2 files, 1 dirs' "$out/baseline.log") == 6 ]]; then
    printf '0\n' >"$out/baseline.rc"
else
    printf '1\n' >"$out/baseline.rc"
    rc=1
fi
step build make "GOARCH=$(go env GOHOSTARCH)" build
file bin/analyze-go bin/status-go bin/trash-go >"$out/helper-architecture.txt"
step regression go test -v -count=3 -run 'TestFoldedDirectory|TestLiveScanCancellation.*Folded' ./cmd/analyze
step race go test -race -count=3 -run 'TestFoldedDirectoryFallbackCountsOnlyScannedContent' ./cmd/analyze
step go go test ./cmd/... ./internal/...
step vet go vet ./...
step shellcheck shellcheck -x mole mo install.sh bin/*.sh lib/*/*.sh scripts/*.sh
step bats bats tests/
(
    set -e
    cd "$base"
    # The injected test is for the red replay only.
    rm -f cmd/analyze/folded_fallback_test.go
)
base_step() {
    local name=$1
    shift
    step "base-$name" bash -c 'base=$1; shift; cd "$base" && exec "$@"' _ "$base" "$@"
}
base_step build make "GOARCH=$(go env GOHOSTARCH)" build
base_step go go test ./cmd/... ./internal/...
base_step vet go vet ./...
base_step shellcheck shellcheck -x mole mo install.sh bin/*.sh lib/*/*.sh scripts/*.sh
base_step bats bats tests/
base_step analyze-pty python3 "$origin/.validation/analyze_quiet_pty_replay.py" "$base"
base_step tui-pty python3 "$origin/.validation/tui_terminal_replay.py" "$base"
step analyze-pty python3 .validation/analyze_quiet_pty_replay.py "$origin"
step tui-pty python3 .validation/tui_terminal_replay.py "$origin"

mount_dir="$tmp/btrfs"
image="$tmp/btrfs.img"
mkdir "$mount_dir"
truncate -s 256M "$image"
if mkfs.btrfs -q "$image" >"$out/btrfs-setup.log" 2>&1 &&
    "$sudo_path" mount -o loop "$image" "$mount_dir" >>"$out/btrfs-setup.log" 2>&1; then
    trap '"$sudo_path" umount "$mount_dir"' EXIT
    "$sudo_path" chown "$(id -u):$(id -g)" "$mount_dir"
    stat -f -c '%T' "$mount_dir" >"$out/btrfs-filesystem.txt"
    if [[ $(cat "$out/btrfs-filesystem.txt") == btrfs ]]; then
        step btrfs env TMPDIR="$mount_dir" go test -v -count=3 -run '^TestFoldedDirectoryFallbackCountsOnlyScannedContent$' ./cmd/analyze
    else
        printf 'Mounted filesystem did not identify as btrfs\n' >>"$out/btrfs-setup.log"
        rc=1
    fi
else
    printf 'skipped: btrfs image could not be mounted on this runner\n' >>"$out/btrfs-setup.log"
fi
exit "$rc"
