"""Measure Status watch trends on the host without retaining raw host metrics."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import platform
import re
import signal
import statistics
import subprocess
import tempfile
import time

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("binary", type=Path)
parser.add_argument("--seconds", type=int, default=600)
parser.add_argument("--sample-every", type=int, default=10)
parser.add_argument("--gomaxprocs", type=int)
args = parser.parse_args()
assert 8 <= args.seconds <= 600 and 1 <= args.sample_every <= 30
host = platform.system()

def capture(command):
    out = subprocess.run(command, capture_output=True, timeout=3, check=True)
    return out.stdout

def read_process(pid):
    if host == "Linux":
        process = Path("/proc") / str(pid)
        fields = dict(row.split(":", 1) for row in (process/"status").read_text().splitlines() if ":" in row)
        return int(fields["VmRSS"].split()[0]), int(fields["Threads"]), len(list((process/"fd").iterdir()))
    rss = int(capture(["/bin/ps", "-o", "rss=", "-p", str(pid)]).strip())
    threads = capture(["/bin/ps", "-M", "-p", str(pid)])
    fds = capture(["/usr/sbin/lsof", "-a", "-p", str(pid), "-Ff"])
    return rss, len(threads.splitlines()) - 1, sum(re.fullmatch(rb"f\d+", row) is not None for row in fds.splitlines())

with tempfile.TemporaryDirectory(prefix="mole-status-watch-trend-") as temp:
    home = Path(temp)
    env = dict(HOME=temp, TMPDIR=temp, PATH=os.environ["PATH"], LC_ALL="C", TERM="dumb", GODEBUG="gctrace=1",
               XDG_CONFIG_HOME=str(home/".config"), XDG_CACHE_HOME=str(home/".cache"),
               XDG_STATE_HOME=str(home/".local/state"), XDG_DATA_HOME=str(home/".local/share"),
               MOLE_TEST_NO_AUTH="1", NO_COLOR="1")
    if args.gomaxprocs:
        env["GOMAXPROCS"] = str(args.gomaxprocs)
    with tempfile.TemporaryFile(dir=temp) as frames, tempfile.TemporaryFile(dir=temp) as errors:
        started = time.monotonic()
        child = subprocess.Popen([str(args.binary.resolve()), "--watch", "--interval", "1s"],
            env=env, cwd=temp, stdin=subprocess.DEVNULL, stdout=frames, stderr=errors, start_new_session=True)
        try:
            deadline = started + args.seconds
            due = started + 1
            sample_count = 0
            while (now := time.monotonic()) < deadline:
                assert child.poll() is None, child.returncode
                if now >= due:
                    rss, threads, fds = read_process(child.pid)
                    assert rss > 0 and threads > 0 and fds >= 3
                    print(json.dumps(dict(host=host, sample_s=round(now-started, 3),
                                          rss_kib=rss, threads=threads, fds=fds)), flush=True)
                    sample_count += 1
                    due += args.sample_every
                time.sleep(.1)
            sent = time.monotonic()
            os.killpg(child.pid, signal.SIGINT)
            while True:
                finished, status, usage = os.wait4(child.pid, os.WNOHANG)
                if finished:
                    child.returncode = os.waitstatus_to_exitcode(status)
                    break
                assert time.monotonic() - sent < 6
                time.sleep(.01)
            exit_ms = (time.monotonic() - sent) * 1000
        finally:
            if child.returncode is None:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                child.wait(timeout=5)
        assert child.returncode in (0, -signal.SIGINT, 130), child.returncode
        for _ in range(30):
            try:
                os.killpg(child.pid, 0)
            except ProcessLookupError:
                break
            time.sleep(.03)
        else:
            raise AssertionError("watch process group still exists")

        frames.seek(0)
        times = []
        for line in frames:
            assert line.endswith(b"\n"), "partial NDJSON frame"
            data = json.loads(line)
            assert isinstance(data["cpu"], dict) and isinstance(data["memory"], dict)
            times.append(datetime.fromisoformat(data["collected_at"].replace("Z", "+00:00")))
        gaps = [(b-a).total_seconds() for a, b in zip(times, times[1:])]
        assert gaps and all(gap > 0 for gap in gaps)
        errors.seek(0)
        stderr = errors.read().decode(errors="replace")
        after_gc_mb = [int(m) for m in re.findall(r"\d+->\d+->(\d+) MB", stderr)]
        print(json.dumps(dict(host=host, duration_s=args.seconds, samples=sample_count, frames=len(times),
                              median_gap_s=statistics.median(gaps), max_gap_s=max(gaps),
                              exit_ms=round(exit_ms, 3), cpu_s=round(usage.ru_utime+usage.ru_stime, 3),
                              peak_rss_bytes=usage.ru_maxrss * (1024 if host == "Linux" else 1),
                              collect_failures=sum(line.startswith("status: collect failed") for line in stderr.splitlines()),
                              heap_after_gc_mb=after_gc_mb, group_gone=True)), flush=True)
