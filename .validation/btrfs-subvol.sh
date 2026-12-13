#!/usr/bin/env bash
set -euo pipefail
scratch=$(mktemp -d)
volume="$scratch/volume"
root="$volume/home/projects"
mounted_child="$root/node_modules/pkg"
mkdir "$volume"
btrfs_mounted=false
child_mounted=false
cleanup() {
    if "$child_mounted"; then sudo umount "$mounted_child"; fi
    if "$btrfs_mounted"; then sudo umount "$volume"; fi
}
trap cleanup EXIT
truncate -s 256M "$scratch/disk"
mkfs.btrfs -q "$scratch/disk"
sudo mount -o loop "$scratch/disk" "$volume"
btrfs_mounted=true
sudo chown "$(id -u):$(id -g)" "$volume"
btrfs subvolume create "$volume/visible"
mkdir -p "$mounted_child" "$root/node_modules/.snapshots"
head -c 8192 /dev/urandom > "$volume/visible/data"
ln "$volume/visible/data" "$volume/visible/data-copy"
sync -f "$volume/visible/data"
btrfs subvolume snapshot -r "$volume/visible" "$root/node_modules/.snapshots/retained"
source=$(findmnt -n -o SOURCE --target "$volume")
sudo mount -t btrfs -o subvol=visible "${source%%\[*}" "$mounted_child"
child_mounted=true
findmnt -n -o TARGET,SOURCE,FSTYPE,FSROOT --target "$mounted_child"
sudo btrfs subvolume list "$volume"
stat -c 'device=%d inode=%i blocks=%b %n' "$mounted_child/data" "$mounted_child/data-copy" "$root/node_modules/.snapshots/retained/data"
mkdir "$scratch/bin"
cat > "$scratch/bin/du" <<'SH'
#!/bin/sh
printf '%s\n' "$*" >> "$MOLE_VALIDATION_DU_LOG"
exit 1
SH
chmod 700 "$scratch/bin/du"
export MOLE_TEST_NO_AUTH=1 HOME="$volume/home" XDG_CONFIG_HOME="$scratch/config" XDG_CACHE_HOME="$scratch/cache"
export MOLE_VALIDATION_DU_LOG="$scratch/du.log"
for mode in normal fallback; do
    for trial in 1 2 3; do
        if [[ $mode == fallback ]]; then
            PATH="$scratch/bin:$PATH" ./mole analyze --json -- "$root"
        else
            ./mole analyze --json -- "$root"
        fi > "$scratch/result.json"
        python3 - "$scratch/result.json" "$mounted_child/data" "$mode" "$trial" <<'PY'
import json, os, sys
path, file, mode, trial = sys.argv[1:]
with open(path, encoding='utf-8') as f:
    result = json.load(f)
st = os.stat(file)
expected = min(st.st_size, st.st_blocks * 512)
assert expected == 8192
assert (result["total_files"], result["total_size"]) == (2, expected), result
print(json.dumps(dict(mode=mode, trial=int(trial), files=2, allocated=expected)))
PY
    done
done
test "$(wc -l < "$MOLE_VALIDATION_DU_LOG")" -ge 3
