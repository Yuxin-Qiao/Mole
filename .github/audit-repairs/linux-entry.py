from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile

repository = Path(sys.argv[1])
with tempfile.TemporaryDirectory() as temporary:
    home = Path(temporary)
    folder = home / "--literal"
    folder.mkdir()
    (folder / "file").write_bytes(b"x")
    env = dict(os.environ, HOME=temporary)
    env.pop("MO_ANALYZE_PATH", None)
    for command in [(repository / "mole", "analyze"), (repository / "bin/analyze-go",)]:
        success = subprocess.run([*command, "--json", "--", "--literal"], env=env,
                                 cwd=home, capture_output=True, check=True, timeout=5)
        assert not success.stderr and json.loads(success.stdout)["total_files"] == 1
        for args in [["--json", "--", "--literal", "extra"], ["--json", ".", "extra"], [".", "--json"]]:
            bad = subprocess.run([*command, *args], env=env, cwd=home, capture_output=True, timeout=5)
            assert bad.returncode == 1 and not bad.stdout, bad
            assert b"unexpected argument:" in bad.stderr and b"mo analyze --help" in bad.stderr, bad
            print(command[0].name, args, "rejected without scan output")
