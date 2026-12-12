set -euo pipefail
unset XDG_CONFIG_HOME XDG_CACHE_HOME XDG_DATA_HOME XDG_STATE_HOME
test "$(uname -m)" = "$EXPECTED_ARCH"
uname -sm
go version
fixtures="$PWD/.github/identity"
for phase in red green; do
 target="$RUNNER_TEMP/$phase"
 git worktree add --detach "$target" c1c38bfd
 if [[ "$phase" == red ]]; then
  cp "$fixtures/cache_identity_test.go" "$target/cmd/analyze/"
  if (cd "$target" && go test ./cmd/analyze -run '^TestDirectoryCacheRejectsReplacement$' -v -count=1) > "$target.log" 2>&1; then
   cat "$target.log"
   exit 1
  fi
  cat "$target.log"
  grep -q 'current cache accepted the replaced directory' "$target.log"
  grep -q '^    --- FAIL: TestDirectoryCacheRejectsReplacement/0s' "$target.log"
  grep -q '^    --- FAIL: TestDirectoryCacheRejectsReplacement/-1h0m0s' "$target.log"
 else
  git -C "$target" apply "$fixtures/linux.patch"
  (cd "$target" && go test ./cmd/analyze -run '^TestDirectoryCacheRejectsReplacement$' -v -count=1 | tee "$target.log")
  grep -q '^--- PASS: TestDirectoryCacheRejectsReplacement ' "$target.log"
  (cd "$target" && go test ./cmd/... ./internal/... && go vet ./cmd/... ./internal/...)
 fi
done
