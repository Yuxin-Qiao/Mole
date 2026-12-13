"""Exercise the installed-style Analyze route with a real Darwin PTY."""
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import select
import struct
import sys
import tempfile
import termios
import time

upstream_driver, src = [Path(value).resolve() for value in sys.argv[1:3]]
sys.dont_write_bytecode = True
sys.path.insert(0, str(upstream_driver.parent))
spec = importlib.util.spec_from_file_location("interactive_pty", upstream_driver)
driver = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = driver
spec.loader.exec_module(driver)
driver.COLUMNS, driver.ROWS = 80, 24
driver.SESSION_KEYS.add(b"unique")
driver.STEP_TIMEOUT = 6
CSI = driver.CSI
wide_only = int(sys.argv[3]) if len(sys.argv) == 4 else None

def populate(root):
    root.mkdir()
    for count in ((wide_only,) if wide_only else (1000, 10000)):
        dest = root/f"wide-{count}"
        dest.mkdir()
        for i in range(count):
            name = f"item-{i:05}"
            if i == count-1:
                name = "zzzz-unique-target"
            elif i % 10 == 0:
                name += "-中文-e\u0301"
            (dest/name).write_bytes(b"x"*17)
    if wide_only:
        return
    deep = root/"nested"
    deep.mkdir()
    for index in range(20):
        project = deep/f"project-{index:02}"
        for path in ("plain", "node_modules", ".git", "a/b/c/d/e/f/g/h"):
            folder = project/path
            folder.mkdir(parents=True)
            for row in range(50):
                (folder/f"payload-{row:02}").write_bytes(b"x"*17)
    os.link(deep/"project-00/plain/payload-00", deep/"project-01/plain/shared-hardlink")
    (deep/"project-01/plain/empty-sparse").touch()
    with (deep/"project-01/plain/empty-sparse").open("wb") as f:
        f.truncate(64 * 1024 * 1024)
    (deep/"project-01/plain/absent-link").symlink_to("not-in-fixture")
    # An explicitly flagged unavailable subtree. Fixture cleanup restores its mode.
    unavailable = deep/"project-19/plain"
    unavailable.chmod(0)

def repaint_window(active, columns, rows):
    terminal = active.terminal
    def adapt(array):
        out = [(r+terminal.blank(columns))[:columns] for r in array[:rows]]
        return out+[terminal.blank(columns) for _ in range(rows-len(out))]
    alt = adapt(terminal.cells)
    terminal.primary = adapt(terminal.primary)
    terminal.cells = alt if terminal.alt else terminal.primary
    terminal.columns, terminal.rows = columns, rows
    terminal.top, terminal.bottom = 0, rows-1
    terminal.move(min(terminal.x,columns-1),min(terminal.y,rows-1))
    fcntl.ioctl(active.slave,termios.TIOCSWINSZ,struct.pack("HHHH",rows,columns,0,0))

def choose(lines):
    for line in lines:
        if line.lstrip().startswith("▶"):
            match=re.search(r"(?:item-\d+|project-\d+|zzzz-unique-target)",line)
            if match:
                return match[0]
    return None

def wait(active, label, cond, *, event=None, action=None, delay=0):
    started = time.monotonic()
    before = len(active.raw)
    if event is not None:
        active.send(event)
    if action is not None:
        action()
    while time.monotonic()-started<driver.STEP_TIMEOUT:
        active.pump(.02)
        if delay:
            time.sleep(delay)
        if active.child_status is not None:
            raise AssertionError(f"exited during {label}: {active.child_status}")
        if active.ready() and not active.terminal.pending and 2026 not in active.terminal.modes:
            expected = cond(active.terminal.lines)
            if expected is not None and len(active.raw)>before:
                active.receipt["steps"].append(dict(event=label,ms=1000*(time.monotonic()-started),
                    session_ms=1000*(time.monotonic()-active.start),wire_bytes=len(active.raw)-before,result=expected))
                return expected
    raise AssertionError(f"{label} timed out: {active.terminal.lines[:8]}")

def text(lines):
    return "\n".join(lines)

def interactive(active, dataset, slow):
    delay = .03 if slow else 0
    first = wait(active, "first selectable entry", lambda lines: choose(lines),delay=delay)
    active.receipt["first_select_elapsed_ms"]=active.receipt["steps"][0]["session_ms"]
    if dataset=="nested":
        deadline=time.monotonic()+6
        while "Scanning" in text(active.terminal.lines):
            active.pump(.02)
            if time.monotonic()>deadline: raise AssertionError("nested scan did not settle")
        first=choose(active.terminal.lines) or first
    for iteration in range(5):
        other = wait(active,"down",lambda lines: choose(lines) if choose(lines) not in (None,first) else None,
                     event=CSI+b"B",delay=delay)
        wait(active,"up",lambda lines: first if choose(lines)==first else None,event=CSI+b"A",delay=delay)
    if dataset == "nested":
        wait(active,"cd to child",lambda lines: "child" if "plain" in text(lines) or "node_modules" in text(lines) or ".git" in text(lines) else None,event=b"\r",delay=delay)
        wait(active,"back",lambda lines: "root" if choose(lines)==first else None,event=CSI+b"D",delay=delay)
    else:
        wait(active,"filter prompt",lambda lines: "filter" if "Filter:" in text(lines) else None,event=b"/",delay=delay)
        wait(active,"filter last",lambda lines:"last" if "(1 matches)" in text(lines) and "unique-target" in text(lines) else None,
             event=b"unique",delay=delay)
        active.send(b"\r")
    for w,h in [(40,10),(60,12),(120,40),(80,24)]:
        wait(active,f"resize {w}x{h}",lambda lines:"redrawn" if len(lines)==h and any("Analyze" in l for l in lines) else None,
             action=lambda: repaint_window(active,w,h),delay=delay)
    if dataset == "nested":
        assert choose(active.terminal.lines)==first
    else:
        wait(active,"clear filter",lambda lines:"cleared" if "Filter:" not in text(lines) and "item-" in text(lines) else None,
             event=b"\x1b",delay=delay)
    started=time.monotonic()
    active.finish(b"q")
    active.receipt["exit_ms"]=1000*(time.monotonic()-started)

def cancel(active, phase):
    deadline=time.monotonic()+6
    saw=None
    while time.monotonic()<deadline:
        active.pump(.005)
        if active.ready():
            screen=text(active.terminal.lines)
            if phase=="first-raw" or phase=="scanning" and "Scanning" in screen or phase=="selectable" and choose(active.terminal.lines):
                saw="Scanning" in screen
                break
    if saw is None:
        raise AssertionError(f"no controlled {phase} barrier")
    start=time.monotonic()
    active.finish(b"\x03")
    active.receipt["exit_ms"]=1000*(time.monotonic()-start)
    active.receipt["saw_scanning_at_cancel"]=saw

with tempfile.TemporaryDirectory(prefix="mole-terminal-matrix-") as directory:
    root=Path(directory)
    data=root/"input"
    populate(data)
    guard=driver.make_entrypoint(src,src/"bin",root/"entry")
    try:
        datasets = (f"wide-{wide_only}",) if wide_only else ("wide-1000","wide-10000","nested")
        for dataset in datasets:
            target=data/dataset
            modes=[(cap, index, "navigation") for cap in ("1","2","") for index in range(3)]
            if not wide_only and dataset!="wide-1000":
                modes += [("1",0,phase) for phase in ("first-raw","scanning","selectable")]
            for cap,index,mode in modes:
                run=root/f"{dataset}-{cap or 'auto'}-{index}-{mode}"
                run.mkdir()
                home,scratch,stubs=(run/name for name in ("home","scratch","guard"))
                env=driver.child_env(home,scratch,stubs)
                env["GOMAXPROCS"]=cap
                driver.seed_overview(src,home)
                receipt=dict(dataset=dataset,gomax=cap or "auto",trial=index,mode=mode,slow_pty=index==2,steps=[])
                try:
                    with driver.session([str(guard),"analyze",str(target)],env,run,"dark",receipt,None) as active:
                        if mode=="navigation":
                            interactive(active,dataset,index==2)
                        else:
                            cancel(active,mode)
                    receipt["completed"]=True
                except (AssertionError,OSError) as error:
                    receipt["completed"]=False
                    receipt["error"]=str(error).replace(str(root),"<fixture>")
                assert not (scratch/"forbidden-exec").exists()
                print(json.dumps(receipt,ensure_ascii=False),flush=True)
    finally:
        if not wide_only:
            (data/"nested/project-19/plain").chmod(0o700)
