package main

import (
	"context"
	"errors"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/shirou/gopsutil/v4/disk"
	"github.com/shirou/gopsutil/v4/host"
	gnet "github.com/shirou/gopsutil/v4/net"
)

func TestPlanStatusSlowProbeMatrix(t *testing.T) {
	savedCmd, savedExists := runCmd, commandExists
	savedPartitions, savedUsage := diskPartitionsFunc, diskUsageFunc
	savedNet, savedProc := ioCountersFunc, collectProcessesFunc
	savedCPU, savedMem := collectCPUFunc, collectMemoryFunc
	savedHost := collectHostInfoFunc
	collectHostInfoFunc = func() *host.InfoStat { return &host.InfoStat{} }
	for _, key := range []string{"https_proxy", "HTTPS_PROXY", "http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"} {
		t.Setenv(key, "")
	}
	t.Cleanup(func() {
		runCmd, commandExists = savedCmd, savedExists
		diskPartitionsFunc, diskUsageFunc = savedPartitions, savedUsage
		ioCountersFunc, collectProcessesFunc = savedNet, savedProc
		collectCPUFunc, collectMemoryFunc = savedCPU, savedMem
		collectHostInfoFunc = savedHost
	})
	for _, name := range []string{"disk", "gpu", "battery", "network", "process"} {
		t.Run(name, func(t *testing.T) {
			faultPhase := "baseline"
			var called, active, overlap atomic.Int32
			fault := errors.New("synthetic " + name + " probe failure")
			detect := func(target string) error {
				if name != target || faultPhase != "failure" {
					return nil
				}
				called.Add(1)
				if active.Add(1) > 1 {
					overlap.Add(1)
				}
				defer active.Add(-1)
				time.Sleep(170 * time.Millisecond)
				return fault
			}
			commandExists = func(cmd string) bool { return cmd == "pmset" || cmd == "system_profiler" }
			runCmd = func(_ context.Context, cmd string, args ...string) (string, error) {
				if cmd == "pmset" {
					if err := detect("battery"); err != nil {
						return "", err
					}
					return "-InternalBattery-0 (id=1234567) 0%; discharging; 4:30 remaining present: true\n", nil
				}
				if cmd == "system_profiler" && strings.Join(args, " ") == "-json SPDisplaysDataType" {
					if err := detect("gpu"); err != nil {
						return "", err
					}
					return `{"SPDisplaysDataType":[{"_name":"fixture-GPU","sppci_cores":"8"}]}`, nil
				}
				return "", errors.New("fixture optional tool unavailable")
			}
			diskPartitionsFunc = func(bool) ([]disk.PartitionStat, error) {
				if err := detect("disk"); err != nil {
					return nil, err
				}
				return []disk.PartitionStat{{Device: "/dev/disk900s1", Mountpoint: "/", Fstype: "apfs"}}, nil
			}
			diskUsageFunc = func(string) (*disk.UsageStat, error) {
				return &disk.UsageStat{Total: 48 << 30, Free: 24 << 30, Used: 24 << 30}, nil
			}
			var netTick atomic.Uint64
			ioCountersFunc = func(bool) ([]gnet.IOCountersStat, error) {
				if name == "network" && faultPhase == "baseline" {
					return nil, errors.New("fixture has no startup network sample")
				}
				if err := detect("network"); err != nil {
					return nil, err
				}
				n := netTick.Add(1)
				return []gnet.IOCountersStat{{Name: "en250", BytesRecv: n << 20}}, nil
			}
			collectProcessesFunc = func() (processSample, error) {
				if err := detect("process"); err != nil {
					return processSample{}, err
				}
				return processSample{parentsAvailable: true}, nil // a valid sample with zero processes
			}
			collectCPUFunc = func() (CPUStatus, error) { return CPUStatus{LogicalCPU: 2}, nil } // valid idle
			collectMemoryFunc = func() (MemoryStatus, error) { return MemoryStatus{Total: 8 << 30}, nil }

			c := NewCollector(ProcessWatchOptions{})
			c.skipTUIUnused = true
			c.cachedNetIPs = map[string]string{}
			c.lastNetIPAt = time.Now()
			faultPhase = "failure"
			start := time.Now()
			snap, err := c.Collect()
			duration := time.Since(start)
			expected := int32(1)
			if name == "network" {
				expected = 2
			} // network rates and macOS proxy fallback independently read the counters
			if called.Load() != expected || active.Load() != 0 || duration < 170*time.Millisecond {
				t.Fatalf("probe accounting calls=%d overlap=%d active=%d elapsed=%v", called.Load(), overlap.Load(), active.Load(), duration)
			}
			if snap.CPU.LogicalCPU != 2 || snap.CPU.Usage != 0 || snap.Memory.Total != 8<<30 || snap.CollectedAt.IsZero() {
				t.Fatal("a delayed optional probe hid successful core sampling")
			}
			if (name == "disk" || name == "process") && !errors.Is(err, fault) {
				t.Fatalf("missing fault: %v", err)
			}
			if name == "battery" && len(snap.Batteries) != 0 {
				t.Fatal("failed battery probe claimed availability")
			}
			if name == "gpu" && (len(snap.GPU) != 1 || snap.GPU[0].Name == "fixture-GPU") {
				t.Fatal("failed GPU probe claimed availability")
			}
			if name == "process" && snap.ProcessCollectedAt != nil {
				t.Fatal("no process sample was collected")
			}
			faultPhase = "recovery"
			start = time.Now()
			recovered, err := c.Collect()
			recovery := time.Since(start)
			if err != nil || len(recovered.Disks) != 1 || len(recovered.GPU) != 1 || recovered.GPU[0].Name != "fixture-GPU" {
				t.Fatalf("optional device recovery: err=%v disks=%d gpu=%d", err, len(recovered.Disks), len(recovered.GPU))
			}
			if len(recovered.Batteries) != 1 || recovered.Batteries[0].Percent != 0 || recovered.ProcessCollectedAt == nil || recovered.ZombieCount == nil || *recovered.ZombieCount != 0 {
				t.Fatalf("zero values were misclassified: battery=%v process-at=%v zombies=%v", recovered.Batteries, recovered.ProcessCollectedAt, recovered.ZombieCount)
			}
			if name == "network" && (len(recovered.Network) != 1 || recovered.Network[0].RxRateMBs != 0) {
				t.Fatal("new network counter invented a prior rate")
			}
			t.Logf("probe=%s full_wait=%v recovered=%v injected_calls=%d overlapping_calls=%d status_error=%t", name, duration, recovery, called.Load(), overlap.Load(), name == "disk" || name == "process")
		})
	}
}
