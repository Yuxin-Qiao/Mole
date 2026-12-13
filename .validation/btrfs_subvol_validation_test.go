package main

import (
	"context"
	"os"
	"path/filepath"
	"sync/atomic"
	"testing"
)

func TestPlanMountedBtrfsFoldedFallback(t *testing.T) {
	root := os.Getenv("MOLE_PLAN_BTRFS_ROOT")
	if root == "" {
		t.Fatal("missing mounted fixture")
	}
	stub := filepath.Join(t.TempDir(), "du")
	marker := filepath.Join(t.TempDir(), "called")
	t.Setenv("MOLE_PLAN_DU_MARKER", marker)
	if err := os.WriteFile(stub, []byte("#!/bin/sh\nprintf x >> \"$MOLE_PLAN_DU_MARKER\"\nexit 1\n"), 0700); err != nil {
		t.Fatal(err)
	}
	useDuStub(t, stub)

	for _, live := range []bool{false, true} {
		m := newModel(root, false)
		var result scanResult
		var err error
		if live {
			msg := runScanResultCmd(t, m.scanBypassingCacheCmd(root))
			result, err = msg.result, msg.err
		} else {
			result, err = scanPathConcurrentWithOptions(context.Background(), root, m.filesScanned, m.dirsScanned, m.bytesScanned, m.currentPath, 0)
		}
		files, dirs, size := atomic.LoadInt64(m.filesScanned), atomic.LoadInt64(m.dirsScanned), atomic.LoadInt64(m.bytesScanned)
		if err != nil || result.State != scanComplete || result.TotalFiles != 2 || result.TotalSize != 8192 || files != 2 || dirs != 2 || size != 8192 {
			t.Fatalf("live=%t: result files=%d size=%d state=%v error=%v; progress=(%d files, %d dirs, %d bytes)", live, result.TotalFiles, result.TotalSize, result.State, err, files, dirs, size)
		}
		t.Logf("live=%t: %d files, %d dirs, %d bytes", live, files, dirs, size)
	}
	calls, err := os.ReadFile(marker)
	if err != nil || string(calls) != "xx" {
		t.Fatalf("expected both scan routes to call du, got %q: %v", calls, err)
	}
}
