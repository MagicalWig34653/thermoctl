package ledsysfs

import (
	"os"
	"path/filepath"
	"testing"
)

func TestWriteContracts(t *testing.T) {
	var cases []contractCase
	for _, present := range []bool{true, false} {
		for _, pattern := range []Pattern{Off, SteadyOn, SlowBlink, FastBlink, TwoShortBlinks, "unknown"} {
			dir := t.TempDir()
			brightness := filepath.Join(dir, "brightness")
			name := string(pattern)
			if present {
				if err := os.WriteFile(brightness, nil, 0o644); err != nil {
					t.Fatal(err)
				}
			} else {
				name += "_without_led"
			}
			err := ApplyPattern(brightness, pattern)
			files := map[string]string{}
			entries, readErr := os.ReadDir(dir)
			if readErr != nil {
				t.Fatal(readErr)
			}
			for _, entry := range entries {
				data, readErr := os.ReadFile(filepath.Join(dir, entry.Name()))
				if readErr != nil {
					t.Fatal(readErr)
				}
				files[entry.Name()] = string(data)
			}
			cases = append(cases, contractCase{"name": name, "input": contractCase{"pattern": pattern, "led_present": present},
				"expected": contractCase{"files": files, "error": errText(err, dir)}})
		}
	}
	writeContract(t, "leds_sysfs", []string{"thermoctl-fleet/watchdog/internal/ledsysfs/ledsysfs.go"}, cases)
}
