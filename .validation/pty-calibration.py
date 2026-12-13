"""Calibrate minimum observable PTY latency with a known delay and bad-frame control."""
import json
import os
import pty
import select
import subprocess
import time
import tty


def expect(master, marker):
    data = bytearray()
    deadline = time.monotonic() + 2
    while marker not in data:
        ready, _, _ = select.select([master], [], [], max(0, deadline - time.monotonic()))
        if not ready:
            raise ValueError(f"missing frame {marker!r}, read {bytes(data)!r}")
        data.extend(os.read(master, 4096))
    if data != marker:
        raise ValueError(f"unexpected frame {bytes(data)!r}")
    return time.monotonic()


def trial(index, bad_frame=False):
    start = time.monotonic()
    subprocess.run(["/usr/bin/true"], check=True, capture_output=True, timeout=2)
    empty = time.monotonic() - start
    master, slave = pty.openpty()
    tty.setraw(slave)
    script = "printf READY; dd bs=1 count=1 of=/dev/null 2>/dev/null; sleep 0.1; printf %s \"$1\"; dd bs=1 count=1 of=/dev/null 2>/dev/null"
    try:
        start = time.monotonic()
        with subprocess.Popen(["/bin/sh", "-ec", script, "_", "ERROR" if bad_frame else "DONE"],
                              stdin=slave, stdout=slave, stderr=slave) as child:
            try:
                first = expect(master, b"READY")
                os.write(master, b"x")
                try:
                    second = expect(master, b"DONE")
                except ValueError as exc:
                    if bad_frame and "ERROR" in str(exc):
                        print(json.dumps({"negative": True, "failed": True}))
                        return
                    raise
                assert not bad_frame and 0.09 <= second - first < 2
                os.write(master, b"q")
                assert child.wait(timeout=2) == 0
                end = time.monotonic()
                assert start < first < second < end
                print(json.dumps(dict(trial=index, empty_ms=1000 * empty,
                                      first_ms=1000 * (first - start), echo_ms=1000 * (second - first),
                                      exit_ms=1000 * (end - second))))
            finally:
                if child.poll() is None:
                    child.kill()
    finally:
        os.close(master)
        os.close(slave)


for index in range(30):
    trial(index)
trial(30, bad_frame=True)
