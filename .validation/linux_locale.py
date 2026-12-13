"""Keep invalid-locale diagnostics separate from CLI output."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

cli = Path.cwd() / "mole"
with tempfile.TemporaryDirectory() as temp:
    for locale in ("C", "C.UTF-8", "zz_ZZ.bogus"):
        env = dict(os.environ, TERM="dumb", LC_ALL=locale, HOME=temp)
        for args in (("--help",), ("--version",), ("history", "--json")):
            run = subprocess.run([cli,*args],env=env,stdin=subprocess.DEVNULL,capture_output=True,timeout=5,check=True)
            if args[0] == "history":
                json.loads(run.stdout)
            else:
                assert run.stdout.strip()
            messages=run.stderr.splitlines()
            assert all(b"setlocale" in msg for msg in messages),messages
            assert bool(messages) == (locale == "zz_ZZ.bogus"),messages
            print(json.dumps(dict(locale=locale,command=args[0],diagnostics=len(messages),code=run.returncode)))
