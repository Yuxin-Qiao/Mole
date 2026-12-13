package main

import (
	"fmt"
	"slices"
	"sort"
	"testing"
	"time"
)

func scaleSample(count int) ([]ProcessInfo, int) {
	processes := make([]ProcessInfo, 0, count)
	zombies := 0
	for i := 0; i < count; i++ {
		p := ProcessInfo{PID: count - i, PPID: 1, Name: "shared", Command: "worker", CPU: float64(i % 10), Memory: float64(i % 5), State: "S"}
		if i%17 == 0 && i < count-1 {
			p.State = "Z"
			zombies++
		}
		processes = append(processes, p)
	}
	return processes, zombies
}

func TestPlanProcessScale(t *testing.T) {
	for _, count := range []int{100, 1000, 5000} {
		t.Run(fmt.Sprint(count), func(t *testing.T) {
			original, wantZ := scaleSample(count)
			want := slices.Clone(original)
			sort.Slice(want, func(i, j int) bool {
				if want[i].CPU != want[j].CPU {
					return want[i].CPU > want[j].CPU
				}
				if want[i].Memory != want[j].Memory {
					return want[i].Memory > want[j].Memory
				}
				return want[i].PID < want[j].PID
			})
			got := topProcesses(original, 11)
			if !slices.Equal(got, want[:11]) {
				t.Fatal("wrong ranking")
			}
			z, parents, complete := summarizeZombies(original, 11, true)
			if z != wantZ || !complete || len(parents) != 1 || parents[0].PID != 1 || parents[0].Count != wantZ {
				t.Fatalf("wrong zombie summary: %d, %v, %t", z, parents, complete)
			}
			now := time.Unix(10, 0)
			watcher := NewProcessWatcher(ProcessWatchOptions{Enabled: true, CPUThreshold: 8, Window: time.Second})
			if got := watcher.Update(now, original); len(got) != 0 {
				t.Fatal("early alert")
			}
			if got := watcher.Update(now.Add(time.Second), original); len(got) != count/5 {
				t.Fatalf("alert count %d", len(got))
			}
			for i := range original {
				original[i].Command = "same-PID-new-command"
			}
			if got := watcher.Update(now.Add(2*time.Second), original); len(got) != 0 {
				t.Fatal("PID reuse carried alert")
			}
		})
	}
}

func BenchmarkPlanProcessScale(b *testing.B) {
	for _, count := range []int{100, 1000, 5000} {
		p, _ := scaleSample(count)
		b.Run(fmt.Sprintf("top/%d", count), func(b *testing.B) {
			b.ReportAllocs()
			for b.Loop() {
				topProcesses(p, 11)
			}
		})
		b.Run(fmt.Sprintf("zombies/%d", count), func(b *testing.B) {
			b.ReportAllocs()
			for b.Loop() {
				summarizeZombies(p, 11, true)
			}
		})
	}
}
