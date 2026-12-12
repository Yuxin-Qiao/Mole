#!/bin/bash
set -euo pipefail
unset XDG_CONFIG_HOME XDG_CACHE_HOME XDG_DATA_HOME XDG_STATE_HOME
uname -sm
arch=$(go env GOARCH)
fixtures="$PWD/.github/audit-repairs"
git fetch --no-tags --depth=1 https://github.com/tw93/Mole.git 0658f64d74eb9838d47a653127e179186fcda66b
candidate=$(mktemp -d "$HOME/mole-linux-candidate.XXXXXX")
git archive FETCH_HEAD | tar -xf - -C "$candidate"
for patch in "$fixtures"/linux-*.patch; do (cd "$candidate" && git apply "$patch"); done
(cd "$candidate" && make build GOARCH="$arch")
status=0
(cd "$candidate" && bats --print-output-on-failure tests/) > candidate.log 2>&1 || status=$?
cat candidate.log
if [[ "$status" != 0 ]]; then
  baseline=$(mktemp -d "$HOME/mole-linux-baseline.XXXXXX")
  git archive FETCH_HEAD | tar -xf - -C "$baseline"
  (cd "$baseline" && make build GOARCH="$arch")
  (cd "$baseline" && bats --print-output-on-failure tests/) > baseline.log 2>&1 || true
  cat baseline.log
  awk '/^not ok /{sub(/^not ok [0-9]+ /,""); print}' candidate.log | LC_ALL=C sort > candidate-failures
  awk '/^not ok /{sub(/^not ok [0-9]+ /,""); print}' baseline.log | LC_ALL=C sort > baseline-failures
  test -s candidate-failures
  diff -u baseline-failures candidate-failures
  echo "Candidate and pristine baseline had identical failing cases"
  exit "$status"
fi
