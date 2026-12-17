import os,sys,subprocess as sp,tempfile,pathlib,json,time
P=pathlib.Path
host=sys.argv[1]
def run(args):
    return sp.run([host,'-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',*args],capture_output=True,timeout=100)
with tempfile.TemporaryDirectory() as t:
    for root in [os.environ['RUNNER_TEMP']+'/base',str(P.cwd())]:
        for mode in ['bad','offline']:
            dest=P(t)/('Space '+str(time.time_ns()))
            r=run(['.github/native.ps1',root,str(dest),mode])
            msg=r.stdout+r.stderr
            mismatch=b'did not match its published checksum and was deleted' in msg
            launcher=(dest/'mo.cmd').exists()
            print(P(root).name,mode,r.returncode,mismatch,launcher,msg.count(b'MOCK '),flush=True)
            bad=mode=='bad'
            stop=bad and root==str(P.cwd())
            assert mismatch==bad and b'MOCK ' in msg and launcher!=stop and r.returncode==int(stop) and not list((dest/'bin').glob('*.exe')),msg[-1200:]
            if stop: assert msg.count(b'MOCK ')==2
