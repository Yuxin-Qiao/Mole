"""Verify a real CLI subdirectory cache against an independent inode total."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

source=Path(sys.argv[1]).resolve()

def oracle(path):
    sizes={}
    for file in path.iterdir():
        status=file.stat()
        sizes[(status.st_dev,status.st_ino)]=min(status.st_size,status.st_blocks*512)
    return len(sizes),sum(sizes.values())

for rep in range(4):
    with tempfile.TemporaryDirectory(prefix="mole-cross-process-cache-") as raw:
        home=Path(raw)
        root=home/"input"
        directory=root/"subdir"
        directory.mkdir(parents=True)
        for i in range(5003):
            (directory/f"row-{i:05d}").write_bytes(bytes([i%255])*137)
        env=dict(HOME=raw,TMPDIR=raw,PATH="/usr/bin:/bin:/usr/sbin:/sbin",
                 TERM="dumb",MOLE_TEST_NO_AUTH="1",GOMAXPROCS="1")
        cache=home/".cache/mole/analyzer"
        wanted=oracle(directory)

        def run(phase, rewritten):
            before=list(cache.glob("*.cache"))
            inode_before=[p.stat().st_ino for p in before]
            started=time.monotonic()
            p=subprocess.run([source/"mole","analyze","--json",root],env=env,cwd=home,
                             capture_output=True,check=True,text=True,timeout=12)
            elapsed=(time.monotonic()-started)*1000
            result=json.loads(p.stdout)
            assert result["scan_status"]=="complete" and not p.stderr
            assert result["total_files"]==wanted[0] and result["total_size"]==wanted[1],(phase,result,wanted)
            record,=cache.glob("*.cache")
            stamp=record.stat()
            assert ((stamp.st_ino not in inode_before)==rewritten), (phase,stamp.st_ino,inode_before)
            print(json.dumps(dict(rep=rep,phase=phase,elapsed_ms=round(elapsed,3),
                                  cache_bytes=stamp.st_size,atomic_rewrite=rewritten,
                                  file_count=wanted[0],measured_bytes=wanted[1])),flush=True)
            return record

        record=run("cold",True)
        run("fresh-cross-process",False)
        record.write_bytes(b"damaged gob fixture")
        # Keep the damaged inode alive while Linux unlinks the entry and
        # republishes it. Otherwise the filesystem can reuse its inode.
        with record.open("rb") as damaged:
            run("corrupt-cache",True)
            assert damaged.read() == b"damaged gob fixture"
        original=directory.stat()
        directory.rename(home/"former")
        directory.mkdir()
        for i in range(129):
            (directory/f"replacement-{i:03d}").write_bytes(b"replacement"*167)
        os.utime(directory,ns=(original.st_atime_ns, original.st_mtime_ns))
        replacement=directory.stat()
        assert replacement.st_ino != original.st_ino and replacement.st_mtime_ns == original.st_mtime_ns
        wanted=oracle(directory)
        run("same-mtime-different-inode",True)
        run("replacement-hot-cross-process",False)
