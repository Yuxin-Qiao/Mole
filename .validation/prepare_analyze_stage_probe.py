"""Generate a Go overlay for isolated, read-only scanner phase timing."""
import json
from pathlib import Path
import sys

base = Path(sys.argv[1]).resolve() / "cmd/analyze/scanner.go"
out = Path(sys.argv[2]).resolve()
text = base.read_text()
for old, new in (
    ("\tdirectory, err := readDirectoryVersion(root)\n",
     "\tplanTiming := os.Getenv(\"MOLE_PLAN_STAGE_ROOT\") == root\n"
     "\tplanStarted := time.Now()\n"
     "\tdirectory, err := readDirectoryVersion(root)\n"),
    ("\tchildren, err := os.ReadDir(root)\n",
     "\tplanReadStart := time.Now()\n"
     "\tchildren, err := os.ReadDir(root)\n"
     "\tplanReadEnd := time.Now()\n"),
    ("\tvar collectorWg sync.WaitGroup\n",
     "\tvar planFirstRow time.Time\n"
     "\tvar collectorWg sync.WaitGroup\n"),
    ("\t\tfor entry := range entryChan {\n",
     "\t\tfor entry := range entryChan {\n"
     "\t\t\tif planTiming && planFirstRow.IsZero() {\n"
     "\t\t\t\tplanFirstRow = time.Now()\n"
     "\t\t\t}\n"),
    ("\t\tsortDirEntriesBySize(entries)\n",
     "\t\tplanSortStart := time.Now()\n"
     "\t\tsortDirEntriesBySize(entries)\n"
     "\t\tif planTiming {\n"
     "\t\t\tfmt.Fprintf(os.Stderr, \"MOLE_PLAN_STAGES %d %d %d %d\\n\",\n"
     "\t\t\t\tplanReadEnd.Sub(planReadStart).Nanoseconds(),\n"
     "\t\t\t\tplanFirstRow.Sub(planStarted).Nanoseconds(),\n"
     "\t\t\t\ttime.Since(planSortStart).Nanoseconds(), len(entries))\n"
     "\t\t}\n"),
):
    assert text.count(old) == 1, old
    text = text.replace(old, new)
patched = out / "analyze-stage-scanner.go"
patched.write_text(text)
(out / "analyze-stage-overlay.json").write_text(json.dumps({"Replace": {str(base): str(patched)}}))
