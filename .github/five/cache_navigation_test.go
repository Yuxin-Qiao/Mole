package main

import (
	"fmt"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestProbeBackdatedDirectoryReplacement(t *testing.T) {
	root := t.TempDir()
	t.Setenv("HOME", root)
	t.Setenv("XDG_CACHE_HOME", filepath.Join(root, "cache"))
	dir := filepath.Join(root, "child")
	if err := os.Mkdir(dir, 0700); err != nil {
		t.Fatal(err)
	}
	if err := saveCacheToDisk(dir, scanResult{TotalSize: 4096, TotalFiles: 1, State: scanComplete}); err != nil {
		t.Fatal(err)
	}
	if err := os.Rename(dir, dir+"-old"); err != nil {
		t.Fatal(err)
	}
	if err := os.Mkdir(dir, 0700); err != nil {
		t.Fatal(err)
	}
	stamp := time.Now().Add(-time.Hour)
	if err := os.Chtimes(dir, stamp, stamp); err != nil {
		t.Fatal(err)
	}
	cached, err := loadCacheFromDisk(dir)
	if err != nil {
		t.Logf("backdated replacement invalidated cache: %v", err)
		return
	}
	t.Logf("backdated replacement reused old size=%d files=%d for an empty directory", cached.TotalSize, cached.TotalFiles)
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
