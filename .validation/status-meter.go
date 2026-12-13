package main

import (
	"encoding/json"
	"os"
	"strconv"
)

var planPaintPath = os.Getenv("MOLE_PLAN_PAINT_RECEIPT")
var planPaintEnabled = planPaintPath != ""
var planPaintFrames, planPaintNs, planPaintPeakNs int64

func init() {
	if !planPaintEnabled {
		return
	}
	fixedLoad, err := strconv.ParseFloat(os.Getenv("MOLE_PLAN_PAINT_CPU"), 64)
	if err != nil {
		panic(err)
	}
	realCPU := collectCPUFunc
	collectCPUFunc = func() (CPUStatus, error) {
		cpu, err := realCPU()
		cpu.Usage = fixedLoad
		for i := range cpu.PerCore {
			cpu.PerCore[i] = fixedLoad
		}
		return cpu, err
	}
}

func planSavePaintReceipt() {
	data, err := json.Marshal(map[string]int64{
		"frames": planPaintFrames,
		"render_ns": planPaintNs,
		"render_peak_ns": planPaintPeakNs,
	})
	if err != nil {
		panic(err)
	}
	if err := os.WriteFile(planPaintPath, data, 0600); err != nil {
		panic(err)
	}
}
