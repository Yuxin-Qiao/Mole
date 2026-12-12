set -euo pipefail
unset XDG_CONFIG_HOME XDG_CACHE_HOME XDG_DATA_HOME XDG_STATE_HOME
test "$(uname -m)" = "$EXPECTED_ARCH"
uname -sm
go version
fixtures="$PWD/.github/five"
base=c1c38bfd
for item in resize status; do
  case "$item" in
    resize) pkg=analyze; pattern=TestResizeKeepsSelectedFileOnScreen ;;
    status) pkg=status; pattern=TestParseArgsRejectsBadInvocations ;;
  esac
  for phase in red green; do
    target="$RUNNER_TEMP/$item-$phase"
    git worktree add --detach "$target" "$base"
    if [[ "$phase" == red ]]; then
      git -C "$target" apply "$fixtures/$item-tests.patch"
      if (cd "$target" && go test "./cmd/$pkg" -count=1 -v -run "^$pattern$") > "$target.log" 2>&1; then
        cat "$target.log"
        exit 1
      fi
      cat "$target.log"
      grep -q "^--- FAIL: $pattern " "$target.log"
    else
      git -C "$target" apply "$fixtures/$item.patch"
      (cd "$target" && go test "./cmd/$pkg" -count=1 -v -run "^$pattern$") | tee "$target.log"
      grep -q "^--- PASS: $pattern " "$target.log"
      (cd "$target" && go test ./cmd/... ./internal/... && go vet ./cmd/... ./internal/...)
    fi
  done
done
(cd "$RUNNER_TEMP/resize-green" && go build -o "$RUNNER_TEMP/analyze" ./cmd/analyze)
(cd "$RUNNER_TEMP/status-green" && go build -o "$RUNNER_TEMP/status" ./cmd/status)
python3 "$fixtures/probe.py" "$RUNNER_TEMP/analyze" "$RUNNER_TEMP/status"
