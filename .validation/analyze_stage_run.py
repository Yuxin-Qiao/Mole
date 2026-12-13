"""Capture real scanner phases in a Go overlay and RSS for the ordinary CLI."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

checkout = Path.cwd()
with tempfile.TemporaryDirectory(prefix="stage-linux-") as folder:
    top = Path(folder)
    overlay = top / "overlay"
    overlay.mkdir()
    subprocess.run(["python3", ".validation/prepare_analyze_stage_probe.py", ".", overlay], check=True)
    binary = top / "analyze-stages"
    subprocess.run(["go", "build", "-overlay", overlay / "analyze-stage-overlay.json",
                    "-o", binary, "./cmd/analyze"], check=True)
    data = hashlib.shake_256(b"fixture").digest(4096)
    for count in (1000, 10000, 50000):
        fixture = top / str(count)
        fixture.mkdir()
        for i in range(count):
            (fixture / f"item-{i:05}").write_bytes(data)
        for trial in range(3):
            for mode, tool in (("instrumented", binary), ("unmodified", checkout / "bin/analyze-go")):
                home = top / f"home-{count}-{trial}-{mode}"
                home.mkdir()
                env = dict(os.environ, HOME=str(home), XDG_CACHE_HOME=str(home / "cache"),
                           MOLE_PLAN_STAGE_ROOT=str(fixture))
                started = time.monotonic()
                run = subprocess.run(["/usr/bin/time","-f","PLAN_RSS %M", tool,"--json","--",fixture],
                                     check=True, capture_output=True, env=env, timeout=20)
                result = json.loads(run.stdout)
                assert result["total_files"] == count and result["total_size"] == 4096 * count
                row = dict(count=count, trial=trial, mode=mode, elapsed_ms=(time.monotonic()-started)*1000)
                row["rss_kib"] = int(re.search(rb"PLAN_RSS (\d+)", run.stderr)[1])
                phases = re.search(rb"MOLE_PLAN_STAGES (\d+) (\d+) (\d+) (\d+)", run.stderr)
                if mode == "instrumented":
                    assert phases, run.stderr
                    row.update(dict(zip(("enumerate_ns","first_item_ns","sort_ns","result_rows"), map(int, phases.groups()))))
                print(json.dumps(row), flush=True)
