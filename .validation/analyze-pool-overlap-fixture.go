package main

import (
	"context"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"sync/atomic"
	"syscall"
	"testing"
	"time"
)

type planOccupancy struct {
	entry, du, queue, fast, overview, goroutines int
}

func planTaskResources(t *testing.T) (int, int) {
	t.Helper()
	fds, err := os.ReadDir("/proc/self/fd")
	if err != nil {
		t.Fatal(err)
	}
	threads, err := os.ReadDir("/proc/self/task")
	if err != nil {
		t.Fatal(err)
	}
	return len(fds), len(threads)
}

func TestPlanAnalyzePoolOverlap(t *testing.T) {
	var fileLimit syscall.Rlimit
	if err := syscall.Getrlimit(syscall.RLIMIT_NOFILE, &fileLimit); err != nil {
		t.Fatal(err)
	}
	for _, scenario := range []string{"native", "held-then-cancel"} {
		t.Run(scenario, func(t *testing.T) {
			root := t.TempDir()
			home := t.TempDir()
			t.Setenv("HOME", home)
			t.Setenv("XDG_CACHE_HOME", filepath.Join(home, "cache"))
			resetOverviewSnapshotForTest()
			t.Cleanup(resetOverviewSnapshotForTest)

			files := make([]byte, 65536)
			browse := filepath.Join(root, "browse")
			const projects, branches, leaves, overviewJobs = 32, 12, 20, 12
			write := func(parent string, count int) {
				t.Helper()
				if err := os.MkdirAll(parent, 0700); err != nil {
					t.Fatal(err)
				}
				for i := range count {
					path := filepath.Join(parent, fmt.Sprintf("file-%03d", i))
					if err := os.WriteFile(path, files[:4096], 0600); err != nil {
						t.Fatal(err)
					}
				}
			}
			flat := os.Getenv("MOLE_PLAN_BROWSE_SHAPE") == "flat"
			wantFiles := int64(projects * (1 + branches*leaves))
			if flat {
				wantFiles = 1000
				write(browse, int(wantFiles))
			} else {
				for n := range projects {
					project := filepath.Join(browse, fmt.Sprintf("project-%02d", n))
					write(project, 1)
					for j := range branches {
						write(filepath.Join(project, "node_modules", fmt.Sprintf("module-%02d", j)), leaves)
					}
				}
			}
			if scenario == "held-then-cancel" || os.Getenv("MOLE_PLAN_BROWSE_SHAPE") != "flat" {
				du := filepath.Join(root, "du-delayed")
				if err := os.WriteFile(du, []byte("#!/bin/sh\n/bin/sleep 0.130\nexec /usr/bin/du \"$@\"\n"), 0700); err != nil {
					t.Fatal(err)
				}
				useDuStub(t, du)
			}

			ctx, cancel := context.WithTimeout(context.Background(), 8*time.Second)
			defer cancel()
			jobs := make(map[string]*scanPublication)
			for i := range overviewJobs {
				dir := filepath.Join(root, fmt.Sprintf("overview-%02d", i))
				write(dir, 200)
				jobs[dir] = newScanPublication(ctx, nil)
			}
			fdsBefore, threadsBefore := planTaskResources(t)
			limiter := newScanLimiter(projects)
			take := func() planOccupancy {
				return planOccupancy{len(limiter.entrySem), len(limiter.duSem), len(limiter.duQueueSem), len(limiter.fastSem), int(planOverviewActive.Load()), runtime.NumGoroutine()}
			}
			before := take()
			var fileCount, dirCount, byteCount int64
			current := new(atomic.Value)
			current.Store("")
			started := time.Now()
			var result scanResult
			var scanErr error
			var scanWall time.Duration
			scanDone, overviewDone := make(chan struct{}), make(chan struct{})
			go func() {
				result, scanErr = scanPathConcurrentWithLimiter(ctx, browse, &fileCount, &dirCount, &byteCount, current, 0, limiter, scanCacheBypass, newScanPublication(ctx, nil))
				scanWall = time.Since(started)
				close(scanDone)
			}()
			go func() {
				if os.Getenv("MOLE_PLAN_NO_OVERVIEW") != "1" {
					prefetchOverviewCache(ctx, jobs)
				}
				close(overviewDone)
			}()

			asleep := time.NewTicker(200 * time.Microsecond)
			defer asleep.Stop()
			var peak, concurrent planOccupancy
			var canceledAt time.Time
			fdsPeak, threadsAtOverlap := fdsBefore, threadsBefore
			var fdsSamples, samples, overlaps, fullQueues int
			for scanDone != nil || overviewDone != nil {
				select {
				case <-scanDone:
					scanDone = nil
				case <-overviewDone:
					overviewDone = nil
				case <-asleep.C:
					v := take()
					samples++
					peak = planOccupancy{
						max(peak.entry, v.entry), max(peak.du, v.du), max(peak.queue, v.queue),
						max(peak.fast, v.fast), max(peak.overview, v.overview), max(peak.goroutines, v.goroutines),
					}
					if v.queue == cap(limiter.duQueueSem) {
						fullQueues++
					}
					if v.entry > 0 && v.du > 0 && v.queue > 0 && v.overview > 0 {
						overlaps++
						if overlaps == 1 {
							concurrent = v
							fds, err := os.ReadDir("/proc/self/fd")
							if err != nil {
								t.Fatal(err)
							}
							fdsPeak = max(fdsPeak, len(fds))
							_, threadsAtOverlap = planTaskResources(t)
						}
					}
					if samples%3 == 0 {
						fds, err := os.ReadDir("/proc/self/fd")
						if err != nil {
							t.Fatal(err)
						}
						fdsSamples++
						fdsPeak = max(fdsPeak, len(fds))
					}
					if scenario == "held-then-cancel" && overlaps > 0 && canceledAt.IsZero() {
						canceledAt = time.Now()
						cancel()
					}
				}
			}
			wall := time.Since(started)
			joined := take()
			after := joined
			settleStarted := time.Now()
			if after.goroutines > before.goroutines {
				stack := make([]byte, 128<<10)
				n := runtime.Stack(stack, true)
				t.Logf("additional goroutine immediately after join:\n%s", stack[:n])
			}
			for after.goroutines > before.goroutines && time.Since(settleStarted) < 250*time.Millisecond {
				time.Sleep(time.Millisecond)
				after = take()
			}
			settleTime := time.Since(settleStarted)
			fdsAfter, threadsAfter := planTaskResources(t)
			if after.entry != 0 || after.du != 0 || after.queue != 0 || after.fast != 0 || after.overview != 0 || after.goroutines != before.goroutines {
				t.Fatalf("leaked work before=%+v after=%+v", before, after)
			}
			if fdsAfter != fdsBefore {
				t.Fatalf("leaked open descriptors before=%d after=%d", fdsBefore, fdsAfter)
			}
			if scenario == "native" {
				if scanErr != nil || result.State != scanComplete || result.TotalFiles != wantFiles || result.TotalSize < 4096*wantFiles {
					t.Fatalf("wrong native scan count=%d bytes=%d state=%v err=%v", result.TotalFiles, result.TotalSize, result.State, scanErr)
				}
			} else if canceledAt.IsZero() || !errors.Is(scanErr, context.Canceled) || wall-canceledAt.Sub(started) > time.Second {
				t.Fatalf("controlled cancellation failed: wall=%v overlap=%d fullQueue=%d err=%v", wall, overlaps, fullQueues, scanErr)
			}

			t.Logf("scenario=%s num_cpu=%d gomaxprocs=%d fd_limit=%d wall=%v capacities=[%d %d %d %d %d] observed_peaks=%+v concurrent=%+v sampled_overlap=%d sampled_full_queue=%d samples=%d fd_samples=%d scan_wall=%v fds=%d/%d/%d threads=%d/%d/%d before=%+v joined=%+v settled_after=%s after=%+v files=%d bytes=%d",
				scenario, runtime.NumCPU(), runtime.GOMAXPROCS(0), fileLimit.Cur, wall,
				cap(limiter.entrySem), cap(limiter.duSem), cap(limiter.duQueueSem), cap(limiter.fastSem), maxConcurrentOverview,
				peak, concurrent, overlaps, fullQueues, samples, fdsSamples, scanWall, fdsBefore, fdsPeak, fdsAfter, threadsBefore, threadsAtOverlap, threadsAfter, before, joined, settleTime, after, result.TotalFiles, result.TotalSize)
		})
	}
}
