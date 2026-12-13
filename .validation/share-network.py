"""Generate an isolated one-read variant from the current Linux source."""
from pathlib import Path

p=Path("cmd/status/metrics_network.go")
s=p.read_text()
def replace(old,new):
    global s
    assert s.count(old)==1,old
    s=s.replace(old,new)
replace("type networkSample struct {", "type ioCounterRead func() ([]net.IOCountersStat, error)\n\ntype networkSample struct {")
replace("func (c *Collector) collectNetwork(now time.Time) []NetworkStatus {",
        "func (c *Collector) collectNetwork(now time.Time) []NetworkStatus {\n\treturn c.collectNetworkWithCounters(now, collectIOCountersSafely)\n}\n\nfunc (c *Collector) collectNetworkWithCounters(now time.Time, read ioCounterRead) []NetworkStatus {")
replace("stats, err := collectIOCountersSafely()\n\tif err != nil {\n\t\t// Restricted", "stats, err := read()\n\tif err != nil {\n\t\t// Restricted")
replace("func collectProxy() ProxyStatus {", "func collectProxy() ProxyStatus {\n\treturn collectProxyWithCounters(collectIOCountersSafely)\n}\n\nfunc collectProxyWithCounters(read ioCounterRead) ProxyStatus {")
replace("if proxy := collectProxyFromTunInterfaces();", "if proxy := collectProxyFromTunCounters(read);")
replace("func collectProxyFromTunInterfaces() ProxyStatus {\n\tstats, err := collectIOCountersSafely()", "func collectProxyFromTunInterfaces() ProxyStatus {\n\treturn collectProxyFromTunCounters(collectIOCountersSafely)\n}\n\nfunc collectProxyFromTunCounters(read ioCounterRead) ProxyStatus {\n\tstats, err := read()")
p.write_text(s)
p=Path("cmd/status/metrics.go")
s=p.read_text()
replace("func (c *Collector) collectFull() (MetricsSnapshot, error) {", "func (c *Collector) collectFull() (MetricsSnapshot, error) {\n\treadCounters := sync.OnceValues(collectIOCountersSafely)")
replace("collected.netStats = c.collectNetworkFull(now); return nil", "c.defaultNetInterface = defaultRouteFunc(); collected.netStats = c.collectNetworkWithCounters(now, readCounters); return nil")
replace("collected.proxyStats = collectProxy()", "collected.proxyStats = collectProxyWithCounters(readCounters)")
p.write_text(s)
