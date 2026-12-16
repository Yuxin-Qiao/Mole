import json, os, subprocess as sp, time, statistics
import psutil
from pathlib import Path

exe = Path('win/bin/status.exe').resolve()
def measure(count):
    start=time.monotonic()
    proc=sp.Popen([str(exe),'--watch','--interval','1s'],stdout=sp.PIPE)
    metrics=psutil.Process(proc.pid)
    readings=[]
    try:
        for i in range(count):
            row=json.loads(proc.stdout.readline())
            readings.append((time.monotonic()-start,metrics.num_handles(),metrics.memory_info().rss))
    finally:
        proc.terminate()
        proc.wait(timeout=5)
    print('samples, first, middle, last',count,readings[0],readings[count//2],readings[-1],flush=True)
    return readings
a,b=measure(16),measure(16)
if all(all(x[4][k]<x[9][k]<x[-1][k] for x in (a,b)) for k in [1]) or all(x[-1][2]>x[4][2]*1.3 for x in (a,b)):
    measure(48)
