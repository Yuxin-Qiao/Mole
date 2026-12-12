set -euo pipefail
unset XDG_CONFIG_HOME XDG_CACHE_HOME XDG_DATA_HOME XDG_STATE_HOME
test "$(uname -m)" = "$EXPECTED_ARCH"
uname -sm
fixtures="$PWD/.github/five"
git fetch --no-tags https://github.com/tw93/Mole.git refs/pull/2378/head:refs/mole-review/2378
test "$(git rev-parse refs/mole-review/2378)" = a07c3f3689e12ba4ee27538c9c94579b4d2a5b91
target="$RUNNER_TEMP/combined"
git worktree add --detach "$target" refs/mole-review/2378
git -C "$target" apply "$fixtures/after-2378.patch"
git -C "$target" apply "$fixtures/all-resize.patch"
cp "$fixtures/all_resize_test.go" "$target/cmd/analyze/resize_test.go"
cp "$fixtures/cache_navigation_test.go" "$target/cmd/analyze/"
cd "$target"
pattern='^Test(ResizeKeepsSelectedFileOnScreen|FailedRescanInvalidatesListing|FailedDirectoryScanDropsStaleRows|DeleteFailurePartialAndAuditWarningRenderInViews|OldDownloadsCountsHardlinksOnce|OldDownloadsOverviewCountsAllocatedBytesOfSparseFiles|FoldedDirectoryFileCountKeepsDUSize|LoadCacheRefusesRecentEntryAfterDirectoryChanges|ScanPathConcurrentRescansChangedChildCache|ManualRefreshBypassesNestedSubdirCache|LiveScanRejectsOlderSamePathStart|LiveScanRejectsDelayedStartedRequest|CachedScanRejectsSupersededResult|ProbeBackdatedDirectoryReplacement)$'
go test ./cmd/analyze -run "$pattern" -count=1 -v
go test ./cmd/analyze -run '^$' -bench '^BenchmarkCachedReentry$' -benchtime=200ms -count=5 -benchmem
go test ./cmd/... ./internal/...
go vet ./cmd/... ./internal/...
