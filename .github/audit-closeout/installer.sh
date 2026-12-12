set -euo pipefail
backend="$1"
set --
source bin/installer.sh
root="$HOME/Downloads"
mkdir -p "$root/sub"
for name in 'A.PkG' 'a compound.dmg.zip' 'old.pkg.zip' 'notes.zip' 'z.mpkg' 'compound.pkg.tar.gz' 'ignore.txt'; do
    printf 'fixture\n' > "$root/$name"
done
printf 'fixture\n' > "$root/sub/space image.DmG"
/bin/dd if=/dev/zero of="$root/Sparse.ISO" bs=4096 count=1 seek=16383 2>/dev/null
# The ZIP lister resolves an executable path, so use an isolated executable stub.
cat > "$HOME/zip-list" <<'SH'
#!/bin/bash
case "${*: -1}" in
    *'a compound.dmg.zip') printf '%s\n' 'App.app/Contents/Info.plist';;
    *) printf '%s\n' 'README.txt';;
esac
SH
chmod +x "$HOME/zip-list"
ZIP_LIST_CMD=("$HOME/zip-list")
scan_all_installers() {
    scan_installers_in_path "$root" "$1" &&
    scan_installers_in_path "$root/sub" "$1"
}
if [[ "$backend" == find ]]; then
    command() {
        [[ "${1:-}:${2:-}" != -v:fd ]] || return 1
        builtin command "$@"
    }
else
    command -v fd >/dev/null || { echo 'native fd unavailable'; exit 77; }
fi
collect_installers
for idx in "${!INSTALLER_PATHS[@]}"; do
    printf 'candidate=%s logical_bytes=%s\n' "${INSTALLER_PATHS[$idx]#$root/}" "${INSTALLER_SIZES[$idx]}"
done
expected="$root/A.PkG:$root/Sparse.ISO:$root/a compound.dmg.zip:$root/sub/space image.DmG:$root/z.mpkg"
[[ "$(IFS=:; echo "${INSTALLER_PATHS[*]}")" == "$expected" ]] || exit 1
# The production preview accounting reads st_blocks; the action callback is a recorder.
mole_delete() { printf 'mock_preview=%s\n' "${1#$root/}"; }
build_installer_delete_plan 1
execute_installer_delete_plan
blocks=$(/usr/bin/stat -f %b "$root/Sparse.ISO")
printf 'sparse logical=%s blocks=%s allocation=%s estimated=%s\n' "${INSTALLER_SIZES[1]}" "$blocks" "$((blocks*512))" "$estimated_freed_bytes"
[[ "$estimated_freed_bytes" == "$((blocks*512))" && "$estimated_freed_bytes" -lt "${INSTALLER_SIZES[1]}" && -f "$root/Sparse.ISO" ]]
