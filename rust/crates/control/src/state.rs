//! Everything the rules remember between two events. The field names are those of the database
//! columns. The state can be written out and read back, which is what a restart is.

use std::collections::{BTreeMap, BTreeSet};

use serde::{Deserialize, Serialize};
use thermoctl_types::{Decimal, ReasonCode, SensorStatus, Timestamp};

use crate::codes::codes;
use crate::config::Configuration;
use crate::emergency::cycle::{CycleSource, CycleState, Phase};
use crate::emergency::stage::Stage;
use crate::pi::{PiCode, PiState};
use crate::schedule::{Override, Vacation};
use crate::storage::stored;

codes!(Controller {
    Hysteresis = "hysteresis",
    Pi = "pi",
});

/// `zone_state`
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ZoneState {
    pub temperature_c: Option<Decimal>,
    pub measured_at: Option<Timestamp>,
    pub sensor_status: SensorStatus,
    pub sensor_stuck: bool,
    pub window_open: Option<bool>,
    pub window_open_since: Option<Timestamp>,
    pub window_alarm: Option<bool>,
    pub window_alarm_previous_known: Option<bool>,
    pub window_open_by_temperature: bool,
    pub window_virtual_since: Option<Timestamp>,
    pub window_temp_drop_recovered_at: Option<Timestamp>,
    pub window_temp_drop_silence_until: Option<Timestamp>,
    pub last_regular_heat_at: Option<Timestamp>,
    /// `last_regular_heat_at` no longer has to be derived from the decisions.
    pub regular_heat_history_compacted: bool,
    pub valve_protection_started_at: Option<Timestamp>,
    pub last_valve_protection_at: Option<Timestamp>,
    pub pi_integral: Decimal,
    pub pi_last_evaluated_at: Option<Timestamp>,
    pub pi_setpoint_context_key: Option<String>,
    pub pi_last_control_armed: Option<bool>,
    pub pi_window_started_at: Option<Timestamp>,
    pub pi_window_duty: Option<Decimal>,
    pub pi_time_balance_seconds: Decimal,
    pub pi_last_switch_at: Option<Timestamp>,
    pub pi_last_switch_heating: Option<bool>,
    pub pi_awaiting_boundary_until: Option<Timestamp>,
    pub pi_last_reset_reason: Option<PiCode>,
}

impl ZoneState {
    pub(crate) fn new(sensor_status: SensorStatus) -> Self {
        Self {
            temperature_c: None,
            measured_at: None,
            sensor_status,
            sensor_stuck: false,
            window_open: None,
            window_open_since: None,
            window_alarm: None,
            window_alarm_previous_known: None,
            window_open_by_temperature: false,
            window_virtual_since: None,
            window_temp_drop_recovered_at: None,
            window_temp_drop_silence_until: None,
            last_regular_heat_at: None,
            regular_heat_history_compacted: false,
            valve_protection_started_at: None,
            last_valve_protection_at: None,
            pi_integral: Decimal::new(0, -6),
            pi_last_evaluated_at: None,
            pi_setpoint_context_key: None,
            pi_last_control_armed: None,
            pi_window_started_at: None,
            pi_window_duty: None,
            pi_time_balance_seconds: Decimal::new(0, -6),
            pi_last_switch_at: None,
            pi_last_switch_heating: None,
            pi_awaiting_boundary_until: None,
            pi_last_reset_reason: None,
        }
    }

    /// Rounds to the columns. A value equal to the stored one is not written, so a stored
    /// "-0.00" outlives a new zero.
    pub(crate) fn store(&mut self, previous: Option<&Self>) {
        let write = |new: Decimal, old: Option<Decimal>, places: usize| {
            old.filter(|old| *old == new)
                .unwrap_or_else(|| stored(new, places))
        };
        let old = previous.and_then(|state| state.temperature_c);
        self.temperature_c = self.temperature_c.map(|new| write(new, old, 2));
        let old = previous.map(|state| state.pi_integral);
        self.pi_integral = write(self.pi_integral, old, 6);
        let old = previous.and_then(|state| state.pi_window_duty);
        self.pi_window_duty = self.pi_window_duty.map(|new| write(new, old, 6));
        let old = previous.map(|state| state.pi_time_balance_seconds);
        self.pi_time_balance_seconds = write(self.pi_time_balance_seconds, old, 6);
    }

    pub(crate) fn clear_pi(&mut self) {
        self.pi_integral = Decimal::ZERO;
        self.pi_last_control_armed = None;
        self.pi_awaiting_boundary_until = None;
        self.pi_last_evaluated_at = None;
        self.pi_last_reset_reason = None;
        self.clear_modulator();
    }

    fn clear_modulator(&mut self) {
        self.pi_setpoint_context_key = None;
        self.pi_window_started_at = None;
        self.pi_window_duty = None;
        self.pi_time_balance_seconds = Decimal::ZERO;
        self.pi_last_switch_at = None;
        self.pi_last_switch_heating = None;
    }

    /// Writes a reset. A wait for a window boundary that is still pending is never shortened.
    pub(crate) fn write_pi_reset(&mut self, reset: PiState, now: Timestamp) {
        self.clear_modulator();
        self.pi_integral = reset.integral;
        self.pi_last_evaluated_at = Some(now);
        self.pi_last_reset_reason = reset.last_reset_reason;
        self.pi_awaiting_boundary_until = self
            .pi_awaiting_boundary_until
            .filter(|wait| *wait > now)
            .max(reset.awaiting_boundary_until);
    }
}

/// `zone_sensor_failure_state`
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct SensorFailureState {
    pub episode_id: Option<i64>,
    pub stage: Stage,
    pub failure_started_at: Option<Timestamp>,
    /// Set while a replacement is being tracked on the way back.
    pub active_source_device_id: Option<i64>,
    pub source_measured_at: Option<Timestamp>,
    pub recovery_started_at: Option<Timestamp>,
    pub last_counted_measurement_at: Option<Timestamp>,
    pub recovery_sample_count: i64,
    pub handover_due_signalled: bool,
}

/// `actuator_emergency_state`, without the columns only a publisher writes.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ActuatorState {
    pub episode_id: i64,
    pub simulated_phase: Option<Phase>,
    pub simulated_phase_deadline_at: Option<Timestamp>,
    pub simulated_on_seconds: Option<i64>,
    pub simulated_off_seconds: Option<i64>,
    pub simulated_cycle_source: Option<CycleSource>,
    pub simulated_warm_locked: Option<bool>,
    pub simulated_handover_attempted_at: Option<Timestamp>,
    pub simulated_last_command_state: Option<bool>,
    pub simulated_last_command_at: Option<Timestamp>,
    /// What the publisher last sent to the relay with success in this emergency.
    pub last_successful_command_state: Option<bool>,
    pub last_evaluated_at: Timestamp,
    pub profile_version: i64,
}

impl ActuatorState {
    /// The start of the phase has no column of its own.
    pub(crate) fn cycle(&self) -> Option<CycleState> {
        let phase = self.simulated_phase?;
        let phase_deadline = self.simulated_phase_deadline_at?;
        let on_seconds = self.simulated_on_seconds?;
        let off_seconds = self.simulated_off_seconds?;
        let duration = match phase {
            Phase::On => on_seconds,
            Phase::Off => off_seconds,
        };
        Some(CycleState {
            phase,
            phase_started_at: crate::clock::shift(phase_deadline, -duration),
            phase_deadline,
            source: self.simulated_cycle_source?,
            on_seconds,
            off_seconds,
            warm_locked: self.simulated_warm_locked?,
        })
    }

    pub(crate) fn set_cycle(&mut self, cycle: Option<&CycleState>) {
        self.simulated_phase = cycle.map(|c| c.phase);
        self.simulated_phase_deadline_at = cycle.map(|c| c.phase_deadline);
        self.simulated_on_seconds = cycle.map(|c| c.on_seconds);
        self.simulated_off_seconds = cycle.map(|c| c.off_seconds);
        self.simulated_cycle_source = cycle.map(|c| c.source);
        self.simulated_warm_locked = cycle.map(|c| c.warm_locked);
    }
}

/// The part of a past decision later cycles look at.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub struct PastDecision {
    pub decided_at: Timestamp,
    pub id: i64,
    pub would_heat: bool,
    pub effective_controller: Controller,
    pub outcome_code: ReasonCode,
}

/// A requested change of the integral, taken over by the next cycle.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub struct PiRequest {
    pub reason: PiCode,
    pub integral: Decimal,
}

/// The part of a zone a failed cycle leaves unchanged.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct ZoneMemory {
    pub zone_state: Option<ZoneState>,
    pub sensor_failure: Option<SensorFailureState>,
    /// By the id of the device assignment.
    pub actuators: BTreeMap<i64, ActuatorState>,
    pub pi_request: Option<PiRequest>,
}

/// The decisions of one zone, ordered by time and id.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct History(Vec<PastDecision>);

impl History {
    pub(crate) fn insert(&mut self, decision: PastDecision) {
        let key = (decision.decided_at, decision.id);
        let place = self
            .0
            .partition_point(|past| (past.decided_at, past.id) < key);
        self.0.insert(place, decision);
    }

    pub(crate) fn remove_from(&mut self, first_id: i64) {
        self.0.retain(|past| past.id < first_id);
    }

    pub(crate) fn forget_before(&mut self, limit: Timestamp) {
        self.0.retain(|past| past.decided_at >= limit);
    }

    pub(crate) fn newest_first(&self) -> impl Iterator<Item = &PastDecision> {
        self.0.iter().rev()
    }

    pub(crate) fn oldest(&self) -> Option<&PastDecision> {
        self.0.first()
    }

    /// The newest decision and the first one of the run it belongs to. The run also begins at a
    /// return from emergency operation: before it the relay followed another plan.
    pub(crate) fn current_run(&self) -> Option<(&PastDecision, &PastDecision)> {
        let newest = self.0.last()?;
        let mut first = newest;
        for past in self.newest_first() {
            if past.would_heat != newest.would_heat {
                break;
            }
            first = past;
            if past.outcome_code == ReasonCode::EmergencyReturn {
                break;
            }
        }
        Some((newest, first))
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Reading<T> {
    pub measured_at: Timestamp,
    pub value: Option<T>,
}

/// The readings of one kind of one device, ordered by time and arrival.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Series<T>(Vec<Reading<T>>);

impl<T> Default for Series<T> {
    fn default() -> Self {
        Self(Vec::new())
    }
}

impl<T> Series<T> {
    pub(crate) fn insert(&mut self, reading: Reading<T>) {
        let place = self
            .0
            .partition_point(|known| known.measured_at <= reading.measured_at);
        self.0.insert(place, reading);
    }

    pub(crate) fn forget_before(&mut self, limit: Timestamp) {
        self.0.retain(|reading| reading.measured_at >= limit);
    }

    pub(crate) fn until(&self, moment: Timestamp) -> &[Reading<T>] {
        &self.0[..self.0.partition_point(|r| r.measured_at <= moment)]
    }

    pub(crate) fn between(&self, from: Timestamp, until: Timestamp) -> &[Reading<T>] {
        let readings = self.until(until);
        &readings[readings.partition_point(|r| r.measured_at < from)..]
    }
}

/// What is known about a device.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct DeviceMemory {
    pub temperatures: Series<Decimal>,
    pub contacts: Series<bool>,
    /// The last attempt to write a room temperature to it.
    pub last_external_write_at: Option<Timestamp>,
    /// The last executed switch command; its state is unknown if the payload was unreadable.
    pub last_switch: Option<(Timestamp, Option<bool>)>,
    /// Readings already compared with the wall sensor.
    pub compared: BTreeSet<Timestamp>,
}

/// The ids given out last.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct Counters {
    pub decision: i64,
    pub episode: i64,
    pub zone_override: i64,
    pub vacation: i64,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct State {
    pub(crate) counters: Counters,
    pub(crate) zones: BTreeMap<i64, ZoneMemory>,
    pub(crate) history: BTreeMap<i64, History>,
    pub(crate) devices: BTreeMap<i64, DeviceMemory>,
    pub(crate) overrides: Vec<Override>,
    pub(crate) vacations: Vec<Vacation>,
}

impl State {
    pub fn zone(&self, zone_id: i64) -> Option<&ZoneMemory> {
        self.zones.get(&zone_id)
    }

    pub fn overrides(&self) -> &[Override] {
        &self.overrides
    }

    pub fn vacations(&self) -> &[Vacation] {
        &self.vacations
    }

    pub(crate) fn forget_removed(&mut self, configuration: &Configuration) {
        let zones = &configuration.zones;
        self.zones.retain(|id, _| zones.contains_key(id));
        self.history.retain(|id, _| zones.contains_key(id));
        self.overrides
            .retain(|entry| zones.contains_key(&entry.zone_id));
        for (id, memory) in &mut self.zones {
            let devices = &zones[id].devices;
            memory
                .actuators
                .retain(|id, _| devices.iter().any(|assignment| assignment.id == *id));
        }
    }
}
