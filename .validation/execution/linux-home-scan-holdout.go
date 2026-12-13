//go:build linux

package main

import (
	"context"
	"math/rand/v2"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"syscall"
	"testing"
	"time"
)

func TestPlanLinuxHomeScanOrders(t *testing.T) {
	for _, overviewFirst := range []bool{true, false} {
		label := "full-first"
		if overviewFirst {
			label = "overview-first"
		}
		t.Run(label, func(t *testing.T) {
			home := t.TempDir()
			t.Setenv("HOME", home)
			resetOverviewSnapshotForTest()
			t.Cleanup(resetOverviewSnapshotForTest)
			files := []string{"Documents/large.bin", "Library/larger.bin", ".cache/largest.bin"}
			rng := rand.New(rand.NewPCG(12818, 9802))
			var allocated []int64
			blocks := func(path string) int64 {
				t.Helper()
				var st syscall.Stat_t
				if err := syscall.Stat(path, &st); err != nil {
					t.Fatal(err)
				}
				return st.Blocks * 512
			}
			for i, rel := range files {
				path := filepath.Join(home, rel)
				dir := filepath.Dir(path)
				if err := os.MkdirAll(dir, 0700); err != nil {
					t.Fatal(err)
				}
				data := make([]byte, (i+2)*2<<20)
				for offset := range data {
					data[offset] = byte(rng.Uint32())
				}
				if err := os.WriteFile(path, data, 0600); err != nil {
					t.Fatal(err)
				}
				allocated = append(allocated, blocks(path))
			}
			original := filepath.Join(home, files[0])
			alias := filepath.Join(home, "Library", "cross-directory-link")
			if err := os.Link(original, alias); err != nil {
				t.Fatal(err)
			}
			left, err := os.Stat(original)
			if err != nil {
				t.Fatal(err)
			}
			right, err := os.Stat(alias)
			if err != nil || !os.SameFile(left, right) {
				t.Fatalf("hardlink identity: %v", err)
			}
			directoryBytes := blocks(home) + blocks(filepath.Join(home, "Documents")) + blocks(filepath.Join(home, "Library"))
			wantOverview := ((allocated[0] + allocated[1] + directoryBytes + 1023) / 1024) * 1024
			wantTop := []int64{min(allocated[2], 8<<20), min(allocated[1], 6<<20), min(allocated[0], 4<<20)}
			wantBrowsableBytes := wantTop[1] + wantTop[2]
			overview := func() {
				t.Helper()
				start := time.Now()
				size, err := measureOverviewSize(context.Background(), home)
				if err != nil || size != wantOverview {
					t.Fatalf("overview got %d, want %d (includes %d directory bytes): %v", size, wantOverview, directoryBytes, err)
				}
				resetOverviewSnapshotForTest()
				entry, err := loadStoredOverviewSnapshot(home)
				if err != nil || entry.Size != wantOverview || !entry.Filtered || entry.Partial {
					t.Fatalf("unexpected stored filtered result: %+v %v", entry, err)
				}
				t.Logf("overview bytes=%d elapsed=%v", size, time.Since(start))
			}
			browse := func(force bool) {
				t.Helper()
				start := time.Now()
				m := newModel(home, false)
				cmd := m.scanFreshCmd(home)
				if force {
					cmd = m.scanBypassingCacheCmd(home)
				}
				msg := runScanResultCmd(t, cmd)
				if msg.err != nil || msg.result.State != scanComplete {
					t.Fatalf("full browse: %s %v", msg.result.State, msg.err)
				}
				var sum int64
				names := make(map[string]bool)
				for _, row := range msg.result.Entries {
					name := filepath.Base(row.Path)
					names[name] = true
					if name == "Library" || name == "Documents" {
						sum += row.Size
					}
				}
				if !names["Library"] || !names["Documents"] || !names[".cache"] || sum != wantBrowsableBytes {
					t.Fatalf("rows=%v bytes=%d, expected Documents and Library total %d with .cache visible", names, sum, wantBrowsableBytes)
				}
				var top []int64
				for _, file := range msg.result.LargeFiles {
					if strings.HasPrefix(file.Path, filepath.Join(home, ".cache", "mole")+string(os.PathSeparator)) {
						continue
					}
					top = append(top, file.Size)
				}
				if !reflect.DeepEqual(top, wantTop) {
					t.Fatalf("full top files=%v, want %v", top, wantTop)
				}
				t.Logf("browse force=%t top=%v elapsed=%v", force, top, time.Since(start))
			}
			if overviewFirst {
				overview()
				browse(false)
			} else {
				browse(false)
				overview()
			}
			browse(true)
		})
	}
}
