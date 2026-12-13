"""Compare the Linux history limiter with a fixed-capacity local experiment."""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time

source = Path(sys.argv[1]).resolve()
program = (source / "bin/history.sh").read_text()
assert "Mole CLI (Linux)" in program and os.geteuid() != 0
history = program[program.index("HISTORY_JSON=false"):]
extract = lambda name: re.search(r"(?ms)^" + name + r"\(\) \{\n.*?^\}", history).group()
parser_body = extract("history_parse")
limit_body = extract("history_keep_newest")
script_text = lambda body: body[body.index("'")+1:body.rindex("'")]
parse_awk = script_text(parser_body)
limit_awk = script_text(limit_body)
ring_awk = r'''
    substr($0, 1, 2) == "S\t" { s[ns++ % n] = $0; next }
    substr($0, 1, 2) == "O\t" { o[no++ % n] = $0; next }
    END {
        for (i = (ns > n ? ns - n : 0); i < ns; i++) print s[i % n]
        for (i = (no > n ? no - n : 0); i < no; i++) print o[i % n]
    }'''
bootstrap = r'''
set -euo pipefail
OPERATIONS_LOG_FILE="$MOLE_PLAN_LOG"
mole_display_path() { printf '%s' "$1"; }
mole_ascii_lowercase() {
    local lower
    lower=$(printf '%s' "$2" | /usr/bin/tr '[:upper:]' '[:lower:]')
    printf -v "$1" '%s' "$lower"
}
awk() {
    if [[ "$MOLE_PLAN_FAIL_AWK" == parser && "$1" != -v ]] ||
       [[ "$MOLE_PLAN_FAIL_AWK" == limiter && "$1" == -v ]]; then
        printf 'O\t2026-01-01 00:00:00\tclean\tfixture\tREMOVED\t/fixture/not-a-result\t-\n'
        return 77
    fi
    exec "$MOLE_PLAN_AWK" "$@"
}
'''
system = platform.system()
bash = shutil.which("bash")
ps = shutil.which("ps")
assert bash and ps and system in ("Darwin","Linux")
alternatives = {}
for candidate in ("awk","gawk","mawk"):
    path = shutil.which(candidate)
    if path:
        alternatives.setdefault(Path(path).resolve(),candidate)

def run(args, note, env, folder, stdin=None, sample_shell=False):
    output = folder / "output"
    error = folder / "stderr"
    started = time.monotonic()
    peak = 0
    events = 0
    with output.open("wb") as stdout, error.open("wb") as stderr:
        child = subprocess.Popen(args,cwd=folder,env=env,stdin=stdin if stdin is not None else subprocess.DEVNULL,
                                 stdout=stdout,stderr=stderr,start_new_session=True)
        next_sample = started
        while True:
            pid, status, usage = os.wait4(child.pid, os.WNOHANG)
            if pid:
                child.returncode = os.waitstatus_to_exitcode(status)
                break
            now = time.monotonic()
            if now-started > 12:
                os.killpg(child.pid,9)
                child.wait(timeout=2)
                raise TimeoutError(note)
            if sample_shell and now>=next_sample:
                command=[ps,"-o","rss=","-p",str(child.pid)]
                stat=subprocess.run(command,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=2)
                raw=stat.stdout.strip()
                if stat.returncode==0 and raw.isdigit():
                    peak=max(peak,int(raw)*1024)
                    events+=1
                next_sample=now+0.02
            time.sleep(0.002)
    return dict(wall_ms=round((time.monotonic()-started)*1000,3),rc=child.returncode,
                wait4_rss_bytes=(1 if system=="Darwin" else 1024)*usage.ru_maxrss,
                shell_sample_peak_rss_bytes=peak if events else None,shell_samples=events),output.read_bytes(),error.read_bytes()

with tempfile.TemporaryDirectory(prefix="mole-linux-history-budget-") as raw:
    work = Path(raw)
    candidate = history.replace(limit_awk,ring_awk)
    assert history != candidate and history.count(limit_awk)==1
    scripts = {name:work/(name+".sh") for name in ("baseline","ring")}
    scripts["baseline"].write_text(bootstrap+history)
    scripts["ring"].write_text(bootstrap+candidate)
    result_env=dict(os.environ)
    result_env.update(HOME=raw,LC_ALL="C",TERM="dumb",MOLE_TEST_NO_AUTH="1",
                      MOLE_PLAN_FAIL_AWK="",TMPDIR=raw,MOLE_PLAN_LOG=str(work/"operations.log"))
    root=work/"operations.log"
    rotated=work/"operations.log.1"
    for rows in (167,48000):
        users=[(i*13 + (i//5))%7 for i in range(rows)]
        counts=Counter(users)
        input_lines=[f"[2026-12-13 10:00:{i%60:02}] [clean run=case-{tag}] {'SKIPPED' if i%17==0 else 'REMOVED'} /fixture/item-{i:05d}-{'x'*38} (1KB)" for i,tag in enumerate(users)]
        split=rows*2//5
        rotated.write_text("\n".join(input_lines[:split])) # no newline before EOF
        root.write_text("\n".join(input_lines[split:])+"\n")
        input_hash=hashlib.sha256(rotated.read_bytes()+root.read_bytes()).hexdigest()
        for path, backend in alternatives.items():
            result_env["MOLE_PLAN_AWK"]=str(path)
            stats,parsed,err=run([str(path),parse_awk,str(rotated),str(root)],"parser",result_env,work)
            assert stats["rc"]==0 and not err and len(parsed.splitlines())==rows+len(counts)
            processed=work/"parsed.tsv"
            processed.write_bytes(parsed)
            print(json.dumps(dict(stage="parser",backend=backend,host=system,rows=rows,**stats)),flush=True)
            for limit in (1,200):
                expected=list(reversed(list(dict.fromkeys(users))))[:limit]
                first=None
                direct_first=None
                for trial in range(3):
                    for mode in (("baseline","ring") if trial%2==0 else ("ring","baseline")):
                        with processed.open("rb") as stdin:
                            stats,trimmed,err=run([str(path),"-v",f"n={limit}",limit_awk if mode=="baseline" else ring_awk],
                                                 "trim",result_env,work,stdin=stdin)
                        assert stats["rc"]==0 and not err and len(trimmed.splitlines())==min(rows,limit)+len(expected)
                        assert direct_first is None or direct_first==trimmed
                        direct_first=trimmed
                        print(json.dumps(dict(stage="limiter",backend=backend,host=system,rows=rows,limit=limit,run=trial,
                                              implementation=mode,**stats)),flush=True)
                        stats,rendered,err=run([bash,str(scripts[mode]),"--json","--limit",str(limit)],
                                              "shell",result_env,work,sample_shell=True)
                        assert stats["rc"]==0 and not err
                        data=json.loads(rendered)
                        sessions=data["sessions"]
                        assert [row["run_id"] for row in sessions]==[f"case-{v}" for v in expected]
                        assert all(row["operation_count"]==counts[seq] for row,seq in zip(sessions,expected))
                        assert [row["path"].split("/fixture/item-")[1][:5] for row in data["operations"]]==[
                            f"{i:05d}" for i in range(rows-1,max(-1,rows-limit-1),-1)]
                        assert first is None or first==rendered
                        first=rendered
                        print(json.dumps(dict(stage="shell",backend=backend,host=system,rows=rows,limit=limit,run=trial,
                                              implementation=mode,**stats)),flush=True)
            for phase in ("parser","limiter"):
                for mode in scripts:
                    failed=dict(result_env,MOLE_PLAN_FAIL_AWK=phase)
                    stats,rendered,err=run([bash,str(scripts[mode]),"--json"],phase,failed,work)
                    assert stats["rc"]==1 and rendered==b"" and err.strip()==b"Could not read operation history.", (phase,stats,err)
                    print(json.dumps(dict(stage="rejected",backend=backend,host=system,rows=rows,phase=phase,
                                          implementation=mode,**stats)),flush=True)
            assert hashlib.sha256(rotated.read_bytes()+root.read_bytes()).hexdigest()==input_hash
