#!/usr/bin/env python3
"""Compare the real macOS Mole Analyze and Status interactive routes on a PTY."""

import sys

sys.dont_write_bytecode = True

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import errno
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import pty
import re
import select
import shlex
import shutil
import signal
import struct
import subprocess
import tempfile
import termios
import time

from vt_screen import CSI, THEMES, Terminal


FROZEN_REV = "014740b753b7af8f81cb9d1e7b12875f17bc58cb"
COLUMNS, ROWS = 132, 44
STEP_TIMEOUT = 10
ROOT_ROWS = ("zulu-dir", "bravo-dir", "alpha.dat")
CHILD_FILES = ("bravo-payload.dat", "zulu-payload.dat")
CAT = "/\\_/\\"
SYSTEM_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
SESSION_KEYS = {b"q", b"\x03", b"\x1b", b"\r", b" ", b"/", b"alpha", b"t", b"j", b"k", b"c",
                CSI + b"A", CSI + b"B", CSI + b"D"}
# Keep the controlling session alive after Mole exits so macOS doesn't revoke
# the slave before the driver can inspect its restored termios settings.
KEEPER = """\
import os, signal, subprocess, sys
signal.signal(signal.SIGINT, lambda *args: None)
status_fd, release_fd = map(int, sys.argv[1:3])
os.write(status_fd, b"ready")
if os.read(release_fd, 1) != b"1":
    sys.exit(1)
status = subprocess.run(sys.argv[3:]).returncode
os.write(status_fd, str(status).encode())
os.close(status_fd)
os.read(release_fd, 1)
"""


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def own_terminal():
    os.setsid()
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)


def tty_changes(before, after):
    labels = ("input_flags", "output_flags", "control_flags", "local_flags", "ispeed", "ospeed", "cc")
    changes = {}
    for label, initial, final in zip(labels, before, after):
        if initial != final:
            changes[label] = [repr(initial), repr(final)]
    return changes


def tty_restoration(slave, initial):
    try:
        restored = termios.tcgetattr(slave)
    except termios.error as error:
        if error.args[0] not in (errno.ENOTTY, errno.EINVAL):
            raise
        return {"termios_restored": None, "termios_probe_error": str(error)}
    raw_changes = tty_changes(initial, restored)
    # Darwin sets PENDIN (retype pending input) on return to canonical mode.
    # It is line discipline state, not part of the application's settings.
    initial, restored = list(initial), list(restored)
    initial[3] &= ~termios.PENDIN
    restored[3] &= ~termios.PENDIN
    changes = tty_changes(initial, restored)
    return {"termios_restored": not changes, "termios_changes": changes,
            "termios_raw_changes": raw_changes}


class Session:
    def __init__(self, master, slave, process, status_fd, terminal, receipt, initial_tty):
        self.master, self.slave, self.process = master, slave, process
        self.status_fd = status_fd
        self.child_status = None
        self.terminal, self.receipt = terminal, receipt
        self.start = time.monotonic()
        self.initial_tty = initial_tty
        self.initial_screen = terminal.lines
        self.initial_cursor = terminal.x, terminal.y
        self.raw = bytearray()
        self.eof = False

    def pump(self, maximum):
        descriptors = [] if self.eof else [self.master]
        if self.child_status is None:
            descriptors.append(self.status_fd)
        if not descriptors:
            return False
        ready, _, _ = select.select(descriptors, [], [], maximum)
        if self.status_fd in ready:
            status = os.read(self.status_fd, 16)
            require(status, "PTY keeper exited without reporting the Mole command status")
            self.child_status = int(status)
        if self.master not in ready:
            return False
        try:
            chunk = os.read(self.master, 65536)
        except OSError as error:
            if error.errno != errno.EIO:
                raise
            chunk = b""
        if not chunk:
            self.eof = True
            return False
        self.raw.extend(chunk)
        replies = self.terminal.feed(chunk)
        if replies:
            os.write(self.master, replies)
        return True

    def ready(self):
        flags = termios.tcgetattr(self.slave)[3]
        return self.terminal.alt and not (flags & (termios.ICANON | termios.ECHO))

    def await_screen(self, description, condition, *, key=None):
        observation = {"step": description}
        if key is not None:
            self.send(key)
            observation["key_hex"] = key.hex()
        deadline = time.monotonic() + STEP_TIMEOUT
        while time.monotonic() < deadline:
            self.pump(0.05)
            require(self.child_status is None and self.process.poll() is None,
                    f"child exited before {description} ({self.child_status})")
            terminal = self.terminal
            require(not terminal.unsupported, f"unhandled terminal controls: {sorted(terminal.unsupported)}")
            if self.ready() and not terminal.pending and 2026 not in terminal.modes:
                screen = terminal.lines
                require(not any("Move to Trash:" in line or "Moving to Trash" in line for line in screen),
                        "unexpected Trash UI")
                details = condition(screen)
                if details is not None:
                    observation.update(details)
                    observation["elapsed_ms"] = round((time.monotonic() - self.start) * 1000, 1)
                    self.receipt["steps"].append(observation)
                    return
        raise AssertionError(f"no matching visible state for {description}")

    def send(self, key):
        require(key in SESSION_KEYS and self.ready(), f"unsafe key or half-initialized PTY: {key!r}")
        os.write(self.master, key)

    def finish(self, key):
        self.send(key)
        self.receipt["exit_key_hex"] = key.hex()
        deadline = time.monotonic() + STEP_TIMEOUT
        while self.child_status is None and time.monotonic() < deadline:
            self.pump(0.05)
        require(self.child_status is not None, "quit key did not stop the router")
        while self.pump(0.05):
            pass
        terminal = self.terminal
        result = {
            "status": self.child_status,
            "alternate_screen_entered": terminal.stats["alt_enter"],
            "alternate_screen_left": terminal.stats["alt_leave"],
            "alternate_screen_still_active": terminal.alt,
            "primary_text_restored": terminal.lines == self.initial_screen,
            "primary_cursor_position_restored": (terminal.x, terminal.y) == self.initial_cursor,
            "cursor_visible": terminal.cursor_visible,
            "cursor_hide_emitted": terminal.stats["cursor_hide"] > 0,
            "cursor_show_emitted": terminal.stats["cursor_show"] > 0,
            **tty_restoration(self.slave, self.initial_tty),
            "default_colors_restored": terminal.colors == terminal.initial_colors,
            "sync_output_ended": 2026 not in terminal.modes,
            "bracketed_paste_reset": 2004 not in terminal.modes,
        }
        self.receipt["exit"] = result
        if sys.platform == "linux" and not result["primary_text_restored"]:
            self.receipt["primary_before_nonempty_rows"] = sum(bool(row.strip()) for row in self.initial_screen)
            self.receipt["primary_after_nonempty_rows"] = sum(bool(row.strip()) for row in terminal.lines)
        require(result["status"] == 0, f"interactive exit was {result['status']}")
        require(result["alternate_screen_entered"] == result["alternate_screen_left"] == 1
                and not terminal.alt and result["primary_text_restored"]
                and result["primary_cursor_position_restored"] and result["cursor_visible"]
                and result["cursor_hide_emitted"] and result["cursor_show_emitted"]
                and result["termios_restored"] is not False and result["default_colors_restored"]
                and result["sync_output_ended"] and result["bracketed_paste_reset"],
                f"incomplete terminal restoration: {result}")
        require(not terminal.unsupported and not terminal.pending and not terminal.decoder.getstate()[0],
                "unparsed terminal output at exit")


@contextmanager
def session(argv, env, workdir, theme, receipt, trace):
    master, slave = pty.openpty()
    status_read, status_write = os.pipe()
    release_read, release_write = os.pipe()
    process = None
    active = None
    terminal = Terminal(COLUMNS, ROWS, theme)
    terminal.feed(b"fixture shell\r\nfixture$ ")
    try:
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLUMNS, 0, 0))
        keeper_args = [sys.executable, "-B", "-c", KEEPER, str(status_write), str(release_read), *argv]
        try:
            process = subprocess.Popen(keeper_args, cwd=workdir, env=env, stdin=slave, stdout=slave,
                stderr=slave, preexec_fn=own_terminal, pass_fds=(status_write, release_read))
        finally:
            os.close(status_write)
            os.close(release_read)
        require(select.select([status_read], [], [], 3)[0] and os.read(status_read, 16) == b"ready",
                "PTY keeper failed to acquire a controlling terminal")
        # The initial sample is after the session acquires the slave and before Mole starts.
        initial_tty = termios.tcgetattr(slave)
        active = Session(master, slave, process, status_read, terminal, receipt, initial_tty)
        os.write(release_write, b"1")
        yield active
    finally:
        os.close(release_write)
        os.close(status_read)
        if active is not None and active.child_status is not None:
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
        if process is not None and process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait(timeout=3)
        os.close(slave)
        os.close(master)
        if active is not None:
            receipt["terminal_replies"] = terminal.replies
            receipt["terminal_counts"] = dict(terminal.stats)
            receipt["alternate_screen_and_cursor_sequences"] = terminal.screen_sequences
            receipt["router_osc7501"] = terminal.router_states
            receipt["wire_sha256"] = sha256(active.raw).hexdigest()
            receipt["wire_bytes"] = len(active.raw)
            if trace is not None:
                trace.write_bytes(active.raw)
                trace.with_suffix(".screen.txt").write_text("\n".join(terminal.lines), encoding="utf-8")


def stable_directory(lines, target, entries):
    header = next((line for line in lines if line.startswith("Analyze Disk")), "")
    return target in header and "Total:" in header and all(
        any(name in line and re.search(r"\d+\.", line) for line in lines) for name in entries
    ) and not any("Scanning" in line or "Showing cached results" in line for line in lines)


def selected(lines, name):
    return any(line.lstrip().startswith("▶") and name in line for line in lines)


def swatches(terminal, anchors):
    evidence = {}
    for label, token, row in anchors:
        if row is None:
            row = next((index for index, line in enumerate(terminal.lines) if token in line), None)
        require(row is not None and token in terminal.lines[row], f"missing color sample {label}")
        evidence[label] = terminal.style_at(row, token)
        require(evidence[label], f"empty color sample {label}")
    return evidence


def exercise_analyze(pty_session, theme, root):
    s = pty_session
    root_name = root.name

    def root_scan(lines):
        if stable_directory(lines, root_name, ROOT_ROWS) and selected(lines, ROOT_ROWS[0]):
            return {"visible_items": list(ROOT_ROWS), "selection": ROOT_ROWS[0], "has_total": True}
        return None

    def selection(name):
        return lambda lines: {"selection": name} if selected(lines, name) else None

    def token(text, *, absent=(), present=()):
        def observed(lines):
            screen = "\n".join(lines)
            if all(item in screen for item in present) and all(item not in screen for item in absent):
                return {"visible": [text, *present], "absent": list(absent)} if text in screen else None
            return None
        return observed

    s.await_screen("fixture root scanned", root_scan)
    s.receipt["swatches"] = swatches(s.terminal, (
        ("title", "Analyze Disk", None), ("path", root_name, None),
        ("selected_item", ROOT_ROWS[0], None), ("selection_marker", "▶", None),
    ))
    require(any(style["fg"].startswith("ansi:") and "bold" in style["attributes"]
                for style in s.receipt["swatches"]["selection_marker"]), "Analyze selection style is missing")
    s.await_screen("down selects second directory", selection(ROOT_ROWS[1]), key=CSI + b"B")
    s.await_screen("j selects file", selection(ROOT_ROWS[2]), key=b"j")
    s.await_screen("up selects second directory", selection(ROOT_ROWS[1]), key=CSI + b"A")

    def child_scan(lines):
        if stable_directory(lines, root_name + "/" + ROOT_ROWS[1], (CHILD_FILES[0],)):
            return {"directory": ROOT_ROWS[1], "visible_item": CHILD_FILES[0], "has_total": True}
        return None

    s.await_screen("Enter opens selected directory", child_scan, key=b"\r")
    s.await_screen("left returns with previous selection", lambda lines: (
        {"directory": root_name, "selection": ROOT_ROWS[1]}
        if stable_directory(lines, root_name, ROOT_ROWS) and selected(lines, ROOT_ROWS[1]) else None
    ), key=CSI + b"D")
    s.await_screen("Space marks visible row", lambda lines: (
        {"marked": ROOT_ROWS[1]} if any("●" in line and ROOT_ROWS[1] in line for line in lines) else None
    ), key=b" ")
    s.await_screen("Space unmarks visible row", lambda lines: (
        {"unmarked": ROOT_ROWS[1]} if any("○" in line and ROOT_ROWS[1] in line for line in lines) else None
    ), key=b" ")
    s.await_screen("slash opens filter prompt", token("Filter:", present=("Enter Apply",)), key=b"/")
    s.await_screen("filter text updates visible rows", token("(1 matches)",
        present=("alpha", ROOT_ROWS[2]), absent=ROOT_ROWS[:2]), key=b"alpha")
    s.await_screen("Enter keeps applied filter", token("(1 matches)", present=(ROOT_ROWS[2],),
        absent=("Enter Apply", *ROOT_ROWS[:2])), key=b"\r")
    s.await_screen("Escape restores root rows", token(ROOT_ROWS[0], present=ROOT_ROWS[1:],
        absent=("Filter:",)), key=b"\x1b")
    s.await_screen("t opens top files", token(CHILD_FILES[0], present=(CHILD_FILES[1],)), key=b"t")
    s.await_screen("t closes top files", token(ROOT_ROWS[0], present=ROOT_ROWS[1:],
        absent=CHILD_FILES), key=b"t")
    s.finish(b"q" if theme == "dark" else b"\x03")


def preferences(home):
    path = home / ".config/mole/status_prefs"
    return dict(line.split("=", 1) for line in path.read_text().splitlines()) if path.exists() else {}


def exercise_status(pty_session, theme, home):
    s = pty_session
    core_line = re.compile(r"\bCore\s*\d+\b")

    def state(*, cat=True, cores=2, prefs=None):
        def observed(lines):
            screen = "\n".join(lines)
            count = sum(len(core_line.findall(line)) for line in lines)
            current = preferences(home)
            if (all(text in screen for text in ("Status", "Health", "CPU", "Memory", "Network"))
                    and (CAT in screen) == cat and count == cores and current == (prefs or {})):
                return {"mascot_visible": cat, "cpu_core_rows": count, "scratch_preferences": current}
            return None
        return observed

    s.await_screen("dashboard populated with two core rows", state())
    s.receipt["swatches"] = swatches(s.terminal, (
        ("title", "Status", 0), ("health_label", "Health", 0), ("cpu_label", "CPU", None),
    ))
    require(any(style["fg"].startswith("#") and "bold" in style["attributes"]
                for style in s.receipt["swatches"]["title"]), "Status truecolor title style is missing")
    s.await_screen("c shows four core rows and persists", state(cores=4, prefs={"cpu_cores": "4"}), key=b"c")
    s.await_screen("k hides mascot and persists", state(cat=False, cores=4,
        prefs={"cpu_cores": "4", "cat_hidden": "true"}), key=b"k")
    s.await_screen("k shows mascot again and persists", state(cores=4,
        prefs={"cpu_cores": "4", "cat_hidden": "false"}), key=b"k")
    s.finish(b"q" if theme == "dark" else b"\x1b")


def make_entrypoint(source, bins, destination):
    (destination / "bin").mkdir(parents=True)
    for name in ("mo", "mole", "bin/analyze.sh", "bin/status.sh"):
        shutil.copy2(source / name, destination / name)
    if (source / "VERSION").is_file():
        shutil.copy2(source / "VERSION", destination / "VERSION")
    (destination / "lib").symlink_to(source / "lib", target_is_directory=True)
    for command in ("analyze", "status"):
        (destination / "bin" / f"{command}-go").symlink_to(bins / f"{command}-go")
    return destination / "mo"


def child_env(home, scratch, guard):
    for path in (home, scratch, guard):
        path.mkdir()
    for program in ("sudo", "osascript", "open", "brew", "installer", "trash"):
        stub = guard / program
        stub.write_text('#!/bin/sh\nprintf "%s\\n" "$0" >> "$MOLE_FORBIDDEN_LOG"\nexit 97\n')
        stub.chmod(0o700)
    return {
        "PATH": str(guard) + ":" + SYSTEM_PATH, "HOME": str(home), "TMPDIR": str(scratch),
        "MOLE_RESOLVED_TMPDIR": str(scratch), "LC_ALL": "en_US.UTF-8", "TERM": "xterm-256color",
        "COLORTERM": "truecolor", "MOLE_TEST_NO_AUTH": "1", "MO_NO_OPLOG": "1",
        "MOLE_FORBIDDEN_LOG": str(scratch / "forbidden-exec"),
    }


def mounted_overview_roots():
    if sys.platform == "linux":
        # The hosted worktree has no project data outside the explicit fixture.
        return []
    # The native mount table is metadata only. Match the eligibility in cmd/analyze/volumes.go.
    output = subprocess.check_output(["/sbin/mount"], text=True, env={"LC_ALL": "C", "PATH": SYSTEM_PATH})
    paths = set()
    for line in output.splitlines():
        if not line.startswith("/dev/disk"):
            continue
        head, flags = line.rsplit(" (", 1)
        _, path = head.split(" on ", 1)
        options = set(flags.removesuffix(")").split(", "))
        if Path(path).parent == Path("/Volumes") and "local" in options and not options & {"read-only", "nobrowse"}:
            paths.add(path)
    return sorted(paths)


def seed_overview(source, home):
    # An explicit path still triggers an overview prefetch in these builds. Seed those rows in
    # the scratch HOME so its cache-hit path needs no sizing workers for the rest of this Mac.
    # The focused path is outside HOME and gets no seed, so its rows are measured live.
    cache_source = (source / "cmd/analyze/cache.go").read_text()
    schema = re.search(r"^const cacheSchemaVersion = (\d+)\b", cache_source, re.M)
    require(schema is not None and "loadStoredOverviewSize(entry.Path)" in cache_source,
            "Analyze overview prefetch cache contract changed")
    volumes = mounted_overview_roots()
    paths = [str(home), "/Applications", "/Library", *volumes]
    snapshot = {path: {"size": 4096, "updated": stamp(), "schema_version": int(schema[1]),
                       "filtered": True} for path in paths}
    cache = home / ".cache/mole/analyzer/overview_sizes.json"
    cache.parent.mkdir(parents=True)
    cache.write_text(json.dumps(snapshot))
    return cache, snapshot, volumes


def verify_overview_seed(cache, seed, volumes, data):
    def canonicalize(entry):
        return {**entry, "updated": datetime.fromisoformat(entry["updated"].replace("Z", "+00:00"))}

    after = json.loads(cache.read_text())
    for path, entry in seed.items():
        require(path in after and canonicalize(after[path]) == canonicalize(entry),
                f"seeded overview measurement changed: {path}")
    require(all(Path(path).is_relative_to(data) for path in after.keys() - seed.keys()),
            "unexpected overview cache measurement outside the scan fixture")
    require(mounted_overview_roots() == volumes, "eligible mount table changed during Analyze")


def fixture_snapshot(root):
    return {str(path.relative_to(root)): sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob("*")) if path.is_file()}


def make_data(root):
    for name, mib in (("zulu-dir/zulu-payload.dat", 8), ("bravo-dir/bravo-payload.dat", 4), ("alpha.dat", 2)):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(os.urandom(mib * 1024 * 1024))
    return fixture_snapshot(root)


def build_metadata(go, build, bins, root):
    env = {"PATH": SYSTEM_PATH, "HOME": str(root), "TMPDIR": str(root), "GOENV": "off",
           "GOTOOLCHAIN": "local", "GOTELEMETRY": "off", "GOPROXY": "off", "GOSUMDB": "off"}
    result = {}
    for command in ("analyze", "status"):
        binary = bins / f"{command}-go"
        require(binary.is_file() and os.access(binary, os.X_OK), f"missing executable {binary}")
        metadata = subprocess.check_output([go, "version", "-m", binary], cwd=root, env=env, text=True, timeout=10)
        dependency = ("github.com/charmbracelet/bubbletea", "v1.3.11") if build == "v1" else (
            "charm.land/bubbletea/v2", "v2.3.0")
        require(f"\tdep\t{dependency[0]}\t{dependency[1]}\th1:" in metadata
                and f"\tpath\tgithub.com/tw93/mole/cmd/{command}\n" in metadata
                and "\tbuild\tGOOS=darwin\n" in metadata and "\n\t=>\t" not in metadata,
                f"unexpected Go build identity: {binary}")
        if build == "v1":
            require(f"vcs.revision={FROZEN_REV}\n" in metadata and "vcs.modified=false\n" in metadata,
                    f"baseline binary must be from {FROZEN_REV}")
        result[command] = {"binary": str(binary), "sha256": sha256(binary.read_bytes()).hexdigest(),
                           "go_version_m": metadata, "bubble_tea": list(dependency)}
    return result


def verify_scan_contract(builds):
    baseline = builds["v1"][0]
    # The provided frozen checkout has a detached HEAD. This also avoids invoking
    # the system Git shim, which may launch Xcode tooling on recent macOS versions.
    revision = (baseline / ".git/HEAD").read_text().strip()
    require(revision == FROZEN_REV, f"baseline source must be {FROZEN_REV}")
    if "v2" in builds:
        candidate = builds["v2"][0]
        for name in ("cache.go", "constants.go", "insights.go", "scanner.go", "volumes.go"):
            relative = Path("cmd/analyze") / name
            require((candidate / relative).read_bytes() == (baseline / relative).read_bytes(),
                    f"recheck fixture-only scan setup for changed {relative}")


def run_case(label, command, theme, route, source, case_dir, data, manifest, diagnostic_dir):
    case_dir.mkdir()
    home, scratch, guard = (case_dir / name for name in ("home", "tmp", "guard"))
    env = child_env(home, scratch, guard)
    argv = [str(route), command]
    if command == "analyze":
        argv.append(str(data))
        cache, seed, volumes = seed_overview(source, home)
    receipt = {"build": label, "command": command, "theme": theme, "steps": [],
               "argv": argv, "cwd": str(case_dir), "environment": env,
               "advertised_foreground": "#" + THEMES[theme][0], "advertised_background": "#" + THEMES[theme][1]}
    trace = diagnostic_dir / f"{label}-{command}-{theme}.pty" if diagnostic_dir is not None else None
    try:
        with session(argv, env, case_dir, theme, receipt, trace) as active:
            if command == "analyze":
                exercise_analyze(active, theme, data)
            else:
                exercise_status(active, theme, home)
        require(receipt["router_osc7501"] == ["state=working:app=mole"], "interactive router dispatch was not observed")
        if label == "v1":
            requests = [record["request"] for record in receipt["terminal_replies"]]
            require(requests[:2] == ["OSC 11", "DSR 6"], "baseline background query/reply was not observed")
        require(not Path(env["MOLE_FORBIDDEN_LOG"]).exists(), "a guarded subprocess was invoked")
        require(fixture_snapshot(data) == manifest, "fixture files changed or went missing")
        if command == "analyze":
            verify_overview_seed(cache, seed, volumes, data)
            receipt["overview_prefetch_seed_unchanged"] = sorted(seed)
        receipt["passed"] = True
    except (AssertionError, OSError, ValueError, termios.error) as error:
        receipt["passed"] = False
        receipt["error"] = str(error)
    return receipt


def compare(cases, builds):
    comparisons = {}

    def style_signature(samples):
        return [(sample["fg"], sample["bg"], sample["attributes"]) for sample in samples]

    for command in ("analyze", "status"):
        for label in builds:
            dark, light = [cases[f"{label}-{command}-{theme}"] for theme in THEMES]
            if not (dark["passed"] and light["passed"]):
                continue
            comparisons[f"{label}-{command}"] = {
                "background_query_replied": [any(reply["request"] == "OSC 11" for reply in case["terminal_replies"])
                                             for case in (dark, light)],
                "rgb_sgr_emitted": [bool(case["terminal_counts"].get("rgb_sgr")) for case in (dark, light)],
                "theme_changes_sgr_at": [name for name, styles in dark["swatches"].items()
                    if style_signature(styles) != style_signature(light["swatches"][name])],
            }
        if "v2" in builds:
            for theme in THEMES:
                v1, v2 = [cases[f"{label}-{command}-{theme}"] for label in ("v1", "v2")]
                if v1["passed"] and v2["passed"]:
                    comparisons[f"{command}-{theme}-v1-v2"] = {
                        "rendered_swatch_changes": [name for name, styles in v1["swatches"].items()
                                                    if styles != v2["swatches"][name]],
                        "terminal_requests": {case["build"]: [record["request"] for record in case["terminal_replies"]]
                                              for case in (v1, v2)},
                    }
    return comparisons


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path, help="frozen baseline checkout")
    parser.add_argument("--baseline-bins", required=True, type=Path)
    parser.add_argument("--candidate-source", type=Path, help="same base with the Bubble Tea v2 migration")
    parser.add_argument("--candidate-bins", type=Path)
    parser.add_argument("--receipt", required=True, type=Path)
    parser.add_argument("--diagnostic-dir", type=Path, help="optional local raw PTY streams and final screens")
    args = parser.parse_args()
    require(sys.platform == "darwin" and os.geteuid() != 0, "this fixture requires unprivileged macOS")
    require(bool(args.candidate_source) == bool(args.candidate_bins), "supply both candidate paths or neither")
    go = shutil.which("go")
    require(go is not None, "go is required to inspect the supplied binaries")
    builds = {"v1": (args.source.resolve(), args.baseline_bins.resolve())}
    if args.candidate_bins is not None:
        builds["v2"] = (args.candidate_source.resolve(), args.candidate_bins.resolve())
    verify_scan_contract(builds)
    output = {"started_at": stamp(), "system": {"macos": subprocess.check_output(
        ["/usr/bin/sw_vers", "-productVersion"], text=True).strip(), "architecture": os.uname().machine},
        "invocation": shlex.join([sys.executable, *sys.argv]), "invocation_cwd": os.getcwd(),
        "baseline_revision": FROZEN_REV, "terminal_columns": COLUMNS, "terminal_rows": ROWS,
        "fixture_sha256": {name: sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
                           for name in ("interactive_pty.py", "vt_screen.py")},
        "builds": {}, "cases": {}}
    if args.diagnostic_dir is not None:
        args.diagnostic_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="mole-bubbletea-pty-", dir="/private/tmp") as directory:
        root = Path(directory)
        data = root / "scan-fixture"
        manifest = make_data(data)
        output["fixture_files_sha256"] = manifest
        for label, (source, bins) in builds.items():
            output["builds"][label] = {"source": str(source), "binaries": build_metadata(go, label, bins, root)}
        entries = {label: make_entrypoint(source, bins, root / label) for label, (source, bins) in builds.items()}
        for command in ("analyze", "status"):
            for theme in THEMES:
                for label in builds:
                    name = f"{label}-{command}-{theme}"
                    receipt = run_case(label, command, theme, entries[label], builds[label][0], root / name,
                                       data, manifest, args.diagnostic_dir)
                    output["cases"][name] = receipt
                    print(f"{'PASS' if receipt['passed'] else 'FAIL'} {name} {receipt.get('error', '')}".rstrip(), flush=True)
        output["comparison"] = compare(output["cases"], builds)
    output["finished_at"] = stamp()
    args.receipt.write_text(json.dumps(output, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0 if all(receipt["passed"] for receipt in output["cases"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
