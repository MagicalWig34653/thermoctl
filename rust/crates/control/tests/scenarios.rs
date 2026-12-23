//! Replays every recorded scenario. The state in memory takes the place of the database, and every
//! recorded step is compared field by field.

use std::collections::BTreeSet;

use serde_json::{Map, Value, json};
use thermoctl_contracts::{Case, Contract, case_files, load};
use thermoctl_control::config::Configuration;
use thermoctl_control::state::State;
use thermoctl_control::{Event, step};
use thermoctl_types::{SensorStatus, Timestamp};

/// Who created an override. Only a database knows its users, tokens and sources.
const OVERRIDE_ORIGIN: [&str; 4] = [
    "absence_id",
    "created_by_token_id",
    "created_by_user_id",
    "source_id",
];
/// Columns of `actuator_emergency_state` only the armed publisher of Python writes. The recording
/// was made without one, so they must be empty.
const PUBLISHER_COLUMNS: [&str; 13] = [
    "armed_episode_id",
    "cycle_source",
    "handover_attempted_at",
    "handover_previous_operating_mode",
    "handover_result",
    "last_successful_command_at",
    "off_seconds",
    "on_seconds",
    "phase",
    "phase_deadline_at",
    "restore_attempted_at",
    "restore_result",
    "warm_locked",
];

const ZONE: i64 = 1;
const SENSOR: i64 = 1;
const WINDOW: i64 = 2;
const VALVE: i64 = 3;

fn configuration(setup: &Value) -> Configuration {
    let modes = ["frost", "comfort", "night"];
    let mode_id = |code: &str| modes.iter().position(|known| *known == code).unwrap() + 1;
    let settings = setup["settings_row"].clone();
    assert_eq!(settings["frost_protection_mode_id"], mode_id("frost"));

    let mut zone = setup["zone_row"].clone();
    let thermostat_mode = setup
        .get("thermostat_mode")
        .cloned()
        .unwrap_or(json!("controlled"));
    let extra = json!({
        "id": ZONE,
        "operating_mode": "auto",
        // The recording has the real clock here. It only matters for valve protection, which is off.
        "created_at": setup["start"],
        "setpoints": setup["setpoints_c"].as_object().unwrap().iter().map(|(code, temperature)| {
            json!({"setpoint_mode_id": mode_id(code), "temperature_c": temperature})
        }).collect::<Vec<_>>(),
        "schedule": setup["schedule"].as_array().unwrap().iter().map(|point| json!({
            "weekday": point["iso_weekday"],
            "minute_of_day": point["local_minute"],
            "setpoint_mode_id": mode_id(point["mode"].as_str().unwrap()),
        })).collect::<Vec<_>>(),
        "temperature_sources": [SENSOR],
        "devices": [
            {"id": 1, "device_id": WINDOW, "role": "window_contact", "thermostat_mode": "controlled"},
            {"id": 2, "device_id": VALVE, "role": "actuator", "thermostat_mode": thermostat_mode},
        ],
    });
    zone.as_object_mut()
        .unwrap()
        .extend(extra.as_object().unwrap().clone());

    let device = |id: i64, name: &str, capability: &str| {
        json!({"id": id, "external_id": setup["devices"][name], "display_name": setup["devices"][name],
               "capabilities": [capability]})
    };
    serde_json::from_value(json!({
        "base_topic": setup["base_topic"],
        "settings": settings,
        "modes": modes.map(|code| json!({
            "id": mode_id(code),
            "code": code,
            "name": format!("{}{}", code[..1].to_uppercase(), &code[1..]),
        })),
        "devices": [
            device(SENSOR, "temperature_sensor", "temperature"),
            device(WINDOW, "window_contact", "contact"),
            device(VALVE, "actuator", "switch"),
        ],
        // The profile a new installation starts with.
        "profiles": [{
            "id": 1, "name": "Notbetrieb Vorgabe", "version": 1,
            "fixed_on_seconds": 600, "fixed_off_seconds": 1200,
            "recovery_seconds": 60, "recovery_samples": 2,
            "warm_restart_hysteresis_k": "1.0000", "curve_points": [],
        }],
        "zones": [zone],
    }))
    .unwrap()
}

fn event(recorded: &Value, at: Timestamp) -> Event {
    let mut event = recorded.as_object().unwrap().clone();
    event.remove("at");
    match event["type"].as_str().unwrap() {
        "override" => {
            let minutes = event.remove("duration_minutes").unwrap().as_i64().unwrap();
            let ends_at = at + jiff::SignedDuration::from_mins(minutes);
            event.insert("zone_id".to_owned(), json!(ZONE));
            event.insert("ends_at".to_owned(), json!(ends_at));
        }
        "cancel_override" => {
            event.insert("zone_id".to_owned(), json!(ZONE));
        }
        _ => {}
    }
    serde_json::from_value(Value::Object(event)).unwrap()
}

fn row(value: impl serde::Serialize) -> Map<String, Value> {
    match json!(value) {
        Value::Object(row) => row,
        other => panic!("not a row: {other}"),
    }
}

/// The rows of the tables after a step, in the shape of the recording.
fn tables(state: &State) -> Value {
    let zone = state.zone(ZONE).unwrap();
    let zone_state = zone.zone_state.as_ref().map(|zone_state| {
        let mut row = row(zone_state);
        row.remove("sensor_status");
        let id = match zone_state.sensor_status {
            SensorStatus::Ok => 1,
            SensorStatus::Stale => 2,
            SensorStatus::NoSource => 3,
        };
        row.insert("sensor_status_id".to_owned(), json!(id));
        row.insert("zone_id".to_owned(), json!(ZONE));
        row
    });
    let failure = zone.sensor_failure.as_ref().map(|failure| {
        let mut row = row(failure);
        row.insert("zone_id".to_owned(), json!(ZONE));
        row
    });
    let actuators: Vec<_> = zone
        .actuators
        .iter()
        .map(|(id, actuator)| {
            let mut row = row(actuator);
            row.insert("zone_device_id".to_owned(), json!(id));
            row.extend(PUBLISHER_COLUMNS.map(|column| (column.to_owned(), Value::Null)));
            row
        })
        .collect();
    let overrides: Vec<_> = state
        .overrides()
        .iter()
        .map(|entry| {
            let mut row = row(entry);
            row.remove("id");
            row.remove("created_at");
            row
        })
        .collect();
    json!({
        "zone_state": Vec::from_iter(zone_state),
        "sensor_failure_state": Vec::from_iter(failure),
        "actuator_emergency_state": actuators,
        "overrides": overrides,
    })
}

fn expected_step(recorded: &Value) -> Value {
    let mut step = recorded.clone();
    for entry in step["overrides"].as_array_mut().unwrap() {
        for column in OVERRIDE_ORIGIN {
            entry.as_object_mut().unwrap().remove(column).unwrap();
        }
    }
    step
}

/// Every difference as `path: expected / actual`.
fn compare(path: &str, expected: &Value, actual: &Value, differences: &mut Vec<String>) {
    match (expected, actual) {
        (Value::Object(left), Value::Object(right)) => {
            let names: BTreeSet<&String> = left.keys().chain(right.keys()).collect();
            for name in names {
                let missing = json!("<missing>");
                compare(
                    &format!("{path}.{name}"),
                    left.get(name).unwrap_or(&missing),
                    right.get(name).unwrap_or(&missing),
                    differences,
                );
            }
        }
        (Value::Array(left), Value::Array(right)) if left.len() == right.len() => {
            for (index, (left, right)) in left.iter().zip(right).enumerate() {
                compare(&format!("{path}[{index}]"), left, right, differences);
            }
        }
        _ if expected == actual => {}
        _ => differences.push(format!("{path}: {expected} / {actual}")),
    }
}

/// The number of compared steps.
fn replay(case: &Case, differences: &mut Vec<String>) -> usize {
    let configuration = configuration(&case.input["setup"]);
    let mut state = State::default();
    let mut expected = case.expected["steps"].as_array().unwrap().iter();
    for (index, recorded) in case.input["events"].as_array().unwrap().iter().enumerate() {
        let kind = recorded["type"].as_str().unwrap();
        if kind == "restart" {
            let written = serde_json::to_string(&state).unwrap();
            state = serde_json::from_str(&written).unwrap();
            continue;
        }
        let at: Timestamp = recorded["at"].as_str().unwrap().parse().unwrap();
        let (next, outcome) = step(&configuration, state, &event(recorded, at), at);
        state = next;
        let outcome = outcome.unwrap();
        assert!(outcome.failed_zones.is_empty(), "{outcome:?}");
        if kind == "mqtt" {
            continue;
        }
        let decisions: Vec<_> = outcome
            .decisions
            .iter()
            .map(|decision| {
                let mut row = row(decision);
                row.remove("id");
                row
            })
            .collect();
        let mut actual = tables(&state);
        actual["at"] = recorded["at"].clone();
        actual["type"] = json!(kind);
        actual["new_decisions"] = json!(decisions);
        compare(
            &format!("{} event {index}", case.name),
            &expected_step(expected.next().expect("more steps than recorded")),
            &actual,
            differences,
        );
    }
    let steps = case.expected["steps"].as_array().unwrap().len();
    assert_eq!(
        expected.count(),
        0,
        "{}: recorded steps are left",
        case.name
    );
    steps
}

#[test]
fn every_recorded_scenario_matches_python() {
    let mut differences = Vec::new();
    let (mut scenarios, mut steps) = (0, 0);
    for name in case_files() {
        if !name.starts_with("scenarios/") {
            continue;
        }
        let contract: Contract<Value, Value> = load(&name).unwrap();
        for case in &contract.cases {
            scenarios += 1;
            steps += replay(case, &mut differences);
        }
    }
    assert!(scenarios >= 11, "only {scenarios} scenarios found");
    println!("{scenarios} scenarios, {steps} steps");
    assert!(
        differences.is_empty(),
        "{} differences:\n{}",
        differences.len(),
        differences[..differences.len().min(30)].join("\n")
    );
}
