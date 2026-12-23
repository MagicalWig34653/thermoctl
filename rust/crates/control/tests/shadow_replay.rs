//! The replay program says what `step` says, and survives broken input.

use std::io::Write;
use std::process::{Command, Output, Stdio};

use serde_json::{Value, json};
use thermoctl_control::config::Configuration;
use thermoctl_control::state::State;
use thermoctl_control::{Event, step};

/// The first events of a run of `tools/contracts/random_cases.py`.
const EVENTS: &str = include_str!("recorded/events.jsonl");
const PROGRAM: &str = env!("CARGO_BIN_EXE_shadow-replay");

fn replay(input: &[u8]) -> Output {
    let mut child = Command::new(PROGRAM)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    child.stdin.take().unwrap().write_all(input).unwrap();
    child.wait_with_output().unwrap()
}

fn lines(output: &Output) -> Vec<Value> {
    let text = std::str::from_utf8(&output.stdout).unwrap();
    text.lines()
        .map(|line| serde_json::from_str(line).unwrap())
        .collect()
}

fn expected() -> Vec<Value> {
    let events: Vec<Value> = EVENTS
        .lines()
        .map(|line| serde_json::from_str(line).unwrap())
        .collect();
    let configuration: Configuration =
        serde_json::from_value(events[0]["configuration"].clone()).unwrap();
    let mut state = State::default();
    let mut expected = Vec::new();
    for (index, event) in events.iter().enumerate().skip(1) {
        assert_ne!(event["type"], "configuration", "the sample has only one");
        if event["type"] == "restart" {
            continue; // must not make a difference
        }
        let at = serde_json::from_value(event["at"].clone()).unwrap();
        let parsed: Event = serde_json::from_value(event.clone()).unwrap();
        let (next, result) = step(&configuration, state, &parsed, at);
        state = next;
        let mut record = match result {
            Ok(outcome) if outcome.is_empty() => continue,
            Ok(outcome) => json!(outcome),
            Err(rejected) => json!({"rejected": rejected}),
        };
        record["line"] = json!(index + 1);
        record["at"] = json!(at);
        record["type"] = event["type"].clone();
        expected.push(record);
    }
    expected
}

#[test]
fn decisions_are_written_as_json_lines() {
    let expected = expected();
    let decisions = |record: &Value| record["decisions"].as_array().map_or(0, Vec::len);
    assert!(expected.iter().map(decisions).sum::<usize>() >= 5);
    assert!(EVENTS.contains(r#""type":"restart""#));

    let output = replay(EVENTS.as_bytes());
    assert!(output.status.success());
    assert!(output.stderr.is_empty());
    assert_eq!(lines(&output), expected);

    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/tests/recorded/events.jsonl");
    let from_file = Command::new(PROGRAM).arg(path).output().unwrap();
    assert!(from_file.status.success());
    assert_eq!(from_file.stdout, output.stdout);
}

#[test]
fn unreadable_lines_are_reported_and_skipped() {
    let (configuration, events) = EVENTS.split_once('\n').unwrap();
    let mut input = br#"{"at":"2026-01-01T00:00:00Z","type":"cycle"}"#.to_vec();
    input.push(b'\n');
    input.extend(configuration.as_bytes());
    input.extend(b"\n\xff\n{\"at\":\"2026-01-01T00:00:00Z\",\"type\":\"unheard\"}\n\n");
    input.extend(
        b"{\"at\":\"2026-01-01T00:00:00Z\",\"type\":\"configuration\",\"configuration\":{}}\n",
    );
    input.extend("[".repeat(100_000).as_bytes());
    input.push(b'\n');
    input.extend(events.as_bytes());

    let output = replay(&input);
    assert_eq!(output.status.code(), Some(1));
    let errors = String::from_utf8(output.stderr.clone()).unwrap();
    let reported: Vec<&str> = errors
        .lines()
        .map(|line| line.split_once(':').unwrap().0)
        .collect();
    assert_eq!(reported, ["line 1", "line 3", "line 4", "line 6", "line 7"]);

    // The rest is decided as if they were not there.
    let moved: Vec<Value> = expected()
        .into_iter()
        .map(|mut record| {
            record["line"] = json!(record["line"].as_u64().unwrap() + 6);
            record
        })
        .collect();
    assert_eq!(lines(&output), moved);
}

#[test]
fn a_missing_file_is_an_error() {
    let output = Command::new(PROGRAM).arg("/nonexistent").output().unwrap();
    assert_eq!(output.status.code(), Some(1));
    assert!(output.stdout.is_empty() && !output.stderr.is_empty());
}
