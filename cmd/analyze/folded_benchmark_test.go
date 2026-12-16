package main

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
	"testing"
)

// BenchmarkFoldedDirectory compares the du probe with the full production
// measurement on the same warm tree. Their difference also includes setup
// and scheduling, so it is not a direct timer for the count walk.
func BenchmarkFoldedDirectory(b *testing.B) {
	if _, err := os.Stat(duBinary); err != nil {
		b.Skipf("du unavailable: %v", err)
	}
	for _, packages := range []int{100, 1000} {
		b.Run(fmt.Sprintf("packages=%d", packages), func(b *testing.B) {
			root := b.TempDir()
			path := filepath.Join(root, "node_modules")
			const perPackage = 10
			for i := range packages {
				dir := filepath.Join(path, fmt.Sprintf("pkg-%04d", i), "dist")
				for j := range perPackage {
					writeFileWithSize(b, filepath.Join(dir, fmt.Sprintf("chunk-%d.js", j)), 64)
				}
			}

			beginScanMounts(root)
			ctx := context.Background()
			limiter := newScanLimiter(1)
			wantFiles := int64(packages * perPackage)
			wantSize, err := getDirectorySizeFromDu(ctx, path)
			if err != nil {
				b.Fatal(err)
			}
			b.Run("du", func(b *testing.B) {
				b.ReportAllocs()
				for b.Loop() {
					size, err := getDirectorySizeFromDu(ctx, path)
					if err != nil || size != wantSize {
						b.Fatalf("du = %d, %v, want %d bytes", size, err, wantSize)
					}
				}
			})
			b.Run("full", func(b *testing.B) {
				b.ReportAllocs()
				for b.Loop() {
					got := measureFoldedDirectory(ctx, path, limiter)
					if got.State != scanComplete || got.TotalFiles != wantFiles || got.TotalSize != wantSize {
						b.Fatalf("state=%v files=%d bytes=%d, want complete with %d files and %d bytes",
							got.State, got.TotalFiles, got.TotalSize, wantFiles, wantSize)
					}
				}
			})
		})
	}
}
