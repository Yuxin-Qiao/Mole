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
  export AUDIT_REAL_FD="$(command -v fd)"
  "$AUDIT_REAL_FD" --version
  wrap=$(mktemp -d "$RUNNER_TEMP/wrap.XXXXXX")
  export AUDIT_FD_TRACE="$wrap/calls"
  cat > "$wrap/fd" <<'FD'
#!/bin/bash
printf '%s\n' "native fd" >> "$AUDIT_FD_TRACE"
exec "$AUDIT_REAL_FD" "$@"
FD
  chmod +x "$wrap/fd"
  export PATH="$wrap:$PATH"
  export MOLE_TEST_MODE=1 MOLE_DRY_RUN=1 LC_ALL=C
  for round in 1 2 3; do
    : > "$AUDIT_FD_TRACE"
    for backend in find fd; do
      HOME=$(mktemp -d "$RUNNER_TEMP/installer.XXXXXX") DRY_RUN=true bash "$fixtures/installer.sh" "$backend" > "$backend.log"
      cat "$backend.log"
      if [[ "$backend" == find ]]; then test ! -s "$AUDIT_FD_TRACE"; fi
    done
    diff -u find.log fd.log
    test "$(wc -l < "$AUDIT_FD_TRACE" | tr -d '[:space:]')" -eq 2
    echo "C04 round=$round fd_calls=2"
  done
  for use_find in 1 0; do
    : > "$AUDIT_FD_TRACE"
    home=$(mktemp -d "$RUNNER_TEMP/purge.XXXXXX")
    mkdir "$home/cache"
    HOME="$home" XDG_CACHE_HOME="$home/cache" MO_USE_FIND="$use_find" bash "$fixtures/purge.sh" > "purge-$use_find.log"
    cat "purge-$use_find.log"
    if [[ "$use_find" == 0 ]]; then test -s "$AUDIT_FD_TRACE"; fi
  done
  # fd marks directory records with a single slash; compare the production filter's output.
  for use_find in 1 0; do
    sed -n '/^actual scanner output:$/,/^synthetic double trailing slash parent:$/p' "purge-$use_find.log" > "purge-$use_find.final"
  done
  diff -u purge-1.final purge-0.final
  echo "C03 final candidate sets identical with both native backends"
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
echo "BEGIN N02 (expected red on baseline)"
if go test ./cmd/status -run '^TestAuditN02NetworkReappearance$' -count=1 -v > n02.log 2>&1; then
  cat n02.log
  echo "N02 baseline now passes"
else
  cat n02.log
  grep -Fq 'unexpected returning frame: map[eth0:2 eth1:2]' n02.log
  grep -Fq 'PASS: TestAuditN02NetworkReappearance/collection-error' n02.log
  grep -Fq 'PASS: TestAuditN02NetworkReappearance/absent-then-reset' n02.log
fi
echo "END N02"
audit A10 go test ./cmd/analyze -run '^TestAuditFoldWalkCost$' -count=1 -v
audit A10-entry python3 "$fixtures/fold_entry.py" "$checkout"
exit "$status"
