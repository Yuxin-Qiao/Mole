"""A/A for an optional sampling harness, using only owned subprocesses."""
import json, os, resource, statistics, subprocess, time
results=[]
for trial in range(30):
    for mode in (('plain','sample') if trial%2==0 else ('sample','plain')):
        start=time.monotonic()
        ru=resource.getrusage(resource.RUSAGE_CHILDREN)
        p=subprocess.Popen(['/bin/sh','-c','/bin/sleep 0.10; printf DONE'],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        polls=0
        if mode=='sample':
            while p.poll() is None:
                resource.getrusage(resource.RUSAGE_CHILDREN)
                polls+=1
                time.sleep(.005)
        out,err=p.communicate(timeout=2)
        elapsed=(time.monotonic()-start)*1000
        ru2=resource.getrusage(resource.RUSAGE_CHILDREN)
        assert p.returncode==0 and out==b'DONE' and not err
        results.append(dict(mode=mode,trial=trial,wall_ms=elapsed,polls=polls,child_cpu_s=ru2.ru_utime+ru2.ru_stime-ru.ru_utime-ru.ru_stime))
def check(value,expected):
    if value!=expected: raise AssertionError('missed expected output')
for expected in (b'DONE',b'WRONG'):
    try: check(b'DONE',expected)
    except AssertionError:
        assert expected==b'WRONG'
        print(json.dumps(dict(negative=True,failed=True)))
    else:
        assert expected==b'DONE'
for result in results: print(json.dumps(result))
