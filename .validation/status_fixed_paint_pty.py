"""Measure Status frame count, CPU time and wire bytes with two fixed CPU values."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

source, driver_file, bins = (Path(p).resolve() for p in sys.argv[1:4])
sys.dont_write_bytecode = True
sys.path.insert(0, str(driver_file.parent))
spec = importlib.util.spec_from_file_location("interactive_pty", driver_file)
driver = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = driver
spec.loader.exec_module(driver)

def ps(*args):
    return subprocess.check_output(["/bin/ps", *args], timeout=4, text=True)

def read_cpu(pid):
    number = ps("-p", str(pid), "-o", "time=").strip()
    return sum(float(x) * 60**i for i, x in enumerate(reversed(number.split(":"))))

with tempfile.TemporaryDirectory(prefix="mole-fixed-paint-") as raw:
    top = Path(raw)
    builds = {"baseline": driver.make_entrypoint(source, bins, top/"baseline")}
    if len(sys.argv) >= 5 and sys.argv[4] != "-":
        builds["candidate"] = driver.make_entrypoint(source, Path(sys.argv[4]).resolve(), top/"candidate")
    duration = int(sys.argv[5]) if len(sys.argv) >= 6 else 12
    matrix = [(80,24,5,"dark"), (80,24,5,"light"), (80,24,90,"dark"), (80,24,90,"light"),
              (132,44,5,"dark"), (132,44,5,"light"), (132,44,90,"dark"), (132,44,90,"light")]
    if len(builds) > 1:
        matrix = matrix[:5]  # retain one wide-window control
    if os.environ.get("MOLE_PLAN_PAINT_WIDE_ONLY") == "1":
        matrix = [case for case in matrix if case[0] == 132]
    for pair, (width,height,usage,theme) in enumerate(matrix):
        driver.COLUMNS, driver.ROWS = width,height
        order = list(builds)
        if pair % 2:
            order.reverse()
        for build in order:
            entry = builds[build]
            case = top/f"{width}-{usage}-{theme}-{build}"
            case.mkdir()
            home, scratch, guard = [case/name for name in ("home","scratch","guard")]
            env = driver.child_env(home,scratch,guard)
            out = case/"paint.json"
            env.update(GOMAXPROCS="1", MOLE_PLAN_PAINT_RECEIPT=str(out), MOLE_PLAN_PAINT_CPU=str(usage))
            record = dict(build=build, width=width, height=height, theme=theme, fixed_cpu=usage, steps=[])
            with driver.session([str(entry),"status"], env, case, theme, record, None) as screen:
                def ready(rows):
                    text = "\n".join(rows)
                    return {"layout": "fallback" if width == 80 else "full"} if (
                        "Terminal too small" in text if width == 80 else all(
                         t in text for t in ("Status","CPU","Memory","Network"))) else None
                screen.await_screen("first status metrics",ready)
                state = [(int(a),int(b),Path(c).name) for line in ps("-axo","pid=,pgid=,comm=").splitlines()
                         if len(columns := line.split(None,2)) == 3 for a,b,c in [columns]]
                pid, = [pid for pid,pgid,name in state if pgid == screen.process.pid and name == "status-go"]
                cpu_before = read_cpu(pid)
                wire_before = len(screen.raw)
                begin = time.monotonic()
                while time.monotonic() - begin < duration:
                    screen.pump(0.02)
                    assert screen.child_status is None
                record["seconds"] = time.monotonic() - begin
                record["cpu_s_after_first"] = round(read_cpu(pid) - cpu_before, 3)
                record["wire_after_first"] = len(screen.raw) - wire_before
                screen.finish(b"q")
            record.update(json.loads(out.read_text()))
            assert record["frames"] > 0 and record["render_ns"] >= record["render_peak_ns"] > 0
            print(json.dumps(record, ensure_ascii=False), flush=True)
