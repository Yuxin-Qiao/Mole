"""Use a fixture-only scan for Linux Purge's TERM and subsequent dry run."""
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import signal
import subprocess
import sys
import tempfile
import time

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("checkout", type=Path)
parser.add_argument("--prepare-only", action="store_true", help="Verify fixture creation without running Purge.")
options = parser.parse_args()
if not options.prepare_only and (platform.system() != "Linux" or os.geteuid() == 0):
    sys.exit("Run this read-only fixture on Linux as an ordinary user.")

checkout=options.checkout.resolve()
launcher=r'''
set -euo pipefail
SCRIPT_DIR="$1"
set -- --dry-run
source "$SCRIPT_DIR/bin/purge.sh"
_MOLE_PROC_ROOT="$HOME/fixture-proc"
get_free_space_kb() { printf '0\n'; }
mole_remove_artifact() { printf 'unexpected removal\n' >&2; exit 90; }
main
'''
def tree_snapshot(root):
    snapshot = {}
    for path in root.rglob("*"):
        info = path.lstat()
        if path.is_symlink():
            contents = os.readlink(path)
        elif path.is_file():
            contents = path.read_bytes().hex()
        else:
            contents = None
        snapshot[str(path.relative_to(root))] = (info.st_mode, info.st_mtime_ns, contents)
    return snapshot

with tempfile.TemporaryDirectory(prefix="mole-linux-purge-term-") as dirname:
    tmp=Path(dirname).resolve()
    home=tmp/"home"
    tools=tmp/"tools"
    scratch=tmp/"scratch"
    for item in (home,tools,scratch): item.mkdir()
    tools.chmod(0o700)
    (home/".config/mole").mkdir(parents=True)
    workspace=home/"projects"
    (home/".config/mole/purge_paths").write_text(str(workspace)+"\n")
    (home/"fixture-proc/self").mkdir(parents=True)
    proc=home/"fixture-proc/99999999"
    proc.mkdir()
    (proc/"fd").mkdir()
    (proc/"status").write_text(f"Name:\tworker\nPPid:\t1\nUid:\t{os.getuid()}\t{os.getuid()}\t{os.getuid()}\t{os.getuid()}\n")
    (proc/"cmdline").write_bytes(b"worker\0")
    (proc/"environ").touch()
    (proc/"comm").write_text("worker\n")
    (proc/"maps").touch()
    def project(name):
        base=workspace/name
        target=base/"target"
        target.mkdir(parents=True)
        (base/"Cargo.toml").write_text("[package]\nname = 'mole_fixture'\nversion = '0.1.0'\n")
        (target/"output").write_bytes(b"x"*4096)
        for p in (target/"output", target, base/"Cargo.toml", base):
            old=time.time()-24*86400
            os.utime(p,(old,old))
        return target
    slow=project("00-slow")
    control=project("10-control")
    held=project("20-held")
    tracked=project("30-authored")
    linked_path=workspace/"35-worktree"
    git_dir=tmp/"git-config"
    git_dir.mkdir()
    git_env=dict(HOME=str(git_dir), PATH=os.environ["PATH"], GIT_CONFIG_NOSYSTEM="1",
                 GIT_CONFIG_GLOBAL="/dev/null")

    def git(project_dir, *arguments):
        subprocess.run(["git", "-C", str(project_dir), *arguments], env=git_env,
                       check=True, timeout=6, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

    git(tracked.parent, "init", "-q")
    git(tracked.parent, "add", "-f", "target/output")
    git(git_dir, "init", "-q")
    git(git_dir, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-qm", "fixture root")
    git(git_dir, "worktree", "add", "-q", "--detach", str(linked_path), "HEAD")
    linked=project("35-worktree")
    git(linked.parent, "add", "-f", "target/output")
    (proc/"cwd").symlink_to(held.parent)
    (proc/"fd/1").symlink_to(held/"output")
    unsafe=workspace/"40-symbolic"
    unsafe.mkdir()
    (unsafe/"Cargo.toml").write_text("fixture")
    (unsafe/"target").symlink_to(control)
    inaccessible=project("50-restricted")
    original_mode = inaccessible.stat().st_mode & 0o777
    if options.prepare_only:
        for authored in (tracked, linked):
            listed = subprocess.check_output(["git", "-C", str(authored.parent), "ls-files", "-z",
                                              "--", "target"], env=git_env, timeout=6)
            assert listed == b"target/output\x00"
        subprocess.run(["bash", "-n", "-c", launcher], check=True, timeout=6)
        assert (proc/"fd/1").resolve(strict=True) == held/"output"
        assert (unsafe/"target").resolve(strict=True) == control
        assert (linked.parent/".git").is_file()
        print(json.dumps(dict(stage="prepare-only", host=platform.system(), candidates=6,
                              tracked_trees=2, proc_fd_target=True, symlink_target=True)))
        sys.exit(0)
    guard=tools/"timeout"
    guard.write_text(r'''#!/bin/sh
if [ "$#" -gt 3 ] && [ "$2" = du ] && [ "$MOLE_PLAN_SLOW" = yes ]; then
    for item in "$@"; do
        if [ "$item" = "$MOLE_PLAN_TARGET" ]; then
            printf '%s\n' "$$" > "$MOLE_PLAN_BARRIER"
            exec /bin/sleep 5
        fi
    done
fi
exec "$MOLE_REAL_TIMEOUT" "$@"
''')
    guard.chmod(0o700)
    timeout=shutil.which("timeout")
    assert timeout
    env=dict(HOME=str(home),XDG_CONFIG_HOME=str(home/".config"),XDG_STATE_HOME=str(home/".local/state"),
             XDG_DATA_HOME=str(home/".local/share"),XDG_CACHE_HOME=str(home/".cache"),TMPDIR=str(scratch),
             MOLE_PLAN_TARGET=str(slow),MOLE_PLAN_BARRIER=str(tmp/"barrier"),
             PATH=str(tools)+":"+os.environ["PATH"],MOLE_REAL_TIMEOUT=timeout,
             TERM="dumb",MOLE_TEST_NO_AUTH="1",GIT_CONFIG_NOSYSTEM="1",GIT_CONFIG_GLOBAL="/dev/null")
    command=["bash","-c",launcher,"fixture",str(checkout)]
    try:
        before=tree_snapshot(workspace)
        for mode in ("yes","no"):
            inaccessible.chmod(0)
            child=subprocess.Popen(command,cwd=home,env=dict(env,MOLE_PLAN_SLOW=mode),
                                   stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
            start=time.monotonic()
            try:
                sent=None
                if mode=="yes":
                    while not (tmp/"barrier").exists() or not (tmp/"barrier").stat().st_size:
                        assert time.monotonic()-start<6 and child.poll() is None, "size probe barrier did not run"
                        time.sleep(.01)
                    sent=time.monotonic()
                    os.killpg(child.pid,signal.SIGTERM)
                out,err=child.communicate(timeout=8)
                if sent:
                    assert child.returncode==130 and b"Would free:" not in out,(out,err,child.returncode)
                else:
                    assert child.returncode==0 and b"Dry run complete - no changes made" in out,(out,err,child.returncode)
                    lines=out.splitlines()
                    for name in (b"00-slow",b"10-control"):
                        assert any(name in l and b"dry" in l for l in lines),(name,out)
                    assert any(b"20-held" in line and b"in use" in line for line in lines), out
                    for name in (b"20-held",b"30-authored",b"35-worktree",b"40-symbolic",b"50-restricted"):
                        assert not any(name in l and b"dry" in l for l in lines),(name,out)
                deadline = time.monotonic() + 2
                while True:
                    try:
                        os.killpg(child.pid, 0)
                    except ProcessLookupError:
                        break
                    assert time.monotonic() < deadline, "group remains after command"
                    time.sleep(.01)
                inaccessible.chmod(original_mode)
                assert tree_snapshot(workspace)==before
                log=home/".local/state/mole/operations.log"
                assert not log.exists() or not log.read_bytes()
                assert not list(scratch.iterdir()), "temporary files remain"
                print(json.dumps(dict(mode=mode,exit_status=child.returncode,group_gone=True,
                    elapsed_ms=round((time.monotonic()-(sent or start))*1000,3),
                    input_unchanged=True,scratch_entries=len(list(scratch.iterdir())))),flush=True)
            finally:
                if child.poll() is None:
                    os.killpg(child.pid,signal.SIGKILL)
                    child.communicate(timeout=3)
    finally:
        inaccessible.chmod(original_mode)
