//! The pure rules against the real Python code: a recorded sample here, thousands on demand:
//!
//! ```text
//! python crates/devices/tests/cases/generate.py /tmp/pure.json --per-kind 20000
//! DEVICES_CASES=/tmp/pure.json cargo test --release -p thermoctl-devices --test differential -- --ignored
//! ```

use std::collections::BTreeMap;

use serde::Deserialize;
use serde_json::{Value, json};
use thermoctl_devices::zigbee_map::Response;
use thermoctl_devices::{classes, matter, payloads, zigbee_map};

#[derive(Deserialize)]
struct Case {
    kind: String,
    input: Value,
    expected: Value,
}

fn text(value: &Value) -> &str {
    value.as_str().unwrap()
}

fn device_classes(input: &Value) -> Value {
    match classes::from_bridge_list(text(input).as_bytes()) {
        Err(error) => json!({ "error": error.to_string() }),
        Ok(devices) => json!({ "devices": devices.iter().map(|d| json!({
            "name": d.name, "address": d.address, "model": d.model,
            "manufacturer": d.manufacturer, "is_group": d.is_group,
            "capabilities": d.capabilities,
            "properties": d.properties.iter().map(|p| json!({
                "name": p.name, "value_type": p.value_type, "unit": p.unit,
                "min_value": p.min_value.map(|v| v.to_string()),
                "max_value": p.max_value.map(|v| v.to_string()),
                "is_readable": p.is_readable, "is_writable": p.is_writable, "values": p.values,
            })).collect::<Vec<_>>(),
        })).collect::<Vec<_>>() }),
    }
}

fn device_payloads(input: &Value) -> Value {
    let value = text(&input["value"]).parse().unwrap();
    let on = input["on"].as_bool().unwrap();
    let has = input["has"].as_bool().unwrap();
    json!({
        "quantized": payloads::quantized_setpoint(value).to_string(),
        "switch": payloads::switch(on).dumps(),
        "thermostat": payloads::thermostat(on, value, has).dumps(),
        "toggle": payloads::toggle(input["channel"].as_i64().unwrap(), on).dumps(),
        "handover": payloads::handover(value).dumps(),
        "restore": payloads::restore(text(&input["mode"])).dumps(),
    })
}

fn zigbee(input: &Value) -> Value {
    match zigbee_map::parse_response(text(input).as_bytes()) {
        None => Value::Null,
        Some(Response::Error(error)) => json!({ "error": error }),
        Some(Response::Map(map)) => {
            let seen: Vec<_> = map.nodes.iter().map(|n| n.last_seen).collect();
            let mut value = json!({ "map": map });
            for (i, at) in seen.into_iter().enumerate() {
                value["map"]["nodes"][i]["last_seen"] = json!(at.map(|t| t.as_microsecond()));
            }
            value
        }
    }
}

fn reply(input: &Value) -> Value {
    match matter::parse_reply(text(input).as_bytes(), "failed_code") {
        Err(error) => json!({ "error": error.to_string() }),
        Ok(s) => json!({
            "online": s.online, "mqtt_connected": s.mqtt_connected, "port": s.port,
            "zones": s.zones, "commissioned": s.commissioned, "fabrics": s.fabrics,
            "window": s.window,
            "pairing": s.pairing.map(|p| [p.qr.expose().to_owned(), p.manual.expose().to_owned()]),
            "entities": s.entities,
        }),
    }
}

fn run(case: &Case) -> Value {
    match case.kind.as_str() {
        "classes" => device_classes(&case.input),
        "payloads" => device_payloads(&case.input),
        "zigbee" => zigbee(&case.input),
        "reply" => reply(&case.input),
        "redact" => json!(matter::redact_pairing(text(&case.input))),
        "port" => json!(matter::port_from(text(&case.input))),
        other => panic!("unknown kind {other}"),
    }
}

fn compare(path: &str) {
    let cases: Vec<Case> = serde_json::from_slice(&std::fs::read(path).unwrap()).unwrap();
    let mut counts = BTreeMap::new();
    let mut failures = BTreeMap::new();
    for case in &cases {
        *counts.entry(case.kind.as_str()).or_insert(0) += 1;
        let got = run(case);
        if got != case.expected {
            failures
                .entry(case.kind.as_str())
                .or_insert_with(|| (0, case.input.clone(), case.expected.clone(), got))
                .0 += 1;
        }
    }
    println!("compared {counts:?}");
    for (kind, (count, input, expected, got)) in &failures {
        println!("{kind}: {count} differ; first input {input}\n python {expected}\n rust   {got}");
    }
    assert!(failures.is_empty(), "{} kinds differ", failures.len());
}

#[test]
fn recorded_sample() {
    compare(concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/tests/recorded/pure.json"
    ));
}

#[test]
#[ignore = "needs DEVICES_CASES"]
fn large_run() {
    compare(&std::env::var("DEVICES_CASES").expect("DEVICES_CASES"));
}
