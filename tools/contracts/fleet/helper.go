package PACKAGE

// Shared writer for the contract generators. fleet.sh copies this file next to
// each generator inside a temporary clone and rewrites the package name.

import (
	"bytes"
	"encoding/json"
	"io"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

type contractCase map[string]any

func writeContract(t *testing.T, name string, sources []string, cases []contractCase) {
	t.Helper()
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	enc.SetIndent("", "  ")
	doc := map[string]any{"contract": "watchdog/" + name, "source": sources, "cases": cases}
	if err := enc.Encode(doc); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(os.Getenv("CONTRACTS_OUT"), name+".json"), buf.Bytes(), 0o644); err != nil {
		t.Fatal(err)
	}
}

// capture runs fn with *stream redirected and returns what was written.
func capture(t *testing.T, stream **os.File, fn func()) string {
	t.Helper()
	r, w, err := os.Pipe()
	if err != nil {
		t.Fatal(err)
	}
	old := *stream
	*stream = w
	done := make(chan string, 1)
	go func() {
		data, _ := io.ReadAll(r)
		done <- string(data)
	}()
	defer func() { *stream = old }()
	fn()
	w.Close()
	return <-done
}

// errText returns nil for no error, with the temporary directory masked.
func errText(err error, dir string) any {
	if err == nil {
		return nil
	}
	if dir == "" {
		return err.Error()
	}
	return strings.ReplaceAll(err.Error(), dir, "<dir>")
}
