"""Build an overlay that pauses specific stages before a JSON record is written."""
import argparse
import json
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("checkout", type=Path)
parser.add_argument("output", type=Path)
parser.add_argument("--platform", choices=("darwin", "linux"), default="darwin")
options = parser.parse_args()
base = options.checkout.resolve() / "cmd/analyze"
dest = options.output.resolve()
read_directory = "os.ReadDir" if options.platform == "linux" else "readScanDir"
enumeration = f"\tchildren, err := {read_directory}(root)\n"
encoding = ("\tif err := encoder.Encode(result); err != nil {"
            if options.platform == "linux" else "\t\tif err := encoder.Encode(record); err != nil {")
write_barrier = ('\tplanPauseJSON("before-output", path)\n'
                 if options.platform == "linux" else '\t\tplanPauseJSON("before-output", target)\n')
routines = {
    "scanner.go": (
        ("\tdirectory, err := readDirectoryVersion(root)", '\tplanPauseJSON("before-scan", root)\n'),
        (enumeration, enumeration + '\tplanPauseJSON("after-enumeration", root)\n'),
    ),
    "json.go": (
        (encoding, write_barrier),
    ),
}
overlays = {}
for name, sites in routines.items():
    source = base/name
    code = source.read_text()
    for anchor, patch in sites:
        assert code.count(anchor) == 1, anchor
        code = code.replace(anchor, patch if anchor in patch else patch+anchor)
    target = dest/("json-signal-"+name)
    target.write_text(code)
    overlays[str(source)] = str(target)

helper = dest/"json-signal-helper.go"
helper.write_text(f'//go:build {options.platform}\n' + '''

package main

import (
	"os"
	"path/filepath"
	"time"
)

func planPauseJSON(stage, target string) {
	if os.Getenv("MOLE_PLAN_JSON_STAGE") != stage || os.Getenv("MOLE_PLAN_JSON_TARGET") != target {
		return
	}
	dir := os.Getenv("MOLE_PLAN_JSON_TRACE")
	if err := os.WriteFile(filepath.Join(dir, "ready"), []byte(stage), 0600); err != nil {
		panic(err)
	}
	end := time.Now().Add(8*time.Second)
	for time.Now().Before(end) {
		if _, err := os.Stat(filepath.Join(dir, "release")); err == nil {
			return
		}
		time.Sleep(time.Millisecond)
	}
	panic("JSON stage fixture exceeded its deadline")
}
''')
overlays[str(base/"zz_plan_json_signal.go")] = str(helper)
(dest/"analyze-json-signal-overlay.json").write_text(json.dumps({"Replace":overlays}))
