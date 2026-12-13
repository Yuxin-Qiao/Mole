"""Check pathname identity across controlled Unicode Analyze PTY selections."""
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

source, driver_file = (Path(arg).resolve() for arg in sys.argv[1:3])
sys.dont_write_bytecode = True
sys.path.insert(0, str(driver_file.parent))
spec = importlib.util.spec_from_file_location("interactive_pty", driver_file)
driver = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = driver
spec.loader.exec_module(driver)
driver.STEP_TIMEOUT = 6

names = ("ascii", "中文缓存", "e\u0301tude", "👩‍💻-joined", "🇨🇦-flag", "ﾊﾝｶｸ",
         "长名字e\u0301👩‍💻" * 10, "control\tpair")
with tempfile.TemporaryDirectory(prefix="mole-visual-unicode-") as raw:
    top = Path(raw).resolve()
    entry = driver.make_entrypoint(source, source/"bin", top/"entry")
    root = top / "unicode-root"
    root.mkdir()
    paths = []
    for i, name in enumerate(names):
        key = f"find{i}"
        folder = root / (name + "-" + key)
        folder.mkdir()
        payload = f"identity-{i}.txt"
        (folder/payload).write_bytes(b"x"*4096)
        paths.append((folder, key, payload))
        driver.SESSION_KEYS.add(key.encode())
    (root/"root-sentinel").write_bytes(b"x")

    for width, height in ((60, 16), (132, 44)):
        driver.COLUMNS, driver.ROWS = width, height
        run = top / f"width-{width}"
        run.mkdir()
        home, scratch, guard = (run / key for key in ("home", "scratch", "guard"))
        env = driver.child_env(home, scratch, guard)
        driver.seed_overview(source, home)
        inspect = subprocess.run([str(entry), "analyze", "--json", str(root)], env=env, cwd=run,
                                 capture_output=True, check=True, timeout=7)
        report = json.loads(inspect.stdout)
        expected = {str(p) for p in root.iterdir()}
        assert {row["path"] for row in report["entries"]} == expected
        assert report["total_files"] == len(paths)+1 and report["total_size"] == len(paths)*4096 + 1
        receipt = dict(width=width, height=height, steps=[], inputs=len(paths), timing={})
        with driver.session([str(entry), "analyze", str(root)], env, run, "dark", receipt, None) as active:
            def contains(word):
                return lambda rows: {"token": word} if any(word in line for line in rows) else None

            active.await_screen("first root view", contains("root-sentinel"))
            for folder, key, payload in paths:
                active.await_screen(f"{key} opens filter", contains("Filter:"), key=b"/")
                started = time.monotonic()

                def focus(rows):
                    if any(line.lstrip().startswith("▶") and key in line for line in rows):
                        return {"selected_row": key}
                    return None

                active.await_screen(f"{key} selects original row", focus, key=key.encode())
                receipt["timing"][key] = round((time.monotonic()-started)*1000, 3)
                active.send(b"\r")
                active.await_screen(f"{key} follows original path", contains(payload), key=b"\r")
                active.await_screen(f"{key} returns to root", contains("root-sentinel"), key=driver.CSI+b"D")
            receipt["wire_tab_count"] = active.raw.count(b"\t")
            active.finish(b"q")
        receipt["json_sha256"] = hashlib.sha256(inspect.stdout.replace(str(top).encode(), b"<fixture>")).hexdigest()
        print(json.dumps(receipt, ensure_ascii=False), flush=True)
