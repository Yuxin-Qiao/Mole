#!/bin/bash
set -euo pipefail
test "$(uname -m)" = "$EXPECTED_ARCH"
unset XDG_CONFIG_HOME XDG_CACHE_HOME XDG_DATA_HOME XDG_STATE_HOME
uname -sm
go version
fixtures="$PWD/.github/audit-fixes"
case "$TARGET_PLATFORM" in
  mac) sha=afafcd2bba88769b827e0f2e1cea3ed01202cf83 ;;
  linux) sha=0658f64d74eb9838d47a653127e179186fcda66b ;;
esac
git fetch --no-tags --depth=1 https://github.com/tw93/Mole.git "$sha"
red=$(mktemp -d "$HOME/mole-red.XXXXXX")
green=$(mktemp -d "$HOME/mole-green.XXXXXX")
git archive FETCH_HEAD | tar -xf - -C "$red"
git archive FETCH_HEAD | tar -xf - -C "$green"
cp "$fixtures/$TARGET_PLATFORM-browse.go" "$red/cmd/analyze/home_overview_browse_test.go"
pattern='TestHomeBrowseUsesFullScanDespiteOverviewSnapshot|TestFullHomeBrowseDoesNotUseFilteredCacheSnapshot|TestFullBrowseScannersSkip|TestFoldedDirectoryFileCountKeepsDUSize'
if (cd "$red" && go test ./cmd/analyze -run '^TestHomeBrowseUsesFullScanDespiteOverviewSnapshot$' -count=3 -v) > "$red/scan.log" 2>&1; then
  cat "$red/scan.log"
  exit 1
fi
cat "$red/scan.log"
grep -F 'warm live scan got' "$red/scan.log"
grep -F 'directory JSON got' "$red/scan.log"
(cd "$green" && git apply "$fixtures/01-analyze-$TARGET_PLATFORM.patch")
if [[ "$TARGET_PLATFORM" == mac ]]; then
  (cd "$red" && git apply --include=tests/uninstall_extended.bats "$fixtures/02-uninstall-json.patch")
  if (cd "$red" && bats --filter 'JSON preserves control bytes' tests/uninstall_extended.bats) > "$red/json.log" 2>&1; then
    cat "$red/json.log"
    exit 1
  fi
  cat "$red/json.log"
  grep -F 'Invalid control character' "$red/json.log"
  (
    cd "$green"
    git apply "$fixtures/02-uninstall-json.patch"
    git apply "$fixtures/03-uninstall-perf.patch"
    shellcheck --rcfile .shellcheckrc bin/uninstall.sh tests/uninstall_extended.bats
    bats tests/uninstall_extended.bats tests/uninstall_steam_launcher.bats
  )
fi
(cd "$green" && go test ./cmd/analyze -run "$pattern" -count=3 -v)
(cd "$green" && go test ./... && go vet ./...)
