"""Exercise time-paced NDJSON consumers against a native Status executable."""
from datetime import datetime
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import tempfile
import time

tool = Path("bin/status-go").resolve()
with tempfile.TemporaryDirectory(prefix="mole-watch-consumer-") as folder:
    for pause in (0.0, 0.35, 1.4):
        env = dict(os.environ, HOME=folder, TERM="dumb", MOLE_TEST_NO_AUTH="1")
        with tempfile.TemporaryFile(dir=folder) as diagnostics:
            process = subprocess.Popen([tool, "--watch", "--interval", "1s"], env=env,
                                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                       stderr=diagnostics, start_new_session=True)
            assert process.stdout is not None
            elapsed = []
            previous = None
            start = time.monotonic()
            try:
                for _ in range(6):
                    assert select.select([process.stdout], [], [], 4)[0], "missing status frame"
                    frame = json.loads(process.stdout.readline())
                    now = datetime.fromisoformat(frame["collected_at"])
                    assert previous is None or now > previous
                    assert {"cpu", "memory", "network"} <= frame.keys()
                    previous = now
                    elapsed.append(round((time.monotonic() - start) * 1000, 2))
                    time.sleep(pause)
                closing = time.monotonic()
                process.stdout.close()
                result = process.wait(timeout=4)
                assert result in (0, -signal.SIGPIPE), result
                diagnostics.seek(0)
                assert not diagnostics.read(), "unexpected provider failure"
                try:
                    os.killpg(process.pid, 0)
                except ProcessLookupError:
                    pass
                else:
                    raise AssertionError("retained process group after close")
                print(json.dumps(dict(consumer_delay_s=pause, elapsed_ms=elapsed, status=result,
                                      closing_ms=round((time.monotonic()-closing)*1000,2))), flush=True)
            finally:
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=3)
