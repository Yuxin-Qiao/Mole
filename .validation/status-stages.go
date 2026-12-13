package main

import (
	"errors"
	"testing"
	"time"

	tea "charm.land/bubbletea/v2"
	"github.com/shirou/gopsutil/v4/host"
)

func TestPlanStatusStagesWithSlowFullAndProcessRecovery(t *testing.T) {
	savedCPU, savedProc, savedHost := collectCPUFunc, collectProcessesFunc, collectHostInfoFunc
	t.Cleanup(func() {
		collectCPUFunc, collectProcessesFunc, collectHostInfoFunc = savedCPU, savedProc, savedHost
	})
	collectHostInfoFunc = func() *host.InfoStat { return &host.InfoStat{} }
	collectCPUFunc = func() (CPUStatus, error) { return CPUStatus{LogicalCPU: 2}, nil }
	processCalls := 0
	fault := errors.New("fixture process enumeration failed")
	collectProcessesFunc = func() (processSample, error) {
		processCalls++
		switch processCalls {
		case 1:
			time.Sleep(2 * time.Second)
		case 2:
			return processSample{}, fault
		}
		return processSample{parentsAvailable: true}, nil
	}
	collector := NewCollector(ProcessWatchOptions{})
	collector.skipTUIUnused = true
	m := model{collector: collector, catHidden: true, width: 132, height: 44}
	started := time.Now()
	if m.View().Content != "Loading..." {
		t.Fatal("expected initial loading view")
	}
	skeleton := time.Since(started)
	next, cmd := m.Update(tickMsg{})
	m = next.(model)
	fast := cmd().(collectionResult)
	if fast.mode != collectionFast || !hasCoreMetrics(fast.data) || processCalls != 0 {
		t.Fatalf("first snapshot must give usable core data without waiting for processes, mode=%v err=%v", fast.mode, fast.err)
	}
	next, nextTick := m.Update(fast)
	m = next.(model)
	first := time.Since(started)
	if !m.schedule.hasSnapshot || m.View().Content == "Loading..." || nextTick == nil {
		t.Fatal("first usable snapshot was not painted")
	}
	if _, quit := m.Update(tea.KeyPressMsg{Code: 'q', Text: "q"}); quit == nil {
		t.Fatal("usable first frame did not accept quit")
	}
	if msg := nextTick(); msg == nil {
		t.Fatal("first full collection was not scheduled")
	}
	next, cmd = m.Update(tickMsg{})
	m = next.(model)
	if _, overlap := m.Update(tickMsg{}); overlap != nil {
		t.Fatal("a concurrent tick started a second collector")
	}
	if m.View().Content == "Loading..." || m.fullCollected {
		t.Fatal("pending full collection hid already available indicators")
	}
	full := cmd().(collectionResult)
	fullElapsed := time.Since(started)
	if full.mode != collectionFull || full.err != nil || full.data.ProcessCollectedAt == nil || full.completedAt.Sub(fast.completedAt) < 2*time.Second {
		t.Fatalf("first full snapshot did not complete correctly: mode=%d err=%v", full.mode, full.err)
	}
	next, _ = m.Update(full)
	m = next.(model)
	previous := *m.metrics.ProcessCollectedAt
	m.schedule.lastProcessAttemptAt = time.Now().Add(-processWatchInterval)
	next, cmd = m.Update(tickMsg{})
	m = next.(model)
	failed := cmd().(collectionResult)
	if failed.mode != collectionProcess || !errors.Is(failed.err, fault) || failed.data.ProcessStale == nil || !*failed.data.ProcessStale || failed.data.ProcessCollectedAt == nil || !failed.data.ProcessCollectedAt.Equal(previous) {
		t.Fatalf("failed process sample did not retain the last snapshot labelled stale: mode=%d err=%v", failed.mode, failed.err)
	}
	next, _ = m.Update(failed)
	m = next.(model)
	if m.schedule.nextMode(failed.completedAt) != collectionFast {
		t.Fatal("failed process sample bypassed the scheduled retry interval")
	}
	m.schedule.lastProcessAttemptAt = time.Now().Add(-processWatchInterval)
	next, cmd = m.Update(tickMsg{})
	m = next.(model)
	recovered := cmd().(collectionResult)
	next, _ = m.Update(recovered)
	m = next.(model)
	if recovered.mode != collectionProcess || recovered.err != nil || processCalls != 3 || m.errMessage != "" || !m.fullCollected || m.metrics.ProcessStale == nil || *m.metrics.ProcessStale || m.metrics.ProcessCollectedAt == nil || !m.metrics.ProcessCollectedAt.After(previous) {
		t.Fatalf("expected one retry with fresh process data: mode=%d err=%v calls=%d", recovered.mode, recovered.err, processCalls)
	}
	t.Logf("model skeleton=%v usable=%v first_full=%v process_attempts=%d recovered_after_failure=%v", skeleton, first, fullElapsed, processCalls, recovered.completedAt.Sub(failed.completedAt))
}
