"""Measure an idle process and a headless Status watch without storing raw metrics."""
import argparse
import json
import os
from pathlib import Path
import platform
import signal
import subprocess
import tempfile
import time

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("binary", type=Path)
parser.add_argument("--duration", type=int, default=35)
options = parser.parse_args()
assert 4 <= options.duration <= 90

with tempfile.TemporaryDirectory(prefix="mole-headless-status-") as temp:
    home = Path(temp) / "home"
    home.mkdir()
    env = {
        "PATH": os.environ["PATH"], "TERM": "dumb", "HOME": str(home), "TMPDIR": temp,
        "XDG_CONFIG_HOME": str(home / ".config"), "XDG_CACHE_HOME": str(home / ".cache"),
        "XDG_STATE_HOME": str(home / ".local/state"), "XDG_DATA_HOME": str(home / ".local/share"),
        "MOLE_TEST_NO_AUTH": "1",
    }
    if "GOMAXPROCS" in os.environ:
        env["GOMAXPROCS"] = os.environ["GOMAXPROCS"]
    for mode in ("idle", "watch"):
        argv = ([str(options.binary.resolve()), "--watch", "--interval", "1s"]
                if mode == "watch" else ["/bin/sleep", str(options.duration + 10)])
        with tempfile.TemporaryFile(dir=temp) as output, tempfile.TemporaryFile(dir=temp) as error:
            started = time.monotonic()
            child = subprocess.Popen(argv, env=env, cwd=home, stdin=subprocess.DEVNULL,
                                     stdout=output, stderr=error, start_new_session=True)
            sent = None
            try:
                while True:
                    pid, status, usage = os.wait4(child.pid, os.WNOHANG)
                    if pid:
                        child.returncode = os.waitstatus_to_exitcode(status)
                        break
                    now = time.monotonic()
                    if sent is None and now - started >= options.duration:
                        sent = now
                        os.killpg(child.pid, signal.SIGINT)
                    if sent is not None and now - sent > 4:
                        raise TimeoutError("process did not exit on SIGINT")
                    time.sleep(.02 if sent is not None else .05)
            finally:
                if child.returncode is None:
                    try:
                        os.killpg(child.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    child.wait(timeout=5)
            assert sent is not None and child.returncode in (0, -signal.SIGINT, 130), child.returncode
            try:
                os.killpg(child.pid, 0)
            except ProcessLookupError:
                pass
            else:
                raise AssertionError("watch process group still exists after exit")
            output.seek(0)
            frames = output.read().splitlines()
            error.seek(0)
            errors = len(error.read().splitlines())
            if mode == "watch":
                assert len(frames) >= options.duration // 2, len(frames)
                decoded = [json.loads(line) for line in frames]
                assert all(isinstance(frame, dict) and {"collected_at", "cpu", "memory", "network"} <= frame.keys()
                           for frame in decoded)
            else:
                assert not frames and not errors
            rss_bytes = usage.ru_maxrss * (1024 if platform.system() == "Linux" else 1)
            print(json.dumps(dict(host=platform.system(), mode=mode, duration_s=options.duration,
                                  frames=len(frames), stderr_lines=errors, peak_rss_bytes=rss_bytes,
                                  cpu_s=round(usage.ru_utime + usage.ru_stime, 4),
                                  exit_ms=round((time.monotonic() - sent) * 1000, 3))), flush=True)
