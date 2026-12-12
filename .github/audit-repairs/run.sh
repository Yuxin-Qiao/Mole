#!/bin/bash
set -euo pipefail
test "$(uname -m)" = "$EXPECTED_ARCH"
unset XDG_CONFIG_HOME XDG_CACHE_HOME XDG_DATA_HOME XDG_STATE_HOME
uname -sm
go version
fixtures="$PWD/.github/audit-repairs"
baseline=$(mktemp -d "$HOME/mole-repair-base.XXXXXX")
candidate=$(mktemp -d "$HOME/mole-repair-candidate.XXXXXX")
case "$TARGET_PLATFORM" in
  macos) sha=afafcd2bba88769b827e0f2e1cea3ed01202cf83 ;;
  linux) sha=0658f64d74eb9838d47a653127e179186fcda66b ;;
esac
git fetch --no-tags --depth=1 https://github.com/tw93/Mole.git "$sha"
git archive --output="$RUNNER_TEMP/mole-base.tar" FETCH_HEAD
tar -xf "$RUNNER_TEMP/mole-base.tar" -C "$baseline"
tar -xf "$RUNNER_TEMP/mole-base.tar" -C "$candidate"
echo "Prepared isolated source at $sha"
expect_red() {
  local name=$1 marker=$2 code=0
  shift 2
  (cd "$baseline" && "$@") > "$baseline/$name.log" 2>&1 || code=$?
  cat "$baseline/$name.log"
  test "$code" -eq 1
  grep -Fq -- "$marker" "$baseline/$name.log"
  echo "EXPECTED BASELINE FAILURE $name"
}
for patch in "$fixtures/$TARGET_PLATFORM"-*.patch; do
  (cd "$baseline" && git apply --include='*/usage_test.go' --include='*/network_sample_test.go' \
    --include='*/overview_cache_process_test.go' --include='tests/history.bats' "$patch")
  (cd "$candidate" && git apply "$patch")
done
if [[ "$TARGET_PLATFORM" == linux ]]; then
  expect_red H01 UnicodeDecodeError bats --filter 'history JSON replaces malformed UTF-8' tests/history.bats
  expect_red H02 'history succeeded despite failing stage parse' bats --filter 'history exits nonzero' tests/history.bats
  expect_red L01 'code=0 continue=true' go test ./cmd/analyze -run '^TestParseArgsRejectsExtraPaths$' -count=1 -v
else
  expect_red A06 'got "100 300", want "200 300"' go test ./cmd/analyze -run '^TestOverviewSnapshotAcrossProcesses$' -count=1 -v
fi
expect_red N01-N02 'want (1, 4)' go test ./cmd/status -run '^TestNetworkRatesUseEachInterfacesLastSample$' -count=1 -v
cd "$candidate"
if [[ "$TARGET_PLATFORM" == linux ]]; then
  shellcheck -x bin/history.sh tests/history.bats
  bats tests/history.bats
  go test ./cmd/analyze -run '^TestParseArgs' -count=3 -v
  go build -o bin/analyze-go ./cmd/analyze
  python3 "$fixtures/linux-entry.py" "$candidate"
else
  go test ./cmd/analyze -run 'TestOverviewSnapshotAcrossProcesses|TestStoreOverviewSizeSkipsWriteWhenValueUnchanged' -count=3 -v
  go test -race ./cmd/analyze ./cmd/status -run 'TestOverviewSnapshotAcrossProcesses|TestNetworkRatesUseEachInterfacesLastSample' -count=1
fi
go test ./cmd/status -run '^TestNetworkRatesUseEachInterfacesLastSample$' -count=3 -v
go test ./...
go vet ./...
echo "GREEN $TARGET_PLATFORM $(uname -m)"
