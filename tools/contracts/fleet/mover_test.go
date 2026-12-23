package main

import (
	"encoding/json"
	"strings"
	"testing"
)

func TestWriteContracts(t *testing.T) {
	hash := strings.Repeat("0", 64)
	entry := func(path string, size int, sha string) string {
		data, err := json.Marshal(map[string]any{"path": path, "size_bytes": size, "sha256": sha})
		if err != nil {
			t.Fatal(err)
		}
		return string(data)
	}
	manifest := func(id string, entries ...string) string {
		return `{"backup_id":"` + id + `","staged_at":"2026-01-01T00:00:00Z","files":[` + strings.Join(entries, ",") + `]}`
	}
	db := entry("thermoctl.db", 1, hash)
	inputs := [][2]string{
		{"database_only", manifest("backup-1", db)},
		{"all_three_files", manifest("backup-1", db, entry("zigbee2mqtt/database.db", 0, hash), entry("zigbee2mqtt/coordinator_backup.json", 2, hash))},
		{"unknown_json_fields_ignored", `{"backup_id":"b","extra":1,"files":[` + db + `]}`},
		{"short_hash_passes_shape_check", manifest("b", entry("thermoctl.db", 1, "x"))},
		{"backup_id_empty", manifest("", db)},
		{"backup_id_missing", `{"files":[` + db + `]}`},
		{"files_empty", manifest("b")},
		{"files_missing", `{"backup_id":"b"}`},
		{"duplicate_path", manifest("b", db, db)},
		{"negative_size", manifest("b", entry("thermoctl.db", -1, hash))},
		{"hash_empty", manifest("b", entry("thermoctl.db", 1, ""))},
		{"unknown_file_name", manifest("b", entry("other.db", 1, hash))},
		{"truncated_json", `{"backup_id":"b","files":[`},
		{"wrong_type", `{"backup_id":1,"files":[]}`},
		{"empty_document", ""},
		{"json_null", "null"},
	}
	for _, path := range []string{"", ".", "..", "/thermoctl.db", "../thermoctl.db", "./thermoctl.db", "zigbee2mqtt//database.db",
		"zigbee2mqtt/", "zigbee2mqtt/../thermoctl.db", "zigbee2mqtt\\database.db", "THERMOCTL.DB"} {
		inputs = append(inputs, [2]string{"path " + path, manifest("b", entry(path, 1, hash))})
	}
	var cases []contractCase
	for _, in := range inputs {
		var parsed Manifest
		expected := contractCase{"parsed": true, "valid": false, "detail": nil}
		if err := json.Unmarshal([]byte(in[1]), &parsed); err != nil {
			expected["parsed"] = false
		} else if err := validateManifestShape(&parsed); err != nil {
			expected["detail"] = detailOf(err, "")
		} else {
			expected["valid"] = true
		}
		cases = append(cases, contractCase{"name": in[0], "input": contractCase{"manifest": in[1]}, "expected": expected})
	}
	writeContract(t, "restore_manifest", []string{"thermoctl-fleet/watchdog/cmd/thermoctl-restore-mover/manifest.go", "thermoctl-fleet/watchdog/cmd/thermoctl-restore-mover/validate.go"}, cases)
}
