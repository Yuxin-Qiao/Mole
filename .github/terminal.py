import os,sys,subprocess as sp,tempfile,pathlib,json,time,shutil,threading
from winpty import PtyProcess,Backend
P=pathlib.Path
shell=[shutil.which(sys.argv[1]),'-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',str(P('mole.ps1').resolve())]
errors=[]
def validate(b):
    return isinstance(json.loads(b.decode('utf8')),dict)
def terminal(args):
    p=PtyProcess.spawn(sp.list2cmdline(args),backend=Backend.ConPTY,dimensions=(1000,400))
    data=[]
    def read():
        try:
            while True: data.append(p.read())
        except EOFError: pass
    th=threading.Thread(target=read,daemon=True)
    th.start()
    th.join(30)
    if th.is_alive():
        p.terminate(force=True)
        raise TimeoutError
    return ''.join(data).encode(),p.exitstatus
with tempfile.TemporaryDirectory() as t:
    for key in ['USERPROFILE','APPDATA','LOCALAPPDATA','fixture']:
        d=P(t)/key
        d.mkdir()
        os.environ[key]=str(d)
    (d/'test.txt').write_text('test')
    for cmd in ['--version','uninstall --list','uninstall --dry-run','clean --dry-run','optimize --dry-run']:
        with tempfile.TemporaryDirectory() as home:
            env=dict(os.environ,USERPROFILE=home)
            r=sp.run(shell+cmd.split(),capture_output=True,env=env,timeout=150,stdin=sp.DEVNULL)
            try:
                assert r.returncode==0
                if cmd.startswith('uninstall'):
                    rows=json.loads(r.stdout)
                    assert isinstance(rows,list) and rows
                    print('inventory',len(rows))
                else: assert (b'Mole version' if cmd=='--version' else b'Dry run complete') in r.stdout
            except Exception: errors.append(cmd)
            print(cmd,r.returncode,len(r.stdout),len(r.stderr),cmd not in errors,flush=True)
    for name in ['analyze','status']:
        for wrap in [False,True]:
            args=(shell+[name] if wrap else [str(P('bin',name+'.exe').resolve())])+['--json']+([str(d)] if name=='analyze' else [])
            for mode in ['pipe','pty']:
                start=time.monotonic()
                try:
                    if mode=='pipe':
                        r=sp.run(args,capture_output=True,timeout=40,stdin=sp.DEVNULL)
                        b,rc=r.stdout,r.returncode
                    else: b,rc=terminal(args)
                    print(name,wrap,mode,rc,len(b),round(time.monotonic()-start,2),b'\x1b]11;' in b,b[:12].hex(),flush=True)
                    assert rc==0 and validate(b)
                except Exception as e:
                    print(type(e).__name__,str(e)[:90])
                    errors.append((name,wrap,mode))
print('exceptions',errors)
sys.exit(bool(errors))
