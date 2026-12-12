"""Measure real Analyze JSON with a fresh application cache and repeated scans."""
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

repo = Path(sys.argv[1])
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    env = dict(os.environ, HOME=temporary)
    env.pop("MO_ANALYZE_PATH", None)
    for count in (1000, 10000):
        folders = {}
        for kind in ("ordinary", "node_modules"):
            parent = root / f"{count}-{kind}"
            child = parent / kind
            child.mkdir(parents=True)
            for i in range(count):
                (child / f"{i}.txt").write_bytes(b"x")
            folders[kind] = (parent, sum(p.stat().st_blocks * 512 for p in child.iterdir()))

        times = {(kind, phase): [] for kind in folders for phase in ("fresh-mole-cache", "repeat")}
        for i in range(4):
            order = list(folders)
            if i % 2:
                order.reverse()
            for kind in order:
                parent, file_bytes = folders[kind]
                trial = dict(env, XDG_CACHE_HOME=str(root / f"cache-{count}-{kind}-{i}"))
                assert not Path(trial["XDG_CACHE_HOME"]).exists()
                for phase in ("fresh-mole-cache", "repeat"):
                    start = time.monotonic()
                    run = subprocess.run([repo / "bin/analyze-go", "--json", parent],
                                         env=trial, capture_output=True, check=True, timeout=8)
                    times[kind, phase].append((time.monotonic() - start) * 1000)
                    value = json.loads(run.stdout)
                    assert value["total_files"] == count and value["scan_status"] == "complete", value
                    if kind == "ordinary":
                        assert value["total_size"] == count, value
                    else:
                        assert value["total_size"] >= file_bytes, value
                    if phase == "fresh-mole-cache" and i == 0:
                        print(f"A10 entry validation files={count} kind={kind} reported_bytes={value['total_size']} file_allocated_bytes={file_bytes}", flush=True)
        for (kind, phase), measurements in times.items():
            print(f"A10 entry files={count} kind={kind} phase={phase} median_ms={statistics.median(measurements):.2f}")
