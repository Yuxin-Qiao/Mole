import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

repo = Path(sys.argv[1])
with tempfile.TemporaryDirectory() as tmp:
    home = Path(tmp)
    env = dict(os.environ, HOME=tmp)
    env.pop("MO_ANALYZE_PATH", None)
    for target, count in [("a", 1), ("b", 2)]:
        folder = home / target
        folder.mkdir()
        for i in range(count):
            (folder / str(i)).write_bytes(b"x" * 8192)
    for argv in [(repo / "mole", "analyze"), (repo / "bin/analyze-go",)]:
        for args, target, count in [
            (["a"], "a", 1), (["b"], "b", 2), (["a", "b"], "a", 1),
            (["a", "missing"], "a", 1), (["--", "a", "b"], "a", 1),
        ]:
            start = time.monotonic()
            run = subprocess.run([*argv, "--json", *args], cwd=home, env=env, capture_output=True, timeout=8)
            elapsed = time.monotonic() - start
            print(argv[0].name, args, "rc", run.returncode, "seconds", round(elapsed, 3), flush=True)
            if run.returncode and len(args) > 1:
                print("Extra operand rejected", run.stderr.decode(errors="replace"), flush=True)
                continue
            assert run.returncode == 0 and not run.stderr and b"\x1b" not in run.stdout, run
            data = json.loads(run.stdout.decode("utf-8", "strict"))
            disk = sum(p.stat().st_blocks * 512 for p in (home / target).iterdir())
            assert data["total_files"] == count and data["total_size"] == disk, data
            print("target", target, "files", count, "allocated", disk, flush=True)
            if len(args) == 1:
                assert elapsed < 1, elapsed
