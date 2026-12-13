"""Keep Analyze and a native Status watch active in both startup orders."""
from contextlib import nullcontext
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import statistics
import subprocess
import sys
import tempfile
import time

definitions = Path(__file__).with_name("real_pty_matrix.py")
namespace = dict(__name__="pty_utilities", __file__=str(definitions))
script = definitions.read_text().split('\nwith tempfile.TemporaryDirectory(prefix="mole-terminal-matrix-")', 1)[0]
exec(compile(script,str(definitions),"exec"),namespace)
driver, checkout = (namespace[k] for k in ("driver","src"))
wait = namespace["wait"]
duration = 30
child_count = 12
per_child = 135
repeat_count = 2

def ps_rows():
    rows = subprocess.check_output(["/bin/ps","-axo","pid=,pgid=,rss=,time=,comm="],
                                   text=True,timeout=3)
    return [line.split(None,4) for line in rows.splitlines() if len(line.split(None,4))==5]

def cpu_seconds(raw):
    return sum(float(piece)*60**i for i,piece in enumerate(reversed(raw.split(":"))))

def get_resource(group, executable):
    members = [row for row in ps_rows() if int(row[1]) == group]
    identified = [row for row in members if Path(row[4]).name == executable]
    assert len(identified)==1,(group,executable,[Path(x[4]).name for x in members])
    pid,_,rss,clock,_ = identified[0]
    files = subprocess.run(["/usr/sbin/lsof","-a","-p",pid,"-Ff"],capture_output=True,timeout=3,check=True,text=True)
    fds = sum(re.fullmatch(r"f\d+",line) is not None for line in files.stdout.splitlines())
    return dict(rss_kib=int(rss),cpu_s=cpu_seconds(clock),fds=fds,members=len(members))

def wait_gone(pgid):
    begun=time.monotonic()
    while time.monotonic()-begun < 3:
        if not any(int(row[1])==pgid for row in ps_rows()):
            return round((time.monotonic()-begun)*1000,3)
        time.sleep(.02)
    raise AssertionError(("known process group still active",pgid))

def stop_watch(proc):
    assert proc.poll() is None
    start=time.monotonic()
    os.killpg(proc.pid,signal.SIGINT)
    while time.monotonic()-start < 3:
        pid, status, usage = os.wait4(proc.pid,os.WNOHANG)
        if pid:
            proc.returncode=os.waitstatus_to_exitcode(status)
            assert proc.returncode==-signal.SIGINT
            return dict(exit_ms=round((time.monotonic()-start)*1000,3),
                        cpu_s=usage.ru_utime+usage.ru_stime,peak_rss_bytes=usage.ru_maxrss,
                        process_group_gone_ms=wait_gone(proc.pid))
        time.sleep(.01)
    raise AssertionError("watch remained after interruption")

def selected(rows):
    for row in rows:
        if row.lstrip().startswith("▶") and (hit:=re.search(r"group-\d\d", row)):
            return hit[0]
    return None

with tempfile.TemporaryDirectory(prefix="mole-sustained-combined-") as raw:
    root=Path(raw)
    data=root/"fixture"
    expected=hashlib.sha256()
    for i in range(child_count):
        directory=data/f"group-{i:02d}"
        directory.mkdir(parents=True)
        for n in range(per_child):
            key=f"sample-{i:02d}-{n:03d}"
            (directory/key).write_bytes(b"x"*4096)
            expected.update(key.encode()+b"\x00")
    entry=driver.make_entrypoint(checkout,checkout/"bin",root/"entry")
    for pair in range(repeat_count):
        modes=("watch-alone","analyze-alone","watch-first","analyze-first")
        for mode in (modes if pair%2==0 else modes[::-1]):
            case=root/f"{pair}-{mode}"
            case.mkdir()
            home, scratch, guard=(case/name for name in ("home","tmp","guard"))
            env=driver.child_env(home,scratch,guard)
            env["GOMAXPROCS"]="1"
            driver.seed_overview(checkout,home)
            checks=subprocess.run([str(entry),"analyze","--json",str(data)],cwd=case,env=env,
                                  capture_output=True,timeout=6,check=True)
            scan=json.loads(checks.stdout)
            assert not checks.stderr and scan["total_files"]==child_count*per_child
            assert scan["total_size"]==child_count*per_child*4096 and scan["scan_status"]=="complete"
            receipt=dict(mode=mode,pair=pair,steps=[],resources=[],seconds=duration,
                         fixture_manifest_sha256=expected.hexdigest(),fixture_items=scan["total_files"],
                         verified_bytes=scan["total_size"])
            use_analyze=mode!="watch-alone"
            with tempfile.TemporaryFile() as frames,tempfile.TemporaryFile() as errors:
                watch=None
                def start():
                    return subprocess.Popen([str(entry),"status","--watch","--interval","1s"],env=env,cwd=case,
                                            stdin=subprocess.DEVNULL,stdout=frames,stderr=errors,start_new_session=True)
                def wait_first(active=None):
                    deadline=time.monotonic()+5
                    while os.fstat(frames.fileno()).st_size==0:
                        assert watch.poll() is None and time.monotonic()<deadline
                        if active is None:
                            time.sleep(.02)
                        else:
                            active.pump(.02)
                try:
                    if mode in ("watch-alone","watch-first"):
                        watch=start()
                        wait_first()
                    with (driver.session([str(entry),"analyze",str(data)],env,case,"dark",receipt,None)
                          if use_analyze else nullcontext()) as active:
                        if active:
                            wait(active,"first Analyze group",selected)
                        if mode=="analyze-first":
                            watch=start()
                            wait_first(active)
                        if active:
                            receipt["analyze_start_before_watch"]=mode=="analyze-first"
                        begin=time.monotonic()
                        next_action=0.0
                        next_sample=0.0
                        rounds=0
                        while time.monotonic()-begin < duration:
                            into=time.monotonic()-begin
                            if into>=next_sample:
                                snapshot={"at_s":round(into,3)}
                                if active:
                                    snapshot["analyze"]=get_resource(active.process.pid,"analyze-go")
                                if watch:
                                    snapshot["watch"]=get_resource(watch.pid,"status-go")
                                # Bound the test well above normal peaks and stop on unusual resource use.
                                assert all(v["rss_kib"]<200*1024 and v["fds"]<96 and v["members"]<20
                                           for k,v in snapshot.items() if k!="at_s"),snapshot
                                receipt["resources"].append(snapshot)
                                next_sample += 3
                            if active and into>=next_action:
                                origin=selected(active.terminal.lines)
                                sibling=wait(active,"down",lambda rows: selected(rows) if selected(rows) not in (origin,None) else None,
                                             event=driver.CSI+b"B")
                                suffix=sibling[-2:]
                                wait(active,"enter selected directory",
                                     lambda rows: suffix if any(f"sample-{suffix}-" in r for r in rows) else None,event=b"\r")
                                wait(active,"return focus",
                                     lambda rows: sibling if selected(rows)==sibling else None,event=driver.CSI+b"D")
                                current=wait(active,"up to original",lambda rows: origin if selected(rows)==origin else None,
                                             event=driver.CSI+b"A")
                                assert current==origin
                                rounds+=1
                                next_action+=2
                            if active:
                                active.pump(.025)
                                assert active.child_status is None
                            else:
                                time.sleep(.025)
                            if watch:
                                assert watch.poll() is None
                        receipt["rounds"]=rounds
                        receipt["overlap_elapsed_s"]=round(time.monotonic()-begin,3)
                        if active:
                            assert rounds>=12
                            started=time.monotonic()
                            active.finish(b"q")
                            receipt["analyze_exit_ms"]=round((time.monotonic()-started)*1000,3)
                    if use_analyze:
                        receipt["analyze_group_gone_ms"]=wait_gone(active.process.pid)
                    if watch:
                        receipt["watch_exit"]=stop_watch(watch)
                        frames.seek(0)
                        parsed=[json.loads(line) for line in frames]
                        errors.seek(0)
                        assert len(parsed)>=24 and not errors.read()
                        assert all(row.get("cpu") and row.get("memory") for row in parsed)
                        receipt["watch_frames"]=len(parsed)
                        receipt["watch_first_and_last_timestamp"]=[parsed[0]["collected_at"],parsed[-1]["collected_at"]]
                    assert not (scratch/"forbidden-exec").exists()
                finally:
                    if watch and watch.poll() is None:
                        os.killpg(watch.pid,signal.SIGKILL)
                        watch.wait(timeout=3)
            assert sum(len(list(d.iterdir())) for d in data.iterdir())==child_count*per_child
            print(json.dumps(receipt,ensure_ascii=False),flush=True)
