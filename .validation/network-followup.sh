#!/usr/bin/env bash
set -euo pipefail
out=$1
mkdir -p "$out"
{ uname -sm; go version; git rev-parse HEAD^; } > "$out/platform.txt"
export MOLE_TEST_NO_AUTH=1 GOTOOLCHAIN=local TERM=dumb
export GOMODCACHE="$(go env GOMODCACHE)"
origin=$PWD
export HOME="$(mktemp -d)"
unset XDG_CONFIG_HOME XDG_CACHE_HOME XDG_DATA_HOME XDG_STATE_HOME
for mode in base variant; do
  src="$(mktemp -d "$RUNNER_TEMP/network-$mode.XXXXXX")"
  git archive HEAD^ | tar -x -C "$src"
  cp .validation/network-followup.go "$src/cmd/status/plan_network_followup_test.go"
  (
    cd "$src"
    if [[ $mode == variant ]]; then
      python3 "$origin/.validation/share-network.py"
      gofmt -w cmd/status/metrics{,_network}.go
      export PLAN_NETWORK_CANDIDATE=1
    fi
    go test -v -count=3 -run '^TestFollowupNetworkReads$' ./cmd/status
    go test ./cmd/status
  ) > "$out/$mode-tests.log" 2>&1 || {
    printf '1\n' > "$out/$mode-tests.rc"
    exit 1
  }
  printf '0\n' > "$out/$mode-tests.rc"
  cd "$src"
  go test -c -o "$out/$mode.test" ./cmd/status > "$out/$mode-build.log" 2>&1
  cd "$origin"
done
for trial in 1 2 3 4 5; do
  modes=(base variant)
  if ((trial % 2 == 0)); then modes=(variant base); fi
  for mode in "${modes[@]}"; do
    GOMAXPROCS=1 "$out/$mode.test" -test.run '^$' -test.bench '^BenchmarkFollowupRealFullCollection$' -test.benchmem -test.benchtime=500ms > "$out/$mode-bench-$trial.log" 2>&1
  done
done
