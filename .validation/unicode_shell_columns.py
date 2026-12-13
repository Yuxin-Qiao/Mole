"""Compare the actual app row formatter under system and Homebrew Bash."""
import errno
import json
import os
from pathlib import Path
import pty
import re
import subprocess
import sys
import tempfile
import unicodedata

source = Path(sys.argv[1]).resolve()
shim = r'''
set -euo pipefail
source "$1/lib/core/common.sh"
source "$1/lib/ui/app_selector.sh"
label="$2"
budget="$3"
printf 'label_width=%s\n' "$(get_display_width "$label")"
format_app_display "$label" "987KB" "Never" 80 "$budget"
printf '\n'
'''
labels = {
    "ascii": ("abcdefgh-tail", 13), "CJK": ("中文缓存-tail", 13),
    "NFD": ("e\u0301tude-fichier", 13), "joined_emoji": ("abcdef👩‍💻-joined-tail", 20),
    "flag": ("abcdef🇨🇦-flag-tail", 18), "kana": ("ﾊﾝｶｸ-filename", 13),
    "long_mixed": ("a中文e\u0301👩‍💻" * 6 + "-tail", 53),
    "controls": ("left\tpart\rrest", None),
}
emoji = re.compile(r"👩‍💻|🇨🇦")
def width(value):
    # Independent oracle for this fixture's fixed two-cell sequences and marks.
    text = emoji.sub("中文"[0], value)
    return sum(0 if unicodedata.combining(c) or c == "\u200d" else
               2 if unicodedata.east_asian_width(c) in {"W", "F"} else 1 for c in text)

with tempfile.TemporaryDirectory(prefix="mole-unicode-shell-") as temp:
    for bash in ("/bin/bash", "/opt/homebrew/bin/bash"):
        version = subprocess.check_output([bash, "--version"], text=True).splitlines()[0]
        for locale in ("C", "en_US.UTF-8"):
            env = dict(HOME=temp, TMPDIR=temp, TERM="xterm-256color", LC_ALL=locale,
                       MOLE_TEST_NO_AUTH="1", PATH="/usr/bin:/bin:/usr/sbin:/sbin")
            for name, (label, wanted_width) in labels.items():
                for budget in (12, 13, 36, 60):
                    fd, slave = pty.openpty()
                    try:
                        child = subprocess.Popen([bash, "--noprofile", "--norc", "-c", shim,
                                                  "fixture", str(source), label, str(budget)],
                                                 env=env, cwd=temp, stdin=slave, stdout=slave, stderr=slave)
                    finally:
                        os.close(slave)
                    try:
                        data = bytearray()
                        while True:
                            try:
                                block = os.read(fd, 8192)
                            except OSError as exc:
                                if exc.errno != errno.EIO:
                                    raise
                                break
                            if not block:
                                break
                            data.extend(block)
                    finally:
                        os.close(fd)
                    assert child.wait(timeout=3) == 0, bytes(data)
                    text = data.decode("utf-8").replace("\r\n", "\n")
                    declared, row = text.splitlines()
                    label_part, sep, right = row.partition("987KB | Unknown")
                    assert sep and not right and not any(ord(c) < 32 for c in row), text
                    chosen = label_part.rstrip()
                    decl = int(declared.split("=")[1])
                    # A truncation may have a dangling ZWJ or retain half a flag.
                    truncated = chosen.endswith("...")
                    head = chosen[:-3] if truncated else chosen
                    joined_split = truncated and any(cluster.startswith(head.removeprefix("abcdef"))
                                                       and cluster != head.removeprefix("abcdef")
                                                       and len(head) > 6 for cluster in ("👩‍💻", "🇨🇦")) if label.startswith("abcdef") else False
                    print(json.dumps(dict(bash=version.split("version ")[1].split("(")[0],
                                          locale=locale, label=name, budget=budget, displayed=chosen,
                                          expected_width=None if name == "controls" else width(label),
                                          declared_width=decl, declared_size_column=budget + 5,
                                          independent_size_column=width(label_part),
                                          truncated=truncated, cluster_split=joined_split),
                                     ensure_ascii=False), flush=True)
