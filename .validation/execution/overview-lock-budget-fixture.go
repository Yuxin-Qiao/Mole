//go:build darwin || linux

package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"sync/atomic"
	"testing"
	"time"

	"golang.org/x/sys/unix"
)

var planBudgetStats atomic.Int64
var planBudgetRenames atomic.Int64
var planBudgetWriterBegan chan struct{}

func planBudgetStatFile(file *os.File) (os.FileInfo, error) {
	planBudgetStats.Add(1)
	return file.Stat()
}

func planBudgetStatPath(path string) (os.FileInfo, error) {
	planBudgetStats.Add(1)
	return os.Stat(path)
}

func planBudgetRename(from, to string) error {
	planBudgetRenames.Add(1)
	return os.Rename(from, to)
}

func planOverviewWriteLock(fd int) error {
	if planBudgetWriterBegan != nil {
		close(planBudgetWriterBegan)
	}
	if !planLockBounded {
		return unix.Flock(fd, unix.LOCK_EX)
	}
	end := time.Now().Add(100 * time.Millisecond)
	for {
		err := unix.Flock(fd, unix.LOCK_EX|unix.LOCK_NB)
		if err == nil || !errors.Is(err, unix.EWOULDBLOCK) {
			return err
		}
		left := time.Until(end)
		if left <= 0 {
			return fmt.Errorf("overview writer wait: %w", context.DeadlineExceeded)
		}
		time.Sleep(min(left, 5*time.Millisecond))
	}
}

func TestPlanOverviewLockBudgets(t *testing.T) {
	for _, n := range []int{1, 100, 900} {
		t.Run(fmt.Sprint(n), func(t *testing.T) {
			home := t.TempDir()
			t.Setenv("HOME", home)
			t.Setenv("XDG_CACHE_HOME", filepath.Join(home, "cache"))
			resetOverviewSnapshotForTest()
			t.Cleanup(resetOverviewSnapshotForTest)
			path, err := getOverviewSizeStorePath()
			if err != nil {
				t.Fatal(err)
			}
			now := time.Now()
			items := make(map[string]overviewSizeSnapshot, n)
			key := filepath.Join(home, "item-0000")
			for i := range n {
				index := filepath.Join(home, fmt.Sprintf("item-%04d", i))
				items[index] = overviewSizeSnapshot{Size: 100, Updated: now, SchemaVersion: cacheSchemaVersion}
			}
			raw, err := json.Marshal(items)
			if err != nil {
				t.Fatal(err)
			}
			if err := os.WriteFile(path, raw, 0600); err != nil {
				t.Fatal(err)
			}
			checkRead := func(want int64) {
				t.Helper()
				got, err := loadStoredOverviewSize(key)
				if err != nil || got != want {
					t.Fatalf("read=%d wanted=%d err=%v", got, want, err)
				}
			}
			checkRead(100)
			before, err := os.Stat(path)
			if err != nil {
				t.Fatal(err)
			}
			planBudgetStats.Store(0)
			planBudgetRenames.Store(0)
			const loops = 120
			reads := make([]time.Duration, loops)
			writes := make([]time.Duration, loops)
			for i := range loops {
				start := time.Now()
				checkRead(100)
				reads[i] = time.Since(start)
			}
			for i := range loops {
				start := time.Now()
				if err := storeOverviewSize(key, 100); err != nil {
					t.Fatal(err)
				}
				writes[i] = time.Since(start)
			}
			after, err := os.Stat(path)
			if err != nil || !os.SameFile(before, after) || !after.ModTime().Equal(before.ModTime()) || planBudgetRenames.Load() != 0 {
				t.Fatalf("no-op write published a fresh inode or timestamp: %v", err)
			}
			sort.Slice(reads, func(i, j int) bool { return reads[i] < reads[j] })
			sort.Slice(writes, func(i, j int) bool { return writes[i] < writes[j] })
			t.Logf("entries=%d bounded=%t p95_hot_read=%v p95_noop_write=%v stat_calls=%d rename_calls=%d cache_bytes=%d",
				n, planLockBounded, reads[113], writes[113], planBudgetStats.Load(), planBudgetRenames.Load(), len(raw))

			lock, err := os.OpenFile(path+".lock", os.O_CREATE|os.O_RDWR, 0600)
			if err != nil {
				t.Fatal(err)
			}
			defer lock.Close()
			if err := unix.Flock(int(lock.Fd()), unix.LOCK_EX|unix.LOCK_NB); err != nil {
				t.Fatal(err)
			}
			type operation struct {
				elapsed time.Duration
				err     error
				value   int64
			}
			writer, reader := make(chan operation, 1), make(chan operation, 1)
			planBudgetWriterBegan = make(chan struct{})
			go func() {
				start := time.Now()
				err := storeOverviewSize(key, 200)
				writer <- operation{elapsed: time.Since(start), err: err}
			}()
			select {
			case <-planBudgetWriterBegan:
			case <-time.After(time.Second):
				t.Fatal("writer did not reach lock")
			}
			go func() {
				start := time.Now()
				size, err := loadStoredOverviewSize(key)
				reader <- operation{elapsed: time.Since(start), err: err, value: size}
			}()
			var r, w operation
			if planLockReordered {
				select {
				case r = <-reader:
					if r.err != nil || r.value != 100 {
						t.Fatalf("hot read during busy lock did not see previous data: %+v", r)
					}
				case <-time.After(80 * time.Millisecond):
					t.Fatal("reader waited behind a busy writer")
				}
			}
			if planLockBounded {
				select {
				case w = <-writer:
					if !errors.Is(w.err, context.DeadlineExceeded) || w.elapsed < 95*time.Millisecond {
						t.Fatalf("wrong busy writer outcome: %+v", w)
					}
				case <-time.After(220 * time.Millisecond):
					t.Fatal("writer stayed blocked beyond deadline")
				}
				checkRead(100)
			} else {
				select {
				case w = <-writer:
					t.Fatalf("baseline writer passed held lock: %+v", w)
				case r = <-reader:
					t.Fatalf("baseline reader unexpectedly bypassed local mutex: %+v", r)
				case <-time.After(165 * time.Millisecond):
				}
			}
			if err := unix.Flock(int(lock.Fd()), unix.LOCK_UN); err != nil {
				t.Fatal(err)
			}
			if !planLockBounded {
				select {
				case w = <-writer:
				case <-time.After(time.Second):
					t.Fatal("baseline writer did not resume")
				}
				if !planLockReordered {
					select {
					case r = <-reader:
					case <-time.After(time.Second):
						t.Fatal("baseline reader did not resume")
					}
					if r.err != nil || r.value != 200 {
						t.Fatalf("unexpected baseline reader result: %+v", r)
					}
				}
				if w.err != nil {
					t.Fatalf("unexpected writer error after release: %+v", w)
				}
			}
			planBudgetWriterBegan = nil
			if err := storeOverviewSize(key, 300); err != nil {
				t.Fatal(err)
			}
			checkRead(300)
			t.Logf("entries=%d bounded=%t busy_writer=%v busy_reader=%v busy_read_value=%d writer_error=%v retry=300",
				n, planLockBounded, w.elapsed, r.elapsed, r.value, w.err)
		})
	}
}
