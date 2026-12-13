"""Exercise Linux inventory parsing with fake package managers and scoped fixtures."""
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile
import time

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("checkout", type=Path)
parser.add_argument("--bash", default=shutil.which("bash"))
options = parser.parse_args()

package_stub = r'''#!/bin/bash
manager=${0##*/}
printf '%s %s\n' "$manager" "${1:-}" >> "$PROBE_LOG"
case "$manager:$1" in
    pacman:-Qqe) printf 'fixture\n'; exit 0 ;;
    pacman:-Qqm) exit 0 ;;
    apt-mark:showmanual) printf 'fixture\n'; exit 0 ;;
    pacman:-Qi) printf 'Name: fixture\nInstalled Size: 4 KiB\n'; exit 0 ;;
    dpkg-query:-W) printf 'fixture\t4\n'; exit 0 ;;
    pacman:-Qo|dpkg-query:-S|snap:list|flatpak:list)
        if [[ "$PROBE_MODE" == busy ]]; then sleep 0.12; exit 124; fi
        if [[ "$PROBE_MODE" == empty ]]; then exit 0; fi
        case "$manager" in
            pacman) printf '%s is owned by fixture 1\n' "$2" ;;
            dpkg-query) printf 'fixture: %s\n' "$3" ;;
            snap) printf 'fixture 1 10 stable sample -\n' ;;
            flatpak) printf 'org.mole.Fixture\tFixture\tuser\n' ;;
        esac
        [[ "$PROBE_MODE" == complete ]]
        ;;
    *) exit 90 ;;
esac
'''
launch = r'''
source "$1"
mole_c() { LC_ALL=C LANG=C "$@"; }
mole_path_kb() { [[ "$1" == "$MOLE_DATA_HOME/flatpak/app/org.mole.Fixture" ]] || return 92; printf '4\n'; }
MOLE_SYS_APPS_DIR="$HOME/apps"
MOLE_SNAP_DESKTOP_DIR="$HOME/snapdesktop"
MOLE_SNAP_SNAPS_DIR="$HOME/snaps"
MOLE_DATA_HOME="$HOME/data"
case "$2" in
    pacman) _inventory_pacman ;;
    apt) _inventory_apt ;;
    snap) _inventory_snap ;;
    flatpak) _inventory_flatpak ;;
esac
'''

with tempfile.TemporaryDirectory(prefix="mole-linux-inventory-") as directory:
    root = Path(directory).resolve()
    home, support, managers = (root / name for name in ("home", "support", "managers"))
    for path in (home, support, managers):
        path.mkdir()
    for name in ("awk", "basename", "cut", "grep", "head", "id", "sleep", "tr", "sed"):
        (support / name).symlink_to(shutil.which(name))
    fixtures = {
        "getent": "#!/bin/sh\nexit 2\n",
        "timeout": '#!/bin/sh\nshift\nexec "$@"\n',
        "stat": '#!/bin/sh\n[ "$1 $2 $3" = "-c %s --" ] && wc -c < "$4"\n',
    }
    (support / "wc").symlink_to(shutil.which("wc"))
    for name, contents in fixtures.items():
        (support / name).write_text(contents)
        (support / name).chmod(0o700)
    for name in ("pacman", "apt-mark", "dpkg-query", "snap", "flatpak"):
        tool = managers / name
        tool.write_text(package_stub)
        tool.chmod(0o700)
    (managers / "apt-get").write_text("#!/bin/sh\nexit 90\n")
    (managers / "apt-get").chmod(0o700)

    desktop = "[Desktop Entry]\nName=Fixture\nExec=fixture\n"
    for name in ("apps/fixture.desktop", "snapdesktop/fixture_main.desktop", "snaps/fixture_10.snap"):
        path = home / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(desktop if path.suffix == ".desktop" else "0" * 4096)
    expected = {
        "pacman": "pacman\tfixture\tFixture\t4\tfixture\tfixture\tsystem",
        "apt": "apt\tfixture\tFixture\t4\tfixture\tfixture\tsystem",
        "snap": "snap\tfixture\tFixture\t4\tfixture_main\tfixture\tsystem",
        "flatpak": "flatpak\torg.mole.Fixture\tFixture\t4\torg.mole.Fixture\torg.mole.Fixture\tuser",
    }
    log = root / "calls"
    source = options.checkout.resolve() / "lib/uninstall/inventory.sh"
    for manager in expected:
        for mode in ("missing", "empty", "busy", "partial", "complete"):
            log.write_text("")
            env = dict(HOME=str(home), PATH=str(support) if mode == "missing" else f"{support}:{managers}",
                       PROBE_MODE=mode, PROBE_LOG=str(log), LC_ALL="C")
            start = time.monotonic()
            proc = subprocess.run([options.bash, "-c", launch, "fixture", str(source), manager],
                                  env=env, text=True, capture_output=True, timeout=4)
            elapsed = (time.monotonic() - start) * 1000
            assert proc.returncode == 0 and not proc.stderr, (manager, mode, proc)
            calls = log.read_text().splitlines()
            assert bool(calls) == (mode != "missing"), (manager, mode, calls)
            output = proc.stdout.rstrip("\n")
            if mode == "complete":
                assert output == expected[manager], (manager, mode, output)
            elif mode == "partial":
                expected_partial = "" if manager == "snap" else expected[manager]
                assert output == expected_partial, (manager, mode, output)
            else:
                assert not output, (manager, mode, output)
            print(json.dumps(dict(host=platform.system(), manager=manager, mode=mode,
                                  emitted_row=bool(output), calls=calls,
                                  elapsed_ms=round(elapsed, 3))), flush=True)
