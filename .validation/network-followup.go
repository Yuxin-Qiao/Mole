package main

import (
	"errors"
	"os"
	"sync/atomic"
	"testing"
	"time"

	"github.com/shirou/gopsutil/v4/net"
)

func TestFollowupNetworkReads(t *testing.T) {
	old := ioCountersFunc
	t.Cleanup(func() { ioCountersFunc = old })
	for _, key := range []string{"https_proxy", "HTTPS_PROXY", "http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"} {
		t.Setenv(key, "")
	}
	candidate := os.Getenv("PLAN_NETWORK_CANDIDATE") == "1"
	for _, mode := range []string{"without-proxy", "explicit-proxy", "unavailable-then-recovered"} {
		t.Run(mode, func(t *testing.T) {
			var calls atomic.Int32
			var unavailable atomic.Bool
			ioCountersFunc = func(bool) ([]net.IOCountersStat, error) {
				calls.Add(1)
				if unavailable.Load() {
					return nil, errors.New("fixture counters missing")
				}
				return []net.IOCountersStat{{Name: "tunfixture", BytesRecv: 8192}, {Name: "fixture0", BytesRecv: 4096}}, nil
			}
			collector := NewCollector(ProcessWatchOptions{})
			if mode == "explicit-proxy" {
				t.Setenv("https_proxy", "http://fixture-proxy.invalid:8080")
			}
			unavailable.Store(mode == "unavailable-then-recovered")
			want := int32(2)
			if candidate || mode == "explicit-proxy" {
				want = 1
			}
			calls.Store(0)
			first, err := collector.Collect()
			if err != nil || calls.Load() != want {
				t.Fatalf("full err=%v reads=%d expected=%d", err, calls.Load(), want)
			}
			switch mode {
			case "without-proxy":
				if !first.Proxy.IsTunnel || first.Proxy.Host != "tunfixture" {
					t.Fatalf("tunnel: %+v", first.Proxy)
				}
			case "explicit-proxy":
				if !first.Proxy.Enabled || first.Proxy.IsTunnel || first.Proxy.Host != "fixture-proxy.invalid:8080" {
					t.Fatalf("explicit: %+v", first.Proxy)
				}
			case "unavailable-then-recovered":
				if first.Proxy.Enabled || len(first.Network) != 0 {
					t.Fatalf("failed counters gave data: %+v %v", first.Proxy, first.Network)
				}
				unavailable.Store(false)
				calls.Store(0)
				after, err := collector.Collect()
				if err != nil || calls.Load() != want || !after.Proxy.IsTunnel || len(after.Network) == 0 {
					t.Fatalf("recovery: %d %+v %v %v", calls.Load(), after.Proxy, after.Network, err)
				}
			}
			calls.Store(0)
			_, err = collector.CollectFast()
			if err != nil || calls.Load() != 1 {
				t.Fatalf("fast err=%v reads=%d", err, calls.Load())
			}
			t.Logf("mode=%s full=%d fast=%d", mode, want, calls.Load())
		})
	}
}

func BenchmarkFollowupRealFullCollection(b *testing.B) {
	for _, key := range []string{"https_proxy", "HTTPS_PROXY", "http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"} {
		b.Setenv(key, "")
	}
	collector := NewCollector(ProcessWatchOptions{})
	b.ReportAllocs()
	for b.Loop() {
		snapshot, err := collector.Collect()
		if err != nil || snapshot.CollectedAt.Before(time.Unix(0, 0)) {
			b.Fatalf("full real collection: %v", err)
		}
	}
}
