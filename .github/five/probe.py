import json
import os
import pathlib
import pty
import select
import statistics
import subprocess
import sys
import tempfile
import time

analyze, status = sys.argv[1:]
with tempfile.TemporaryDirectory(prefix="mole-five-") as scratch:
    root = pathlib.Path(scratch)
    env = dict(os.environ, HOME=str(root), TERM="dumb", XDG_CACHE_HOME=str(root / "cache"))
    def scan(path, cold=False):
        e = dict(env, XDG_CACHE_HOME=tempfile.mkdtemp(dir=root)) if cold else env
        start = time.perf_counter()
        result = subprocess.run([analyze, "--json", str(path)], env=e, capture_output=True, check=True, timeout=25)
        return json.loads(result.stdout), (time.perf_counter()-start)*1000
    target = root / "fixture"
    target.mkdir()
    child = target / "child"
    child.mkdir()
    orig = child / "old"
    orig.write_bytes(b"a"*4096)
    for op in ("initial", "rename", "move", "atomic_replace", "in_place", "repeated"):
        if op == "rename":
            orig.rename(child / "new")
        elif op == "move":
            (child / "new").rename(target / "moved")
            orig.write_bytes(b"a"*4096)
        elif op == "atomic_replace":
            replacement = child / "replacement"
            replacement.write_bytes(b"b"*65536)
            replacement.replace(orig)
        elif op == "in_place":
            orig.write_bytes(b"c"*131072)
        warm, _ = scan(target)
        cold, _ = scan(target, True)
        direct, _ = scan(child, True)
        row = next((e for e in warm["entries"] if e["name"]=="child"), {})
        print("CACHE", op, warm["total_size"], cold["total_size"], row.get("size"), direct["total_size"], warm.get("total_files"), cold.get("total_files"), flush=True)
        if op in ("initial", "rename", "move", "atomic_replace"):
            assert warm["total_size"] == cold["total_size"] and row.get("size") == direct["total_size"]
    for count in (1000, 10000):
        tree = root / f"perf-{count}"
        tree.mkdir()
        for i in range(20):
            (tree/str(i)).mkdir()
        for i in range(count):
            (tree/str(i%20)/str(i)).write_bytes(b"x"*4096)
        for path in (tree, tree/"0"):
            cold_times, warm_times = [], []
            scan(path)
            for _ in range(7):
                cold, cold_ms = scan(path, True)
                warm, warm_ms = scan(path)
                assert cold["total_size"] == warm["total_size"] and cold.get("total_files") == warm.get("total_files")
                cold_times.append(cold_ms)
                warm_times.append(warm_ms)
            print("SCAN", count, path.name, [round(statistics.median(v), 2) for v in (cold_times,warm_times)], "files", warm.get("total_files"), flush=True)

    for args, expected in [(["--help"],0),(["oops","--json"],1),(["--","oops"],1),(["--json"],0)]:
        r = subprocess.run([status,*args], env=env, capture_output=True, timeout=12)
        assert r.returncode == expected, (args,r.returncode,r.stderr)
        if args == ["--json"]:
            assert isinstance(json.loads(r.stdout), dict)
        if expected:
            assert b"unexpected argument" in r.stderr and not r.stdout
        print("STATUS", args, r.returncode, flush=True)
    def idle_cpu():
        master, slave = pty.openpty()
        child = subprocess.Popen([status], env=dict(env,TERM="xterm-256color"), stdin=slave,stdout=slave,stderr=slave)
        os.close(slave)
        try:
            def sample(seconds):
                deadline = time.monotonic()+seconds
                while time.monotonic()<deadline:
                    if select.select([master], [], [], min(0.1, max(0,deadline-time.monotonic())))[0]:
                        os.read(master,65536)
                assert child.poll() is None
                stat = pathlib.Path(f"/proc/{child.pid}/stat").read_text().rsplit(")",1)[1].split()
                return int(stat[11])+int(stat[12])
            start = sample(7)
            end = sample(5)
            return 100*(end-start)/os.sysconf("SC_CLK_TCK")/5
        finally:
            child.terminate()
            child.wait(timeout=5)
            os.close(master)
    print("STATUS_IDLE_CPU_PERCENT", [round(idle_cpu(),2) for _ in range(3)], flush=True)
