//go:build linux

package main

import (
	"bytes"
	"os"
	"path/filepath"
	"testing"
)

func TestPlanOverviewStoreFailureDoesNotPublish(t *testing.T) {
	if os.Geteuid() == 0 {
		t.Skip("fixture requires an unprivileged user")
	}
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("XDG_CACHE_HOME", filepath.Join(home, "xdg"))
	resetOverviewSnapshotForTest()
	t.Cleanup(resetOverviewSnapshotForTest)
	path := filepath.Join(home, "fixture")
	if err := storeOverviewSize(path, 100); err != nil {
		t.Fatal(err)
	}
	store, err := getOverviewSizeStorePath()
	if err != nil {
		t.Fatal(err)
	}
	before, err := os.ReadFile(store)
	if err != nil {
		t.Fatal(err)
	}
	dir := filepath.Dir(store)
	mode, err := os.Stat(dir)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = os.Chmod(dir, mode.Mode().Perm()) })
	if err = os.Chmod(dir, 0500); err != nil {
		t.Fatal(err)
	}
	if err = storeOverviewSize(path, 200); err == nil {
		t.Fatal("read-only fixture allowed publication")
	}
	raw, err := os.ReadFile(store)
	if err != nil || !bytes.Equal(before, raw) {
		t.Fatalf("previous snapshot changed: %v", err)
	}
	if got, err := loadStoredOverviewSize(path); err != nil || got != 100 {
		t.Fatalf("last persisted read: %d %v", got, err)
	}
	if err = os.Chmod(dir, mode.Mode().Perm()); err != nil {
		t.Fatal(err)
	}
	if err = storeOverviewSize(path, 300); err != nil {
		t.Fatal(err)
	}
	if got, err := loadStoredOverviewSize(path); err != nil || got != 300 {
		t.Fatalf("after retry: %d %v", got, err)
	}

	corruptPath := filepath.Join(dir, "corrupt-fixture")
	if err = os.WriteFile(corruptPath, []byte("{"), 0600); err != nil {
		t.Fatal(err)
	}
	if err = os.Rename(corruptPath, store); err != nil {
		t.Fatal(err)
	}
	if got, err := loadStoredOverviewSize(path); err == nil || got != 0 {
		t.Fatalf("invalid data appeared as hit: %d %v", got, err)
	}
	if err = storeOverviewSize(path, 400); err != nil {
		t.Fatal(err)
	}
	if got, err := loadStoredOverviewSize(path); err != nil || got != 400 {
		t.Fatalf("after corrupt file repaired: %d %v", got, err)
	}
}
