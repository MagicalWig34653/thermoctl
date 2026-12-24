//! A store in memory and an actuator that only writes down, both loaded from the worlds that
//! `tests/cases/publishing.py` exports.

#![allow(dead_code)]

use std::collections::{BTreeMap, BTreeSet};
use std::convert::Infallible;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};

use serde::de::DeserializeOwned;
use serde_json::{Value, json};
use thermoctl_control::config::ThermostatMode;
use thermoctl_devices::classes::PropertyDescription;
use thermoctl_devices::publish::actuator::{
    Actuator as Out, Link, MerossAnswer, MerossFault, Publication, SendError,
};
use thermoctl_devices::publish::store::*;
use thermoctl_devices::pyjson::Json;
use thermoctl_types::{Decimal, Timestamp};

pub fn get<T: DeserializeOwned>(value: &Value) -> T {
    serde_json::from_value(value.clone()).unwrap_or_else(|e| panic!("{e}: {value}"))
}

fn decimal(value: &Value) -> Option<Decimal> {
    value.as_str().map(|s| s.parse().unwrap())
}

pub fn outcome(code: &str) -> Outcome {
    [
        Outcome::Executed,
        Outcome::Suppressed,
        Outcome::Failed,
        Outcome::NoCommand,
    ]
    .into_iter()
    .find(|o| o.code() == code)
    .unwrap()
}

pub struct Memory {
    pub world: Value,
    pub leader: Vec<bool>,
    pub rows: BTreeMap<i64, EmergencyRow>,
    pub probes: Vec<Value>,
    pub commands: Vec<Command>,
    pub decisions: Vec<Decision>,
    pub notices: Vec<Notice>,
    pub commits: usize,
    /// The last answer to `is_leader`, for a `Recorder` that watches it.
    pub last_leader_answer: Arc<AtomicBool>,
    /// What a `Recorder` sees of the database at the moment something leaves.
    pub durable: Arc<Mutex<Durable>>,
}

#[derive(Default)]
pub struct Durable {
    /// Read or written since the last commit.
    pub open: bool,
    /// The emergency rows as of that commit.
    pub rows: BTreeMap<i64, EmergencyRow>,
}

impl Memory {
    pub fn new(world: Value, leader: bool) -> Self {
        let rows = world["rows"]
            .as_array()
            .unwrap()
            .iter()
            .map(|r| {
                let row = row(r);
                (row.zone_device_id, row)
            })
            .collect();
        let probes = world["probes"].as_array().unwrap().clone();
        Self {
            world,
            leader: vec![leader],
            rows,
            probes,
            commands: Vec::new(),
            decisions: Vec::new(),
            notices: Vec::new(),
            commits: 0,
            last_leader_answer: Arc::default(),
            durable: Arc::default(),
        }
    }
}

fn row(r: &Value) -> EmergencyRow {
    EmergencyRow {
        zone_device_id: get(&r["zone_device_id"]),
        armed_episode_id: get(&r["armed_episode_id"]),
        phase: get(&r["phase"]),
        phase_deadline_at: get(&r["phase_deadline_at"]),
        on_seconds: get(&r["on_seconds"]),
        off_seconds: get(&r["off_seconds"]),
        cycle_source: get(&r["cycle_source"]),
        warm_locked: get(&r["warm_locked"]),
        handover_attempted_at: get(&r["handover_attempted_at"]),
        handover_result: r["handover_result"].as_str().map(outcome),
        handover_previous_operating_mode: get(&r["handover_previous_operating_mode"]),
        restore_attempted_at: get(&r["restore_attempted_at"]),
        restore_result: r["restore_result"].as_str().map(outcome),
        last_successful_command_state: get(&r["last_successful_command_state"]),
        last_successful_command_at: get(&r["last_successful_command_at"]),
        profile_version: get(&r["profile_version"]),
    }
}

pub fn row_json(r: &EmergencyRow) -> Value {
    json!({
        "zone_device_id": r.zone_device_id, "profile_version": r.profile_version,
        "armed_episode_id": r.armed_episode_id, "phase": r.phase,
        "phase_deadline_at": r.phase_deadline_at, "on_seconds": r.on_seconds,
        "off_seconds": r.off_seconds, "cycle_source": r.cycle_source,
        "warm_locked": r.warm_locked, "handover_attempted_at": r.handover_attempted_at,
        "handover_result": r.handover_result.map(Outcome::code),
        "handover_previous_operating_mode": r.handover_previous_operating_mode,
        "restore_attempted_at": r.restore_attempted_at,
        "restore_result": r.restore_result.map(Outcome::code),
        "last_successful_command_state": r.last_successful_command_state,
        "last_successful_command_at": r.last_successful_command_at,
    })
}

fn device(d: &Value) -> Device {
    Device {
        id: get(&d["id"]),
        external_id: get(&d["external_id"]),
        is_external_zigbee: get(&d["is_external"]),
        name: get(&d["name"]),
        integration: get(&d["integration"]),
        capabilities: get(&d["capabilities"]),
        properties: d["properties"]
            .as_array()
            .unwrap()
            .iter()
            .map(|p| Property {
                description: PropertyDescription {
                    name: get(&p["name"]),
                    value_type: get(&p["value_type"]),
                    unit: get(&p["unit"]),
                    min_value: decimal(&p["min"]),
                    max_value: decimal(&p["max"]),
                    is_readable: get(&p["readable"]),
                    is_writable: get(&p["writable"]),
                    values: get(&p["values"]),
                },
                last_value_text: get(&p["last_text"]),
                last_value_number: decimal(&p["last_number"]),
                last_value_at: get(&p["last_at"]),
            })
            .collect(),
        actuator_zones: get(&d["actuator_zones"]),
        is_controller: get(&d["is_controller"]),
    }
}

impl Store for Memory {
    type Error = Infallible;

    async fn settings(&mut self) -> Result<Option<Settings>, Infallible> {
        let s = &self.world["setting"];
        Ok((!s.is_null()).then(|| Settings {
            control_armed: get(&s["control_armed"]),
            shadow_interval_seconds: get(&s["shadow_interval_seconds"]),
        }))
    }

    async fn is_leader(&mut self) -> Result<bool, Infallible> {
        // A list of answers: the last one stays.
        let answer = if self.leader.len() > 1 {
            self.leader.remove(0)
        } else {
            self.leader[0]
        };
        self.last_leader_answer.store(answer, Ordering::SeqCst);
        self.durable.lock().unwrap().open = true;
        Ok(answer)
    }

    async fn commit(&mut self) -> Result<(), Infallible> {
        self.commits += 1;
        *self.durable.lock().unwrap() = Durable {
            open: false,
            rows: self.rows.clone(),
        };
        Ok(())
    }

    async fn zones(&mut self) -> Result<Vec<Zone>, Infallible> {
        Ok(self.world["zones"]
            .as_array()
            .unwrap()
            .iter()
            .map(|z| Zone {
                id: get(&z["id"]),
                name: get(&z["name"]),
                operating_mode: get(&z["operating_mode"]),
            })
            .collect())
    }

    async fn modes(&mut self) -> Result<Vec<Mode>, Infallible> {
        Ok(self.world["modes"]
            .as_array()
            .unwrap()
            .iter()
            .map(|m| Mode {
                id: get(&m["id"]),
                name: get(&m["name"]),
            })
            .collect())
    }

    async fn deleted_zones(&mut self) -> Result<BTreeSet<i64>, Infallible> {
        Ok(get(&self.world["deleted_zones"]))
    }

    async fn zone_view(&mut self, zone_id: i64, _now: Timestamp) -> Result<ZoneView, Infallible> {
        let v = &self.world["views"][zone_id.to_string()];
        let setpoints: BTreeMap<String, String> = get(&v["mode_setpoints"]);
        Ok(ZoneView {
            temperature_c: decimal(&v["temperature_c"]),
            sensor_status: get(&v["sensor_status"]),
            window_open: get(&v["window_open"]),
            window_open_by_temperature: get(&v["window_open_by_temperature"]),
            setpoint_c: decimal(&v["setpoint_c"]).unwrap(),
            setpoint_reason: get(&v["setpoint_reason"]),
            frost_protection_c: decimal(&v["frost_protection_c"]).unwrap(),
            next_switch: get(&v["next_switch"]),
            override_active: get(&v["override_active"]),
            latest_decision: get(&v["latest_decision"]),
            last_switch: get(&v["last_switch"]),
            mode_setpoints: setpoints
                .iter()
                .map(|(k, v)| (k.parse().unwrap(), v.parse().unwrap()))
                .collect(),
            parameters: get(&v["parameters"]),
        })
    }

    async fn outdoor_temperature(
        &mut self,
        _now: Timestamp,
    ) -> Result<Option<Decimal>, Infallible> {
        Ok(decimal(&self.world["outdoor"]))
    }

    async fn actuators(&mut self, zone_id: i64) -> Result<Vec<Actuator>, Infallible> {
        let list = self.world["actuators"][zone_id.to_string()].clone();
        let mut result = Vec::new();
        for a in list.as_array().into_iter().flatten() {
            let device = self.device(get(&a["device_id"])).await?.unwrap();
            result.push(Actuator {
                zone_device_id: get(&a["zone_device_id"]),
                thermostat_mode: get::<ThermostatMode>(&a["mode"]),
                device,
            });
        }
        Ok(result)
    }

    async fn device(&mut self, device_id: i64) -> Result<Option<Device>, Infallible> {
        Ok(self.world["devices"]
            .as_array()
            .unwrap()
            .iter()
            .find(|d| d["id"] == device_id)
            .map(device))
    }

    async fn external_devices(&mut self, prefix: &str) -> Result<Vec<i64>, Infallible> {
        Ok(self.world["devices"]
            .as_array()
            .unwrap()
            .iter()
            .map(device)
            .filter(|d| d.is_external_zigbee && d.external_id.starts_with(prefix))
            .map(|d| d.id)
            .collect())
    }

    async fn write_channels(&mut self, _now: Timestamp) -> Result<Vec<WriteChannel>, Infallible> {
        Ok(self.world["write_channels"]
            .as_array()
            .unwrap()
            .iter()
            .map(|c| {
                let v = &c["value"];
                WriteChannel {
                    id: get(&c["id"]),
                    device_id: get(&c["device_id"]),
                    property_name: get(&c["property_name"]),
                    kind: get(&c["kind"]),
                    value: decimal(&v["number"])
                        .map(ChannelValue::Number)
                        .or_else(|| v["text"].as_str().map(|t| ChannelValue::Text(t.to_owned()))),
                }
            })
            .collect())
    }

    async fn failure_states(&mut self) -> Result<BTreeMap<i64, FailureState>, Infallible> {
        let map: BTreeMap<String, Value> = get(&self.world["failures"]);
        Ok(map
            .iter()
            .map(|(k, v)| {
                (
                    k.parse().unwrap(),
                    FailureState {
                        episode_id: get(&v["episode_id"]),
                        emergency: get(&v["emergency"]),
                    },
                )
            })
            .collect())
    }

    async fn emergency_inputs(
        &mut self,
        zone_id: i64,
        _now: Timestamp,
    ) -> Result<EmergencyInputs, Infallible> {
        let v = &self.world["emergency_inputs"][zone_id.to_string()];
        Ok(EmergencyInputs {
            setpoint_c: decimal(&v["setpoint_c"]).unwrap(),
            profile: get(&v["profile"]),
            profile_version: get(&v["profile_version"]),
            outdoor: get(&v["outdoor"]),
            min_on_seconds: get(&v["min_on_seconds"]),
            min_off_seconds: get(&v["min_off_seconds"]),
        })
    }

    async fn emergency_row(
        &mut self,
        zone_device_id: i64,
    ) -> Result<Option<EmergencyRow>, Infallible> {
        Ok(self.rows.get(&zone_device_id).cloned())
    }

    async fn save_emergency_row(&mut self, row: &EmergencyRow) -> Result<(), Infallible> {
        self.rows.insert(row.zone_device_id, row.clone());
        self.durable.lock().unwrap().open = true;
        Ok(())
    }

    async fn last_executed_switch(
        &mut self,
        device_id: i64,
    ) -> Result<Option<(Timestamp, String)>, Infallible> {
        // A command recorded in this cycle is visible, as in one database transaction.
        let recorded = self.commands.iter().rev().find(|c| {
            c.device_id == device_id && c.command == "switch" && c.outcome == Outcome::Executed
        });
        if let Some(command) = recorded {
            return Ok(Some((command.sent_at, command.payload.clone())));
        }
        Ok(get(
            &self.world["last_switch_commands"][device_id.to_string()]
        ))
    }

    async fn probe(
        &mut self,
        zone_id: i64,
        device_id: i64,
        _now: Timestamp,
    ) -> Result<Option<(Probe, i64)>, Infallible> {
        Ok(self
            .probes
            .iter()
            .filter(|p| p["zone_id"] == zone_id && p["device_id"] == device_id)
            .max_by_key(|p| (get::<Timestamp>(&p["started_at"]), get::<i64>(&p["id"])))
            .map(|p| {
                (
                    Probe {
                        id: get(&p["id"]),
                        started_at: get(&p["started_at"]),
                        ends_at: get(&p["ends_at"]),
                        returned_at: get(&p["returned_at"]),
                        returned_heating: get(&p["returned_heating"]),
                        person: get(&p["person"]),
                    },
                    get(&p["min_off"]),
                )
            }))
    }

    async fn save_probe_return(
        &mut self,
        probe_id: i64,
        at: Timestamp,
        heating: bool,
    ) -> Result<(), Infallible> {
        for p in self.probes.iter_mut().filter(|p| p["id"] == probe_id) {
            p["returned_at"] = json!(at);
            p["returned_heating"] = json!(heating);
        }
        Ok(())
    }

    async fn save_probe_outcome(
        &mut self,
        probe_id: i64,
        outcome: Outcome,
    ) -> Result<(), Infallible> {
        for p in self.probes.iter_mut().filter(|p| p["id"] == probe_id) {
            p["outcome"] = json!(outcome.code());
        }
        Ok(())
    }

    async fn matter_config(&mut self) -> Result<String, Infallible> {
        Ok(get(&self.world["matter_config"]))
    }

    async fn record_command(&mut self, command: Command) {
        self.commands.push(command);
    }

    async fn record_decision(&mut self, decision: Decision) {
        self.decisions.push(decision);
    }

    async fn record_notice(&mut self, notice: &Notice) {
        self.notices.push(notice.clone());
    }
}

/// Writes down what would leave. `plan`: topics that refuse or raise.
#[derive(Default)]
pub struct Recorder {
    pub primary: bool,
    pub generation: Option<u64>,
    pub plan: BTreeMap<String, String>,
    pub meross_mode: String,
    pub rejection: Option<String>,
    pub publications: Vec<(Link, Publication)>,
    pub meross: Vec<(String, String)>,
    pub invalidated: usize,
    pub leader_answer: Option<Arc<AtomicBool>>,
    /// Commands that left although the last answer about leadership was "no".
    pub sent_as_standby: usize,
    pub durable: Option<Arc<Mutex<Durable>>>,
    /// Per command that left: its target, whether a transaction was open and the committed rows.
    pub at_send: Vec<(String, bool, BTreeMap<i64, EmergencyRow>)>,
    /// Whether a transaction was open when the Matter configuration left.
    pub matter_sent_open: Option<bool>,
}

impl Recorder {
    fn watch_durable(&mut self, target: &str) {
        if let Some(durable) = &self.durable {
            let durable = durable.lock().unwrap();
            self.at_send
                .push((target.to_owned(), durable.open, durable.rows.clone()));
        }
    }

    fn watch_leader(&mut self) {
        if let Some(answer) = &self.leader_answer
            && !answer.load(Ordering::SeqCst)
        {
            self.sent_as_standby += 1;
        }
    }
}

impl Out for Recorder {
    fn has_primary(&self) -> bool {
        self.primary
    }

    fn external_generation(&self) -> Option<u64> {
        self.generation
    }

    async fn publish(&mut self, link: Link, publication: Publication) -> Result<bool, SendError> {
        if publication.switches {
            self.watch_leader();
            self.watch_durable(&publication.topic);
        }
        if publication.topic.ends_with("/matter/config")
            && let Some(durable) = &self.durable
        {
            self.matter_sent_open = Some(durable.lock().unwrap().open);
        }
        let answer = self.plan.get(&publication.topic).cloned();
        self.publications.push((link, publication));
        match answer.as_deref() {
            Some("raise") => Err(SendError("boom".to_owned())),
            other => Ok(other != Some("refuse")),
        }
    }

    fn meross_available(&self) -> bool {
        self.meross_mode != "absent"
    }

    fn meross_rejection(&self) -> Option<String> {
        self.rejection.clone()
    }

    async fn meross_toggle(
        &mut self,
        device_uuid: &str,
        payload: Json,
    ) -> Result<MerossAnswer, MerossFault> {
        self.watch_leader();
        self.watch_durable(device_uuid);
        let text = payload.dumps();
        self.meross.push((device_uuid.to_owned(), text.clone()));
        let sent: Value = serde_json::from_str(&text).unwrap();
        let fault = |message: &str, session| {
            Err(MerossFault {
                message: message.to_owned(),
                session,
            })
        };
        let onoff = sent["togglex"]["onoff"].as_i64().unwrap();
        Ok(MerossAnswer {
            method: match self.meross_mode.as_str() {
                "device_error" => return fault("Geraet schweigt", false),
                "connect_error" => return fault("refused", true),
                "error_method" => Some("ERROR".to_owned()),
                "no_method" => None,
                _ => Some("SETACK".to_owned()),
            },
            togglex: match self.meross_mode.as_str() {
                "echo" => Some((json!(0), json!(onoff))),
                "mismatch" => Some((json!(0), json!(1 - onoff))),
                "partial" => Some((json!("0"), Value::Null)),
                _ => None,
            },
        })
    }

    fn invalidate_meross(&mut self) {
        self.invalidated += 1;
    }
}
