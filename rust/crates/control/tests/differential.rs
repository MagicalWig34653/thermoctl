//! Thousands of random cases against the real Python code, on demand:
//!
//! ```text
//! python tools/contracts/random_cases.py /tmp/cases
//! CONTROL_CASES=/tmp/cases cargo test --release -p thermoctl-control --test differential -- --ignored
//! ```

mod common;

use std::collections::BTreeMap;
use std::path::PathBuf;
use std::{env, fs, thread};

use common::{compare, parse, row};
use jiff::civil::Date;
use jiff::tz::TimeZoneDatabase;
use serde::Deserialize;
use serde_json::{Value, json};
use thermoctl_contracts::{Contract, load};
use thermoctl_control::config::{Configuration, SchedulePoint};
use thermoctl_control::decision::{Situation, decide};
use thermoctl_control::emergency::cycle::{CycleInput, advance};
use thermoctl_control::feedforward::smoothed_outdoor;
use thermoctl_control::pi::{ModulatorState, PiCycleInput, PiState, pi_cycle};
use thermoctl_control::reading::{self, readings};
use thermoctl_control::schedule::{current_point, local_day_start, schedule_clock};
use thermoctl_control::state::State;
use thermoctl_control::window_drop::{
    temperature_drop_k, temperature_dropped_since, temperature_recovered, window_open_suspected,
};
use thermoctl_control::{Event, step};
use thermoctl_types::{Decimal, Timestamp};

#[derive(Deserialize)]
struct Case {
    kind: String,
    input: Value,
    expected: Value,
}

fn pi(input: &Value) -> Value {
    let mut state = PiState {
        integral: Decimal::ZERO,
        last_evaluated_at: None,
        setpoint_context_key: None,
        modulator: ModulatorState::NEUTRAL,
        awaiting_boundary_until: None,
        last_reset_reason: None,
    };
    let outputs: Vec<_> = parse::<Vec<PiCycleInput>>(input)
        .iter()
        .map(|cycle| {
            let output = pi_cycle(&state, cycle).unwrap();
            state = output.state.clone();
            output
        })
        .collect();
    json!(outputs)
}

fn emergency(input: &Value) -> Value {
    let mut state = None;
    let outputs: Vec<_> = parse::<Vec<CycleInput>>(input)
        .iter()
        .map(|cycle| {
            let output = advance(state.as_ref(), cycle);
            state = Some(output.state.clone());
            output
        })
        .collect();
    json!(outputs)
}

fn schedule(input: &Value) -> Value {
    #[derive(Deserialize)]
    struct Input {
        timezone: String,
        now: Timestamp,
        day: Date,
        points: Vec<SchedulePoint>,
    }
    let input: Input = parse(input);
    let zone = TimeZoneDatabase::bundled().get(&input.timezone).unwrap();
    let clock = schedule_clock(input.now, &zone);
    let point = current_point(&input.points, clock);
    let seconds = clock.strftime("%Y-%m-%dT%H:%M:%S").to_string();
    let clock = match clock.subsec_nanosecond() / 1000 {
        0 => seconds,
        micros => format!("{seconds}.{micros:06}"),
    };
    json!({
        "clock": clock,
        "point": point.map(|point| (point.weekday, point.minute_of_day)),
        "day_start": local_day_start(input.day, &zone),
    })
}

fn window(input: &Value) -> Value {
    #[derive(Deserialize)]
    struct Input {
        samples: Vec<(Timestamp, Decimal)>,
        now: Timestamp,
        window_minutes: i64,
        opened_at: Timestamp,
        closed_at: Timestamp,
        drop_threshold_k: Decimal,
        max_plausible_drop_k: Decimal,
    }
    let case: Input = parse(input);
    let (samples, now, window) = (&case.samples, case.now, case.window_minutes);
    let (threshold, cap) = (case.drop_threshold_k, case.max_plausible_drop_k);
    json!({
        "drop_k": temperature_drop_k(samples, now, window, cap),
        "suspected": window_open_suspected(samples, now, window, threshold, cap),
        "recovered": temperature_recovered(samples, case.opened_at, now, window, threshold),
        "dropped_since_opened": temperature_dropped_since(samples, case.closed_at, now, threshold),
    })
}

fn outdoor(input: &Value) -> Value {
    let samples: Vec<(Timestamp, Option<Decimal>)> = parse(&input["samples"]);
    let hours = input["hours"].as_i64().unwrap();
    json!(smoothed_outdoor(&samples, parse(&input["now"]), hours).unwrap())
}

/// Texts a contact cannot report have no place in the core; they only count as unknown.
fn payload(input: &Value) -> Value {
    let message = readings(
        input["payload"].as_str().unwrap(),
        parse(&input["received_at"]),
    );
    let rows: Vec<_> = message
        .map(|message| {
            let at = message.measured_at;
            let row = |value: &reading::Value| match value {
                reading::Value::Temperature(number) => {
                    json!({"at": at, "capability": "temperature", "number": number})
                }
                reading::Value::Contact(closed) => {
                    json!({"at": at, "capability": "contact", "closed": closed})
                }
            };
            message.values.iter().map(row).collect()
        })
        .unwrap_or_default();
    json!(rows)
}

fn expected_payload(expected: &Value) -> Value {
    let mut rows = expected.clone();
    for row in rows.as_array_mut().unwrap() {
        let row = row.as_object_mut().unwrap();
        let text = row.remove("text").unwrap();
        if row["capability"] == "contact" {
            row.remove("number");
            let closed = match text.as_str() {
                Some("true") => Some(true),
                Some("false") => Some(false),
                _ => None,
            };
            row.insert("closed".to_owned(), json!(closed));
        }
    }
    rows
}

/// Drops the columns the core does not have, by name.
fn without(rows: &Value, columns: &[&str]) -> Value {
    let mut rows = rows.clone();
    for row in rows.as_array_mut().unwrap() {
        for column in columns {
            let removed = row.as_object_mut().unwrap().remove(*column);
            assert!(removed.is_some(), "no column {column}");
        }
    }
    rows
}

fn without_overrides(rows: &Value) -> Value {
    without(
        rows,
        &[
            "absence_id",
            "created_by_token_id",
            "created_by_user_id",
            "source_id",
        ],
    )
}

fn with_id(name: &str, id: i64, value: impl serde::Serialize) -> Value {
    let mut row = row(value);
    row.insert(name.to_owned(), json!(id));
    Value::Object(row)
}

struct Installation {
    configuration: Configuration,
    state: State,
    zones: Vec<i64>,
    episodes: BTreeMap<i64, Value>,
    /// SQLite hands out the ids of deleted rows again, the core never does.
    reused_ids: bool,
}

/// One event, in the shape of the recording.
fn apply(house: &mut Installation, recorded: &Value) -> Value {
    let kind = recorded["type"].as_str().unwrap();
    if kind == "configuration" {
        let given = &recorded["configuration"];
        house.configuration = parse(given);
        let zones = zone_ids(given);
        house.reused_ids |= house.zones.iter().any(|id| !zones.contains(id));
        for episode in house.episodes.values_mut() {
            if !zones.contains(&episode["zone_id"].as_i64().unwrap_or_default()) {
                episode["zone_id"] = Value::Null;
            }
        }
        house.zones = zones;
        return json!({});
    }
    house.reused_ids |= kind == "retention";
    if kind == "restart" {
        let written = serde_json::to_string(&house.state).unwrap();
        house.state = serde_json::from_str(&written).unwrap();
        return json!({});
    }
    let event: Event = parse(recorded);
    let state = std::mem::take(&mut house.state);
    let (state, result) = step(&house.configuration, state, &event, parse(&recorded["at"]));
    house.state = state;
    let state = &house.state;

    let mut actual = json!({});
    let outcome = match result {
        Ok(outcome) => outcome,
        Err(rejected) => {
            actual["rejected"] = json!(rejected);
            Default::default()
        }
    };
    if kind.contains("override") || kind.contains("vacation") {
        actual["overrides"] = json!(state.overrides());
        actual["vacations"] = json!(state.vacations());
    }
    if kind != "cycle" {
        assert!(outcome.is_empty());
        return actual;
    }

    for start in &outcome.episodes_started {
        let mut row = row(start);
        row.insert("ended_at".to_owned(), Value::Null);
        row.insert("ended_reason_code".to_owned(), Value::Null);
        house.episodes.insert(start.id, Value::Object(row));
    }
    for end in &outcome.episodes_ended {
        let episode = house.episodes.get_mut(&end.id).expect("a known episode");
        episode["ended_at"] = json!(end.ended_at);
        episode["ended_reason_code"] = json!(end.ended_reason_code);
    }
    let zones = || {
        let ids = house.zones.iter();
        ids.filter_map(|id| Some((*id, state.zone(*id)?)))
    };
    let dropped = |request: &thermoctl_control::outcome::DroppedRequest| json!({"summary": request.summary, "detail": request.detail});
    actual["failed_zones"] = json!(outcome.failed_zones.len());
    actual["decisions"] = json!(outcome.decisions);
    actual["actuator_intents"] = json!(outcome.actuator_intents);
    actual["source_comparisons"] = json!(outcome.source_comparisons);
    actual["audit"] = json!(
        outcome
            .dropped_requests
            .iter()
            .map(dropped)
            .collect::<Vec<_>>()
    );
    actual["episodes"] = json!(house.episodes.values().collect::<Vec<_>>());
    actual["zone_state"] = zones()
        .filter_map(|(id, zone)| Some(with_id("zone_id", id, zone.zone_state.as_ref()?)))
        .collect();
    actual["sensor_failure"] = zones()
        .filter_map(|(id, zone)| Some(with_id("zone_id", id, zone.sensor_failure.as_ref()?)))
        .collect();
    actual["actuators"] = zones()
        .flat_map(|(_, zone)| &zone.actuators)
        .map(|(id, actuator)| with_id("zone_device_id", *id, actuator))
        .collect();
    actual
}

/// The columns only a database or the armed publisher fills are named here.
fn expected_step(recorded: &Value) -> Value {
    let mut step = recorded.clone();
    if !recorded["overrides"].is_null() {
        step["overrides"] = without_overrides(&recorded["overrides"]);
        step["vacations"] = without(
            &recorded["vacations"],
            &[
                "created_at",
                "created_by_token_id",
                "created_by_user_id",
                "source_id",
            ],
        );
    }
    if recorded["decisions"].is_null() {
        return step;
    }
    // Always `true` in the shadow run, and the type of an intent says so.
    step["actuator_intents"] = without(&recorded["actuator_intents"], &["id", "simulated"]);
    step["source_comparisons"] = without(&recorded["source_comparisons"], &["id"]);
    step["episodes"] = without(&recorded["episodes"], &["notification_state"]);
    step["zone_state"] = without(&recorded["zone_state"], &["sensor_status_id", "updated_at"]);
    step["actuators"] = without(&recorded["actuators"], &common::PUBLISHER_COLUMNS);
    step
}

fn zone_ids(configuration: &Value) -> Vec<i64> {
    let zones = configuration["zones"].as_array().unwrap();
    zones
        .iter()
        .map(|zone| zone["id"].as_i64().unwrap())
        .collect()
}

/// Drops `id` wherever a row has one.
fn without_ids(rows: Option<&mut Value>) {
    for row in rows.and_then(Value::as_array_mut).into_iter().flatten() {
        row.as_object_mut().unwrap().remove("id");
    }
}

/// The context of PI names a running override by its id.
fn without_override_id(rows: Option<&mut Value>) {
    for row in rows.and_then(Value::as_array_mut).into_iter().flatten() {
        let key = &mut row["pi_setpoint_context_key"];
        if key.as_str().is_some_and(|key| key.starts_with("override:")) {
            *key = json!("override");
        }
    }
}

fn run(input: &Value, expected: &Value, path: &str, differences: &mut Vec<String>) -> usize {
    let events = input.as_array().unwrap();
    let configuration = &events[0]["configuration"];
    let mut house = Installation {
        configuration: parse(configuration),
        state: State::default(),
        zones: zone_ids(configuration),
        episodes: BTreeMap::new(),
        reused_ids: false,
    };
    let steps = expected.as_array().unwrap();
    assert_eq!(steps.len(), events.len() - 1);
    for (index, (event, recorded)) in events[1..].iter().zip(steps).enumerate() {
        let mut actual = apply(&mut house, event);
        let mut recorded = expected_step(recorded);
        // The zone is known to the core; the table of intents only has its name.
        let intents = actual.get_mut("actuator_intents");
        for intent in intents.and_then(Value::as_array_mut).into_iter().flatten() {
            intent.as_object_mut().unwrap().remove("zone_id");
        }
        if recorded.get("overrides").is_none() {
            // A rejected event leaves everything as it was, which the next one shows.
            for name in ["overrides", "vacations"] {
                actual.as_object_mut().unwrap().remove(name);
            }
        }
        if recorded.get("rejected").is_some() && actual["rejected"].is_null() {
            recorded["event"] = event.clone();
        }
        if house.reused_ids {
            for name in ["decisions", "overrides"] {
                without_ids(actual.get_mut(name));
                without_ids(recorded.get_mut(name));
            }
            without_override_id(actual.get_mut("zone_state"));
            without_override_id(recorded.get_mut("zone_state"));
        }
        let path = format!("{path} event {} {}", index + 1, event["type"]);
        let before = differences.len();
        compare(&path, &recorded, &actual, differences);
        if differences.len() > before {
            break; // everything after it follows from it
        }
    }
    steps.len()
}

type Counts = BTreeMap<String, usize>;

fn check(
    kind: &str,
    name: &str,
    input: &Value,
    expected: &Value,
    counts: &mut Counts,
    differences: &mut Vec<String>,
) {
    *counts.entry(kind.to_owned()).or_default() += 1;
    let actual = match kind {
        "decide" => json!(decide(&parse::<Situation>(input))),
        "pi" => pi(input),
        "schedule" => schedule(input),
        "emergency" => emergency(input),
        "window" => window(input),
        "outdoor" => outdoor(input),
        "payload" => {
            let mut found = Vec::new();
            compare(
                name,
                &expected_payload(expected),
                &payload(input),
                &mut found,
            );
            differences.extend(found.iter().map(|text| format!("{text} {input}")));
            return;
        }
        "run" => {
            let steps = run(input, expected, name, differences);
            *counts.entry("steps in runs".to_owned()).or_default() += steps;
            return;
        }
        other => panic!("unknown kind of case: {other}"),
    };
    compare(name, expected, &actual, differences);
}

fn check_file(path: &PathBuf) -> (Counts, Vec<String>) {
    let mut counts = Counts::new();
    let mut differences = Vec::new();
    for (line, text) in fs::read_to_string(path).unwrap().lines().enumerate() {
        let case: Case = serde_json::from_str(text).unwrap();
        let name = format!("{}:{} {}", path.display(), line + 1, case.kind);
        check(
            &case.kind,
            &name,
            &case.input,
            &case.expected,
            &mut counts,
            &mut differences,
        );
    }
    (counts, differences)
}

fn assert_none(differences: &[String]) {
    assert!(
        differences.is_empty(),
        "{} differences:\n{}",
        differences.len(),
        differences[..differences.len().min(40)].join("\n")
    );
}

fn check_contract(name: &str) -> Counts {
    let mut counts = Counts::new();
    let mut differences = Vec::new();
    let contract: Contract<Value, Value> = load(name).unwrap();
    for case in &contract.cases {
        let (kind, _) = case.name.split_once('-').unwrap();
        check(
            kind,
            &case.name,
            &case.input,
            &case.expected,
            &mut counts,
            &mut differences,
        );
    }
    assert_none(&differences);
    counts
}

#[test]
fn the_recorded_sample_matches_python() {
    assert!(check_contract("control/random")["steps in runs"] > 100);
}

#[test]
fn the_directed_cases_match_python() {
    let counts = check_contract("control/directed");
    assert!(counts["run"] >= 20 && counts["pi"] >= 3);
}

#[test]
#[ignore = "needs CONTROL_CASES, a directory written by tools/contracts/random_cases.py"]
fn random_cases_match_python() {
    let directory = env::var("CONTROL_CASES").expect("CONTROL_CASES names the directory");
    let files: Vec<PathBuf> = fs::read_dir(directory)
        .unwrap()
        .map(|entry| entry.unwrap().path())
        .collect();
    assert!(!files.is_empty(), "no cases");
    let workers: Vec<_> = files
        .into_iter()
        .map(|file| thread::spawn(move || check_file(&file)))
        .collect();
    let mut counts: Counts = Counts::new();
    let mut differences = Vec::new();
    for worker in workers {
        let (file_counts, file_differences) = worker.join().unwrap();
        for (kind, count) in file_counts {
            *counts.entry(kind).or_default() += count;
        }
        differences.extend(file_differences);
    }
    println!("{counts:?}");
    assert_none(&differences);
}
