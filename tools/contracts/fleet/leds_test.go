package main

import (
	"os"
	"path/filepath"
	"strconv"
	"testing"
	"time"
)

const ledNow = int64(1_700_000_000)

type variant[T any] struct {
	name  string
	value *T
}

func TestWriteContracts(t *testing.T) {
	ledDecisions(t)
	ledInputFiles(t)
}

func ledDecisions(t *testing.T) {
	agent := func(age int64, cloud, fault, control string) *AgentStatus {
		return &AgentStatus{Timestamp: ledNow - age, CloudContact: cloud, Fault: fault, Control: control}
	}
	health := func(age int64, digest string) *HealthReport {
		return &HealthReport{Timestamp: ledNow - age, Digest: digest}
	}
	stale := int64(defaultStaleAfter / time.Second)
	inputs := func(r *RegistrationStatus, s *WatchdogState, h *HealthReport, a *AgentStatus) (contractCase, Inputs) {
		doc := contractCase{"now_unix": ledNow, "stale_after_seconds": stale, "registration": nil, "state": nil, "health": nil, "agent_status": nil}
		if r != nil {
			doc["registration"] = contractCase{"status": r.Status}
		}
		if s != nil {
			doc["state"] = contractCase{"desired": s.Desired, "since": s.Since}
		}
		if h != nil {
			doc["health"] = contractCase{"timestamp": h.Timestamp, "digest": h.Digest}
		}
		if a != nil {
			doc["agent_status"] = contractCase{"timestamp": a.Timestamp, "cloud_contact": a.CloudContact, "fault": a.Fault, "control": a.Control}
		}
		return doc, Inputs{Now: time.Unix(ledNow, 0), StaleAfter: defaultStaleAfter, State: s, Health: h, Registration: r, AgentStatus: a}
	}
	registrations := []variant[RegistrationStatus]{{"unregistered", nil}, {"waiting", &RegistrationStatus{"waiting_for_assignment"}}, {"assigned", &RegistrationStatus{"assigned"}}}
	states := []variant[WatchdogState]{{"no_state", nil}, {"state", &WatchdogState{Desired: "sha256:new", Since: ledNow - 1000}}}
	healths := []variant[HealthReport]{
		{"no_health", nil}, {"health_ok", health(10, "sha256:new")}, {"health_wrong_digest", health(10, "sha256:old")},
		{"health_at_stale_limit", health(stale, "sha256:new")}, {"health_stale", health(stale+1, "sha256:new")},
		{"health_future", health(-1, "sha256:new")}, {"health_before_since", health(1001, "sha256:new")},
	}
	agents := []variant[AgentStatus]{
		{"no_agent", nil}, {"agent_ok", agent(10, "ok", "none", "ok")}, {"agent_cloud_lost", agent(10, "lost", "none", "ok")},
		{"agent_stale", agent(stale+1, "ok", "none", "ok")}, {"agent_future", agent(-1, "ok", "none", "ok")},
	}
	var cases []contractCase
	for _, r := range registrations {
		for _, s := range states {
			for _, h := range healths {
				for _, a := range agents {
					doc, in := inputs(r.value, s.value, h.value, a.value)
					cases = append(cases, contractCase{"name": "device/" + r.name + "/" + s.name + "/" + h.name + "/" + a.name,
						"input": doc, "expected": contractCase{"device": DecideDevice(in)}})
				}
			}
		}
	}
	system := func(name string, a *AgentStatus) {
		doc, in := inputs(nil, nil, nil, a)
		cases = append(cases, contractCase{"name": "system/" + name, "input": doc, "expected": contractCase{"system": DecideSystem(in)}})
	}
	system("no_agent", nil)
	for _, age := range []int64{-1, 0, stale, stale + 1} {
		for _, fault := range []string{"none", "open", "unexpected"} {
			for _, control := range []string{"ok", "stalled", "unexpected"} {
				system("age_"+strconv.FormatInt(age, 10)+"/fault_"+fault+"/control_"+control, agent(age, "ok", fault, control))
			}
		}
	}
	writeContract(t, "leds_decide", []string{"thermoctl-fleet/watchdog/cmd/thermoctl-leds/decide.go", "thermoctl-fleet/watchdog/cmd/thermoctl-leds/main.go"}, cases)
}

func ledInputFiles(t *testing.T) {
	load := map[string]func(string) (any, error){
		"state": func(p string) (any, error) {
			v, err := loadWatchdogState(p)
			if v == nil {
				return nil, err
			}
			return contractCase{"desired": v.Desired, "since": v.Since}, err
		},
		"health": func(p string) (any, error) {
			v, err := loadHealthReport(p)
			if v == nil {
				return nil, err
			}
			return contractCase{"timestamp": v.Timestamp, "digest": v.Digest}, err
		},
		"registration": func(p string) (any, error) {
			v, err := loadRegistrationStatus(p)
			if v == nil {
				return nil, err
			}
			return contractCase{"status": v.Status}, err
		},
		"agent_status": func(p string) (any, error) {
			v, err := loadAgentStatus(p)
			if v == nil {
				return nil, err
			}
			return contractCase{"timestamp": v.Timestamp, "cloud_contact": v.CloudContact, "fault": v.Fault, "control": v.Control}, err
		},
	}
	var cases []contractCase
	for _, in := range []struct {
		name, kind string
		content    any
	}{
		{"state_complete", "state", "desired=sha256:new\nsince=5\n"},
		{"state_without_desired", "state", "since=5\n"},
		{"state_without_since_is_error", "state", "desired=d\n"},
		{"state_missing_file", "state", nil},
		{"health_complete", "health", "timestamp=5\ndigest=d\nversion=1\n"},
		{"health_without_timestamp", "health", "digest=d\n"},
		{"health_broken_line", "health", "timestamp=5\nbroken\n"},
		{"registration_waiting", "registration", "status=waiting_for_assignment\nverification_code=000000\n"},
		{"registration_empty", "registration", ""},
		{"registration_missing_file", "registration", nil},
		{"agent_complete", "agent_status", "timestamp=5\ncloud_contact=lost\nfault=open\ncontrol=stalled\n"},
		{"agent_timestamp_only", "agent_status", "timestamp=5\n"},
		{"agent_bad_timestamp", "agent_status", "timestamp=x\n"},
		{"agent_empty", "agent_status", ""},
	} {
		dir := t.TempDir()
		path := filepath.Join(dir, "input.env")
		if in.content != nil {
			if err := os.WriteFile(path, []byte(in.content.(string)), 0o600); err != nil {
				t.Fatal(err)
			}
		}
		value, err := load[in.kind](path)
		cases = append(cases, contractCase{"name": in.name, "input": contractCase{"kind": in.kind, "content": in.content},
			"expected": contractCase{"value": value, "error": errText(err, dir)}})
	}
	writeContract(t, "leds_input_files", []string{"thermoctl-fleet/watchdog/cmd/thermoctl-leds/inputs.go"}, cases)
}
