"""Record measurement limits and verify that fixture-local state and workers are isolated."""
import json
import os
from pathlib import Path
import platform
import resource
import signal
import subprocess
import tempfile
import time

limits = resource.getrlimit(resource.RLIMIT_NOFILE)
page_count = os.sysconf("SC_PHYS_PAGES")
print(json.dumps(dict(host=platform.system(), machine=platform.machine(), release=platform.release(),
                      logical_cpus=os.cpu_count(),
                      affinity_cpus=len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else None,
                      memory_bytes=page_count * os.sysconf("SC_PAGE_SIZE") if page_count > 0 else None,
                      fd_limits=limits)), flush=True)

with tempfile.TemporaryDirectory(prefix="mole-calibration-") as directory:
    root = Path(directory).resolve()
    keys = ["HOME", "TMPDIR", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"]
    env = {key: str(root / key.lower()) for key in keys}
    for path in env.values():
        Path(path).mkdir()
    env["PATH"] = "/usr/bin:/bin"
    command = r'''
    set -eu
    for folder in "$HOME" "$TMPDIR" "$XDG_CONFIG_HOME" "$XDG_CACHE_HOME" "$XDG_DATA_HOME" "$XDG_STATE_HOME"; do
        printf 'local\n' > "$folder/marker"
    done
    /bin/sleep 10 &
    child=$!
    trap 'wait "$child" || :; exit 130' TERM
    printf '%s\n' "$child" > "$TMPDIR/child"
    wait "$child"
    '''
    process = subprocess.Popen(["/bin/sh", "-c", command], cwd=root, env=env,
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, start_new_session=True)
    try:
        barrier = Path(env["TMPDIR"]) / "child"
        deadline = time.monotonic() + 4
        while not barrier.exists() or not barrier.stat().st_size:
            assert time.monotonic() < deadline and process.poll() is None
            time.sleep(.005)
        start = time.monotonic()
        os.killpg(process.pid, signal.SIGTERM)
        out, err = process.communicate(timeout=3)
        assert process.returncode == 130 and not out and err in (b"", b"Terminated\n"), (process.returncode, out, err)
        assert all((Path(env[key]) / "marker").read_bytes() == b"local\n" for key in keys)
        try:
            os.killpg(process.pid, 0)
        except ProcessLookupError:
            pass
        else:
            raise AssertionError("worker group survives termination")
        print(json.dumps(dict(exit=process.returncode, isolated_roots=len(keys),
                              group_gone=True, term_ms=round((time.monotonic() - start) * 1000, 3))))
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate(timeout=3)
