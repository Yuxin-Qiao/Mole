"""Exercise no-network cold Linux startup and real menu update-cache policy."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import termios
import time

import interactive_pty as driver

source = Path.cwd()
shell = r'''
source "$1/mole"
mole_runs_installed_tree() { return 0; }
mole_update_fetch_latest() {
    printf 'called\n' >> "$HOME/lookup"
    sleep .4
    printf '99.9.9\n'
}
dir="$MOLE_CACHE_HOME/mole"
mkdir -p "$dir"
case "$2" in
    fresh) printf '%s 86400\n' "$(date +%s)" > "$dir/update_check"; printf 99.8.8 > "$dir/update_latest";;
    expired) printf '1 86400\n' > "$dir/update_check";;
esac
printf 'LOADED\n'
interactive_main_menu
'''

def wait(active, condition, label):
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        active.pump(.02)
        if condition():
            return 1000 * (time.monotonic() - active.start)
        assert active.child_status is None, (label, active.child_status, active.raw[-1600:])
    raise AssertionError((label, active.raw[-1600:]))

with tempfile.TemporaryDirectory(prefix="mole-cold-linux-") as folder:
    root = Path(folder)
    for trial in range(6):
        order = ("fresh", "missing", "expired")
        for mode in order if trial % 2 == 0 else reversed(order):
            case = root / f"{trial}-{mode}"
            case.mkdir()
            home, temp, guard = [case / x for x in ("home", "temp", "guard")]
            env = driver.child_env(home, temp, guard)
            for tool in ("curl", "wget", "ssh"):
                guard_file = guard / tool
                guard_file.write_text('#!/bin/sh\nprintf blocked >> "$MOLE_FORBIDDEN_LOG"\nexit 97\n')
                guard_file.chmod(0o700)
            git_guard = guard / "git"
            git_guard.write_text("""#!/bin/sh
if [ "$#" -eq 5 ] && [ "$1" = -C ] && [ "$3" = rev-parse ] && [ "$4" = --short ] && [ "$5" = HEAD ]; then
    exec /usr/bin/git "$@"
fi
printf blocked >> "$MOLE_FORBIDDEN_LOG"
exit 97
""")
            git_guard.chmod(0o700)
            for label, flags in (("help", ["--help"]), ("version", ["--version"]), ("history", ["history", "--json"])):
                started = time.monotonic()
                child = subprocess.run([source / "mole", *flags], cwd=case, env=env,
                                       stdin=subprocess.DEVNULL, capture_output=True, timeout=5, check=True)
                assert child.stdout.strip()
                if label == "history":
                    json.loads(child.stdout)
                print(json.dumps(dict(trial=trial, cache=mode, command=label,
                                      ms=1000 * (time.monotonic() - started))), flush=True)
            env.update(MOLE_TEST_MODE="1", MOLE_SKIP_MAIN="1")
            receipt = {}
            with driver.session(["/bin/bash", "-c", shell, "fixture", str(source), mode],
                                env, case, "dark", receipt, None) as active:
                loaded = wait(active, lambda: b"LOADED" in active.raw, "loaded")
                frame = wait(active, lambda: b"Q Quit" in active.raw, "first frame")
                if mode == "fresh":
                    assert b"99.8.8" in active.raw
                    assert not (home / "lookup").exists()
                else:
                    assert b"99.9.9" not in active.raw
                    wait(active, lambda: (home / ".cache/mole/update_latest").exists(), "background lookup")
                    assert (home / "lookup").read_text() == "called\n"
                wait(active, lambda: not termios.tcgetattr(active.slave)[3] & termios.ICANON, "menu input")
                os.write(active.master, b"q")
                wait(active, lambda: active.child_status is not None, "menu quit")
                assert active.child_status == 0
                receipt.update(driver.tty_restoration(active.slave, active.initial_tty))
                assert receipt["termios_restored"] is True
            assert not (temp / "forbidden-exec").exists()
            print(json.dumps(dict(trial=trial, cache=mode, command="menu", loaded_ms=loaded,
                                  frame_ms=frame, receipt=receipt)), flush=True)
