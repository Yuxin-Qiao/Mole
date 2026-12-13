"""Check Linux's limiter with independently generated records and negative controls."""
from collections import defaultdict, deque
import difflib
import hashlib
import json
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import tempfile

checkout = Path(sys.argv[1]).resolve()
patch = Path(sys.argv[2]).resolve()
destination = Path(sys.argv[3]).resolve()
seed = 60349179
randomizer = random.Random(seed)

def expected(records, limit):
    keep = defaultdict(lambda: deque(maxlen=limit))
    for row in records:
        if row[:2] in (b'S\t', b'O\t'):
            keep[row[:1]].append(row)
    return b''.join(row+b'\n' for kind in (b'S',b'O') for row in keep[kind])

def extract(path):
    script = path.read_text()
    body = re.search(r"(?ms)^history_keep_newest\(\) \{\n(.*?)^\}",script)[1]
    return body[body.index("'")+1:body.rindex("'")]

inputs = []
manifest = []
for limit in (1,2,17,200):
    for count in (0,1,limit,limit+1,2*limit+11,5*limit+3,1113,5103):
        rows = []
        for i in range(count):
            column = randomizer.choice((b'S',b'O',b'O',b'O',b'X',b'o'))
            label = f"case{len(inputs):02d}-{(i*13)%43:02d}-{randomizer.choice(('nfc','中文','é','tab-fixed'))}".encode()
            rows.append(column+b"\t"+label+b"\t"+str(i).encode())
            if i%23==19:
                # Ensure repeated byte-identical rows still retain multiplicity.
                rows.append(rows[-1])
        payload = b"\n".join(rows)
        if len(inputs)%2==0 and payload:
            payload += b"\n"
        wanted = expected(rows,limit)
        identity = len(inputs)
        manifest.append(dict(id=identity,limit=limit,rows=len(rows),eof_newline=payload.endswith(b'\n'),
                             input_sha256=hashlib.sha256(payload).hexdigest(),
                             expected_sha256=hashlib.sha256(wanted).hexdigest()))
        inputs.append((limit,payload,wanted))
destination.write_text(json.dumps(dict(seed=seed,cases=manifest),indent=2)+"\n")

with tempfile.TemporaryDirectory(prefix="mole-ring-holdout-") as raw:
    root=Path(raw)
    (root/"bin").mkdir()
    initial=checkout/"bin/history.sh"
    shutil.copyfile(initial,root/"bin/history.sh")
    subprocess.run(["patch","-p1","-i",str(patch)],cwd=root,capture_output=True,check=True)
    baseline, candidate=extract(initial),extract(root/"bin/history.sh")
    # Known wrong bound drops the newest operation even if a slot is present.
    last="i < no; i++) print o[i % n]"
    assert candidate.count(last)==1 and baseline!=candidate
    negative=candidate.replace(last,"i < no-1; i++) print o[i % n]")

    awk_bins={Path(path).resolve():name for name in reversed(("awk","gawk","mawk"))
              if (path:=shutil.which(name))}
    assert awk_bins
    for path,name in awk_bins.items():
        programs = [("frozen",baseline),("ring",candidate),("intentional-dropped-operation",negative)]
        randomizer.shuffle(programs)
        for alias,(program, body) in enumerate(programs):
            matches=0
            mismatches=[]
            for case,(limit,payload,wanted) in enumerate(inputs):
                actual=subprocess.run([str(path),"-v",f"n={limit}",body],input=payload,cwd=root,
                                      timeout=4,capture_output=True,check=True)
                assert not actual.stderr
                if actual.stdout==wanted:
                    matches+=1
                else:
                    mismatches.append(case)
                    assert program=="intentional-dropped-operation",(program,name,case)
            if program=="intentional-dropped-operation":
                assert len(mismatches)>=16,(program,mismatches)
            else:
                assert matches==len(inputs)
            print(json.dumps(dict(backend=name,alias=alias,unsealed_implementation=program,
                                  matched=matches,mismatched=mismatches,fixtures=len(inputs))),flush=True)
