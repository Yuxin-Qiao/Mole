#!/usr/bin/env bash
# Run the frozen Linux plan in a new local directory on the current host.
set -euo pipefail

if [[ $# -ne 2 ]]; then
    printf 'Usage: bash linux-native-replay.sh <Linux git checkout> <results directory>\n' >&2
    exit 2
fi
if [[ $(uname -s) != Linux || $EUID -eq 0 ]]; then
    printf 'Run on an existing Linux host as a regular user.\n' >&2
    exit 2
fi
case "$(uname -m)" in
    x86_64) architecture=amd64 ;;
    aarch64) architecture=arm64 ;;
    *) printf 'Expected Linux amd64 or arm64.\n' >&2; exit 2 ;;
esac
for tool in git tar go make shellcheck bats timeout python3 patch; do
    command -v "$tool" >/dev/null || { printf 'Missing tool: %s\n' "$tool" >&2; exit 2; }
done
unset GOOS GOARCH
if [[ $(go env GOHOSTOS) != linux || $(go env GOHOSTARCH) != "$architecture" ]]; then
    printf 'The Go toolchain architecture must match the current host.\n' >&2
    exit 2
fi

pack_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
source_dir=$(cd -- "$1" && pwd)
output_dir=$(cd -- "$2" && pwd)
source_commit=bdfcab4cbc690835d84572e6f83e7f05d6dca554
git -C "$source_dir" cat-file -e "$source_commit^{commit}"
module_cache=$(go env GOMODCACHE)
run_dir=$(mktemp -d "$output_dir/mole-linux-$architecture.XXXXXXXX")
printf 'Receipts: %s\n' "$run_dir"
mkdir "$run_dir/src" "$run_dir/home" "$run_dir/tmp" "$run_dir/go-cache" "$run_dir/tools"
git -C "$source_dir" archive "$source_commit" | tar -x -C "$run_dir/src"

export HOME="$run_dir/home" TMPDIR="$run_dir/tmp"
export XDG_CONFIG_HOME="$HOME/.config" XDG_CACHE_HOME="$HOME/.cache"
export XDG_STATE_HOME="$HOME/.local/state" XDG_DATA_HOME="$HOME/.local/share"
export TERM=xterm-256color MOLE_TEST_NO_AUTH=1
export GOMODCACHE="$module_cache" GOCACHE="$run_dir/go-cache" GOPROXY=off GOENV=off
export GOTOOLCHAIN=local
cat > "$run_dir/tools/sudo" <<'NO_SUDO'
#!/bin/sh
printf 'The plan does not run sudo.\n' >&2
exit 126
NO_SUDO
chmod 700 "$run_dir/tools/sudo"
export PATH="$run_dir/tools:$PATH"

cd "$run_dir/src"
printf '%s\n' "$source_commit" > "$run_dir/commit"
{ uname -sm; go version; go env GOOS GOARCH; } > "$run_dir/platform.txt"
overall=0
run_step() {
    local name=$1 budget=$2 state=0
    shift 2
    timeout --kill-after=10s "$budget" "$@" > "$run_dir/$name.log" 2>&1 || state=$?
    printf '%s\n' "$state" > "$run_dir/$name.rc"
    if [[ $state -ne 0 ]]; then overall=1; fi
}

run_step fixture-preflight 15s python3 "$pack_dir/execution/host_fixture_preflight.py"
run_step calibration-aa 45s python3 "$pack_dir/execution/calibrate_followup.py"
if ! grep -q '"group_gone": true' "$run_dir/fixture-preflight.log" ||
    ! grep -q '"negative": true, "failed": true' "$run_dir/calibration-aa.log"; then
    printf '1\n' > "$run_dir/calibration-completeness.rc"
    overall=1
fi
run_step build 300s make "GOARCH=$architecture" build
run_step analyze-directory-cache 180s python3 "$pack_dir/execution/analyze_cross_process_cache.py" "$PWD"
if [[ $(grep -c '"phase": "replacement-hot-cross-process"' "$run_dir/analyze-directory-cache.log") -ne 4 ]]; then
    printf '1\n' > "$run_dir/analyze-directory-cache.rc"
    overall=1
fi
run_step analyze-quiet-pty 30s python3 "$pack_dir/execution/analyze_quiet_pty_replay.py" "$PWD"
if [[ $(grep -c '"host": "Linux".*"raw_json": true' "$run_dir/analyze-quiet-pty.log") -ne 6 ]]; then
    printf '1\n' > "$run_dir/analyze-quiet-pty.rc"
    overall=1
fi
run_step tui-terminal 120s python3 "$pack_dir/execution/tui_terminal_replay.py" "$PWD"
if [[ $(grep -c '"host": "Linux".*"restored": true' "$run_dir/tui-terminal.log") -ne 8 ]]; then
    printf '1\n' > "$run_dir/tui-terminal.rc"
    overall=1
fi
signal_overlay="$run_dir/json-signal-overlay"
mkdir "$signal_overlay"
run_step analyze-signal-prepare 30s python3 "$pack_dir/execution/prepare_analyze_json_signal.py" \
    "$PWD" "$signal_overlay" --platform linux
if [[ $(<"$run_dir/analyze-signal-prepare.rc") == 0 ]]; then
    run_step analyze-signal-build 180s go build -overlay "$signal_overlay/analyze-json-signal-overlay.json" \
        -o "$signal_overlay/analyze-go" ./cmd/analyze
    if [[ $(<"$run_dir/analyze-signal-build.rc") == 0 ]]; then
        run_step analyze-signal-fd64 180s python3 "$pack_dir/execution/analyze_json_signal_matrix.py" \
            "$PWD" "$signal_overlay/analyze-go" --single-path --fd-limit 64
        if [[ $(grep -c '"host": "Linux".*"group_gone": true' "$run_dir/analyze-signal-fd64.log") -ne 27 ]]; then
            printf '1\n' > "$run_dir/analyze-signal-fd64.rc"
            overall=1
        fi
    fi
fi
run_step go 600s env -u XDG_CONFIG_HOME -u XDG_CACHE_HOME -u XDG_STATE_HOME -u XDG_DATA_HOME \
    go test ./cmd/... ./internal/...
home_fixture=cmd/analyze/zz_plan_linux_home_test.go
if [[ ! -e "$home_fixture" ]]; then
    cp "$pack_dir/execution/linux-home-scan-holdout.go" "$home_fixture"
    run_step analyze-home-order 150s go test -v -count=3 \
        -run '^(TestPlanLinuxHomeScanOrders|TestHomeBrowseUsesFullScanDespiteOverviewSnapshot|TestHomeOverviewCountsHardlinksAcrossChildrenOnce)$' ./cmd/analyze
    if [[ $(grep -c 'browse force=true top=' "$run_dir/analyze-home-order.log") -ne 6 ]]; then
        printf '1\n' > "$run_dir/analyze-home-order.rc"
        overall=1
    fi
else
    printf 'Home fixture destination already exists.\n' > "$run_dir/analyze-home-order.log"
    printf '1\n' > "$run_dir/analyze-home-order.rc"
    overall=1
fi
run_step vet 300s go vet ./...
run_step shellcheck 300s shellcheck -x mole mo install.sh bin/*.sh lib/*/*.sh scripts/*.sh
# Bats creates an isolated per-test HOME. Keep its base short enough for
# Linux's Unix socket pathname limit.
run_step bats 1200s env BATS_TMPDIR=/tmp bats tests/
run_step status-minimal 180s go test -v -count=3 \
    -run '^(TestReadGPUsWithoutDRMOrUnknownVendorIsEmpty|TestReadBatteriesNoPowerSupplyDirectory|TestCollectFastAvoidsExternalCommands|TestNetworkRatesUseEachInterfacesLastSample)$' ./cmd/status
for test_name in TestReadGPUsWithoutDRMOrUnknownVendorIsEmpty TestReadBatteriesNoPowerSupplyDirectory \
    TestCollectFastAvoidsExternalCommands TestNetworkRatesUseEachInterfacesLastSample; do
    if ! grep -Fq "=== RUN   $test_name" "$run_dir/status-minimal.log"; then
        printf '1\n' > "$run_dir/status-minimal.rc"
        overall=1
    fi
done
run_step status-headless 100s python3 "$pack_dir/execution/headless_status_resources.py" "$PWD/bin/status-go"
if ! grep -q '"host": "Linux".*"mode": "watch"' "$run_dir/status-headless.log"; then
    printf '1\n' > "$run_dir/status-headless.rc"
    overall=1
fi
run_step status-watch-90 115s python3 "$pack_dir/execution/status_watch_long_portable.py" \
    "$PWD/bin/status-go" --seconds 90 --gomaxprocs 1
run_step status-watch-600 650s python3 "$pack_dir/execution/status_watch_long_portable.py" \
    "$PWD/bin/status-go" --seconds 600 --gomaxprocs 1
for duration in 90 600; do
    if ! grep -q "\"host\": \"Linux\", \"duration_s\": $duration, .* \"group_gone\": true" "$run_dir/status-watch-$duration.log"; then
        printf '1\n' > "$run_dir/status-watch-$duration.rc"
        overall=1
    fi
done
network_test=cmd/status/zz_plan_network_rate_test.go
if [[ ! -e "$network_test" ]]; then
    cp "$pack_dir/execution/status-network-rate-holdout.go" "$network_test"
    run_step status-network-holdout 180s go test -v -count=3 -run '^TestPlanNetworkRateHoldout$' ./cmd/status
    if [[ $(grep -c '^--- PASS: TestPlanNetworkRateHoldout ' "$run_dir/status-network-holdout.log") -ne 3 ]]; then
        printf '1\n' > "$run_dir/status-network-holdout.rc"
        overall=1
    fi
else
    printf 'Network fixture destination already exists.\n' > "$run_dir/status-network-holdout.log"
    printf '1\n' > "$run_dir/status-network-holdout.rc"
    overall=1
fi
run_step mock-package-inventory 45s python3 "$pack_dir/execution/linux_inventory_probe.py" "$PWD"
if ! grep -q '"host": "Linux".*"manager": "flatpak".*"mode": "complete"' "$run_dir/mock-package-inventory.log"; then
    printf '1\n' > "$run_dir/mock-package-inventory.rc"
    overall=1
fi
run_step mock-package-busy 120s bats --formatter tap \
    --filter 'apt: nothing runs while apt or dpkg is busy|no orphan is reported when flatpak cannot list' tests/uninstall.bats
if ! grep -qx '1\.\.2' "$run_dir/mock-package-busy.log"; then
    printf '1\n' > "$run_dir/mock-package-busy.rc"
    overall=1
fi
run_step clean-output-history 90s python3 "$pack_dir/execution/linux_clean_receipts.py" "$PWD"
if ! grep -q '"host": "Linux".*"mode": "all-refused"' "$run_dir/clean-output-history.log" ||
    ! grep -q '"host": "Linux".*"mode": "whole-command-refused", "exit": 1' "$run_dir/clean-output-history.log"; then
    printf '1\n' > "$run_dir/clean-output-history.rc"
    overall=1
fi
run_step purge-terminate-retry 45s python3 "$pack_dir/execution/linux_purge_interrupt_replay.py" "$PWD"
if ! grep -q '"mode": "yes", "exit_status": 130' "$run_dir/purge-terminate-retry.log" ||
    ! grep -q '"mode": "no", "exit_status": 0' "$run_dir/purge-terminate-retry.log"; then
    printf '1\n' > "$run_dir/purge-terminate-retry.rc"
    overall=1
fi
run_step cache-list 120s go test -list '^TestOverviewSnapshotAcrossProcesses$' ./cmd/analyze
if [[ $(<"$run_dir/cache-list.rc") == 0 ]] &&
    grep -Fxq 'TestOverviewSnapshotAcrossProcesses' "$run_dir/cache-list.log"; then
    run_step cache-replay 180s go test -v -count=3 -run '^TestOverviewSnapshotAcrossProcesses$' ./cmd/analyze
else
    printf 'Expected cross-process regression is missing or failed to compile.\n' > "$run_dir/cache-replay.log"
    printf '1\n' > "$run_dir/cache-replay.rc"
    overall=1
fi

fault_fixture="$pack_dir/execution/overview-store-failure-linux-fixture.go"
if [[ -f "$fault_fixture" && ! -e cmd/analyze/plan_overview_store_failure_test.go &&
    $(head -n 1 "$fault_fixture") == '//go:build linux' ]]; then
    cp "$fault_fixture" cmd/analyze/plan_overview_store_failure_test.go
    run_step cache-faults 180s go test -v -count=3 -run '^TestPlanOverviewStoreFailureDoesNotPublish$' ./cmd/analyze
    if ! grep -q '^=== RUN   TestPlanOverviewStoreFailureDoesNotPublish$' "$run_dir/cache-faults.log"; then
        printf '1\n' > "$run_dir/cache-faults.rc"
        overall=1
    fi
else
    printf 'Fault fixture missing or destination already exists.\n' > "$run_dir/cache-faults.log"
    printf '1\n' > "$run_dir/cache-faults.rc"
    overall=1
fi
fault_overlay="$run_dir/fault-overlay"
mkdir "$fault_overlay"
run_step fault-overlay-prepare 30s python3 "$pack_dir/execution/prepare_overview_snapshot_faults.py" "$PWD" "$fault_overlay"
if [[ $(<"$run_dir/fault-overlay-prepare.rc") == 0 ]]; then
    run_step publication-fault-matrix 180s go test -v -timeout=60s -count=3 \
        -overlay "$fault_overlay/overview-fault-overlay.json" \
        -run '^TestPlanOverviewPublicationFaultMatrix$' ./cmd/analyze
    if ! grep -q 'phase=crash-before-rename exit=87 ' "$run_dir/publication-fault-matrix.log"; then
        printf '1\n' > "$run_dir/publication-fault-matrix.rc"
        overall=1
    fi
else
    printf 'Could not prepare the publication fault overlay.\n' > "$run_dir/publication-fault-matrix.log"
    printf '1\n' > "$run_dir/publication-fault-matrix.rc"
    overall=1
fi
for lock_mode in false order true; do
    budget_overlay="$run_dir/budget-$lock_mode"
    mkdir "$budget_overlay"
    run_step "budget-$lock_mode-prepare" 30s python3 \
        "$pack_dir/execution/prepare_overview_lock_budget.py" "$PWD" "$budget_overlay" "$lock_mode"
    if [[ $(<"$run_dir/budget-$lock_mode-prepare.rc") == 0 ]]; then
        run_step "budget-$lock_mode" 180s go test -v -timeout=60s -count=3 \
            -overlay "$budget_overlay/overview-budget-overlay.json" \
            -run '^TestPlanOverviewLockBudgets$' ./cmd/analyze
        if ! grep -q 'entries=900 .* busy_writer=' "$run_dir/budget-$lock_mode.log"; then
            printf '1\n' > "$run_dir/budget-$lock_mode.rc"
            overall=1
        fi
    else
        printf 'Could not prepare the contention overlay.\n' > "$run_dir/budget-$lock_mode.log"
        printf '1\n' > "$run_dir/budget-$lock_mode.rc"
        overall=1
    fi
done
run_step history-awk-budget 300s python3 "$pack_dir/execution/linux_history_awk_budget.py" "$PWD"
if ! grep -q '"stage": "rejected".*"host": "Linux"' "$run_dir/history-awk-budget.log"; then
    printf '1\n' > "$run_dir/history-awk-budget.rc"
    overall=1
fi
# The folded-directory fixture measures the current local filesystem only.
# Run on an already available btrfs or slow device when that is the target.
folded_fixture="$pack_dir/execution/linux-folded-holdout-fixture.go"
folded_target=cmd/analyze/zz_plan_linux_folded_test.go
if [[ -f "$folded_fixture" && ! -e "$folded_target" ]]; then
    cp "$folded_fixture" "$folded_target"
    run_step folded-mixed-io 180s go test -v -timeout=60s -count=3 \
        -run '^TestPlanLinuxFoldedMixedIO$' ./cmd/analyze
    if ! grep -q 'mode=cancel .*external_du_calls=1' "$run_dir/folded-mixed-io.log"; then
        printf '1\n' > "$run_dir/folded-mixed-io.rc"
        overall=1
    fi
else
    printf 'Folded-directory fixture missing or destination already exists.\n' > "$run_dir/folded-mixed-io.log"
    printf '1\n' > "$run_dir/folded-mixed-io.rc"
    overall=1
fi
run_step history-awk-holdout 180s python3 "$pack_dir/execution/history_ring_holdout.py" \
    "$PWD" "$pack_dir/execution/linux-history-ring-experiment.patch" "$run_dir/history-awk-holdout-expectations.json"
if ! grep -q '"unsealed_implementation": "intentional-dropped-operation"' "$run_dir/history-awk-holdout.log"; then
    printf '1\n' > "$run_dir/history-awk-holdout.rc"
    overall=1
fi
exit "$overall"
