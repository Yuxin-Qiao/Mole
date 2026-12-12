#!/bin/bash
set -euo pipefail
test "$(uname -m)" = "$EXPECTED_ARCH"
unset XDG_CONFIG_HOME XDG_CACHE_HOME XDG_DATA_HOME XDG_STATE_HOME
uname -sm
go version
fixtures="$PWD/.github/audit-closeout"
checkout=$(mktemp -d "$RUNNER_TEMP/mole-closeout.XXXXXX")
case "$TARGET_PLATFORM" in
  mac) sha=afafcd2bba88769b827e0f2e1cea3ed01202cf83 ;;
  linux) sha=0658f64d74eb9838d47a653127e179186fcda66b ;;
esac
git fetch --no-tags --depth=1 https://github.com/tw93/Mole.git "$sha"
git archive FETCH_HEAD | tar -xf - -C "$checkout"
cd "$checkout"
if [[ "$TARGET_PLATFORM" == mac ]]; then
  command -v fd
  fd --version
  bats tests/installer_fd.bats tests/installer_zip.bats
  for backend in find fd; do
    HOME=$(mktemp -d "$RUNNER_TEMP/installer.XXXXXX") DRY_RUN=true bash "$fixtures/installer.sh" "$backend" > "$backend.log"
    cat "$backend.log"
  done
  diff -u find.log fd.log
  exit
fi
status=0
audit() {
  local card="$1"
  shift
  echo "BEGIN $card"
  local rc=0
  "$@" || rc=$?
  echo "END $card rc=$rc"
  if [[ "$rc" -ne 0 ]]; then status=1; fi
}
audit Q03 go test ./...
audit Q03-vet go vet ./...
audit build go build -o bin/analyze-go ./cmd/analyze
cp "$fixtures/composite.go" cmd/analyze/audit_composite_test.go
cp "$fixtures/resize.go" cmd/analyze/audit_resize_test.go
cp "$fixtures/fold.go" cmd/analyze/audit_fold_test.go
cp "$fixtures/network.go" cmd/status/audit_network_test.go
audit R01 go test ./cmd/analyze -run 'TestAuditReturnClearsPriorNoticeAndReplacedListing|TestDirectoryCacheRejectsReplacement' -count=3 -v
audit R02 go test ./cmd/analyze -run 'TestAuditResizeWithNotice|TestResizeKeepsSelectedFileOnScreen|TestDeleteFailurePartialAndAuditWarningRenderInViews|TestFailedRescanInvalidatesListing' -count=3 -v
audit R04 python3 "$fixtures/pty_probe.py" "$checkout"
audit L01 python3 "$fixtures/analyze_cli.py" "$checkout"
audit H01-H02-H04-C07 python3 "$fixtures/history.py" "$checkout"
audit N02 go test ./cmd/status -run '^TestAuditN02NetworkReappearance$' -count=1 -v
audit A10 go test ./cmd/analyze -run '^TestAuditFoldWalkCost$' -count=1 -v
exit "$status"
