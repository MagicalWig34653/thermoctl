//! Nothing that moves a valve or a relay leaves while a condition of arming is missing: every
//! path once, then each condition taken away alone.

mod common;

use common::{Memory, Recorder};
use serde_json::{Value, json};
use thermoctl_devices::publish::{Config, PublicationState, cycle};

const NOW: &str = "2026-10-01T12:00:00Z";

fn property(name: &str) -> Value {
    json!({"name": name, "value_type": "numeric", "unit": null, "min": null, "max": null,
           "readable": true, "writable": true, "values": [],
           "last_text": null, "last_number": null, "last_at": null})
}

fn device(id: i64, integration: &str, capability: &str, properties: &[&str]) -> Value {
    json!({"id": id, "external_id": format!("device{id}"), "is_external": false,
           "name": format!("Device {id}"), "integration": integration,
           "capabilities": [capability],
           "properties": properties.iter().map(|p| property(p)).collect::<Vec<_>>(),
           "actuator_zones": [[1, "Room"]], "is_controller": false})
}

fn assignment(device: i64, mode: &str) -> Value {
    json!({"zone_device_id": device, "mode": mode, "device_id": device})
}

fn row(device: i64, armed: Option<i64>, previous: Option<&str>) -> Value {
    json!({"zone_device_id": device, "profile_version": 1, "armed_episode_id": armed,
           "phase": null, "phase_deadline_at": null, "on_seconds": null, "off_seconds": null,
           "cycle_source": null, "warm_locked": null, "handover_attempted_at": null,
           "handover_result": null, "handover_previous_operating_mode": previous,
           "restore_attempted_at": null, "restore_result": null,
           "last_successful_command_state": null, "last_successful_command_at": null})
}

/// Zone 1 heats normally, zone 2 is in emergency operation, zone 3 has just recovered.
fn world() -> Value {
    let view = json!({"temperature_c": "19.0", "sensor_status": "ok", "window_open": false,
        "window_open_by_temperature": false, "setpoint_c": "21.0", "setpoint_reason": "schedule",
        "frost_protection_c": "7.0", "next_switch": null, "override_active": false,
        "latest_decision": [true, "too cold"], "last_switch": null, "mode_setpoints": {},
        "parameters": {}});
    let inputs = json!({"setpoint_c": "18.0", "profile_version": 1, "min_on_seconds": 10,
        "min_off_seconds": 10, "outdoor": {"value_c": null, "usable": false},
        "profile": {"fixed_on_seconds": 20, "fixed_off_seconds": 30,
                    "warm_restart_hysteresis_k": "1.0", "curve_points": []}});
    let zones = [1, 2, 3].map(|id| json!({"id": id, "name": "Room", "operating_mode": "auto"}));
    json!({
        "setting": {"control_armed": true, "shadow_interval_seconds": 60},
        "zones": zones,
        "modes": [], "deleted_zones": [], "outdoor": null, "matter_config": "{}",
        "views": {"1": view, "2": view, "3": view},
        "emergency_inputs": {"2": inputs, "3": inputs},
        "actuators": {
            "1": [assignment(1, "self_regulating"), assignment(2, "controlled"),
                  assignment(3, "controlled"), assignment(4, "controlled")],
            "2": [assignment(5, "controlled"), assignment(6, "controlled"),
                  assignment(7, "controlled")],
            "3": [assignment(8, "controlled")],
        },
        "devices": [
            device(1, "zigbee2mqtt", "thermostat", &["occupied_heating_setpoint"]),
            device(2, "zigbee2mqtt", "switch", &[]),
            device(3, "zigbee2mqtt", "thermostat", &[]),
            device(4, "meross", "switch", &[]),
            device(5, "zigbee2mqtt", "thermostat",
                   &["occupied_heating_setpoint", "operating_mode"]),
            device(6, "zigbee2mqtt", "switch", &[]),
            device(7, "meross", "switch", &[]),
            device(8, "zigbee2mqtt", "thermostat", &[]),
        ],
        "write_channels": [],
        "failures": {"2": {"episode_id": 5, "stage": "notbetrieb"},
                     "3": {"episode_id": 4, "stage": "normal"}},
        "rows": [row(5, None, None), row(6, None, None), row(7, None, None),
                 row(8, Some(4), Some("schedule"))],
        "last_switch_commands": {}, "probes": [],
    })
}

struct Situation {
    world: Value,
    leader: Vec<bool>,
    armed_at_startup: bool,
    primary: bool,
    meross_mode: &'static str,
}

fn all_conditions() -> Situation {
    Situation {
        world: world(),
        leader: vec![true],
        armed_at_startup: true,
        primary: true,
        meross_mode: "ok",
    }
}

/// Runs one cycle and returns the switching MQTT topics, the Meross sockets addressed and how
/// many commands left while this instance had just been told it is not the leader.
async fn run(situation: Situation) -> (Vec<String>, Vec<String>, usize) {
    let config = Config {
        prefix: "thermoctl".to_owned(),
        zigbee_base: "zigbee2mqtt".to_owned(),
        external_device_prefix: None,
        armed_at_startup: situation.armed_at_startup,
    };
    let mut store = Memory::new(situation.world, true);
    store.leader = situation.leader;
    let mut out = Recorder {
        primary: situation.primary,
        meross_mode: situation.meross_mode.to_owned(),
        leader_answer: Some(store.last_leader_answer.clone()),
        ..Recorder::default()
    };
    cycle(
        &mut store,
        &mut out,
        &mut PublicationState::default(),
        &config,
        NOW.parse().unwrap(),
        "system",
    )
    .await
    .unwrap();
    let mqtt = out
        .publications
        .iter()
        .filter(|(_, p)| p.switches)
        .map(|(_, p)| p.topic.clone())
        .collect();
    let meross = out.meross.iter().map(|(uuid, _)| uuid.clone()).collect();
    (mqtt, meross, out.sent_as_standby)
}

fn topics(devices: &[i64]) -> Vec<String> {
    devices
        .iter()
        .map(|d| format!("zigbee2mqtt/device{d}/set"))
        .collect()
}

#[tokio::test]
async fn with_every_condition_every_path_sends() {
    let (mqtt, meross, standby) = run(all_conditions()).await;
    // Emergency handover and relay, restore, then the valve, the relay and the valve we switch.
    // Zone 3 is restored and then heated normally again.
    assert_eq!(mqtt, topics(&[5, 6, 8, 1, 2, 3, 8]));
    assert_eq!(meross, ["device7", "device4"]);
    assert_eq!(standby, 0);
}

#[tokio::test]
async fn without_the_setting_row_nothing_switches() {
    let mut situation = all_conditions();
    situation.world["setting"] = Value::Null;
    let (mqtt, meross, _) = run(situation).await;
    assert_eq!((mqtt, meross), (vec![], vec![]));
}

#[tokio::test]
async fn in_the_dry_run_nothing_switches() {
    let mut situation = all_conditions();
    situation.world["setting"]["control_armed"] = json!(false);
    let (mqtt, meross, _) = run(situation).await;
    assert_eq!((mqtt, meross), (vec![], vec![]));
}

#[tokio::test]
async fn a_standby_instance_switches_nothing() {
    let mut situation = all_conditions();
    situation.leader = vec![false];
    let (mqtt, meross, _) = run(situation).await;
    assert_eq!((mqtt, meross), (vec![], vec![]));
}

#[tokio::test]
async fn not_armed_at_startup_keeps_the_meross_sockets_still() {
    // For MQTT this bolt is the client's own.
    let mut situation = all_conditions();
    situation.armed_at_startup = false;
    let (_, meross, _) = run(situation).await;
    assert_eq!(meross, Vec::<String>::new());
}

#[tokio::test]
async fn without_a_meross_session_no_socket_is_addressed() {
    let mut situation = all_conditions();
    situation.meross_mode = "absent";
    assert_eq!(run(situation).await.1, Vec::<String>::new());
}

#[tokio::test]
async fn without_a_primary_broker_no_socket_is_addressed() {
    let mut situation = all_conditions();
    situation.primary = false;
    assert_eq!(run(situation).await.1, Vec::<String>::new());
}

#[tokio::test]
async fn leadership_lost_at_any_point_stops_every_later_command() {
    // The claim is asked afresh before each command: lose it after the n-th answer.
    for answers in 0..30 {
        let mut situation = all_conditions();
        situation.leader = vec![true; answers];
        situation.leader.push(false);
        let (_, _, standby) = run(situation).await;
        assert_eq!(standby, 0, "lost after {answers} answers");
    }
}

fn config(external_device_prefix: Option<&str>) -> Config {
    Config {
        prefix: "thermoctl".to_owned(),
        zigbee_base: "zigbee2mqtt".to_owned(),
        external_device_prefix: external_device_prefix.map(str::to_owned),
        armed_at_startup: true,
    }
}

/// One cycle on a store and a state that live on; returns what it sent out to move something.
async fn again(
    store: &mut Memory,
    state: &mut PublicationState,
    out: &mut Recorder,
) -> Vec<String> {
    out.publications.clear();
    out.durable = Some(store.durable.clone());
    let prefix = out.generation.map(|_| "ext/");
    cycle(
        store,
        out,
        state,
        &config(prefix),
        NOW.parse().unwrap(),
        "system",
    )
    .await
    .unwrap();
    out.publications
        .iter()
        .filter(|(_, p)| p.switches)
        .map(|(_, p)| p.topic.clone())
        .collect()
}

fn recorder() -> Recorder {
    Recorder {
        primary: true,
        meross_mode: "ok".to_owned(),
        ..Recorder::default()
    }
}

/// Only the zone that heats normally.
fn one_zone() -> Value {
    let mut world = world();
    world["zones"] = json!([world["zones"][0]]);
    world["failures"] = json!({});
    world
}

/// Everything sent in a full cycle, with what the database held at that moment.
async fn full_cycle() -> Recorder {
    let mut store = Memory::new(world(), true);
    let mut out = recorder();
    again(&mut store, &mut PublicationState::default(), &mut out).await;
    out
}

#[tokio::test]
async fn no_command_leaves_inside_an_open_transaction() {
    let out = full_cycle().await;
    assert_eq!(out.at_send.len(), 9);
    let inside: Vec<&String> = out
        .at_send
        .iter()
        .filter(|(_, open, _)| *open)
        .map(|(target, ..)| target)
        .collect();
    assert_eq!(inside, Vec::<&String>::new());
}

/// Asking for the lead takes the write lock: a slow broker must not hold it (`_finish_database_work`).
#[tokio::test]
async fn the_matter_configuration_leaves_outside_a_transaction() {
    assert_eq!(full_cycle().await.matter_sent_open, Some(false));
}

/// A crash right after sending must find the attempt on record.
#[tokio::test]
async fn handover_and_restore_are_on_record_before_they_leave() {
    let out = full_cycle().await;
    let first = |target: &str| {
        let sent = out.at_send.iter().find(|(t, ..)| t == target);
        &sent.expect("not sent").2
    };
    let handover = &first("zigbee2mqtt/device5/set")[&5];
    assert!(handover.handover_attempted_at.is_some(), "handover");
    let restore = &first("zigbee2mqtt/device8/set")[&8];
    assert!(restore.restore_attempted_at.is_some(), "restore");
}

#[tokio::test]
async fn a_dry_run_leaves_the_one_handover_for_later() {
    let mut world = world();
    world["setting"]["control_armed"] = json!(false);
    let mut store = Memory::new(world, true);
    let (mut state, mut out) = (PublicationState::default(), recorder());
    assert_eq!(
        again(&mut store, &mut state, &mut out).await,
        Vec::<String>::new()
    );
    assert_eq!(store.rows[&5].handover_attempted_at, None);
    store.world["setting"]["control_armed"] = json!(true);
    let sent = again(&mut store, &mut state, &mut out).await;
    assert!(
        sent.contains(&"zigbee2mqtt/device5/set".to_owned()),
        "{sent:?}"
    );
}

#[tokio::test]
async fn a_restart_of_the_external_broker_sends_every_command_again() {
    let mut world = one_zone();
    for device in world["devices"].as_array_mut().unwrap() {
        device["is_external"] = json!(true);
        device["external_id"] = json!(format!("ext/device{}", device["id"]));
    }
    let mut store = Memory::new(world, true);
    let (mut state, mut out) = (PublicationState::default(), recorder());
    out.generation = Some(1);
    let first = again(&mut store, &mut state, &mut out).await;
    assert_eq!(first.len(), 3, "{first:?}");
    // The same connection: nothing has changed, nothing is repeated.
    assert_eq!(
        again(&mut store, &mut state, &mut out).await,
        Vec::<String>::new()
    );
    out.generation = Some(2);
    assert_eq!(again(&mut store, &mut state, &mut out).await, first);
}

#[tokio::test]
async fn a_thermostat_is_not_heated_to_a_setpoint_it_does_not_accept() {
    for setpoint in ["30.5", "4.5"] {
        let mut world = one_zone();
        world["views"]["1"]["setpoint_c"] = json!(setpoint);
        let mut store = Memory::new(world, true);
        let (mut state, mut out) = (PublicationState::default(), recorder());
        let sent = again(&mut store, &mut state, &mut out).await;
        assert!(
            !sent.contains(&"zigbee2mqtt/device3/set".to_owned()),
            "{setpoint}: {sent:?}"
        );
    }
}

#[tokio::test]
async fn a_valve_command_that_failed_is_sent_again() {
    let valve = "zigbee2mqtt/device1/set".to_owned();
    for failure in ["refuse", "raise"] {
        let mut store = Memory::new(one_zone(), true);
        let (mut state, mut out) = (PublicationState::default(), recorder());
        out.plan.insert(valve.clone(), failure.to_owned());
        assert!(
            again(&mut store, &mut state, &mut out)
                .await
                .contains(&valve)
        );
        out.plan.clear();
        let sent = again(&mut store, &mut state, &mut out).await;
        assert!(sent.contains(&valve), "{failure}: {sent:?}");
        // Done now.
        assert!(
            !again(&mut store, &mut state, &mut out)
                .await
                .contains(&valve)
        );
    }
}

/// Old data can hold one reading-only valve in two zones. While one of them is not fed
/// (replacement source or emergency operation), the other one's value goes out once, and once
/// more when both are fed again.
#[tokio::test]
async fn a_shared_reading_only_valve_is_fed_again_once() {
    for stage in ["ersatzquelle", "notbetrieb", "rueckkehrpruefung"] {
        let mut world = world();
        world["devices"][0]["properties"] = json!([property("remote_temperature")]);
        world["actuators"] = json!({"1": [assignment(1, "reading_only")],
                                    "2": [assignment(1, "reading_only")], "3": []});
        world["failures"] = json!({"2": {"episode_id": 5, "stage": stage}});
        let mut store = Memory::new(world, true);
        let mut state = PublicationState::default();
        let mut out = Recorder {
            primary: true,
            ..Recorder::default()
        };
        let mut sent = Vec::new();
        for _ in 0..3 {
            sent.push(again(&mut store, &mut state, &mut out).await.len());
        }
        store.world["failures"]["2"]["stage"] = json!("normal");
        for _ in 0..3 {
            sent.push(again(&mut store, &mut state, &mut out).await.len());
        }
        assert_eq!(sent, [1, 0, 0, 1, 0, 0], "{stage}");
    }
}

#[tokio::test]
async fn no_display_value_goes_to_a_device_of_an_external_zigbee() {
    let mut situation = all_conditions();
    let mut panel = device(9, "zigbee2mqtt", "switch", &["position"]);
    panel["is_external"] = json!(true);
    panel["is_controller"] = json!(true);
    situation.world["devices"]
        .as_array_mut()
        .unwrap()
        .push(panel);
    situation.world["write_channels"] = json!([{"id": 1, "device_id": 9,
        "property_name": "position", "kind": "fixed", "value": {"number": "20", "text": null}}]);
    let (mqtt, _, _) = run(situation).await;
    assert_eq!(mqtt, topics(&[5, 6, 8, 1, 2, 3, 8]));
}
