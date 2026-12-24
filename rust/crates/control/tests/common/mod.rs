//! Shared by the tests that compare rows with Python.

// Every test binary uses its own part of this module.
#![allow(dead_code)]

use std::collections::BTreeSet;

use serde::Serialize;
use serde::de::DeserializeOwned;
use serde_json::{Map, Value, json};
use thermoctl_types::Timestamp;

/// Columns of `actuator_emergency_state` only the armed publisher of Python writes.
pub const PUBLISHER_COLUMNS: [&str; 13] = [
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

pub fn parse<T: DeserializeOwned>(value: &Value) -> T {
    T::deserialize(value).unwrap_or_else(|error| panic!("{error}: {value}"))
}

pub fn row(value: impl Serialize) -> Map<String, Value> {
    match json!(value) {
        Value::Object(row) => row,
        other => panic!("not a row: {other}"),
    }
}

/// Python writes `.500000`, Rust `.5`.
fn same_instant(left: &Value, right: &Value) -> bool {
    let instant = |value: &Value| value.as_str()?.parse::<Timestamp>().ok();
    instant(left).is_some_and(|left| Some(left) == instant(right))
}

/// Every difference as `path: expected / actual`.
pub fn compare(path: &str, expected: &Value, actual: &Value, differences: &mut Vec<String>) {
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
        _ if expected == actual || same_instant(expected, actual) => {}
        _ => differences.push(format!("{path}: {expected} / {actual}")),
    }
}
