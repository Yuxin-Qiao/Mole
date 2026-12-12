import fcntl,termios,json,os, pathlib, pty,select,subprocess,sys,tempfile,time,errno
s=pathlib.Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory() as d:
 d=pathlib.Path(d).resolve()
 (d/'data').mkdir()
 sample=d/'data'/'file'
 sample.write_bytes(b'x'*8192)
 env=dict(PATH='/usr/bin:/bin:/usr/sbin:/sbin',HOME=str(d),TERM='xterm-256color',MOLE_TEST_NO_AUTH='1')
 def own_terminal():
  os.setsid()
  fcntl.ioctl(0,termios.TIOCSCTTY,0)
 for args, want in [(['--json',str(sample.parent)],0),(['--json',str(d/'absent')],1),(['--help'],0)]:
  fd,slave=pty.openpty()
  start=time.monotonic()
  try:
   with subprocess.Popen([str(s/'mole'),'analyze',*args],stdin=slave,stdout=slave,stderr=slave,env=env,preexec_fn=own_terminal) as p:
    os.close(slave)
    payload=b''
    try:
     while True:
      remaining=start+8-time.monotonic()
      assert remaining>0 and select.select([fd],[],[],remaining)[0],'PTY timed out'
      try: chunk=os.read(fd,65536)
      except OSError as exc:
       if exc.errno!=errno.EIO: raise
       break
      if not chunk: break
      payload+=chunk
     rc=p.wait(timeout=2)
    finally:
     if p.poll() is None: p.kill()
  finally: os.close(fd)
  elapsed=time.monotonic()-start
  print('args', [pathlib.Path(a).name for a in args], 'rc',rc,'elapsed',round(elapsed,3),'esc',b'\x1b' in payload,flush=True)
  assert rc==want and b'\x1b' not in payload and elapsed<1,payload
  if args[0]=='--help': assert b'Usage: mo analyze' in payload
  elif want: assert not payload.lstrip().startswith(b'{')
  else:
   obj=json.loads(payload)
   assert obj['total_files']==1 and obj['total_size']==sample.stat().st_blocks*512
 print('PASS success JSON, missing root, help')
