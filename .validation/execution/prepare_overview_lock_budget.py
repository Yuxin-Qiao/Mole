"""Build either the measured baseline or an isolated 100 ms lock experiment."""
import json
from pathlib import Path
import sys

checkout, output = (Path(arg).resolve() for arg in sys.argv[1:3])
bounded = sys.argv[3]
assert bounded in ("true", "false", "order")
reordered = bounded != "false"
bounded = str(bounded == "true").lower()
source = checkout/"cmd/analyze/cache.go"
text = source.read_text()
start = text.index("func updateOverviewSnapshots(")
end = text.index("\nfunc persistOverviewSnapshotLocked(", start)
part = text[start:end]
site = "unix.Flock(int(lock.Fd()), unix.LOCK_EX)"
assert part.count(site)==1
part = part.replace(site, "planOverviewWriteLock(int(lock.Fd()))")
if reordered:
    mutex = "\toverviewSnapshotMu.Lock()\n\tdefer overviewSnapshotMu.Unlock()\n"
    hold = "\tif err := planOverviewWriteLock(int(lock.Fd())); err != nil {\n\t\treturn err\n\t}\n"
    assert part.count(mutex)==1 and part.count(hold)==1
    part=part.replace(mutex,"").replace(hold,hold+mutex)
text=text[:start]+part+text[end:]
if "unix." not in text:
    text=text.replace('\t"golang.org/x/sys/unix"\n', "")
stat_path="info, err := os.Stat(storePath)"
stat_file="info, err := f.Stat()"
if stat_path in text:
    assert text.count(stat_path)==1
    text=text.replace(stat_path,"info, err := planBudgetStatPath(storePath)")
    text=text.replace("info, err = file.Stat()","info, err = planBudgetStatFile(file)")
else:
    assert text.count(stat_file)==1
    text=text.replace(stat_file,"info, err := planBudgetStatFile(f)")
rename="os.Rename(tmpPath, storePath)"
assert text.count(rename)==1
text=text.replace(rename,"planBudgetRename(tmpPath, storePath)")
target=output/"budget-overlay-cache.go"
target.write_text(text+f"\nconst planLockBounded = {bounded}\nconst planLockReordered = {str(reordered).lower()}\n")
fixture=Path(__file__).with_name("overview-lock-budget-fixture.go").resolve()
assert fixture.is_file()
(output/"overview-budget-overlay.json").write_text(json.dumps({"Replace": {
    str(source): str(target),
    str(source.parent/"plan_overview_lock_budget_test.go"): str(fixture),
}}))
