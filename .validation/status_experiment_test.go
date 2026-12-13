package main

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"testing"
)

type planRenderInputs struct {
	Metrics                     MetricsSnapshot
	Error                       string
	Width, Height, Frame, Cores int
	Hidden, Full, Ready         bool
}

type planStatusFrameCache struct {
	valid bool
	key   [32]byte
	text  string
}

func (cache *planStatusFrameCache) render(m model) string {
	raw, err := json.Marshal(planRenderInputs{
		Metrics: m.metrics, Error: m.errMessage, Width: m.width, Height: m.height,
		Frame: m.animFrame, Cores: m.cpuCores, Hidden: m.catHidden,
		Full: m.fullCollected, Ready: m.schedule.hasSnapshot,
	})
	if err != nil {
		panic(err)
	}
	key := sha256.Sum256(raw)
	if !cache.valid || cache.key != key {
		cache.text = m.View().Content
		cache.key, cache.valid = key, true
	}
	return cache.text
}

func planStatusExperimentModel() model {
	return model{width: 80, height: 24, cpuCores: 8,
		schedule: collectionSchedule{hasSnapshot: true}, fullCollected: true,
		metrics: MetricsSnapshot{
			CPU:     CPUStatus{LogicalCPU: 8, Usage: 5, PerCore: []float64{1, 2, 3, 4, 5, 6, 7, 8}},
			Memory:  MemoryStatus{Total: 8 << 30, Used: 4 << 30, Available: 4 << 30},
			Network: []NetworkStatus{{Name: "fixture0", RxRateMBs: 1}},
		},
	}
}

func TestPlanStatusExperimentRenderEquivalence(t *testing.T) {
	m := planStatusExperimentModel()
	var cache planStatusFrameCache
	for i := range 120 {
		switch i % 6 {
		case 1:
			m.width, m.height = 132, 44
		case 2:
			m.metrics.CPU.Usage = float64(i)
			m.metrics.CPU.PerCore[0] = float64(i)
		case 3:
			m.animFrame++
		case 4:
			m.errMessage = fmt.Sprintf("fixture-%d", i)
			m.metrics.Network[0].RxRateMBs = float64(i)
		case 5:
			m.errMessage, m.width, m.height = "", 80, 24
		}
		if got, want := cache.render(m), m.View().Content; got != want {
			t.Fatalf("frame %d changed output", i)
		}
	}
}

func BenchmarkPlanStatusRenderReuse(b *testing.B) {
	for _, shape := range []string{"fixed", "changing"} {
		for _, cached := range []bool{false, true} {
			b.Run(fmt.Sprintf("%s/cached=%t", shape, cached), func(b *testing.B) {
				m := planStatusExperimentModel()
				var cache planStatusFrameCache
				b.ReportAllocs()
				for b.Loop() {
					if shape == "changing" {
						m.metrics.CPU.Usage++
						m.animFrame = (m.animFrame + 1) % 12
					}
					if cached {
						_ = cache.render(m)
					} else {
						_ = m.View()
					}
				}
			})
		}
	}
}
