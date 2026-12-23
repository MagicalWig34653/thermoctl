//! The publishing state machine against the real `services/publishing.py`:
//!
//! ```text
//! python crates/devices/tests/cases/publishing.py /tmp/publishing.json --scenarios 3000
//! DEVICES_CASES=/tmp/publishing.json cargo test --release -p thermoctl-devices \
//!     --test publishing_differential -- --ignored
//! ```

mod common;

use std::collections::BTreeMap;

use common::{Memory, Recorder, get, row_json};
use serde_json::{Value, json};
use thermoctl_devices::publish::actuator::Link;
use thermoctl_devices::publish::store::Notice;
use thermoctl_devices::publish::{
    Config, PublicationState, cycle, send_display_values_on_report, send_zone_notice,
};

async fn run_step(config: &Config, state: &mut PublicationState, step: &Value) -> Value {
    let generation: Option<u64> = get(&step["generation"]);
    let mut store = Memory::new(step["world"].clone(), get(&step["leader"]));
    let mut out = Recorder {
        primary: get(&step["primary"]),
        generation,
        plan: get(&step["plan"]),
        meross_mode: get(&step["meross_mode"]),
        rejection: get(&step["meross_rejection"]),
        ..Recorder::default()
    };
    let report = cycle(
        &mut store,
        &mut out,
        state,
        config,
        get(&step["now"]),
        "system",
    )
    .await
    .unwrap();
    let raising = out.plan.values().any(|v| v == "raise");
    let displayed = if raising {
        0
    } else {
        send_display_values_on_report(
            &mut store,
            &mut out,
            state,
            config,
            get(&step["reporting"]),
            get(&step["now"]),
        )
        .await
        .unwrap()
    };
    let [key, severity, title, text]: [String; 4] = get(&step["notice"]);
    let window = key.starts_with("fenster:");
    let notice = Notice {
        key,
        severity: if severity == "stoerung" {
            "stoerung"
        } else {
            "entwarnung"
        },
        title,
        text,
        kind: "sensor_fault",
    };
    // A failure is the caller's to log.
    let _ = send_zone_notice(&mut out, &notice, &config.prefix, window).await;
    let publications: Vec<_> = out
        .publications
        .iter()
        .map(|(link, p)| {
            let link = if *link == Link::Devices && generation.is_some() {
                "devices"
            } else {
                "primary"
            };
            json!([link, p.topic, p.payload, p.switches, p.retained])
        })
        .collect();
    let commands: Vec<_> = store
        .commands
        .iter()
        .map(|c| {
            json!([
                c.sent_at,
                c.source,
                c.zone_id,
                c.zone_name,
                c.device_id,
                c.device_name,
                c.command,
                c.payload,
                c.outcome.code(),
                c.error,
                c.reason
            ])
        })
        .collect();
    let decisions: Vec<_> = store
        .decisions
        .iter()
        .map(|d| {
            json!([
                d.episode_id,
                d.zone_device_id,
                d.zone_name,
                d.device_name,
                d.decided_at,
                d.action,
                d.reason_code,
                d.reason,
                d.phase,
                d.phase_deadline_at,
                d.cycle_source,
                d.on_seconds,
                d.off_seconds,
                d.outdoor_c.map(|v| v.to_fixed(2)),
                d.profile_version
            ])
        })
        .collect();
    let mut probes: Vec<Value> = store
        .probes
        .iter()
        .map(|p| {
            json!({"id": p["id"], "returned_at": p["returned_at"],
                   "returned_heating": p["returned_heating"], "outcome": p["outcome"]})
        })
        .collect();
    probes.sort_by_key(|p| p["id"].as_i64());
    json!({
        "sent": report.sent,
        "displayed": displayed,
        "publications": publications,
        "meross": out.meross,
        "invalidated": out.invalidated,
        "commands": commands,
        "decisions": decisions,
        "rows": store.rows.values().map(row_json).collect::<Vec<_>>(),
        "probes": probes,
        "notices": report.notices.iter()
            .map(|n| json!([n.key, n.severity, n.title, n.text])).collect::<Vec<_>>(),
    })
}

/// The first part in which the two differ.
fn difference(expected: &Value, got: &Value) -> Option<String> {
    for (key, want) in expected.as_object().unwrap() {
        let have = &got[key];
        if want == have {
            continue;
        }
        if let (Some(a), Some(b)) = (want.as_array(), have.as_array()) {
            let at = a.iter().zip(b).position(|(a, b)| a != b);
            let at = at.unwrap_or(a.len().min(b.len()));
            return Some(format!(
                "{key}[{at}] (python {} entries, rust {})\n python {}\n rust   {}",
                a.len(),
                b.len(),
                a.get(at).unwrap_or(&Value::Null),
                b.get(at).unwrap_or(&Value::Null)
            ));
        }
        return Some(format!("{key}\n python {want}\n rust   {have}"));
    }
    None
}

async fn compare(path: &str) {
    let scenarios: Vec<Value> = serde_json::from_slice(&std::fs::read(path).unwrap()).unwrap();
    let mut counts: BTreeMap<&str, usize> = BTreeMap::new();
    let mut failed = Vec::new();
    for scenario in &scenarios {
        let c = &scenario["config"];
        let config = Config {
            prefix: get(&c["prefix"]),
            zigbee_base: get(&c["zigbee_base"]),
            external_device_prefix: get(&c["external_device_prefix"]),
            armed_at_startup: get(&c["armed_at_startup"]),
        };
        let mut state = PublicationState::default();
        for (number, step) in scenario["steps"].as_array().unwrap().iter().enumerate() {
            let got = run_step(&config, &mut state, step).await;
            for key in ["publications", "commands", "decisions", "meross", "notices"] {
                *counts.entry(key).or_default() += got[key].as_array().unwrap().len();
            }
            *counts.entry("cycles").or_default() += 1;
            *counts.entry("display reports").or_default() +=
                got["displayed"].as_u64().unwrap() as usize;
            if let Some(text) = difference(&step["expected"], &got) {
                failed.push(format!(
                    "scenario {} step {number}: {text}",
                    scenario["number"]
                ));
                break;
            }
        }
    }
    println!("compared {} scenarios {counts:?}", scenarios.len());
    assert!(
        failed.is_empty(),
        "{} scenarios differ; first:\n{}",
        failed.len(),
        failed[..failed.len().min(3)].join("\n")
    );
}

#[tokio::test]
async fn recorded_sample() {
    compare(concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/tests/recorded/publishing.json"
    ))
    .await;
}

#[tokio::test]
#[ignore = "needs DEVICES_CASES"]
async fn large_run() {
    compare(&std::env::var("DEVICES_CASES").expect("DEVICES_CASES")).await;
}
