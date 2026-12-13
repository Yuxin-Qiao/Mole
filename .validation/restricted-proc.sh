#!/usr/bin/env bash
set -euo pipefail
binary=$PWD/bin/status-go
sandbox=$(mktemp -d)
mkdir "$sandbox/proc" "$sandbox/home"
for field in stat cpuinfo meminfo uptime loadavg; do
    cat "/proc/$field" > "$sandbox/proc/$field"
done
printf 'host unmapped proc directory: '
test -r /proc/net/dev
echo available
sudo unshare --mount --propagation private -- /bin/bash -euc '
    mount --bind "$1/proc" /proc
    mount -o remount,bind,ro /proc
    test ! -e /proc/net/dev
    home="$1/home"
    exec setpriv --reuid="$2" --regid="$3" --clear-groups        env HOME="$home" TMPDIR="$home" TERM=dumb MOLE_TEST_NO_AUTH=1 "$4" --json
' _ "$sandbox" "$(id -u)" "$(id -g)" "$binary" | python3 -c 'import json,sys; j=json.load(sys.stdin); assert j["memory"]["total"] > 0 and j["cpu"]["logical_cpu"] > 0 and not j["network"],j.keys(); print("read-only limited proc: usable CPU and memory, unavailable network")'
