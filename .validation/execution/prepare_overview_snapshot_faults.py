"""Inject four selected failure sites and a process-exit barrier through an overlay."""
import json
from pathlib import Path
import sys

checkout, output = (Path(value).resolve() for value in sys.argv[1:3])
out = output / "fault-overlay-cache.go"
source = checkout / "cmd/analyze/cache.go"
content = source.read_text()
start = content.index("func persistOverviewSnapshotLocked(")
end = content.index("\nfunc ", start + 1)
region = content[start:end]
sites = (
    ("os.CreateTemp(", "planSnapshotCreate("),
    ("tmp.Write(data)", "planSnapshotWrite(tmp, data)"),
    ("if err := tmp.Close();", "if err := planSnapshotClose(tmp);"),
    ("os.Rename(tmpPath, storePath)", "planSnapshotRename(tmpPath, storePath)"),
)
for anchor, patch in sites:
    assert region.count(anchor) == 1, anchor
    region = region.replace(anchor, patch)
out.write_text(content[:start]+region+content[end:])
fixture = Path(__file__).with_name("overview-snapshot-fault-fixture.go").resolve()
assert fixture.is_file()
mapping = {str(source): str(out), str(source.parent/"plan_overview_snapshot_fault_test.go"): str(fixture)}
(output/"overview-fault-overlay.json").write_text(json.dumps({"Replace":mapping}))
