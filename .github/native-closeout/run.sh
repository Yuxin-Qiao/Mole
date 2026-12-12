#!/bin/bash
# Run from an isolated Linux checkout. Pass a writable artifact directory.
set -euo pipefail
[[ "$(uname -s)" == Linux && "$EUID" -ne 0 ]] || { echo "Use a native Linux host as a regular user." >&2; exit 1; }
artifact_dir="$(realpath "$1")"
[[ -d "$artifact_dir" ]]
export TERM=xterm-256color MOLE_TEST_NO_AUTH=1
# Fixtures establish their own HOME and XDG state.
unset XDG_CONFIG_HOME XDG_CACHE_HOME XDG_DATA_HOME XDG_STATE_HOME
run_check() {
  local label="$1" status=0
  shift
  "$@" > "$artifact_dir/$label.log" 2>&1 || status=$?
  printf '%s\t%s\n' "$label" "$status" >> "$artifact_dir/exits.tsv"
  return "$status"
}
native_arch="$(go env GOHOSTARCH)"
{
  uname -sm
  go env GOHOSTARCH GOARCH
  shellcheck --version
  git rev-parse HEAD
  git status --short
} > "$artifact_dir/context.txt"
run_check build make build "GOARCH=$native_arch"
file bin/{trash,status,analyze}-go >> "$artifact_dir/context.txt"
failed=0
run_check go go test ./cmd/... ./internal/... || failed=1
run_check vet go vet ./... || failed=1
# Ubuntu's ShellCheck emits informational notices in unchanged upstream files.
# Keep warnings and errors across the full tree and lint the changed script at full severity.
run_check shellcheck-history shellcheck -x bin/history.sh || failed=1
run_check shellcheck shellcheck --severity=warning -x mole mo install.sh bin/*.sh lib/*/*.sh scripts/*.sh || failed=1
run_check bats bats tests/ || failed=1
exit "$failed"
