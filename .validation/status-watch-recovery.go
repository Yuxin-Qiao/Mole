package main

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"os"
	"os/exec"
	"strings"
	"testing"
	"time"

	"github.com/shirou/gopsutil/v4/disk"
	"github.com/shirou/gopsutil/v4/host"
)

func TestPlanWatchRecoveryChild(t *testing.T) {
	if os.Getenv("MOLE_PLAN_WATCH_RECOVERY_CHILD") != "1" {
		return
	}
	failure := errors.New("fixture all core groups failed during full collection")
	collectHostInfoFunc = func() *host.InfoStat { return &host.InfoStat{} }
	collectCPUFunc = func() (CPUStatus, error) { return CPUStatus{}, failure }
	collectMemoryFunc = func() (MemoryStatus, error) { return MemoryStatus{}, failure }
	diskPartitionsFunc = func(bool) ([]disk.PartitionStat, error) { return nil, failure }
	processAttempts := 0
	collectProcessesFunc = func() (processSample, error) {
		processAttempts++
		if processAttempts == 1 {
			return processSample{}, failure
		}
		return processSample{parentsAvailable: true}, nil
	}
	runCmd = func(context.Context, string, ...string) (string, error) { return "", failure }
	commandExists = func(string) bool { return false }
	runWatchStdout(30 * time.Millisecond)
	os.Exit(0)
}

func TestPlanWatchStreamsFullFailureAndRecovery(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 8*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, os.Args[0], "-test.run=^TestPlanWatchRecoveryChild$")
	cmd.Env = append(os.Environ(), "MOLE_PLAN_WATCH_RECOVERY_CHILD=1", "HOME="+t.TempDir(), "MOLE_TEST_NO_AUTH=1")
	var diagnostics bytes.Buffer
	cmd.Stderr = &diagnostics
	pipe, err := cmd.StdoutPipe()
	if err != nil {
		t.Fatal(err)
	}
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	defer func() {
		_ = pipe.Close()
		if cmd.ProcessState == nil {
			_ = cmd.Process.Kill()
			_ = cmd.Wait()
		}
	}()
	scanner := bufio.NewScanner(pipe)
	scanner.Buffer(make([]byte, 1024), 1<<20)
	var previous time.Time
	seenFullFailure, seenRecovered := false, false
	count := 0
	for scanner.Scan() {
		count++
		var frame MetricsSnapshot
		if err := json.Unmarshal(scanner.Bytes(), &frame); err != nil {
			t.Fatalf("invalid NDJSON on frame %d: %v", count, err)
		}
		if frame.CollectedAt.IsZero() || !frame.CollectedAt.After(previous) {
			t.Fatalf("invalid frame timestamp on frame %d", count)
		}
		previous = frame.CollectedAt
		switch count {
		case 1:
			if !hasCoreMetrics(frame) || frame.ProcessCollectedAt != nil {
				t.Fatal("first frame lacked fast core data or falsely advertised a process sample")
			}
		case 2:
			if hasCoreMetrics(frame) || frame.ProcessCollectedAt != nil {
				t.Fatal("all-core failure frame falsely advertised a usable sample")
			}
			seenFullFailure = true
		}
		if frame.ProcessCollectedAt != nil {
			if !seenFullFailure || !hasCoreMetrics(frame) || frame.ZombieCount == nil || *frame.ZombieCount != 0 || frame.ProcessStale == nil || *frame.ProcessStale {
				t.Fatal("recovered sample did not distinguish legitimate zero from no data")
			}
			seenRecovered = true
			break
		}
	}
	closedAt := time.Now()
	_ = pipe.Close()
	waitErr := cmd.Wait()
	if !seenRecovered || scanner.Err() != nil || ctx.Err() != nil {
		t.Fatalf("stream did not recover: frames=%d read=%v wait=%v deadline=%v", count, scanner.Err(), waitErr, ctx.Err())
	}
	if waitErr != nil && !strings.Contains(waitErr.Error(), "broken pipe") {
		t.Fatalf("closing the consumer left an unexpected exit: %v", waitErr)
	}
	if !strings.Contains(diagnostics.String(), "fixture all core groups failed during full collection") {
		t.Fatalf("expected diagnostic on stderr: %q", &diagnostics)
	}
	t.Logf("decoded=%d all_core_failed=%t processes_recovered=%t elapsed_after_reader_closed=%v exit=%v diagnostics_lines=%d", count, seenFullFailure, seenRecovered, time.Since(closedAt), waitErr, len(strings.Split(strings.TrimSpace(diagnostics.String()), "\n")))
}
