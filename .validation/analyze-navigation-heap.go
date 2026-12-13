package main

import (
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"
)

func TestPlanNavigationHeapPlateau(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	resetOverviewSnapshotForTest()
	t.Cleanup(resetOverviewSnapshotForTest)
	root := filepath.Join(home, "root")
	for i := range 20 {
		dir := filepath.Join(root, fmt.Sprintf("dir-%02d", i))
		if err := os.MkdirAll(dir, 0700); err != nil {
			t.Fatal(err)
		}
		for j := range 110 {
			if err := os.WriteFile(filepath.Join(dir, fmt.Sprintf("file-%03d", j)), []byte("fixture"), 0600); err != nil {
				t.Fatal(err)
			}
		}
	}
	m := newModel(root, false)
	msg := runScanResultCmd(t, m.scanCmd(root))
	next, _ := m.Update(msg)
	m = next.(model)
	if m.path != root || len(m.entries) != 20 {
		t.Fatalf("root listing path=%s rows=%d", m.path, len(m.entries))
	}
	var cold, warm []time.Duration
	cacheEnd := 0
	maximumRows := 0
	sample := func(visit int) {
		t.Helper()
		var before, after runtime.MemStats
		runtime.ReadMemStats(&before)
		runtime.GC()
		runtime.ReadMemStats(&after)
		entries := 0
		for _, cache := range m.cache {
			entries += len(cache.Entries)
		}
		if len(m.history) != 0 {
			t.Fatalf("navigation history grew while back at root: %d", len(m.history))
		}
		cacheEnd = len(m.cache)
		maximumRows = max(maximumRows, entries)
		fd, fdErr := os.ReadDir("/proc/self/fd")
		tasks, taskErr := os.ReadDir("/proc/self/task")
		status, procErr := os.ReadFile("/proc/self/status")
		if fdErr != nil || taskErr != nil || procErr != nil {
			t.Fatalf("cannot sample process resources: %v %v %v", fdErr, taskErr, procErr)
		}
		for line := range strings.Lines(string(status)) {
			if strings.HasPrefix(line, "VmRSS:") {
				t.Logf("resources visits=%d fd=%d threads=%d %s", visit, len(fd), len(tasks), strings.TrimSpace(line))
			}
		}
		t.Logf("visits=%d live_objects=%d live_bytes=%d heap_before_gc=%d cache_dirs=%d cached_rows=%d goroutines=%d",
			visit, after.HeapObjects, after.HeapAlloc, before.HeapAlloc, cacheEnd, entries, runtime.NumGoroutine())
	}
	sample(0)
	for i := range 100 {
		want := filepath.Join(root, fmt.Sprintf("dir-%02d", i%20))
		m.selectEntryPath(want)
		started := time.Now()
		child, cmd := m.enterSelectedDir()
		m = child.(model)
		for pass := 0; cmd != nil && m.scanning && pass < 3; pass++ {
			result := runScanResultCmd(t, cmd)
			if result.err != nil {
				t.Fatal(result.err)
			}
			child, cmd = m.Update(result)
			m = child.(model)
		}
		if m.path != want || len(m.entries) != 110 || m.scanning {
			t.Fatalf("visit %d path=%s rows=%d scanning=%v", i, m.path, len(m.entries), m.scanning)
		}
		elapsed := time.Since(started)
		if i < 20 {
			cold = append(cold, elapsed)
		} else {
			warm = append(warm, elapsed)
		}
		parent, _ := m.goBack()
		m = parent.(model)
		if m.path != root || m.selectedEntryPath() != want {
			t.Fatalf("visit %d parent=%s current=%s, want %s", i, m.path, m.selectedEntryPath(), want)
		}
		if (i+1)%10 == 0 {
			sample(i + 1)
		}
	}
	time.Sleep(500 * time.Millisecond)
	sample(101)
	t.Logf("navigation cold=%v warm=%v", cold, warm)
	if cacheEnd != 21 || maximumRows != 2220 {
		t.Fatalf("unexpected retention: cache=%d rows=%d", cacheEnd, maximumRows)
	}
}
