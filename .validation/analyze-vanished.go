package main

import (
	"context"
	"os"
	"path/filepath"
	"testing"
)

func TestPlanFoldedDirectoryVanishesAfterEnumeration(t *testing.T) {
	home := t.TempDir()
	root := filepath.Join(home, "data")
	folded := filepath.Join(root, "node_modules")
	removed := filepath.Join(home, "moved")
	writeFileWithSize(t, filepath.Join(folded, "child", "data"), 8192)
	writeFileWithSize(t, filepath.Join(root, "retained"), 4096)
	t.Setenv("HOME", home)
	t.Setenv("PLAN_FOLDED_SOURCE", folded)
	t.Setenv("PLAN_FOLDED_DESTINATION", removed)
	stub := filepath.Join(home, "du")
	if err := os.WriteFile(stub, []byte("#!/bin/sh\nmv -- \"$PLAN_FOLDED_SOURCE\" \"$PLAN_FOLDED_DESTINATION\"\nexit 1\n"), 0700); err != nil {
		t.Fatal(err)
	}
	useDuStub(t, stub)
	m := newModel(root, false)
	result, err := scanPathConcurrentWithOptions(context.Background(), root, m.filesScanned, m.dirsScanned, m.bytesScanned, m.currentPath, 0)
	if _, movedErr := os.Stat(filepath.Join(removed, "child", "data")); movedErr != nil {
		t.Fatalf("move barrier was not reached: %v", movedErr)
	}
	if err != nil || result.State != scanPartial || result.TotalSize != 4096 || result.TotalFiles != 1 {
		t.Fatalf("directory vanished, result: state=%v size=%d files=%d err=%v", result.State, result.TotalSize, result.TotalFiles, err)
	}
	t.Logf("state=%v size=%d files=%d", result.State, result.TotalSize, result.TotalFiles)
}
