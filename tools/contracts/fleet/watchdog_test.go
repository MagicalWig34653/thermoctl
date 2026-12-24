package main

import (
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"time"
)

const epoch = int64(1_700_000_000)

type scriptedRuntime struct {
	clock             *int64
	running           bool
	digest            string
	restarts          int
	restartsFromSec   int64 // restarts apply from this elapsed second on
	statusError       string
	statusErrorOnCall int // 1-based, 0 = every call when statusError is set
	startErrors       map[string]string
	calls             int
	started           []string
}

func (r *scriptedRuntime) Status() (bool, string, int, error) {
	r.calls++
	if r.statusError != "" && (r.statusErrorOnCall == 0 || r.statusErrorOnCall == r.calls) {
		return false, "", 0, errors.New(r.statusError)
	}
	restarts := 0
	if *r.clock-epoch >= r.restartsFromSec {
		restarts = r.restarts
	}
	return r.running, r.digest, restarts, nil
}

func (r *scriptedRuntime) Start(digest string) error {
	r.started = append(r.started, digest)
	if msg := r.startErrors[digest]; msg != "" {
		return errors.New(msg)
	}
	return nil
}

func TestWriteContracts(t *testing.T) {
	stateFiles(t)
	healthFiles(t)
	reconcile(t)
	cliRuntimeContract(t)
}

func checkMode(t *testing.T, dir, state, health string) contractCase {
	t.Helper()
	var code int
	var stdout string
	stderr := capture(t, &os.Stderr, func() {
		stdout = capture(t, &os.Stdout, func() { code = runCheckMode(state, health) })
	})
	return contractCase{"exit_code": code, "stdout": stdout, "stderr": strings.ReplaceAll(stderr, dir, "<dir>")}
}

func put(t *testing.T, path, content string) {
	t.Helper()
	if err := os.WriteFile(path, []byte(content), 0o600); err != nil {
		t.Fatal(err)
	}
}

func stateFiles(t *testing.T) {
	inputs := [][2]string{
		{"complete", "desired=sha256:new\nproven=sha256:old\nsince=1700000000\nesim_previous_profile=profile-a\nesim_deadline=1700000600\n"},
		{"desired_only", "desired=sha256:new\n"},
		{"comments_blank_lines_whitespace", "# comment\n\n  desired = sha256:new  \n\tproven=sha256:old\n"},
		{"crlf_line_endings", "desired=sha256:new\r\nproven=sha256:old\r\nsince=5\r\n"},
		{"unknown_keys_ignored", "desired=sha256:new\nfuture_key=1\n"},
		{"duplicate_key_last_wins", "desired=sha256:a\ndesired=sha256:b\n"},
		{"value_contains_equals", "desired=a=b=c\n"},
		{"no_trailing_newline", "desired=sha256:new"},
		{"trailing_comment_is_part_of_value", "desired=sha256:new # note\n"},
		{"keys_are_case_sensitive", "DESIRED=sha256:new\n"},
		{"empty_file", ""},
		{"desired_missing", "proven=sha256:old\n"},
		{"desired_empty", "desired=\n"},
		{"line_without_equals", "desired=sha256:new\ngarbage\n"},
		{"since_not_a_number", "desired=d\nsince=2026-01-01T00:00:00Z\n"},
		{"since_fraction", "desired=d\nsince=1.5\n"},
		{"since_negative", "desired=d\nsince=-1\n"},
		{"since_plus_sign", "desired=d\nsince=+7\n"},
		{"since_overflow", "desired=d\nsince=9223372036854775808\n"},
		{"since_empty_is_zero", "desired=d\nsince=\n"},
		{"esim_deadline_invalid", "desired=d\nesim_deadline=soon\n"},
	}
	var cases []contractCase
	for _, in := range inputs {
		dir := t.TempDir()
		path := filepath.Join(dir, "state.env")
		put(t, path, in[1])
		cases = append(cases, contractCase{"name": in[0], "input": contractCase{"state_file": in[1]},
			"expected": contractCase{"check_mode": checkMode(t, dir, path, "")}})
	}
	dir := t.TempDir()
	cases = append(cases, contractCase{"name": "file_missing", "input": contractCase{"state_file": nil},
		"expected": contractCase{"check_mode": checkMode(t, dir, filepath.Join(dir, "state.env"), "")}})
	writeContract(t, "state_file", []string{"thermoctl-fleet/watchdog/state.go", "thermoctl-fleet/watchdog/linefile.go", "thermoctl-fleet/watchdog/main.go"}, cases)
}

func healthFiles(t *testing.T) {
	inputs := [][2]string{
		{"complete", "timestamp=1700000000\ndigest=sha256:new\nversion=0.4.0\n"},
		{"timestamp_only", "timestamp=1700000000\n"},
		{"unknown_keys_ignored", "timestamp=1\nextra=x\n"},
		{"comments_and_whitespace", "# c\n timestamp = 12 \n digest = d \n"},
		{"empty_file", ""},
		{"timestamp_missing", "digest=sha256:new\nversion=1\n"},
		{"timestamp_empty", "timestamp=\n"},
		{"timestamp_invalid", "timestamp=now\n"},
		{"truncated_line", "timestamp=1700000000\ndig"},
		{"truncated_value", "timestamp=1700000000\ndigest=sha2"},
	}
	var cases []contractCase
	run := func(name string, content any) {
		dir := t.TempDir()
		state, health := filepath.Join(dir, "state.env"), filepath.Join(dir, "health.env")
		put(t, state, "desired=sha256:new\n")
		if content != nil {
			put(t, health, content.(string))
		}
		cases = append(cases, contractCase{"name": name,
			"input":    contractCase{"state_file": "desired=sha256:new\n", "health_file": content},
			"expected": contractCase{"check_mode": checkMode(t, dir, state, health)}})
	}
	for _, in := range inputs {
		run(in[0], in[1])
	}
	run("file_missing", nil)
	writeContract(t, "health_file", []string{"thermoctl-fleet/watchdog/health.go", "thermoctl-fleet/watchdog/linefile.go", "thermoctl-fleet/watchdog/main.go"}, cases)
}

type healthWrite struct {
	at      int64
	content string
}

type scenario struct {
	name              string
	desired, proven   string
	sinceOffset       int64 // state.since relative to the start of the pass
	sinceZero         bool
	running           bool
	runningDigest     string
	restarts          int
	restartsFromSec   int64
	statusError       string
	statusErrorOnCall int
	startErrors       map[string]string
	health            []healthWrite
}

func report(offset int64, digest string) string {
	return "timestamp=" + strconv.FormatInt(epoch+offset, 10) + "\ndigest=" + digest + "\nversion=0.4.0\n"
}

func reconcile(t *testing.T) {
	const n, o = "sha256:new", "sha256:old"
	swap := func(s scenario) scenario {
		s.desired, s.proven, s.running, s.runningDigest = n, o, true, n
		return s
	}
	scenarios := []scenario{
		{name: "status_error", desired: n, proven: o, statusError: "runtime unreachable"},
		{name: "stopped_desired_equals_proven_starts", desired: n, proven: n},
		{name: "running_desired_equals_proven_nothing", desired: n, proven: n, running: true, runningDigest: n},
		{name: "running_other_digest_left_alone", desired: n, proven: o, running: true, runningDigest: "sha256:foreign"},
		{name: "running_unknown_digest_left_alone", desired: n, proven: o, running: true},
		{name: "start_failure_not_rolled_back", desired: n, proven: o, startErrors: map[string]string{n: "no such image"}},
		{name: "stopped_swap_becomes_healthy_after_30s", desired: n, proven: o, health: []healthWrite{{30, report(30, n)}}},
		swap(scenario{name: "healthy_immediately", health: []healthWrite{{0, report(0, n)}}}),
		swap(scenario{name: "health_timeout_no_file"}),
		swap(scenario{name: "health_wrong_digest_times_out", health: []healthWrite{{0, report(0, o)}}}),
		swap(scenario{name: "health_older_than_since_times_out", health: []healthWrite{{0, report(-1, n)}}}),
		swap(scenario{name: "health_incomplete_no_timestamp", health: []healthWrite{{0, "digest=sha256:new\n"}}}),
		swap(scenario{name: "health_incomplete_no_digest", health: []healthWrite{{0, "timestamp=1700000000\n"}}}),
		swap(scenario{name: "health_empty_file", health: []healthWrite{{0, ""}}}),
		swap(scenario{name: "health_broken_line", health: []healthWrite{{0, report(0, n) + "garbage\n"}}}),
		swap(scenario{name: "health_incomplete_then_complete", health: []healthWrite{{0, "timestamp="}, {60, report(60, n)}}}),
		swap(scenario{name: "health_arrives_at_deadline", health: []healthWrite{{600, report(600, n)}}}),
		swap(scenario{name: "health_arrives_after_deadline", health: []healthWrite{{605, report(605, n)}}}),
		swap(scenario{name: "three_restarts_immediately", restarts: 3}),
		swap(scenario{name: "three_restarts_beat_healthy_report", restarts: 3, health: []healthWrite{{0, report(0, n)}}}),
		swap(scenario{name: "two_restarts_healthy", restarts: 2, health: []healthWrite{{0, report(0, n)}}}),
		swap(scenario{name: "three_restarts_after_20s", restarts: 3, restartsFromSec: 20}),
		swap(scenario{name: "status_error_while_waiting", statusError: "daemon gone", statusErrorOnCall: 3}),
		swap(scenario{name: "resumed_past_deadline_rolls_back", sinceOffset: -601}),
		swap(scenario{name: "resumed_waits_only_remainder", sinceOffset: -590}),
		swap(scenario{name: "resumed_past_deadline_fresh_report_stays", sinceOffset: -3000, health: []healthWrite{{0, report(0, n)}}}),
		swap(scenario{name: "report_age_120s_is_fresh", sinceOffset: -700, health: []healthWrite{{0, report(-120, n)}}}),
		swap(scenario{name: "report_age_121s_is_stale", sinceOffset: -700, health: []healthWrite{{0, report(-121, n)}}}),
		swap(scenario{name: "report_from_future_counts", health: []healthWrite{{0, report(3600, n)}}}),
		swap(scenario{name: "since_zero_without_report", sinceZero: true}),
		{name: "empty_proven_reports_error", desired: n, running: true, runningDigest: n, sinceOffset: -601},
		{name: "rollback_start_failure", desired: n, proven: o, running: true, runningDigest: n, restarts: 3, startErrors: map[string]string{o: "tag failed"}},
	}
	var cases []contractCase
	for _, s := range scenarios {
		clock := epoch
		dir := t.TempDir()
		path := filepath.Join(dir, "health.env")
		apply := func() {
			for _, w := range s.health {
				if w.at <= clock-epoch {
					put(t, path, w.content)
				}
			}
		}
		apply()
		since := epoch + s.sinceOffset
		if s.sinceZero {
			since = 0
		}
		rt := &scriptedRuntime{clock: &clock, running: s.running, digest: s.runningDigest, restarts: s.restarts,
			restartsFromSec: s.restartsFromSec, statusError: s.statusError, statusErrorOnCall: s.statusErrorOnCall, startErrors: s.startErrors}
		sleeps := 0
		var outcome Outcome
		var err error
		stderr := capture(t, &os.Stderr, func() {
			outcome, err = Reconcile(rt, State{Desired: s.desired, Proven: s.proven, Since: since}, path,
				func() time.Time { return time.Unix(clock, 0) },
				func(d time.Duration) {
					sleeps++
					if sleeps > 1000 {
						panic("scenario never returns: " + s.name)
					}
					clock += int64(d / time.Second)
					apply()
				})
		})
		writes := []contractCase{}
		for _, w := range s.health {
			writes = append(writes, contractCase{"at_seconds": w.at, "content": w.content})
		}
		started := rt.started
		if started == nil {
			started = []string{}
		}
		name := map[Outcome]string{OutcomeOK: "ok", OutcomeRolledBack: "rolled_back"}[outcome]
		cases = append(cases, contractCase{"name": s.name,
			"input": contractCase{"now_unix": epoch, "state": contractCase{"desired": s.desired, "proven": s.proven, "since": since},
				"runtime": contractCase{"running": s.running, "digest": s.runningDigest, "restarts": s.restarts, "restarts_from_seconds": s.restartsFromSec,
					"status_error": s.statusError, "status_error_on_call": s.statusErrorOnCall, "start_errors": s.startErrors},
				"health_writes": writes},
			"expected": contractCase{"outcome": name, "error": errText(err, dir), "started": started, "sleeps": sleeps,
				"elapsed_seconds": clock - epoch, "status_calls": rt.calls, "stderr": stderr}})
	}
	writeContract(t, "reconcile", []string{"thermoctl-fleet/watchdog/watch.go"}, cases)
}

func cliRuntimeContract(t *testing.T) {
	old := execCommand
	defer func() { execCommand = old }()
	digest := "sha256:" + strings.Repeat("ab", 32)
	other := "sha256:" + strings.Repeat("cd", 32)
	rt := cliRuntime{bin: "docker", compose: "/etc/thermoctl-agent/compose.yml", repo: "registry.example/agent"}
	config := contractCase{"bin": rt.bin, "compose": rt.compose, "repo": rt.repo}
	var cases []contractCase
	var argv [][]string
	for _, in := range [][2]string{{"start_valid_digest", digest}, {"start_uppercase_refused", "sha256:" + strings.Repeat("AB", 32)},
		{"start_short_refused", "sha256:abcd"}, {"start_option_like_refused", "--privileged"}, {"start_empty_refused", ""}} {
		argv = [][]string{}
		execCommand = func(name string, args ...string) *exec.Cmd {
			argv = append(argv, append([]string{name}, args...))
			return exec.Command("true")
		}
		err := rt.Start(in[1])
		cases = append(cases, contractCase{"name": in[0], "input": contractCase{"config": config, "digest": in[1]},
			"expected": contractCase{"argv": argv, "error": errText(err, "")}})
	}
	match := "registry.example/agent@" + other
	for _, in := range []struct {
		name, inspect, repoDigests string
		fail                       bool
	}{
		{"status_running", "true 2 sha256:image\n", match, false},
		{"status_stopped", "false 1 sha256:image\n", match, false},
		{"status_too_few_fields", "true 1\n", match, false},
		{"status_inspect_fails", "", match, true},
		{"status_bad_restart_count", "true x sha256:image\n", match, false},
		{"status_foreign_repo", "true 0 sha256:image\n", "other.example/agent@" + other, false},
		{"status_repo_suffix_not_matched", "true 0 sha256:image\n", "mirror.example/registry.example/agent@" + other, false},
		{"status_second_repo_digest_matches", "true 0 sha256:image\n", "other.example/x@" + digest + " " + match, false},
		{"status_no_repo_digests", "true 0 sha256:image\n", "", false},
	} {
		argv = [][]string{}
		execCommand = func(name string, args ...string) *exec.Cmd {
			argv = append(argv, append([]string{name}, args...))
			if in.fail {
				return exec.Command("false")
			}
			out := in.inspect
			if args[0] == "image" {
				out = in.repoDigests
			}
			return exec.Command("printf", "%s", out)
		}
		running, got, restarts, err := rt.Status()
		cases = append(cases, contractCase{"name": in.name,
			"input":    contractCase{"config": config, "inspect_output": in.inspect, "repo_digests_output": in.repoDigests, "inspect_fails": in.fail},
			"expected": contractCase{"argv": argv, "running": running, "digest": got, "restarts": restarts, "error": errText(err, "")}})
	}
	writeContract(t, "container_runtime", []string{"thermoctl-fleet/watchdog/runtime.go"}, cases)
}
