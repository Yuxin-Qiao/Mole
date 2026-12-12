set -euo pipefail
unset XDG_CONFIG_HOME XDG_CACHE_HOME XDG_DATA_HOME XDG_STATE_HOME
test "$(uname -m)" = "$EXPECTED_ARCH"
uname -sm
go version
fixtures="$PWD/.github/verify-followups"
git fetch --no-tags https://github.com/tw93/Mole.git refs/pull/2380/head:refs/mole-review/2380
test "$(git rev-parse refs/mole-review/2380)" = 9adf97426acabddecf2e7541bdfe6e0b328d2699
for item in nav trash links; do
  base=c1c38bfd
  case "$item" in
    nav) base=refs/mole-review/2380; regression=TestFailedRescanInvalidatesListing ;;
    trash) regression=TestDeleteFailurePartialAndAuditWarningRenderInViews ;;
    links) regression=TestOldDownloadsCountsHardlinksOnce ;;
  esac
  for phase in red green; do
    target="$RUNNER_TEMP/$item-$phase"
    git worktree add --detach "$target" "$base"
    if [[ "$phase" == red ]]; then
      git -C "$target" apply "$fixtures/$item-tests.patch"
      if (cd "$target" && go test ./cmd/analyze -count=1 -v -run "^$regression$") > "$target.log" 2>&1; then
        cat "$target.log"
        exit 1
      fi
      cat "$target.log"
      grep -q "^--- FAIL: $regression " "$target.log"
    else
      git -C "$target" apply "$fixtures/$item.patch"
      (cd "$target" && go test ./cmd/analyze -count=1 -v -run "^($regression|TestFailedDirectoryScanDropsStaleRows)$") | tee "$target.log"
      grep -q "^--- PASS: $regression " "$target.log"
      if grep -Eq '^ *--- SKIP:' "$target.log"; then exit 1; fi
      (cd "$target" && go test ./cmd/... ./internal/... && go vet ./cmd/... ./internal/...)
    fi
  done
done
