package main

import (
	"fmt"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestProbeBackdatedDirectoryReplacement(t *testing.T) {
	state := scanHome(t)
	t.Setenv("HOME", state)
	t.Setenv("XDG_CACHE_HOME", filepath.Join(state, "cache"))
	root := filepath.Join(state, "root")
	dir := filepath.Join(root, "child")
	if err := os.MkdirAll(dir, 0700); err != nil {
		t.Fatal(err)
	}
	for i := 0; i < subdirCacheMinFiles; i++ {
		if err := os.WriteFile(filepath.Join(dir, fmt.Sprint(i)), make([]byte, 4096), 0600); err != nil {
			t.Fatal(err)
		}
	}
	m := newModel(root, false)
	measure := func(result scanResultMsg) scanResult {
		t.Helper()
		if result.err != nil {
			t.Fatal(result.err)
		}
		return result.result
	}
	before := measure(runScanResultCmd(t, m.scanFreshCmd(root)))
	if cached, err := loadCacheFromDisk(dir); err != nil || cached.TotalFiles != subdirCacheMinFiles {
		t.Fatalf("ordinary scan did not seed the child cache: %v", err)
	}
	info, err := os.Stat(dir)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.Rename(dir, filepath.Join(state, "moved")); err != nil {
		t.Fatal(err)
	}
	if err := os.Mkdir(dir, 0700); err != nil {
		t.Fatal(err)
	}
	stamp := info.ModTime().Add(-time.Hour)
	if err := os.Chtimes(dir, stamp, stamp); err != nil {
		t.Fatal(err)
	}
	ordinary := measure(runScanResultCmd(t, m.scanFreshCmd(root)))
	refreshed := measure(runScanResultCmd(t, m.scanBypassingCacheCmd(root)))
	if before.TotalFiles != subdirCacheMinFiles || before.TotalSize <= 0 || refreshed.TotalFiles != 0 || refreshed.TotalSize != 0 {
		t.Fatalf("unexpected control: before=%d/%d refresh=%d/%d", before.TotalFiles, before.TotalSize, refreshed.TotalFiles, refreshed.TotalSize)
	}
	t.Logf("backdated directory replacement files/bytes: initial %d/%d, ordinary re-scan %d/%d, bypass %d/%d", before.TotalFiles, before.TotalSize, ordinary.TotalFiles, ordinary.TotalSize, refreshed.TotalFiles, refreshed.TotalSize)
}

func BenchmarkCachedReentry(b *testing.B) {
	for _, count := range []int{1000, 10000} {
		b.Run(fmt.Sprint(count), func(b *testing.B) {
			root := b.TempDir()
			child := filepath.Join(root, "child")
			entries := make([]dirEntry, count)
			for i := range entries {
				name := fmt.Sprintf("file-%d", i)
				entries[i] = dirEntry{Name: name, Path: filepath.Join(child, name), Size: 4096}
			}
			m := newModel(root, false)
			m.scanning = false
			m.entries = []dirEntry{{Name: "child", Path: child, IsDir: true, Size: int64(count) * 4096}}
			m.entriesAll = m.entries
			m.cache[child] = historyEntry{Path: child, Entries: entries, TotalFiles: int64(count), TotalSize: int64(count) * 4096, State: scanComplete}
			b.ResetTimer()
			for i := 0; i < b.N; i++ {
				next, cmd := m.enterSelectedDir()
				entered := next.(model)
				if cmd != nil || len(entered.entries) != count {
					b.Fatal("expected the complete cached child")
				}
				next, cmd = entered.goBack()
				m = next.(model)
				if cmd != nil || m.path != root {
					b.Fatal("expected cached parent")
				}
			}
		})
	}
}
