"""Send real signals to the Analyze command from pipes at three fixed stages."""
import argparse
import json
import os
from pathlib import Path
import platform
import resource
import shutil
import signal
import subprocess
import tempfile
import time

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("checkout", type=Path)
parser.add_argument("binary", type=Path)
parser.add_argument("--single-path", action="store_true")
parser.add_argument("--fd-limit", type=int)
options = parser.parse_args()
source, binary = options.checkout.resolve(), options.binary.resolve()
host = platform.system()
linux = host == "Linux"

def limit_descriptors():
    _, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    resource.setrlimit(resource.RLIMIT_NOFILE, (options.fd_limit, hard))

with tempfile.TemporaryDirectory(prefix="mole-json-interrupt-") as raw:
    top = Path(raw).resolve()
    entry = top / "entry"
    (entry/"bin").mkdir(parents=True)
    shutil.copy2(source/"mole", entry/"mole")
    (entry/"bin"/"analyze-go").symlink_to(binary)
    if linux:
        shutil.copy2(source/"VERSION", entry/"VERSION")
        shutil.copy2(source/"bin/analyze.sh", entry/"bin/analyze.sh")
        (entry/"lib").symlink_to(source/"lib", target_is_directory=True)
    fixtures = [top/"earlier", top/"interrupted"]
    allocated = {}
    for count, fixture in zip((7, 120), fixtures):
        fixture.mkdir()
        for i in range(count):
            (fixture/f"test-{i:03}").write_bytes(os.urandom(4096))
        allocated[count] = sum(path.stat().st_blocks * 512 for path in fixture.iterdir())
    for repeat in range(3):
        for earlier in ((False,) if linux or options.single_path else (False, True)):
            for stage in ("before-scan", "after-enumeration", "before-output"):
                for outcome in ("release", "INT", "TERM"):
                    run = top/f"{repeat}-{earlier}-{stage}-{outcome}"
                    run.mkdir()
                    scratch = run/"tmp"
                    scratch.mkdir()
                    env = dict(HOME=str(run), TMPDIR=str(scratch), TERM="dumb",
                               PATH="/usr/bin:/bin:/usr/sbin:/sbin", MOLE_TEST_NO_AUTH="1",
                               MOLE_PLAN_JSON_STAGE=stage, MOLE_PLAN_JSON_TRACE=str(run),
                               MOLE_PLAN_JSON_TARGET=str(fixtures[1]))
                    if options.fd_limit is not None:
                        env["GOMAXPROCS"] = "1"
                    args = [str(entry/"mole"), "analyze", "--json", *map(str, fixtures if earlier else fixtures[1:])]
                    child = subprocess.Popen(args, env=env, cwd=run, stdin=subprocess.DEVNULL,
                                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
                                             preexec_fn=limit_descriptors if options.fd_limit is not None else None)
                    start = time.monotonic()
                    try:
                        while not (run/"ready").exists():
                            if child.poll() is not None:
                                raise AssertionError(child.communicate(timeout=1))
                            assert time.monotonic()-start < 4, "missing phase marker"
                            time.sleep(.002)
                        blocked = time.monotonic()
                        if outcome == "release":
                            (run/"release").touch()
                        else:
                            os.killpg(child.pid, getattr(signal, "SIG"+outcome))
                        out, err = child.communicate(timeout=4)
                        elapsed = time.monotonic()-blocked
                        expected_rc = 0 if outcome == "release" else -getattr(signal, "SIG"+outcome)
                        assert child.returncode == expected_rc and not err, (child.returncode, err)
                        if earlier:
                            assert out.endswith(b"\n")
                            records = [json.loads(line) for line in out.splitlines()]
                            counts = [7,120] if outcome == "release" else [7]
                        elif outcome == "release":
                            records, counts = [json.loads(out)], [120]
                        else:
                            assert not out
                            records, counts = [], []
                        assert [r["total_files"] for r in records] == counts
                        assert [r["total_size"] for r in records] == [allocated[n] for n in counts]
                        assert all(r["scan_status"] == "complete" for r in records)
                        for _ in range(80):
                            try:
                                os.killpg(child.pid, 0)
                            except ProcessLookupError:
                                break
                            time.sleep(.025)
                        else:
                            raise AssertionError("process group survives after command exit")
                    finally:
                        if child.poll() is None:
                            os.killpg(child.pid, signal.SIGKILL)
                            child.communicate(timeout=3)
                    print(json.dumps(dict(host=host, fd_limit=options.fd_limit, trial=repeat, stage=stage, preceding_record=earlier,
                                          action=outcome, returned=child.returncode, totals=counts,
                                          feedback_ms=round(elapsed*1000,3), group_gone=True)), flush=True)
