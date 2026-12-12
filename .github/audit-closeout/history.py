import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

repo = Path(sys.argv[1])
real_awk = shutil.which("awk")
assert real_awk
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    state = root / "state"
    app = state / "mole"
    app.mkdir(parents=True)
    bindir = root / "bin"
    bindir.mkdir()
    awk = bindir / "awk"
    awk.write_text("""#!/bin/bash
kind=producer
[[ "$1" == -v && "$2" == n=* ]] && kind=limit
if [[ "$kind" == "${AUDIT_AWK:-}" || "$kind" == producer && "${AUDIT_AWK:-}" == partial ]]; then
    if [[ "$AUDIT_AWK" == partial ]]; then printf 'O\\t19'; fi
    echo "fixture failed $kind" >&2
    exit 7
fi
exec "$AUDIT_REAL_AWK" "$@"
""")
    awk.chmod(0o755)
    env = dict(os.environ, HOME=tmp, XDG_STATE_HOME=str(state),
               LC_ALL="C", AUDIT_REAL_AWK=real_awk, PATH=f"{bindir}:{os.environ['PATH']}")
    log = app / "operations.log"
    rotated = app / "operations.log.1"
    def row(index, run, path):
        suffix = f" run={run}" if run else ""
        return f"[2026-12-01 01:02:{index:02d}] [clean{suffix}] SKIPPED ".encode() + path + b" (held)"
    def history(limit=20, fault=""):
        files = {p: p.read_bytes() for p in app.iterdir()}
        run = subprocess.run([repo / "mole", "history", "--json", "--limit", str(limit)],
                             env=dict(env, AUDIT_AWK=fault), capture_output=True, timeout=8)
        assert {p: p.read_bytes() for p in app.iterdir()} == files
        return run
    paths = ["/fixture/文", "/fixture/e\u0301", r"/fixture/a\b"]
    good = b"\n".join(row(i, "A", p.encode()) for i, p in enumerate(paths)) + b"\n"
    log.write_bytes(good)
    run = history()
    data = json.loads(run.stdout.decode("utf-8", "strict"))
    assert run.returncode == 0 and [op["path"] for op in data["operations"]] == paths[::-1]
    log.write_bytes(good + row(4, "A", b"/fixture/\xff") + b"\n")
    run = history()
    try:
        invalid = json.loads(run.stdout.decode("utf-8", "strict"))
        print("H01", run.returncode, "valid UTF-8", repr(invalid["operations"][0]["path"]))
    except UnicodeDecodeError:
        print("H01", run.returncode, "invalid UTF-8 emitted", b"\xff" in run.stdout)
    log.write_bytes(good)
    for fault in ["producer", "limit", "partial"]:
        run = history(fault=fault)
        marker = f"fixture failed {'producer' if fault == 'partial' else fault}".encode()
        assert marker in run.stderr, run
        parsed = json.loads(run.stdout) if run.stdout else {}
        print("H02", fault, "rc", run.returncode, "operations", len(parsed.get("operations", [])), "marker", True)
    for body in [b"", b"invalid record\n"]:
        log.write_bytes(body)
        run = history()
        assert run.returncode == 0 and json.loads(run.stdout)["operations"] == [] and not run.stderr
    first = b"\n".join([row(1, "A", b"/a1"), row(2, "B", b"/b1"), row(3, "", b"/legacy1")])
    second = b"\n".join([row(4, "A", b"/a2"), row(5, "", b"/legacy2"), row(6, "B", b"/b2")])
    for limit, count in [(1, 1), (2, 2), (20, 6), (200, 6)]:
        rotated.write_bytes(first)
        log.write_bytes(second)
        split = history(limit)
        rotated.unlink()
        log.write_bytes(first + b"\n" + second)
        single = history(limit)
        assert split.returncode == single.returncode == 0 and split.stdout == single.stdout
        value = json.loads(split.stdout)
        assert len(value["operations"]) == count and len(value["sessions"]) == min(limit, 4), value
        assert [item["path"] for item in value["operations"]] == [
            "/b2", "/legacy2", "/a2", "/legacy1", "/b1", "/a1"
        ][:limit]
        assert [(item["run_id"], item["operation_count"]) for item in value["sessions"]] == [
            ("", 1), ("", 1), ("B", 2), ("A", 2)
        ][:limit]
        print("H04", limit, "sessions", len(value["sessions"]), "operations", count)
    log.write_bytes(good)
    recorder = """
set -e
source lib/core/base.sh
source lib/core/log.sh
DRY_RUN=true log_operation clean REMOVED /fixture/preview mock
DRY_RUN=true log_operation clean SKIPPED /fixture/preview-held protected
"""
    subprocess.run(["bash", "-c", recorder], cwd=repo, env=env, check=True, timeout=8)
    assert log.read_bytes() == good
    recorder = recorder.split("DRY_RUN=")[0] + """
DRY_RUN=false log_operation clean REMOVED /fixture/mock-action mock
DRY_RUN=false log_operation clean SKIPPED /fixture/mock-held protected
"""
    subprocess.run(["bash", "-c", recorder], cwd=repo, env=env, check=True, timeout=8)
    ops = json.loads(history().stdout)["operations"]
    assert [(op["path"], op["detail"]) for op in ops[:2]] == [
        ("/fixture/mock-held", "protected"), ("/fixture/mock-action", "mock")
    ], ops
    print("C07 byte-identical preview; simulated actions retained with details")
