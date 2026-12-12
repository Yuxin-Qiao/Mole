package main

import (
	"errors"
	"testing"
	"time"

	"github.com/shirou/gopsutil/v4/net"
)

func TestAuditN02NetworkReappearance(t *testing.T) {
	const mib = 1 << 20
	start := time.Unix(100, 0)
	for _, tc := range []struct {
		name                    string
		missing, failure, reset bool
		want, ethControl, peer  float64
	}{
		{"continuous", false, false, false, 1, 1, 2},
		{"absent-one-successful-sample", true, false, false, 1, 1, 2},
		{"collection-error", false, true, false, 1, 1, 2},
		{"absent-then-reset", true, false, true, 0, 0, 2},
	} {
		t.Run(tc.name, func(t *testing.T) {
			orig := ioCountersFunc
			t.Cleanup(func() { ioCountersFunc = orig })
			c := Collector{cachedNetIPs: map[string]string{}, lastNetIPAt: start}
			for i := 0; i < 4; i++ {
				now := start.Add(time.Duration(i) * time.Second)
				eth := uint64(10+i) * mib
				if tc.reset && i >= 2 {
					eth = uint64(i-2) * mib
				}
				other := uint64(20+2*i) * mib
				absent := i == 1 && tc.missing
				failed := i == 1 && tc.failure
				ioCountersFunc = func(pernic bool) ([]net.IOCountersStat, error) {
					if !pernic {
						t.Fatal("expected per-interface")
					}
					if failed {
						return nil, errors.New("synthetic counter failure")
					}
					out := []net.IOCountersStat{{Name: "eth1", BytesRecv: other}}
					if !absent {
						out = append(out, net.IOCountersStat{Name: "eth0", BytesRecv: eth})
					}
					return out, nil
				}
				prev, peerPrev := c.prevNet["eth0"].BytesRecv, c.prevNet["eth1"].BytesRecv
				elapsed := time.Duration(0)
				if !c.lastNetAt.IsZero() {
					elapsed = now.Sub(c.lastNetAt)
				}
				rows := c.collectNetwork(now)
				rates := map[string]float64{}
				for _, r := range rows {
					rates[r.Name] = r.RxRateMBs
				}
				t.Logf("t=+%ds elapsed_success=%s previous=(%d,%d) current=(%d,%d) absent=%t error=%t rows=%v last_success=%s", i, elapsed, prev, peerPrev, eth, other, absent, failed, rates, c.lastNetAt.Format(time.RFC3339))
				switch i {
				case 1:
					if failed && (len(rows) != 0 || !c.lastNetAt.Equal(start)) {
						t.Fatal("failure advanced baseline")
					}
					if absent && (len(rows) != 1 || rates["eth1"] != 2 || !c.lastNetAt.Equal(now)) {
						t.Fatal("successful omission did not advance common clock")
					}
				case 2:
					t.Logf("eth0 per-interface elapsed control=%g; observed=%g", tc.ethControl, rates["eth0"])
					if len(rows) != 2 || rates["eth0"] != tc.want || rates["eth1"] != tc.peer {
						t.Fatalf("unexpected returning frame: %v", rates)
					}
				case 3:
					if len(rows) != 2 || rates["eth0"] != 1 || rates["eth1"] != 2 {
						t.Fatalf("baseline did not recover: %v", rates)
					}
				}
			}
		})
	}
}
