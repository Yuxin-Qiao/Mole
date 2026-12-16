package main

import (
	"errors"
	"path/filepath"
	"testing"
)

func TestVerificationRetry(t *testing.T) {
	m := newModel(t.TempDir(), false)
	m.scanCmd(m.path)
	stale := liveScanStartMsg{id: m.liveScanID, path: m.path, entries: []dirEntry{{Name: "stale", Path: filepath.Join(m.path, "stale")}}}
	m.scanCmd(m.path)
	n, _ := m.Update(liveScanStartMsg{id: m.liveScanID, path: m.path, err: errors.New("fixture")})
	m = n.(model)
	retry := m.scanCmd(m.path)
	id := m.liveScanID
	n, _ = m.Update(stale)
	m = n.(model)
	if len(m.entries) != 0 || m.liveScanID != id {
		t.Fatal("late listing replaced retry")
	}
	n, wait := m.Update(retry())
	if wait == nil {
		t.Fatal("retry ignored")
	}
	n, _ = n.Update(wait())
	m = n.(model)
	if m.scanning || m.liveScanID != 0 || len(m.entries) != 0 {
		t.Fatal("retry did not finish")
	}
}
