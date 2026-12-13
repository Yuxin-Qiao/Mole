"""Compare Go CPU visibility and an independent bounded I/O task queue."""
import concurrent.futures, json, os, sys, pathlib, resource, statistics, subprocess, tempfile, time
with tempfile.TemporaryDirectory(prefix='mole-probe-go-') as tmp:
    p=pathlib.Path(tmp)
    source=p/'probe.go'
    source.write_text('package main\nimport ("fmt";"runtime")\nfunc main(){fmt.Println(runtime.NumCPU(),runtime.GOMAXPROCS(0))}\n')
    exe=p/'probe'
    subprocess.run(["go","build","-o",str(exe),str(source)],check=True)
    for cap in (None,'1','2'):
        env=os.environ.copy()
        if cap: env['GOMAXPROCS']=cap
        else: env.pop('GOMAXPROCS',None)
        cpu,maxprocs=map(int,subprocess.check_output([exe],env=env).split())
        print(json.dumps(dict(cap=cap,cpu=cpu,maxprocs=maxprocs,fd=resource.getrlimit(resource.RLIMIT_NOFILE))),flush=True)
    for round_ in range(5):
        for workers in ((1,2,4,8) if round_%2==0 else (8,4,2,1)):
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                def task(i):
                    subprocess.run(['/bin/sleep','0.2' if i%10==0 else '0.02'],check=True)
                    return i
                start=time.monotonic()
                jobs=[pool.submit(task,i) for i in range(20)]
                times=[]
                while not all(f.done() for f in jobs):
                    t=time.monotonic()
                    subprocess.run(['/usr/bin/true'],check=True)
                    times.append(1000*(time.monotonic()-t))
                    time.sleep(.015)
                assert [f.result() for f in jobs]==list(range(20))
                print(json.dumps(dict(round=round_,workers=workers,seconds=time.monotonic()-start,foreground_ms=times)),flush=True)
