package main

import (
	"fmt"
	"slices"
	"testing"
	"time"

	tea "charm.land/bubbletea/v2"
)

func TestPlanWideLiveFilterAndStaleResult(t *testing.T) {
	for _, n := range []int{1000, 5000, 10000} {
		t.Run(fmt.Sprint(n), func(t *testing.T) {
			m := liveUpdateFixture(n)
			m.liveSortMode = liveSortContinuous
			m.liveScanID = 1
			m.liveScanEvents = make(chan liveScanEventMsg)
			copied := slices.Clone(m.entriesAll)
			stop := false
			m.liveScanCancel = func() { stop = true }
			selected := copied[n-1]
			m.entryFilter = selected.Name
			m.applyEntryFilter()
			if m.selectedEntryPath() != selected.Path {
				t.Fatal("last item did not become the sole selectable match")
			}
			flushes := 0
			var maxTick time.Duration
			for i := range n {
				entry := copied[n-1-i]
				entry.Size = int64(n - i)
				next, _ := m.Update(liveScanEventMsg{id: 1, path: m.path, kind: liveScanChildDone, entry: entry})
				m = next.(model)
				if i%250 != 249 {
					continue
				}
				if m.selectedEntryPath() != selected.Path || !m.liveEntriesDirty {
					t.Fatal("child publication unexpectedly redrew the filtered view")
				}
				start := time.Now()
				next, _ = m.Update(tickMsg(time.Now()))
				maxTick = max(maxTick, time.Since(start))
				m = next.(model)
				flushes++
				if m.liveEntriesDirty || m.selectedEntryPath() != selected.Path || len(m.entries) != 1 {
					t.Fatal("tick did not preserve filtered selection")
				}
				if i == n/2-1 {
					next, _ = m.Update(tea.WindowSizeMsg{Width: 54, Height: 12})
					m = next.(model)
					if m.selectedEntryPath() != selected.Path {
						t.Fatal("resize lost the active selection")
					}
				}
			}
			m.entryFilter = "does-not-match"
			m.applyEntryFilter()
			if len(m.entries) != 0 || m.selectedEntryPath() != "" {
				t.Fatal("no-match filter retained a selectable row")
			}
			m.resetEntryFilter()
			if len(m.entries) != n || m.entries[0].Path != selected.Path || m.entries[0].Size != int64(n) {
				t.Fatal("clearing filter did not restore the sorted rows")
			}
			for i := 1; i < n; i++ {
				if m.entries[i-1].Size <= m.entries[i].Size {
					t.Fatalf("incorrect order at index %d", i)
				}
			}
			m.history = []historyEntry{{Path: "/fixture-parent", Entries: []dirEntry{{Name: "fixture", Path: "/fixture-parent/fixture", Size: 123}}, TotalSize: 123, State: scanComplete}}
			back, _ := m.goBack()
			m = back.(model)
			if !stop || m.path != "/fixture-parent" || m.selectedEntryPath() != "/fixture-parent/fixture" {
				t.Fatal("back did not cancel the current listing and restore the parent")
			}
			next, cmd := m.Update(liveScanEventMsg{id: 1, path: "/fixture", kind: liveScanComplete, result: scanResult{TotalSize: 999}})
			m = next.(model)
			if cmd != nil || m.totalSize != 123 || len(m.entries) != 1 {
				t.Fatal("old result incorrectly published into the parent")
			}
			t.Logf("entries=%d display_tick_flushes=%d max_tick=%v cursor_retained=true stale_result_rejected=true", n, flushes, maxTick)
		})
	}
}
