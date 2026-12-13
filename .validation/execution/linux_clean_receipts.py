"""Compare Linux Clean's exit, terminal and History on strictly scoped fixtures."""
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("checkout", type=Path)
parser.add_argument("--bash", default=shutil.which("bash"))
options = parser.parse_args()
assert os.geteuid() != 0

clean = r'''
set -euo pipefail
SCRIPT_DIR=$1
set -- "${@:2}"
source "$SCRIPT_DIR/bin/clean.sh"
_MOLE_MOUNTINFO="$HOME/mountinfo"
mole_rule_paths_kb() { printf '%d\n' "$(($# * 16))"; }
prompt_for_system_clean() { :; }
clean_system() { :; }
clean_trash() { :; }
report_unknown_caches() { :; }
get_free_space_kb() { printf '0\n'; }
clean_user_rules() {
    clean_rule 'Fixture cache' "$HOME/.cache/fixture" ""
    clean_rule 'Keep separate' "$HOME/.cache/whitelisted" ""
    clean_rule 'Protected store' "$HOME/.cache/protected/Service Worker" ""
}
if [[ "$FIXTURE_HOST" == Darwin ]]; then
    readlink() {
        if [[ "$1" == -e ]]; then
            [[ "$#" -eq 3 && "$2" == -- && -e "$3" ]] || return 1
            /usr/bin/readlink -f -- "$3"
        else
            /usr/bin/readlink "$@"
        fi
    }
    stat() {
        [[ "$1" == -c && "$3" == -- ]] || return 90
        local field
        case "$2" in
            %d) field=%d ;;
            %s) field=%z ;;
            *) return 90 ;;
        esac
        shift 3
        /usr/bin/stat -f "$field" "$@"
    }
fi
rm() {
    [[ "$#" -eq 4 && "$1" == -rf && "$2" == --one-file-system && "$3" == -- ]] || return 91
    case "$4" in
        "$HOME/.cache/fixture/first"|"$HOME/.cache/fixture/second") ;;
        *) printf 'Unexpected cleanup path\n' >&2; return 91 ;;
    esac
    [[ ! -L "$4" && ! -L "${4%/*}" ]] || return 91
    if [[ "$FIXTURE_HOST" == Darwin ]]; then
        /bin/rm -rf -- "$4"
    else
        /bin/rm "$@"
    fi
}
main
'''

checkout = options.checkout.resolve()
host = platform.system()
tmp_parent = "/private/tmp" if host == "Darwin" else "/tmp"
with tempfile.TemporaryDirectory(prefix="mole-linux-clean-rc-", dir=tmp_parent) as folder:
    for mode in ("preview", "success", "partial", "all-refused", "log-is-directory", "whole-command-refused"):
        home = Path(folder) / mode
        cache = home / ".cache"
        first = cache / "fixture/first"
        second = cache / "fixture/second"
        whitelisted = cache / "whitelisted/keep"
        protected = cache / "protected/Service Worker/ScriptCache"
        for target in (first, second, whitelisted, protected):
            target.mkdir(parents=True)
            (target / "data").write_bytes(b"fixture\n")
        (home / ".config/mole").mkdir(parents=True)
        (home / ".config/mole/whitelist").write_text("Keep separate\n")
        (home / "mountinfo").write_text("31 0 0:23 / / rw - fixture fixture rw\n")
        lock_dirs = []
        if mode in ("partial", "all-refused"):
            lock_dirs = [second] if mode == "partial" else [first, second]
        if mode == "whole-command-refused":
            lock_dirs = [cache]

        log = home / ".local/state/mole/operations.log"
        if mode == "log-is-directory":
            log.mkdir(parents=True)
        env = dict(HOME=str(home), PATH="/usr/bin:/bin:/usr/sbin:/sbin", TERM="dumb",
                   LC_ALL="C", MOLE_TEST_NO_AUTH="1", FIXTURE_HOST=host)
        command = [options.bash, "-c", clean, "fixture", str(checkout)]
        if mode == "preview":
            command.append("--dry-run")
        for path in lock_dirs:
            path.chmod(0o500)
        try:
            result = subprocess.run(command, env=env, cwd=home, stdin=subprocess.DEVNULL,
                                    text=True, capture_output=True, timeout=8)
        finally:
            for path in lock_dirs:
                path.chmod(0o700)
        expected = {
            "preview": (0, "Potential space: 33KB", True, True, {}),
            "success": (0, "Removed: 33KB", False, False, {"first": "removed", "second": "removed"}),
            "partial": (0, "Removed: 16KB", False, True, {"first": "removed", "second": "failed"}),
            "all-refused": (0, "System was already clean", True, True, {"first": "failed", "second": "failed"}),
            "log-is-directory": (0, "Removed: 33KB", False, False, {}),
            "whole-command-refused": (1, "Nothing was removed.", True, True, {}),
        }
        returncode, summary, keep_first, keep_second, operations = expected[mode]
        terminal = result.stdout + result.stderr
        assert result.returncode == returncode and summary in terminal, (mode, result)
        assert (first.exists(), second.exists()) == (keep_first, keep_second), (mode, result)
        assert whitelisted.is_dir() and protected.is_dir()
        hist = subprocess.run([options.bash, str(checkout / "bin/history.sh"), "--json"],
                              env={**env, "SCRIPT_DIR": str(checkout)}, cwd=home,
                              stdin=subprocess.DEVNULL, text=True, capture_output=True, timeout=8)
        assert hist.returncode == 0 and not hist.stderr, (mode, hist)
        history = json.loads(hist.stdout)
        assert {Path(row["path"]).name: row["action"] for row in history["operations"]} == operations
        assert len(history["operations"]) == len(operations)
        assert len(history["sessions"]) == int(bool(operations))
        if operations:
            assert all(row["run_id"] == history["sessions"][0]["run_id"] for row in history["operations"])
        warnings = result.stderr.count("operations.log")
        assert warnings == (2 if mode == "log-is-directory" else 0), (mode, result.stderr)
        print(json.dumps(dict(host=host, mode=mode, exit=result.returncode, terminal=summary,
                              preserved_targets=[name for name, keep in (("first", keep_first), ("second", keep_second)) if keep],
                              history=operations, raw_log_errors=warnings)), flush=True)
