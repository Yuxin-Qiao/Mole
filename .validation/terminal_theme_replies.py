"""Measure terminal theme response modes using the same real CLI PTY driver."""
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

source, driver_path = [Path(arg).resolve() for arg in sys.argv[1:3]]
sys.dont_write_bytecode = True
sys.path.insert(0,str(driver_path.parent))
spec = importlib.util.spec_from_file_location("interactive_pty",driver_path)
driver = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = driver
spec.loader.exec_module(driver)
BaseTerminal = driver.Terminal

class MissingOrLateColors(BaseTerminal):
    def string(self, kind, payload):
        if kind == b"]" and payload in (b"10;?",b"11;?",b"12;?"):
            self.theme_requests = getattr(self,"theme_requests",0) + 1
            if mode in ("silent", "dumb"):
                return b""
            if mode == "delayed":
                time.sleep(.15)
        return super().string(kind, payload)

driver.Terminal = MissingOrLateColors

def analyze_selection(lines):
    for row in lines:
        if row.lstrip().startswith("▶"):
            match = re.search(r"item-([0-9]+)\.txt",row)
            if match:
                return {"selected":match[1]}
    return None

def status_selection(lines, cores):
    screen = "\n".join(lines)
    seen = len(re.findall(r"\bCore\s*\d+\b", screen))
    if all(token in screen for token in ("Status","Health","CPU","Memory")) and seen == cores:
        return {"cores":seen}
    return None

with tempfile.TemporaryDirectory(prefix="mole-theme-probe-") as raw:
    home = Path(raw)
    entry = driver.make_entrypoint(source,source/"bin",home/"entry")
    target = home/"focused"
    target.mkdir()
    for i in range(12):
        (target/f"item-{i:02d}.txt").write_bytes(b"mole\n")
    for command in ("analyze","status"):
        for mode in ("dark","light","delayed","silent","dumb","no-color"):
            case = home/f"{command}-{mode}"
            case.mkdir()
            child_home, scratch, guard = [case/key for key in ("home","scratch","guard")]
            env = driver.child_env(child_home,scratch,guard)
            driver.seed_overview(source,child_home)
            if mode in ("dumb","no-color"):
                env.pop("COLORTERM")
            if mode == "dumb":
                env["TERM"] = "dumb"
            if mode == "no-color":
                env["NO_COLOR"] = "1"
            args = [str(entry), command]
            if command == "analyze":
                args.append(str(target))
            receipt = dict(command=command, mode=mode, steps=[])
            with driver.session(args,env,case,"light" if mode=="light" else "dark",receipt,None) as active:
                if command=="analyze":
                    active.await_screen("first selectable item",analyze_selection)
                    first = receipt["steps"][0]["selected"]
                    def moved(lines):
                        value=analyze_selection(lines)
                        return value if value and value["selected"]!=first else None
                    active.await_screen("first arrow moved focus",moved,key=driver.CSI+b"B")
                else:
                    active.await_screen("first core display",lambda lines:status_selection(lines,2))
                    active.await_screen("first key changed core count",lambda lines:status_selection(lines,4),key=b"c")
                receipt["theme_requests"] = getattr(active.terminal,"theme_requests",0)
                active.finish(b"q")
            assert not (scratch/"forbidden-exec").exists()
            ctrl=re.compile(rb"[\x1b\x00-\x08\x0e-\x1f]")
            json_args = args[:2] + ["--json"] + args[2:]
            json_run=subprocess.run(json_args, env=env, cwd=case, capture_output=True,
                                    stdin=subprocess.DEVNULL, timeout=30, check=True)
            assert not ctrl.search(json_run.stdout) and isinstance(json.loads(json_run.stdout),dict)
            receipt["json_no_controls"]=True
            print(json.dumps(receipt),flush=True)
