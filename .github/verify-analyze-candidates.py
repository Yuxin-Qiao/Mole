import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time


def measure(executable, root, home):
    home.mkdir(exist_ok=True)
    env = dict(os.environ, HOME=str(home))
    start = time.monotonic()
    result = json.loads(subprocess.check_output([executable, "--json", root], env=env))
    return (time.monotonic() - start) * 1000, result


for count in (10_000, 50_000):
    with tempfile.TemporaryDirectory() as scratch:
        scratch = Path(scratch)
        root = scratch / "project"
        folded = root / "workspace" / "node_modules"
        (folded / "data").mkdir(parents=True)
        for i in range(count):
            (folded / "data" / str(i)).touch()
        (root / "README").write_text("one visible file")
        (folded / "data" / "0").write_text("allocated")
        results = [[], []]
        for i in range(7):
            paired = {}
            for version in ((0, 1) if i % 2 == 0 else (1, 0)):
                elapsed, info = measure(sys.argv[version + 1], root, scratch / f"{version}-{i}")
                results[version].append(elapsed)
                assert info["scan_status"] == "complete", info
                assert info["total_files"] == (1 if version == 0 else count + 1), info
                paired[version] = info["total_size"]
            assert paired[0] == paired[1], paired
        warm_home = scratch / "1-0"
        analyzer_cache = warm_home / ".cache" / "mole"
        entries = {entry: entry.stat().st_mtime_ns for entry in analyzer_cache.rglob("*.cache")}
        assert entries, analyzer_cache
        _, warm = measure(sys.argv[2], root, warm_home)
        assert warm["scan_status"] == "complete", warm
        assert warm["total_files"] == count + 1, warm
        assert warm["total_size"] == paired[1], warm
        assert all(entry.stat().st_mtime_ns == stamp for entry, stamp in entries.items()), entries
        old, new = map(statistics.median, results)
        print(f"{count} folded files: old {old:.1f} ms, new {new:.1f} ms; allocated bytes {paired[1]}")
        assert new - old < 150 and new < old * 2.0 + 20, (old, new)
