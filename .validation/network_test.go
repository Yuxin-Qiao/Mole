package main

import (
	"fmt"
	"testing"
	"time"

	"github.com/shirou/gopsutil/v4/net"
)

func TestPlanNetworkSameTimestamp(t *testing.T) {
	start := time.Now()
	c := Collector{cachedNetIPs: map[string]string{}, lastNetIPAt: start}
	old := ioCountersFunc
	t.Cleanup(func() { ioCountersFunc = old })
	counters := []net.IOCountersStat{{Name: "en0", BytesRecv: 8200 << 20, BytesSent: 3300 << 20}}
	ioCountersFunc = func(bool) ([]net.IOCountersStat, error) { return counters, nil }
	for _, at := range []time.Time{start, start} {
		got := c.collectNetwork(at)
		if len(got) != 1 || got[0].RxRateMBs != 0 || got[0].TxRateMBs != 0 {
			t.Fatalf("empty interval rates %+v", got)
		}
	}
	counters[0].BytesRecv += 1 << 20
	counters[0].BytesSent += 1 << 20
	got := c.collectNetwork(start.Add(time.Second))
	if len(got) != 1 || got[0].RxRateMBs != 1 || got[0].TxRateMBs != 1 {
		t.Fatalf("one second delta %+v", got)
	}
}
func BenchmarkPlanNetworkScale(b *testing.B) {
	for _, n := range []int{1, 16, 128} {
		b.Run(fmt.Sprint(n), func(b *testing.B) {
			start := time.Now()
			c := Collector{cachedNetIPs: map[string]string{}, lastNetIPAt: start.Add(24 * time.Hour)}
			old := ioCountersFunc
			b.Cleanup(func() { ioCountersFunc = old })
			counters := make([]net.IOCountersStat, n)
			for i := range counters {
				counters[i].Name = fmt.Sprintf("en%d", i)
			}
			ioCountersFunc = func(bool) ([]net.IOCountersStat, error) { return counters, nil }
			c.collectNetwork(start)
			b.ReportAllocs()
			for b.Loop() {
				start = start.Add(time.Second)
				c.lastNetIPAt = start // keep the synthetic interface-name cache warm
				for i := range counters {
					counters[i].BytesRecv += uint64(i+1) << 20
					counters[i].BytesSent += 1 << 20
				}
				got := c.collectNetwork(start)
				if len(got) != min(n, 3) || got[0].RxRateMBs != float64(n) || got[0].TxRateMBs != 1 {
					b.Fatalf("wrong scale rates %+v", got)
				}
			}
		})
	}
}
