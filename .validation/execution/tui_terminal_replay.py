"""Verify narrow/wide redraw and terminal restoration on the real command routes."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import platform
import pty
import re
import select
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import time

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("checkout", type=Path)
options = parser.parse_args()
checkout = options.checkout.resolve()

osc_query = re.compile(rb"\x1b\](10|11);\?(?:\x07|\x1b\\)")
terminal_codes = re.compile(rb"\x1b\][^\x07]*?(?:\x07|\x1b\\)|\x1b\[[0-?]*[ -/]*[@-~]")
wide = (60, 150)
narrow = (10, 62)

def resize(fd, dimensions):
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", *dimensions, 0, 0))

def exercise(root, fixture, command, theme, key_name, key):
    home = root / f"{command}-{theme}-{key_name}"
    home.mkdir()
    env = dict(HOME=str(home), TMPDIR=str(home), PATH=os.environ["PATH"], LC_ALL="en_US.UTF-8",
               TERM="xterm-256color", COLORTERM="truecolor", GOMAXPROCS="1", MOLE_TEST_NO_AUTH="1",
               XDG_CONFIG_HOME=str(home/".config"), XDG_CACHE_HOME=str(home/".cache"),
               XDG_DATA_HOME=str(home/".local/share"), XDG_STATE_HOME=str(home/".local/state"),
               COLORFGBG="15;0" if theme == "dark" else "0;15")
    argv = [str(checkout/"mole"), command]
    if command == "analyze":
        argv.append(str(fixture))
    master, slave = pty.openpty()
    resize(slave, wide)
    status_read, status_write = os.pipe()
    gate_read, gate_write = os.pipe()

    def controlling_terminal():
        os.setsid()
        fcntl.ioctl(slave, termios.TIOCSCTTY, 0)

    started = time.monotonic()
    child = None
    data = bytearray()
    last_parsed = 0
    replies = 0
    # Darwin loses the slave's ioctl interface when the session leader exits.
    # Keep that session alive until we have independently read the restored mode.
    keeper = """import os, subprocess, sys
status, gate = map(int, sys.argv[1:3])
os.write(status, b"ready")
if os.read(gate, 1):
    rc = subprocess.call(sys.argv[3:])
    os.write(status, str(rc).encode())
    os.read(gate, 1)
"""

    def read_one(duration):
        nonlocal last_parsed, replies
        if not select.select([master], [], [], duration)[0]:
            return
        data.extend(os.read(master, 4096))
        for query in osc_query.finditer(data, last_parsed):
            is_background = query[1] == b"11"
            black = is_background == (theme == "dark")
            component = b"0000" if black else b"ffff"
            os.write(master, b"\x1b]" + query[1] + b";rgb:" + b"/".join([component] * 3) + b"\x1b\\")
            last_parsed = query.end()
            replies += 1
        assert len(data) < 400000, "terminal output exceeded the fixture budget"

    def wait_text(token, offset=0, timeout=7):
        deadline = time.monotonic() + timeout
        while child.poll() is None:
            if token in terminal_codes.sub(b"", data[offset:]):
                return
            assert time.monotonic() < deadline, (command, theme, token, len(data))
            read_one(.02)
        raise AssertionError((command, theme, "exited before paint", child.returncode))

    try:
        child = subprocess.Popen([sys.executable, "-I", "-c", keeper, str(status_write), str(gate_read), *argv],
                                 cwd=home, env=env, stdin=slave, stdout=slave, stderr=slave,
                                 pass_fds=(status_write, gate_read), preexec_fn=controlling_terminal)
        assert select.select([status_read], [], [], 3)[0] and os.read(status_read, 32) == b"ready"
        original = termios.tcgetattr(slave)
        os.write(gate_write, b"1")
        marker = b"fixture-focus" if command == "analyze" else b"Status"
        wait_text(marker)
        assert termios.tcgetattr(slave)[3] & (termios.ICANON | termios.ECHO) == 0
        initial_ms = (time.monotonic() - started) * 1000
        offset = len(data)
        resize(slave, narrow)
        if command == "status":
            wait_text(b"Terminal too small", offset)
        else:
            wait_text(b"fixture-focus", offset)
        narrow_ms = (time.monotonic() - started) * 1000 - initial_ms
        offset = len(data)
        resize(slave, wide)
        wait_text(marker, offset)
        before_exit = time.monotonic()
        os.write(master, key)
        while not select.select([status_read], [], [], 0)[0]:
            assert time.monotonic() - before_exit < 4, (command, theme, key_name, "exit timed out")
            read_one(.02)
        command_rc = int(os.read(status_read, 32))
        assert command_rc == 0, command_rc
        restored = termios.tcgetattr(slave)
        pending_changed = False
        if platform.system() == "Darwin":
            # Match the existing PTY driver. Darwin can set this state bit
            # on the transition back into canonical mode.
            pending_changed = bool((restored[3] ^ original[3]) & termios.PENDIN)
            restored[3] &= ~termios.PENDIN
            original[3] &= ~termios.PENDIN
        assert restored == original, ("terminal settings were not restored", original, restored)
        exit_ms = (time.monotonic()-before_exit) * 1000
        os.write(gate_write, b"2")
        child.wait(timeout=3)
        try:
            os.killpg(child.pid, 0)
        except ProcessLookupError:
            pass
        except PermissionError:
            if platform.system() != "Darwin":
                raise
            groups = subprocess.check_output(["/bin/ps", "-ax", "-o", "pgid="], timeout=2)
            assert str(child.pid).encode() not in groups.split(), "process group survived exit"
        else:
            raise AssertionError("process group survived exit")
        return dict(host=platform.system(), command=command, theme=theme, key=key_name,
                    initial_ms=round(initial_ms, 3), narrow_ms=round(narrow_ms, 3),
                    exit_ms=round(exit_ms, 3),
                    queried_theme=replies > 0, pendin_changed=pending_changed, restored=True)
    finally:
        if child is not None and child.poll() is None:
            os.killpg(child.pid, signal.SIGKILL)
            child.wait(timeout=3)
        os.close(master)
        os.close(slave)
        for descriptor in (status_read, status_write, gate_read, gate_write):
            os.close(descriptor)

with tempfile.TemporaryDirectory(prefix="mole-tty-replay-") as tmp:
    root = Path(tmp).resolve()
    fixture = root / "data"
    fixture.mkdir()
    (fixture / "fixture-focus").write_text("check terminal redraw\n")
    for command in ("analyze", "status"):
        for theme in ("dark", "light"):
            for key_name, key in (("q", b"q"), ("ctrl-c", b"\x03")):
                print(json.dumps(exercise(root, fixture, command, theme, key_name, key)), flush=True)
