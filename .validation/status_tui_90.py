import fcntl
import struct
import termios
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

fixture, source = [Path(a).resolve() for a in sys.argv[1:3]]
sys.dont_write_bytecode = True
sys.path.insert(0,str(fixture.parent))
spec = importlib.util.spec_from_file_location('interactive_pty',fixture)
driver=importlib.util.module_from_spec(spec)
sys.modules[spec.name]=driver
spec.loader.exec_module(driver)

class TerminalWithBackTab(driver.Terminal):
    def csi(self, params, intermediate, final):
        if final == 'Z' and not intermediate and (not params or params.isdecimal()):
            n = int(params or '1') or 1
            x = ((min(self.x,self.columns-1)-1)//8 - (n-1))*8
            self.move(max(x,0),self.y)
            return
        return super().csi(params,intermediate,final)
driver.Terminal=TerminalWithBackTab
duration=int(sys.argv[3]) if len(sys.argv)>3 else 90

def command(*args):
    return subprocess.run(args,capture_output=True,text=True,check=True,timeout=3).stdout

def cpu(seconds):
    x=seconds.split(":")
    return sum(float(el)*60**i for i,el in enumerate(reversed(x)))

with tempfile.TemporaryDirectory(prefix='mole-status-live-') as temp:
    top=Path(temp)
    entry=driver.make_entrypoint(source,source/'bin',top/'entry')
    for cap in ('1',''):
        case=top/('cap-'+(cap or 'default'))
        case.mkdir()
        home,scratch,guard=[case/name for name in ('home','scratch','guard')]
        env=driver.child_env(home,scratch,guard)
        env['GOMAXPROCS']=cap
        evidence=dict(cap=cap or 'default',steps=[],checkpoints=[])
        with driver.session([str(entry),'status'],env,case,'dark',evidence,None) as live:
            def ready(lines):
                joined='\n'.join(lines)
                return {'visible':True} if all(n in joined for n in ('Status','Health','CPU','Memory')) else None
            live.await_screen('first usable metrics',ready)
            ps=command('/bin/ps','-axo','pid=,ppid=,comm=')
            descendants={live.process.pid}
            pool=[line.split(maxsplit=2) for line in ps.splitlines() if len(line.split(maxsplit=2))==3]
            for _ in range(10):
                descendants.update(int(pid) for pid,ppid,name in pool if int(ppid) in descendants)
            matches=[pid for pid,ppid,name in pool if int(pid) in descendants and Path(name).name=='status-go']
            assert len(matches)==1, len(matches)
            pid=matches[0]
            evidence['process']='status-go'
            evidence['duration_s']=duration
            t0=time.monotonic()
            deadline=t0+duration
            next_tick=t0
            last_size=len(live.raw)
            last_t=t0
            max_gap=0
            bursts=0
            while time.monotonic()<deadline:
                live.pump(.02)
                assert live.child_status is None
                now=time.monotonic()
                if len(live.raw)>last_size:
                    bursts+=1
                    max_gap=max(max_gap,now-last_t)
                    last_size=len(live.raw)
                    last_t=now
                if now>=next_tick:
                    proc = Path('/proc') / pid
                    stat = (proc / 'stat').read_text().rsplit(')', 1)[1].split()
                    seconds = (int(stat[11]) + int(stat[12])) / os.sysconf('SC_CLK_TCK')
                    rss_kib = int(stat[21]) * os.sysconf('SC_PAGE_SIZE') // 1024
                    fd = len(list((proc / 'fd').iterdir()))
                    evidence['checkpoints'].append(dict(at_s=now-t0,cpu_s=seconds,
                        rss_kib=rss_kib,fds=fd,
                        wire=len(live.raw),wire_bursts=bursts))
                    next_tick+=10
            def resize(w,h):
                term=live.terminal
                def fit(grid):
                    lines=[(line+term.blank(w))[:w] for line in grid[:h]]
                    return lines+[term.blank(w) for _ in range(h-len(lines))]
                prev=fit(term.cells)
                term.primary=fit(term.primary)
                term.cells=prev if term.alt else term.primary
                term.columns,term.rows=w,h
                term.top,term.bottom=0,h-1
                term.move(min(term.x,w-1),min(term.y,h-1))
                fcntl.ioctl(live.slave,termios.TIOCSWINSZ,struct.pack("HHHH",h,w,0,0))
            for w,h in ([(40,10),(60,12),(80,24),(120,40),(driver.COLUMNS,driver.ROWS)] if duration<90 else []):
                previous=len(live.raw)
                resize(w,h)
                def visible(lines):
                    screen='\n'.join(lines)
                    if len(live.raw)>previous and ('Terminal too small' in screen or ('CPU' in screen and 'Memory' in screen)):
                        return dict(width=w,height=h,reason='fallback' if 'Terminal too small' in screen else 'metrics')
                live.await_screen(f'resize {w}x{h}',visible)
            start_exit=time.monotonic()
            live.finish(b'q')
            evidence['exit_ms']=(time.monotonic()-start_exit)*1000
            evidence['max_ui_burst_gap_s']=max_gap
        assert not (scratch/'forbidden-exec').exists()
        print(json.dumps(evidence),flush=True)
