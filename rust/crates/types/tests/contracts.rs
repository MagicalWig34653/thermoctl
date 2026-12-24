//! The shared types against the recorded behaviour of the Python code.

use std::collections::BTreeMap;

use serde::Deserialize;
use serde_json::Value;
use thermoctl_contracts::{Contract, load};
use thermoctl_types::{Decimal, OperatingMode, ReasonCode, Rounding, SensorStatus, Timestamp};

#[derive(Deserialize)]
struct Operands {
    a: Decimal,
    b: Option<Decimal>,
}

fn actual(input: &Operands, operation: &str) -> Option<String> {
    let a = input.a;
    if let Some(b) = input.b {
        return match operation {
            "add" => Some(a + b),
            "sub" => Some(a - b),
            "mul" => Some(a * b),
            "div" => a.checked_div(b),
            "max" => Some(a.max(b)),
            "min" => Some(a.min(b)),
            "compare" => return Some((a.cmp(&b) as i8).to_string()),
            _ => panic!("unknown operation {operation}"),
        }
        .map(|value| value.to_string());
    }
    if let Some(places) = operation.strip_prefix("fixed_") {
        return Some(a.to_fixed(places.parse().unwrap()));
    }
    if let Some(rest) = operation.strip_prefix("quantize_") {
        let (places, rounding) = rest.split_once('_').unwrap();
        let rounding = match rounding {
            "half_even" => Rounding::HalfEven,
            "half_up" => Rounding::HalfUp,
            "down" => Rounding::Down,
            _ => panic!("unknown rounding {rounding}"),
        };
        return a
            .quantize(places.parse().unwrap(), rounding)
            .map(|value| value.to_string());
    }
    let value = match operation {
        "text" => a,
        "neg" => -a,
        "abs" => a.abs(),
        "normalized" => a.normalize(),
        _ => panic!("unknown operation {operation}"),
    };
    Some(value.to_string())
}

#[test]
fn decimal_arithmetic_matches_python() {
    let contract: Contract<Operands, BTreeMap<String, Value>> = load("control/decimal").unwrap();
    let mut failed = Vec::new();
    for case in &contract.cases {
        for (operation, expected) in &case.expected {
            let expected = match expected {
                Value::Null => None,
                Value::String(text) => Some(text.clone()),
                number => Some(number.to_string()),
            };
            let actual = actual(&case.input, operation);
            if actual != expected {
                failed.push(format!(
                    "{} {operation}: {actual:?}, Python {expected:?}",
                    case.name
                ));
            }
        }
    }
    assert!(
        failed.is_empty(),
        "{} differ, first: {:#?}",
        failed.len(),
        &failed[..failed.len().min(10)]
    );
}

#[test]
fn text_that_is_no_finite_number_is_rejected() {
    for text in [
        "",
        "-",
        ".",
        "abc",
        "NaN",
        "Infinity",
        "1,5",
        " 1",
        "1_0",
        "1E",
        "--1",
        "1.2.3",
        "1E999999999",
        "1E-999999999",
        "999999999999999999999999999999999999999",
    ] {
        assert!(text.parse::<Decimal>().is_err(), "{text:?}");
    }
    assert!(serde_json::from_str::<Decimal>("20.5").is_err());
}

#[test]
fn quantize_beyond_the_precision_is_none() {
    let large: Decimal = "1E+27".parse().unwrap();
    assert!(large.quantize(0, Rounding::HalfEven).is_some());
    assert!(large.quantize(1, Rounding::HalfEven).is_none());
}

#[test]
fn recorded_codes_and_instants_are_known() {
    let contract: Contract<Value, Value> = load("control/decide").unwrap();
    let mut seen = Vec::new();
    for case in &contract.cases {
        let text = |value: &Value| value.as_str().unwrap().to_owned();
        let mode: OperatingMode = text(&case.input["operating_mode"]).parse().unwrap();
        let status: SensorStatus =
            serde_json::from_value(case.input["sensor_status"].clone()).unwrap();
        let reason: ReasonCode = text(&case.expected["reason_code"]).parse().unwrap();
        assert_eq!(mode.as_str(), case.input["operating_mode"]);
        assert_eq!(
            serde_json::to_value(status).unwrap(),
            case.input["sensor_status"]
        );
        seen.push(reason);
    }
    // Written by thermoctl/services/shadow_run.py, not by a decision.
    let written: ReasonCode = "notbetrieb_rueckkehr_start".parse().unwrap();
    assert_eq!(written, ReasonCode::EmergencyReturn);
    seen.push(written);
    for reason in ReasonCode::ALL {
        assert!(seen.contains(reason), "{reason} is in no contract");
    }
    assert!("heating".parse::<ReasonCode>().is_err());

    let instant: Timestamp = serde_json::from_str("\"2026-03-29T00:00:00Z\"").unwrap();
    assert_eq!(
        serde_json::to_string(&instant).unwrap(),
        "\"2026-03-29T00:00:00Z\""
    );
}
