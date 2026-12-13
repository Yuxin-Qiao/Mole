"""Replay Analyze's seven-file JSON contract with pipe and silent terminal consumers."""
import argparse
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import pty
import select
import signal
import struct
import subprocess
import tempfile
import termios
import time

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("checkout", type=Path)
options = parser.parse_args()

with tempfile.TemporaryDirectory(prefix="mole-quiet-pty-") as directory:
    root = Path(directory).resolve()
    fixture = root / "--debug"
    fixture.mkdir()
    sizes = []
    for index, name in enumerate(("plain", "中文", ".dot", "a line\nbreak", "-arg", "with space", "a|b")):
        path = fixture / name
        path.write_bytes(hashlib.shake_256(bytes([index])).digest(4096))
        sizes.append(path.stat().st_blocks * 512)
    assert all(sizes)
    command = [str(options.checkout.resolve() / "mole"), "analyze", "--json", "--", fixture.name]
    for kind in ("pipe", "pty"):
        for trial in range(3):
            home = root / f"{kind}-{trial}"
            home.mkdir()
            env = dict(HOME=str(home), TMPDIR=str(home), PATH=os.environ["PATH"], LC_ALL="C",
                       TERM="xterm-256color", MOLE_TEST_NO_AUTH="1")
            start = time.monotonic()
            if kind == "pipe":
                child = subprocess.run(command, env=env, cwd=root, stdin=subprocess.DEVNULL,
                                       capture_output=True, timeout=5)
                result, error, code = child.stdout, child.stderr, child.returncode
            else:
                master, slave = pty.openpty()
                fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))

                def terminal_session():
                    os.setsid()
                    fcntl.ioctl(slave, termios.TIOCSCTTY, 0)

                output = bytearray()
                with tempfile.TemporaryFile(dir=home) as diagnostics:
                    child = subprocess.Popen(command, env=env, cwd=root, stdin=slave, stdout=slave,
                                             stderr=diagnostics, preexec_fn=terminal_session)
                    os.close(slave)
                    try:
                        deadline = start + 5
                        while True:
                            remaining = deadline - time.monotonic()
                            if remaining <= 0:
                                raise TimeoutError("silent terminal did not finish")
                            if not select.select([master], [], [], remaining)[0]:
                                raise TimeoutError("silent terminal produced no final response")
                            try:
                                block = os.read(master, 65536)
                            except OSError as exc:
                                if exc.errno != errno.EIO:
                                    raise
                                break
                            if not block:
                                break
                            output.extend(block)
                            assert len(output) <= 65536, "unexpected terminal output"
                        code = child.wait(timeout=max(0.01, deadline - time.monotonic()))
                    finally:
                        if child.poll() is None:
                            os.killpg(child.pid, signal.SIGKILL)
                            child.wait(timeout=3)
                        os.close(master)
                    diagnostics.seek(0)
                    result, error = bytes(output), diagnostics.read()
            elapsed = (time.monotonic() - start) * 1000
            assert code == 0 and not error and b"\x1b" not in result, (code, error, result[:80])
            report = json.loads(result)
            assert report["total_files"] == 7 and report["total_size"] == sum(sizes), report
            assert Path(report["path"]) == fixture, report["path"]
            assert elapsed < 1000, (kind, elapsed)
            print(json.dumps(dict(host=platform.system(), kind=kind, trial=trial + 1, raw_json=True,
                                  files=7, allocated_bytes=sum(sizes), elapsed_ms=round(elapsed, 3))), flush=True)
