//go:build linux

package main

import (
	"context"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"sync/atomic"
	"syscall"
	"testing"
	"time"
)

func TestPlanLinuxFoldedMixedIO(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("XDG_CACHE_HOME", filepath.Join(home, "cache"))
	root := filepath.Join(home, "fixture")
	folded := filepath.Join(root, "node_modules")
	if err := os.MkdirAll(filepath.Join(folded, "pkg", "nested"), 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.MkdirAll(filepath.Join(folded, ".snapshots"), 0700); err != nil {
		t.Fatal(err)
	}
	ordinary := filepath.Join(folded, "pkg", "nested", "ordinary")
	if err := os.WriteFile(ordinary, make([]byte, 8192), 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.Link(ordinary, filepath.Join(folded, "hardlink")); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink("not-present", filepath.Join(folded, "broken-link")); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(folded, ".snapshots", "excluded"), make([]byte, 65536), 0600); err != nil {
		t.Fatal(err)
	}
	sparse := filepath.Join(folded, "pkg", "sparse")
	fd, err := os.Create(sparse)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := fd.WriteAt([]byte("mole"), 64<<20); err != nil {
		t.Fatal(err)
	}
	if err := fd.Close(); err != nil {
		t.Fatal(err)
	}

	fallbackBytes := int64(0)
	for _, path := range []string{ordinary, sparse} {
		stat, err := os.Stat(path)
		if err != nil {
			t.Fatal(err)
		}
		fallbackBytes += min(stat.Size(), stat.Sys().(*syscall.Stat_t).Blocks*512)
	}
	realDu := duBinary
	if _, err := os.Stat(realDu); err != nil {
		t.Fatalf("GNU du dependency: %v", err)
	}
	oracleRaw, err := exec.Command(realDu, "-skP", "--exclude=.snapshots", folded).Output()
	if err != nil {
		t.Fatal(err)
	}
	oracleKB, err := strconv.ParseInt(strings.Fields(string(oracleRaw))[0], 10, 64)
	if err != nil {
		t.Fatal(err)
	}
	var filesystem syscall.Statfs_t
	if err = syscall.Statfs(root, &filesystem); err != nil {
		t.Fatal(err)
	}

	for _, mode := range []string{"normal", "slow", "subtotal", "fallback", "cancel"} {
		t.Run(mode, func(t *testing.T) {
			stub := filepath.Join(t.TempDir(), "du")
			trace := filepath.Join(home, "trace-"+mode)
			t.Setenv("MOLE_PLAN_FOLDED_TRACE", trace)
			t.Setenv("MOLE_PLAN_FOLDED_MODE", mode)
			t.Setenv("MOLE_PLAN_FOLDED_DU", realDu)
			if err := os.WriteFile(stub, []byte(`#!/bin/sh
printf '.\n' >> "$MOLE_PLAN_FOLDED_TRACE"
case "$MOLE_PLAN_FOLDED_MODE" in
  slow) sleep 0.10 ;;
  subtotal) printf '8\tpartial\n'; exit 1 ;;
  fallback) exit 1 ;;
  cancel) exec sleep 4 ;;
esac
exec "$MOLE_PLAN_FOLDED_DU" "$@"
`), 0700); err != nil {
				t.Fatal(err)
			}
			useDuStub(t, stub)
			ctx, cancel := context.WithCancel(context.Background())
			defer cancel()
			start := time.Now()
			limiter := newScanLimiter(1)
			var files, dirs, bytes int64
			var current atomic.Value
			current.Store("")
			beginScanMounts(root)
			type answer struct {
				data scanResult
				err  error
			}
			done := make(chan answer, 1)
			go func() {
				value, err := scanLiveTarget(ctx,
					liveScanTarget{kind: liveScanTargetFoldedDirectory, path: folded},
					make(chan fileEntry, 1), limiter, &files, &dirs, &bytes, &current, scanCacheBypass, newScanPublication(ctx, cancel))
				done <- answer{value, err}
			}()
			if mode == "cancel" {
				deadline := time.Now().Add(time.Second)
				for {
					if data, err := os.ReadFile(trace); err == nil && len(data) > 0 {
						break
					}
					if time.Now().After(deadline) {
						t.Fatal("external du did not start")
					}
					time.Sleep(time.Millisecond)
				}
				start = time.Now()
				cancel()
			}
			var got answer
			select {
			case got = <-done:
			case <-time.After(2500 * time.Millisecond):
				t.Fatal("folded scan did not finish within test time")
			}
			elapsed := time.Since(start)
			if len(limiter.duSem) != 0 {
				t.Fatal("folded semaphore permit leaked")
			}
			if traceData, err := os.ReadFile(trace); err != nil || string(traceData) != ".\n" {
				t.Fatalf("external probe count wrong: data=%q err=%v", traceData, err)
			}
			if mode == "cancel" {
				if !errors.Is(got.err, context.Canceled) || elapsed > time.Second {
					t.Fatalf("cancel did not stop external probe: %v %v", elapsed, got.err)
				}
			} else {
				expectedBytes, expectedState := oracleKB*1024, scanComplete
				switch mode {
				case "slow":
					if elapsed < 90*time.Millisecond {
						t.Fatal("slow probe did not run")
					}
				case "subtotal":
					expectedBytes, expectedState = 8192, scanPartial
				case "fallback":
					expectedBytes = fallbackBytes
				}
				if got.err != nil || got.data.TotalFiles != 3 || got.data.TotalSize != expectedBytes || got.data.State != expectedState {
					t.Fatalf("files=%d size=%d state=%s err=%v expected=3/%d/%s", got.data.TotalFiles, got.data.TotalSize, got.data.State, got.err, expectedBytes, expectedState)
				}
			}
			t.Logf("mode=%s filesystem_magic=%s external_du_calls=1 elapsed=%v state=%s size=%d files=%d err=%v",
				mode, fmt.Sprintf("%x", filesystem.Type), elapsed, got.data.State, got.data.TotalSize, got.data.TotalFiles, got.err)
		})
	}
}
