"""Count acquisitions in the existing background overview pool, in a Go overlay."""
import json
from pathlib import Path
import sys

source = Path(sys.argv[1]).resolve() / "cmd/analyze"
out = Path(sys.argv[2]).resolve()
limit = int(sys.argv[3]) if len(sys.argv) == 4 else None
cache = source / "cache.go"
code = cache.read_text()
signature = "func prefetchOverviewCache("
entry = "\t\t\tcase sem <- struct{}{}:\n\t\t\t\tdefer func() { <-sem }()"
assert code.count(signature) == 1 and code.count(entry) == 1
code = code.replace(signature, "var planOverviewActive atomic.Int32\n\n" + signature)
code = code.replace(entry, "\t\t\tcase sem <- struct{}{}:\n\t\t\t\tplanOverviewActive.Add(1)\n"
                    "\t\t\t\tdefer func() { planOverviewActive.Add(-1); <-sem }()")
if limit:
    capacity = "sem := make(chan struct{}, maxConcurrentOverview)"
    assert code.count(capacity) == 1
    code = code.replace(capacity, f"sem := make(chan struct{{}}, {limit})")
overlay_cache = out / "analyze-pool-overlay-cache.go"
overlay_cache.write_text(code)
(out / "analyze-pool-overlay.json").write_text(json.dumps({"Replace": {
    str(cache): str(overlay_cache),
    str(source/"plan_pool_overlap_test.go"): str(out/"analyze-pool-overlap-fixture.go"),
}}))
