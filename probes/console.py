import json, os, subprocess as sp, threading
from pathlib import Path
from winpty import PtyProcess

base = Path(os.environ['RUNNER_TEMP'])
target = base / '--data 测试'
target.mkdir()
(target / 'item.txt').write_text('fixture')
args = ['analyze', '--json', '--', target.name]
def validate(raw):
    obj = json.loads(raw)
    assert Path(obj['path']).name == target.name and obj['total_files'] == 1
for version, host in [(5, 'powershell.exe'), (7, 'pwsh.exe')]:
    folder = base / f'cli {version} 测试'
    installed = folder / 'installed'
    for entry in [[host,'-NoProfile','-File',str(installed/'mole.ps1')], [str(installed/'mo.cmd')], [str(folder/'package'/'mo.exe')]]:
        run = sp.run(entry + args, cwd=base, capture_output=True, timeout=50)
        print(version, Path(entry[0]).name, run.returncode, len(run.stdout), len(run.stderr), flush=True)
        assert run.returncode == 0, run.stderr[:250]
        validate(run.stdout.decode('utf-8-sig'))
    # A silent ConPTY does not answer terminal queries. No keyboard input is sent.
    os.environ['PATH'] = str(installed) + os.pathsep + os.environ['PATH']
    for command in ([str(folder/'package'/'mo.exe'), *args],
                    [os.environ['COMSPEC'], '/d', '/c', 'mo.cmd', *args]):
        proc = PtyProcess.spawn(command, cwd=str(base), dimensions=(45,250))
        data = []
        def read():
            try:
                while True:
                    part=proc.read(4096)
                    if not part:break
                    data.append(part)
            except EOFError:pass
        thread=threading.Thread(target=read, daemon=True)
        thread.start()
        thread.join(35)
        if thread.is_alive():
            proc.close(force=True)
            raise TimeoutError('silent terminal')
        import re
        raw=''.join(data)
        assert not re.search(r'\x1b\](10|11);\?',raw)
        plain=re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]|\x1b\]0;[^\x07\x1b]*(?:\x07|\x1b\\)','',raw)
        print('ConPTY framing',len(raw),ascii(plain[:110]),proc.exitstatus,flush=True)
        validate(plain.strip())
        assert proc.exitstatus == 0
        print('ConPTY passed',version,proc.exitstatus)
