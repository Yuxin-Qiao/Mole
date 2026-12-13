"""Consume actual PTY output in paced chunks during repeated resize and input."""
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import termios
import time

source, driver_path = (Path(arg).resolve() for arg in sys.argv[1:3])
sys.dont_write_bytecode = True
sys.path.insert(0, str(driver_path.parent))
spec = importlib.util.spec_from_file_location("interactive_pty", driver_path)
driver = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = driver
spec.loader.exec_module(driver)
driver.STEP_TIMEOUT = 10

class TerminalWithBackTab(driver.Terminal):
    def csi(self, params, intermediate, final):
        if final == "Z" and not intermediate and (not params or params.isdecimal()):
            count = int(params or "1") or 1
            column = ((min(self.x,self.columns-1)-1)//8 - (count-1))*8
            self.move(max(column,0),self.y)
            return b""
        return super().csi(params, intermediate, final)

driver.Terminal = TerminalWithBackTab

def resize(session,w,h):
    term = session.terminal
    def fit(grid):
        rows=[(line+term.blank(w))[:w] for line in grid[:h]]
        return rows+[term.blank(w) for _ in range(h-len(rows))]
    alt=fit(term.cells)
    term.primary=fit(term.primary)
    term.cells=alt if term.alt else term.primary
    term.columns,term.rows=w,h
    term.top,term.bottom=0,h-1
    term.move(min(term.x,w-1),min(term.y,h-1))
    fcntl.ioctl(session.slave,termios.TIOCSWINSZ,struct.pack("HHHH",h,w,0,0))

with tempfile.TemporaryDirectory(prefix="mole-rate-pty-") as raw:
    top=Path(raw)
    fixture=top/"wide-data"
    fixture.mkdir()
    for i in range(25):
        (fixture/f"visible-{i:02d}").write_bytes(b"x")
    entry=driver.make_entrypoint(source,source/"bin",top/"entry")
    for program in ("analyze","status"):
        for chunk in (96,192):
            case=top/f"{program}-{chunk}"
            case.mkdir()
            home,scratch,guard=(case/key for key in ("home","scratch","guard"))
            env=driver.child_env(home,scratch,guard)
            driver.seed_overview(source,home)
            env["GOMAXPROCS"]="1"
            receipt=dict(program=program,bytes_per_chunk=chunk,period_ms=20,steps=[],resizes=[])
            args=[str(entry),program]
            if program=="analyze":
                args.append(str(fixture))
            theme="dark" if chunk==96 else "light"
            with driver.session(args,env,case,theme,receipt,None) as s:
                original_read=os.read
                next_read=0.0
                capture_clock=[]
                def throttle(fd,count):
                    global next_read
                    if fd!=s.master:
                        return original_read(fd,count)
                    pause=next_read-time.monotonic()
                    if pause>0:
                        time.sleep(pause)
                    payload=original_read(fd,min(count,chunk))
                    now=time.monotonic()
                    next_read=now+.020
                    if payload:
                        capture_clock.append((now,len(payload)))
                    return payload
                os.read=throttle
                try:
                    def selected(lines):
                        return next((row for row in lines if row.lstrip().startswith("▶") and "visible-" in row),"")
                    def panel(lines):
                        return all(token in "\n".join(lines) for token in ("Status","CPU","Memory"))

                    s.await_screen("first usable frame",lambda lines: {"usable":True} if (
                        bool(selected(lines)) if program=="analyze" else panel(lines)) else None)
                    if program=="analyze":
                        def focus_id(rows):
                            row = selected(rows)
                            return row.split("visible-")[1][:2] if row else None
                        original=focus_id(s.terminal.lines)
                        s.await_screen("down moves focus once",lambda rows: {"moved":True} if focus_id(rows) not in (None,original) else None,key=driver.CSI+b"B")
                        wanted=focus_id(s.terminal.lines)
                    for repetition in range(4):
                        for w,h in ((40,10),(60,12),(80,24),(120,40),(132,44)):
                            before=len(s.raw)
                            began=time.monotonic()
                            resize(s,w,h)
                            def layout(lines):
                                text="\n".join(lines)
                                if len(s.raw)==before or len(lines)!=h:
                                    return None
                                if program=="analyze":
                                    good="Analyze" in text
                                    if w>=120:
                                        good=good and f"visible-{wanted}" in selected(lines)
                                else:
                                    good=panel(lines) if w>=120 else "Terminal too small" in text
                                return {"geometry":[w,h]} if good else None
                            try:
                                s.await_screen(f"resize {w}x{h}",layout)
                            except AssertionError as failure:
                                print(json.dumps(dict(program=program, chunk=chunk, width=w, height=h,
                                    repetition=repetition, frame=s.terminal.lines[:18],
                                    wire_delta=len(s.raw)-before, pending=len(s.terminal.pending),
                                    wanted=wanted if program=="analyze" else None)), file=sys.stderr)
                                raise failure
                            receipt["resizes"].append(dict(shape=[w,h],round=repetition,
                                                           redraw_ms=round((time.monotonic()-began)*1000,3),
                                                           consumed_bytes=len(s.raw)-before))
                    if program=="status":
                        s.await_screen("keyboard during paced output",
                                       lambda rows: {"core_count":4} if panel(rows) and driver.preferences(home).get("cpu_cores")=="4" else None,key=b"c")
                    started=time.monotonic()
                    s.finish(b"q")
                    receipt["exit_ms"]=round((time.monotonic()-started)*1000,3)
                finally:
                    os.read=original_read
            assert capture_clock and all(v<=chunk for _,v in capture_clock)
            assert all(b[0]-a[0]>=.018 for a,b in zip(capture_clock,capture_clock[1:]))
            receipt["read_chunks"]=len(capture_clock)
            print(json.dumps(receipt,ensure_ascii=False),flush=True)
