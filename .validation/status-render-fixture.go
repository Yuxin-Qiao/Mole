package main

import (
	"fmt"
	"testing"
)

func BenchmarkPlanStatusRender(b *testing.B) {
	for _, width := range []int{40, 80, 120} {
		for _, usage := range []float64{5, 90} {
			b.Run(fmt.Sprintf("width%d/cpu%.0f", width, usage), func(b *testing.B) {
				cpu := CPUStatus{Usage: usage, LogicalCPU: 8}
				for range 8 {
					cpu.PerCore = append(cpu.PerCore, usage)
				}
				m := model{width: width, height: 24, schedule: collectionSchedule{hasSnapshot: true}, fullCollected: true, metrics: MetricsSnapshot{
					CPU: cpu, Memory: MemoryStatus{Total: 8 << 30, Used: 4 << 30, Available: 4 << 30},
					Network: []NetworkStatus{{Name: "en0", RxRateMBs: 1}},
				}}
				first := m.View().Content
				if first == "" {
					b.Fatal("empty view")
				}
				b.ReportAllocs()
				b.ReportMetric(float64(len(first)), "frame-bytes")
				for b.Loop() {
					if next := m.View().Content; next != first {
						b.Fatal("static input rendered a different frame")
					}
				}
			})
		}
	}
}
