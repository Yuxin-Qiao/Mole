package main

import (
	"errors"
	"testing"
	"time"

	"github.com/shirou/gopsutil/v4/net"
)

func TestPlanNetworkRateHoldout(t *testing.T) {
	base := time.Unix(1200000, 0)
	collector := Collector{
		cachedNetIPs: map[string]string{},
		lastNetIPAt:  base.Add(time.Hour),
	}
	original := ioCountersFunc
	t.Cleanup(func() { ioCountersFunc = original })

	const mib = uint64(1 << 20)
	counter := func(name string, received, sent uint64) net.IOCountersStat {
		return net.IOCountersStat{Name: name, BytesRecv: received * mib, BytesSent: sent * mib}
	}
	type rate struct{ rx, tx float64 }
	rows := []struct {
		name     string
		seconds  int
		counters []net.IOCountersStat
		fail     bool
		expected map[string]rate
	}{
		{"initial cumulative counters", 0, []net.IOCountersStat{counter("fixture0", 500, 800), counter("fixture1", 70, 91)}, false, map[string]rate{"fixture0": {}, "fixture1": {}}},
		{"same timestamp with new bytes", 0, []net.IOCountersStat{counter("fixture0", 501, 802), counter("fixture1", 70, 91)}, false, map[string]rate{"fixture0": {10, 20}, "fixture1": {}}},
		{"legitimate omission and late interface", 1, []net.IOCountersStat{counter("fixture1", 74, 95), counter("fixture2", 900, 200)}, false, map[string]rate{"fixture1": {4, 4}}},
		{"failed read retains all successful baselines", 2, []net.IOCountersStat{counter("fixture0", 9999, 9999)}, true, nil},
		{"returning and reset counters", 4, []net.IOCountersStat{counter("fixture0", 505, 810), counter("fixture1", 1, 1), counter("fixture2", 906, 212)}, false, map[string]rate{"fixture0": {1, 2}, "fixture1": {}, "fixture2": {2, 4}}},
		{"exact retention edge", 64, []net.IOCountersStat{counter("fixture0", 625, 930)}, false, map[string]rate{"fixture0": {2, 2}}},
		{"expired sample cannot supply a rate", 65, []net.IOCountersStat{counter("fixture1", 1001, 1001), counter("fixture2", 1000, 1000)}, false, nil},
		{"after re-establishing baseline", 66, []net.IOCountersStat{counter("fixture1", 1002, 1003), counter("fixture2", 1003, 1005)}, false, map[string]rate{"fixture1": {1, 2}, "fixture2": {3, 5}}},
	}
	for _, row := range rows {
		ioCountersFunc = func(bool) ([]net.IOCountersStat, error) {
			if row.fail {
				return row.counters, errors.New("fixture counter read failed")
			}
			return row.counters, nil
		}
		got := collector.collectNetwork(base.Add(time.Duration(row.seconds) * time.Second))
		if len(got) != len(row.expected) {
			t.Fatalf("%s: got %v, expected %v", row.name, got, row.expected)
		}
		for _, iface := range got {
			want, present := row.expected[iface.Name]
			if !present || iface.RxRateMBs != want.rx || iface.TxRateMBs != want.tx {
				t.Fatalf("%s: interface %q got (%v,%v), expected %v", row.name, iface.Name, iface.RxRateMBs, iface.TxRateMBs, row.expected)
			}
		}
		t.Logf("%s: %d rows", row.name, len(got))
	}
}
