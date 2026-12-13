//go:build darwin || linux

package main

import (
	"bytes"
	"context"
	"errors"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"syscall"
	"testing"
	"time"
)

var planStoreFault string
var planStoreFaultHits int

func planSnapshotFailure(phase string) error {
	if planStoreFault != phase {
		return nil
	}
	planStoreFaultHits++
	if phase == "create" || phase == "write" {
		return syscall.ENOSPC
	}
	return syscall.EIO
}

func planSnapshotCreate(dir, pattern string) (*os.File, error) {
	if err := planSnapshotFailure("create"); err != nil {
		return nil, err
	}
	return os.CreateTemp(dir, pattern)
}

func planSnapshotWrite(tmp *os.File, data []byte) (int, error) {
	if err := planSnapshotFailure("write"); err != nil {
		written, actualErr := tmp.Write(data[:len(data)/2])
		if actualErr != nil {
			return written, actualErr
		}
		return written, err
	}
	return tmp.Write(data)
}

func planSnapshotClose(tmp *os.File) error {
	if err := tmp.Close(); err != nil {
		return err
	}
	return planSnapshotFailure("close")
}

func planSnapshotRename(from, into string) error {
	if planStoreFault == "crash-before-rename" {
		os.Exit(87)
	}
	if err := planSnapshotFailure("rename"); err != nil {
		return err
	}
	return os.Rename(from, into)
}

func TestPlanOverviewPublicationFaultMatrix(t *testing.T) {
	if folder := os.Getenv("MOLE_PLAN_OVERVIEW_CRASH_HOME"); folder != "" {
		planStoreFault = "crash-before-rename"
		if err := storeOverviewSize(filepath.Join(folder, "original"), 987); err != nil {
			t.Fatal(err)
		}
		t.Fatal("did not enter the intended publication barrier")
	}
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("XDG_CACHE_HOME", filepath.Join(home, "cache"))
	resetOverviewSnapshotForTest()
	t.Cleanup(resetOverviewSnapshotForTest)
	app := filepath.Join(home, "original")
	sibling := filepath.Join(home, "sibling")
	if err := storeOverviewSize(app, 100); err != nil {
		t.Fatal(err)
	}
	if err := storeOverviewSize(sibling, 500); err != nil {
		t.Fatal(err)
	}
	cache, err := getOverviewSizeStorePath()
	if err != nil {
		t.Fatal(err)
	}
	read := func() []byte {
		raw, err := os.ReadFile(cache)
		if err != nil {
			t.Fatal(err)
		}
		return raw
	}
	checkValue := func(key string, expected int64) {
		t.Helper()
		got, err := loadStoredOverviewSize(key)
		if err != nil || got != expected {
			t.Fatalf("snapshot value %d, wanted %d, err=%v", got, expected, err)
		}
	}
	checkTemps := func(expected int) {
		t.Helper()
		temps, err := filepath.Glob(cache + ".*.tmp")
		if err != nil || len(temps) != expected {
			t.Fatalf("temp file count %d, wanted %d, err=%v", len(temps), expected, err)
		}
	}
	var prev int64 = 100
	for i, phase := range []string{"create", "write", "close", "rename"} {
		before := read()
		planStoreFault, planStoreFaultHits = phase, 0
		err := storeOverviewSize(app, 300)
		planStoreFault = ""
		if planStoreFaultHits != 1 || err == nil || !(errors.Is(err, syscall.ENOSPC) || errors.Is(err, syscall.EIO)) {
			t.Fatalf("phase %s did not inject the expected failure: hits=%d err=%v", phase, planStoreFaultHits, err)
		}
		checkTemps(0)
		if !bytes.Equal(before, read()) {
			t.Fatalf("phase %s changed the durable snapshot", phase)
		}
		checkValue(app, prev)
		checkValue(sibling, 500)
		prev = 700 + int64(i)
		if err := storeOverviewSize(app, prev); err != nil {
			t.Fatalf("phase %s failed recovery: %v", phase, err)
		}
		checkValue(app, prev)
		t.Logf("phase=%s retained previous data, cleaned temp, released lock and recovered=%d", phase, prev)
	}

	before := read()
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	child := exec.CommandContext(ctx, os.Args[0], "-test.run=^TestPlanOverviewPublicationFaultMatrix$")
	child.Env = append(os.Environ(), "MOLE_PLAN_OVERVIEW_CRASH_HOME="+home)
	child.Stdin, child.Stdout, child.Stderr = nil, io.Discard, os.Stderr
	err = child.Run()
	var state *exec.ExitError
	if !errors.As(err, &state) || state.ExitCode() != 87 {
		t.Fatalf("unexpected process result at pre-rename barrier: %v", err)
	}
	checkTemps(1)
	if !bytes.Equal(before, read()) {
		t.Fatal("terminated writer altered the authoritative store")
	}
	resetOverviewSnapshotForTest()
	checkValue(app, prev)
	checkValue(sibling, 500)
	if err := storeOverviewSize(app, 800); err != nil {
		t.Fatal(err)
	}
	checkValue(app, 800)
	checkValue(sibling, 500)
	t.Log("phase=crash-before-rename exit=87 temp-ignored old-snapshot-readable lock-released new-publication=800")
}
