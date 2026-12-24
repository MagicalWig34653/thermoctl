//! What publishing expects from the database (`thermoctl-db`).
//!
//! Every method answers from the current database state; nothing is cached on this side. The
//! rules that decide what is sent live in this crate, so a store only loads and saves rows.
//! Values that the control rules compute (setpoint, next switch, parameters, emergency profile,
//! outdoor temperature) come ready from the store, which computes them with `thermoctl-control`.
//!
//! Requirements on an implementation:
//!
//! - [`Store::is_leader`] compares the cluster claim with the database clock on every call; a
//!   missing claim row means leader.
//! - [`Store::commit`] makes everything written so far durable and closes the transaction. It
//!   is called before every wait for the network.
//! - Writing a command log entry, a decision or a fault notice never fails towards the caller:
//!   an error is logged and swallowed, and the rest of the transaction stays usable.
//! - [`Store::record_notice`] writes the audit entry with the action
//!   `notification.sent` or `notification.suppressed` (`services/notice_routing.py`).
//! - Lists are ordered as documented per method; the order decides the order on the wire.

use std::collections::{BTreeMap, BTreeSet};

use thermoctl_control::config::ThermostatMode;
use thermoctl_control::emergency::cycle::{CycleProfile, CycleSource, OutdoorSample, Phase};
use thermoctl_types::{Decimal, Timestamp};

use crate::classes::PropertyDescription;

#[derive(Debug, Clone, Copy)]
pub struct Settings {
    pub control_armed: bool,
    pub shadow_interval_seconds: i64,
}

#[derive(Debug, Clone)]
pub struct Zone {
    pub id: i64,
    pub name: String,
    pub operating_mode: String,
}

#[derive(Debug, Clone)]
pub struct Mode {
    pub id: i64,
    pub name: String,
}

/// Everything published or sent for one zone at one moment.
#[derive(Debug, Clone)]
pub struct ZoneView {
    /// From the stored zone state.
    pub temperature_c: Option<Decimal>,
    pub sensor_status: Option<String>,
    pub window_open: bool,
    pub window_open_by_temperature: bool,
    /// The resolved setpoint and why.
    pub setpoint_c: Decimal,
    pub setpoint_reason: String,
    pub frost_protection_c: Decimal,
    pub next_switch: Option<Timestamp>,
    pub override_active: bool,
    /// `would_heat` and `reason` of the latest decision.
    pub latest_decision: Option<(bool, String)>,
    /// The latest decision that flipped `would_heat`.
    pub last_switch: Option<Timestamp>,
    /// Stored setpoint per mode id.
    pub mode_setpoints: BTreeMap<i64, Decimal>,
    /// The effective control parameters as Python writes them, keyed by name.
    pub parameters: BTreeMap<String, String>,
}

#[derive(Debug, Clone)]
pub struct Property {
    pub description: PropertyDescription,
    pub last_value_text: Option<String>,
    pub last_value_number: Option<Decimal>,
    pub last_value_at: Option<Timestamp>,
}

#[derive(Debug, Clone)]
pub struct Device {
    pub id: i64,
    pub external_id: String,
    pub is_external_zigbee: bool,
    pub name: String,
    /// Code of the integration, for example `zigbee2mqtt`.
    pub integration: String,
    pub capabilities: BTreeSet<String>,
    pub properties: Vec<Property>,
    /// Zones in which the device is an actuator, ordered by zone name and id.
    pub actuator_zones: Vec<(i64, String)>,
    pub is_controller: bool,
}

impl Device {
    pub fn property(&self, name: &str) -> Option<&Property> {
        self.properties.iter().find(|p| p.description.name == name)
    }

    pub fn writable(&self, name: &str) -> Option<&Property> {
        self.property(name).filter(|p| p.description.is_writable)
    }

    pub fn can(&self, capability: &str) -> bool {
        self.capabilities.contains(capability)
    }
}

/// One actuator assignment of a zone.
#[derive(Debug, Clone)]
pub struct Actuator {
    pub zone_device_id: i64,
    pub thermostat_mode: ThermostatMode,
    pub device: Device,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ChannelValue {
    Number(Decimal),
    Text(String),
}

/// A controller channel of direction `write`, with the value it would send now.
#[derive(Debug, Clone)]
pub struct WriteChannel {
    pub id: i64,
    pub device_id: i64,
    pub property_name: String,
    pub kind: String,
    pub value: Option<ChannelValue>,
}

/// The sensor failure state of a zone that has one.
#[derive(Debug, Clone, Copy)]
pub struct FailureState {
    pub episode_id: Option<i64>,
    /// Stage `notbetrieb` or `rueckkehrpruefung`.
    pub emergency: bool,
    /// Stage `ersatzquelle`: the zone regulates on a thermostat's own reading.
    pub on_replacement: bool,
}

impl FailureState {
    pub fn of(episode_id: Option<i64>, stage: &str) -> Self {
        Self {
            episode_id,
            emergency: matches!(stage, "notbetrieb" | "rueckkehrpruefung"),
            on_replacement: stage == "ersatzquelle",
        }
    }
}

#[derive(Debug, Clone)]
pub struct EmergencyInputs {
    pub setpoint_c: Decimal,
    pub profile: CycleProfile,
    pub profile_version: i64,
    pub outdoor: OutdoorSample,
    pub min_on_seconds: i64,
    pub min_off_seconds: i64,
}

/// The armed emergency bookkeeping of one actuator assignment (`actuator_emergency_state`).
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct EmergencyRow {
    pub zone_device_id: i64,
    pub armed_episode_id: Option<i64>,
    pub phase: Option<Phase>,
    pub phase_deadline_at: Option<Timestamp>,
    pub on_seconds: Option<i64>,
    pub off_seconds: Option<i64>,
    pub cycle_source: Option<CycleSource>,
    pub warm_locked: Option<bool>,
    pub handover_attempted_at: Option<Timestamp>,
    pub handover_result: Option<Outcome>,
    pub handover_previous_operating_mode: Option<String>,
    pub restore_attempted_at: Option<Timestamp>,
    pub restore_result: Option<Outcome>,
    pub last_successful_command_state: Option<bool>,
    pub last_successful_command_at: Option<Timestamp>,
    /// Version of the profile the episode started with; read only.
    pub profile_version: i64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Outcome {
    Executed,
    Suppressed,
    Failed,
    NoCommand,
}

impl Outcome {
    /// The code in `command_outcome`.
    pub fn code(self) -> &'static str {
        match self {
            Self::Executed => "executed",
            Self::Suppressed => "suppressed",
            Self::Failed => "failed",
            Self::NoCommand => "decided_no_command",
        }
    }
}

/// An entry of the command log (`device_command`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Command {
    pub sent_at: Timestamp,
    pub source: String,
    pub zone_id: i64,
    pub zone_name: String,
    pub device_id: i64,
    pub device_name: String,
    pub command: &'static str,
    pub payload: String,
    pub outcome: Outcome,
    pub error: Option<String>,
    pub reason: String,
}

/// An `actuator_decision` row. `simulated` is always false here.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Decision {
    pub episode_id: Option<i64>,
    pub zone_device_id: i64,
    pub zone_name: String,
    pub device_name: String,
    pub decided_at: Timestamp,
    pub action: String,
    pub reason_code: String,
    pub reason: String,
    pub phase: Option<Phase>,
    pub phase_deadline_at: Option<Timestamp>,
    pub cycle_source: Option<CycleSource>,
    pub on_seconds: Option<i64>,
    pub off_seconds: Option<i64>,
    pub outdoor_c: Option<Decimal>,
    pub profile_version: i64,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Notice {
    pub key: String,
    /// `stoerung` or `entwarnung`.
    pub severity: &'static str,
    pub title: String,
    pub text: String,
    pub kind: &'static str,
}

/// The latest remote output test (`control_probe`) of a device in a zone.
#[derive(Debug, Clone)]
pub struct Probe {
    pub id: i64,
    pub started_at: Timestamp,
    pub ends_at: Timestamp,
    pub returned_at: Option<Timestamp>,
    pub returned_heating: Option<bool>,
    pub person: String,
}

pub trait Store: Send {
    type Error: std::error::Error;

    /// `None` before the setup is finished.
    fn settings(&mut self) -> impl Future<Output = Result<Option<Settings>, Self::Error>> + Send;
    fn is_leader(&mut self) -> impl Future<Output = Result<bool, Self::Error>> + Send;
    fn commit(&mut self) -> impl Future<Output = Result<(), Self::Error>> + Send;

    /// By id.
    fn zones(&mut self) -> impl Future<Output = Result<Vec<Zone>, Self::Error>> + Send;
    /// By sort order.
    fn modes(&mut self) -> impl Future<Output = Result<Vec<Mode>, Self::Error>> + Send;
    /// Zone ids the audit log records as deleted.
    fn deleted_zones(&mut self) -> impl Future<Output = Result<BTreeSet<i64>, Self::Error>> + Send;
    fn zone_view(
        &mut self,
        zone_id: i64,
        now: Timestamp,
    ) -> impl Future<Output = Result<ZoneView, Self::Error>> + Send;
    /// The current outdoor temperature, if there is one.
    fn outdoor_temperature(
        &mut self,
        now: Timestamp,
    ) -> impl Future<Output = Result<Option<Decimal>, Self::Error>> + Send;

    /// All actuator assignments of the zone, by sort order and assignment id.
    fn actuators(
        &mut self,
        zone_id: i64,
    ) -> impl Future<Output = Result<Vec<Actuator>, Self::Error>> + Send;
    fn device(
        &mut self,
        device_id: i64,
    ) -> impl Future<Output = Result<Option<Device>, Self::Error>> + Send;
    /// Ids of the external Zigbee devices whose `external_id` starts with `prefix`.
    fn external_devices(
        &mut self,
        prefix: &str,
    ) -> impl Future<Output = Result<Vec<i64>, Self::Error>> + Send;
    /// All write channels, in the order of the table.
    fn write_channels(
        &mut self,
        now: Timestamp,
    ) -> impl Future<Output = Result<Vec<WriteChannel>, Self::Error>> + Send;

    /// Zones that have a sensor failure state.
    fn failure_states(
        &mut self,
    ) -> impl Future<Output = Result<BTreeMap<i64, FailureState>, Self::Error>> + Send;
    fn emergency_inputs(
        &mut self,
        zone_id: i64,
        now: Timestamp,
    ) -> impl Future<Output = Result<EmergencyInputs, Self::Error>> + Send;
    fn emergency_row(
        &mut self,
        zone_device_id: i64,
    ) -> impl Future<Output = Result<Option<EmergencyRow>, Self::Error>> + Send;
    fn save_emergency_row(
        &mut self,
        row: &EmergencyRow,
    ) -> impl Future<Output = Result<(), Self::Error>> + Send;
    /// Time and payload of the last executed `switch` command of the device, including one
    /// recorded in this cycle.
    fn last_executed_switch(
        &mut self,
        device_id: i64,
    ) -> impl Future<Output = Result<Option<(Timestamp, String)>, Self::Error>> + Send;

    /// The latest probe of the device in the zone that has started, and the zone's minimum
    /// off time (the larger of the hysteresis and the PI value).
    fn probe(
        &mut self,
        zone_id: i64,
        device_id: i64,
        now: Timestamp,
    ) -> impl Future<Output = Result<Option<(Probe, i64)>, Self::Error>> + Send;
    fn save_probe_return(
        &mut self,
        probe_id: i64,
        at: Timestamp,
        heating: bool,
    ) -> impl Future<Output = Result<(), Self::Error>> + Send;
    fn save_probe_outcome(
        &mut self,
        probe_id: i64,
        outcome: Outcome,
    ) -> impl Future<Output = Result<(), Self::Error>> + Send;

    /// The published Matter configuration, as compact ASCII JSON.
    fn matter_config(&mut self) -> impl Future<Output = Result<String, Self::Error>> + Send;

    fn record_command(&mut self, command: Command) -> impl Future<Output = ()> + Send;
    fn record_decision(&mut self, decision: Decision) -> impl Future<Output = ()> + Send;
    fn record_notice(&mut self, notice: &Notice) -> impl Future<Output = ()> + Send;
}
