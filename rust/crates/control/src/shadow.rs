//! One control cycle over all zones (`thermoctl/services/shadow_run.py`).

mod controller;
mod failure;
pub mod outcome;

pub(crate) use failure::relays;

use thermoctl_types::{Decimal, ReasonCode, SensorStatus, Timestamp};

use crate::RuleError;
use crate::clock::{DAY, MINUTE, elapsed, seconds, whole_seconds};
use crate::config::{Configuration, DeviceRole, ThermostatMode, Zone};
use crate::decision::{ControlParameters, Situation, decide};
use crate::emergency::stage::Stage;
use crate::ingest;
use crate::schedule::{
    Setpoint, frost_setpoint, resolved_setpoint, running_override, running_vacation,
};
use crate::solar::{HourlyForecast, reduction, sun_expected};
use crate::state::{Controller, History, PastDecision, State, ZoneMemory, ZoneState};
use crate::text::difference_with;
use controller::PiSituation;
use outcome::{ControllerReport, DecisionRecord, Outcome, ZoneFailure};

/// What is the same for every zone of a cycle.
struct Cycle<'a> {
    configuration: &'a Configuration,
    now: Timestamp,
    forecast: Option<&'a [HourlyForecast]>,
}

/// One zone at work. Its memory and its counters are copies: a failing zone leaves no trace.
struct ZoneCycle<'a> {
    cycle: &'a Cycle<'a>,
    zone: &'a Zone,
    parameter: ControlParameters,
    state: &'a State,
    history: &'a mut History,
    zone_state: ZoneState,
    memory: ZoneMemory,
    last_decision_id: i64,
    last_episode_id: i64,
    outcome: Outcome,
}

pub(crate) fn run(
    configuration: &Configuration,
    state: &mut State,
    forecast: Option<&[HourlyForecast]>,
    now: Timestamp,
) -> Outcome {
    let cycle = Cycle {
        configuration,
        now,
        forecast,
    };
    let mut outcome = Outcome::default();
    for zone in configuration.zones.values() {
        let memory = state.zones.get(&zone.id).cloned().unwrap_or_default();
        let Some(zone_state) = memory.zone_state.clone() else {
            continue; // `ingest::advance` has not seen the zone yet
        };
        let mut history = state.history.remove(&zone.id).unwrap_or_default();
        let first_new_id = state.counters.decision + 1;
        let mut work = ZoneCycle {
            cycle: &cycle,
            zone,
            parameter: configuration.parameters(zone),
            state,
            history: &mut history,
            zone_state,
            memory,
            last_decision_id: state.counters.decision,
            last_episode_id: state.counters.episode,
            outcome: Outcome::default(),
        };
        match work.run() {
            Ok(()) => {
                let ZoneCycle {
                    mut zone_state,
                    mut memory,
                    last_decision_id,
                    last_episode_id,
                    outcome: zone_outcome,
                    ..
                } = work;
                zone_state.store(memory.zone_state.as_ref());
                memory.zone_state = Some(zone_state);
                state.counters.decision = last_decision_id;
                state.counters.episode = last_episode_id;
                state.zones.insert(zone.id, memory);
                for comparison in &zone_outcome.source_comparisons {
                    let device = state.devices.entry(comparison.device_id).or_default();
                    device.compared.insert(comparison.measured_at);
                }
                outcome.append(zone_outcome);
            }
            Err(error) => {
                history.remove_from(first_new_id);
                outcome.failed_zones.push(ZoneFailure {
                    zone_id: zone.id,
                    error: error.to_string(),
                });
            }
        }
        state.history.insert(zone.id, history);
    }
    outcome
}

/// Lowers the setpoint for an expected sun, before the decision sees it. The last value is the
/// applied reduction.
fn with_solar_setback(
    cycle: &Cycle,
    zone: &Zone,
    parameter: &ControlParameters,
    setpoint: &Setpoint,
    frost_c: Decimal,
) -> (Decimal, String, Option<Decimal>) {
    let hours = cycle.configuration.settings.solar_setback_lookahead_hours;
    let applied = cycle
        .forecast
        .filter(|forecast| sun_expected(forecast, cycle.now, hours.into()))
        .and_then(|_| {
            reduction(
                setpoint.temperature_c,
                frost_c,
                zone.solar_gain_factor,
                parameter.solar_setback_max_k,
            )
        });
    let Some(reduction) = applied else {
        return (setpoint.temperature_c, setpoint.reason.clone(), None);
    };
    let reason = format!(
        "{} Sonnenabsenkung: {} wegen erwarteter Sonneneinstrahlung in den nächsten {hours} \
         Stunden.",
        setpoint.reason,
        difference_with(-reduction, 1),
    );
    (setpoint.temperature_c - reduction, reason, Some(reduction))
}

/// Ends a protection run that is over and tells whether a new one is due and whether one was
/// active until now. The cycle that ends a run still counts as active, or its on-state would
/// pass for ordinary heating.
fn advance_valve_protection(
    zone: &Zone,
    state: &mut ZoneState,
    history: &History,
    now: Timestamp,
) -> (bool, bool) {
    let duration = seconds(i64::from(zone.valve_protection_duration_minutes) * MINUTE);
    let started_at = state.valve_protection_started_at;
    if started_at.is_some_and(|started_at| elapsed(started_at, now) >= duration) {
        state.valve_protection_started_at = None;
        state.last_valve_protection_at = Some(now);
    }
    if !state.regular_heat_history_compacted {
        state.last_regular_heat_at = history
            .newest_first()
            .find(|past| past.would_heat && past.outcome_code != ReasonCode::ValveProtection)
            .map(|past| past.decided_at);
        state.regular_heat_history_compacted = true;
    }
    let last_movement = zone
        .created_at
        .max(state.last_regular_heat_at.unwrap_or(zone.created_at))
        .max(state.last_valve_protection_at.unwrap_or(zone.created_at));
    let interval = seconds(i64::from(zone.valve_protection_interval_days) * DAY);
    (
        elapsed(last_movement, now) >= interval,
        started_at.is_some(),
    )
}

fn remember_heating(state: &mut ZoneState, heating: bool, reason_code: ReasonCode, now: Timestamp) {
    if reason_code == ReasonCode::ValveProtection {
        state.valve_protection_started_at = state.valve_protection_started_at.or(Some(now));
    } else if heating && reason_code != ReasonCode::BlockedMinimumDuration {
        state.valve_protection_started_at = None;
        state.last_regular_heat_at = Some(now);
    }
}

impl ZoneCycle<'_> {
    fn record(&mut self, mut decision: DecisionRecord) {
        self.last_decision_id += 1;
        decision.id = self.last_decision_id;
        decision.store();
        self.history.insert(PastDecision {
            decided_at: decision.decided_at,
            id: decision.id,
            would_heat: decision.would_heat,
            effective_controller: decision.controller.effective_controller,
            outcome_code: decision.outcome_code,
        });
        self.outcome.decisions.push(decision);
    }

    /// The minimum durations continue from what the relay really did during the emergency. Only
    /// with exactly one relay is there one answer.
    fn record_return_from_emergency(&mut self) {
        let relays = failure::relays(self.cycle.configuration, self.zone);
        let [relay] = relays[..] else { return };
        let Some(on) = self
            .memory
            .actuators
            .get(&relay)
            .and_then(|actuator| actuator.last_successful_command_state)
        else {
            return;
        };
        self.record(DecisionRecord {
            id: 0,
            zone_id: self.zone.id,
            decided_at: self.cycle.now,
            temperature_c: None,
            setpoint_c: None,
            setpoint_reason: String::new(),
            scheduled_setpoint_c: None,
            solar_setback_k: None,
            would_heat: on,
            previous_would_heat: None,
            outcome_code: ReasonCode::EmergencyReturn,
            reason: format!(
                "Rückkehr aus dem Notbetrieb: realer Schaltzustand ({}) übernommen \
                 -- Grundlage für die Mindestschaltdauer.",
                if on { "ein" } else { "aus" }
            ),
            controller: ControllerReport::new(Controller::Hysteresis),
        });
    }

    fn run(&mut self) -> Result<(), RuleError> {
        let Cycle {
            configuration, now, ..
        } = *self.cycle;
        let zone = self.zone;
        let zone_state = &self.zone_state;
        let window_open = zone_state.window_open == Some(true);
        let window_open_by_temperature = zone_state.window_open_by_temperature;
        let window_closed_for_s = match zone_state.window_open {
            Some(false) => ingest::window_closed_for(self.state, zone, now),
            _ => None,
        };
        let mut measured_c = zone_state.temperature_c;
        let mut sensor_status = zone_state.sensor_status;

        let zone_override = running_override(&self.state.overrides, zone.id, now);
        let vacation = running_vacation(&self.state.vacations, now);
        let setpoint = resolved_setpoint(configuration, zone, zone_override, vacation, now);
        let frost_c = frost_setpoint(configuration, zone);

        // Before the history is read: the way back adds to it.
        let failure = self.advance_sensor_failure()?;
        let stage = failure
            .as_ref()
            .map_or(Stage::Normal, |failure| failure.stage);
        let replacement = failure
            .as_ref()
            .and_then(|failure| failure.replacement.as_ref());
        if let Some(replacement) = replacement {
            measured_c = replacement.temperature_c;
            sensor_status = SensorStatus::Ok;
        }
        if failure.as_ref().is_some_and(|failure| failure.ended) {
            self.record_return_from_emergency();
        }
        if !stage.is_emergency() {
            // The publisher of Python clears it after the cycle that read it.
            for actuator in self.memory.actuators.values_mut() {
                actuator.last_successful_command_state = None;
            }
        }

        let run = self.history.current_run();
        let previous_would_heat = run.map(|(newest, _)| newest.would_heat);
        let held_for_s = run.map(|(_, first)| whole_seconds(first.decided_at, now));
        let phase_started_by = run.map(|(_, first)| first.effective_controller);
        let (setpoint_c, setpoint_reason, solar_setback_k) =
            with_solar_setback(self.cycle, zone, &self.parameter, &setpoint, frost_c);
        let (valve_protection_due, valve_protection_active) =
            advance_valve_protection(zone, &mut self.zone_state, self.history, now);
        let mut actuators = zone.devices_as(DeviceRole::Actuator).peekable();
        let on_off_actuators_only = actuators.peek().is_some()
            && actuators.all(|actuator| actuator.thermostat_mode == ThermostatMode::Controlled);

        let situation = Situation {
            measured_c,
            setpoint_c,
            setpoint_reason,
            frost_c,
            operating_mode: zone.operating_mode,
            heating_now: previous_would_heat.unwrap_or(false),
            held_for_s,
            window_open,
            window_closed_for_s,
            sensor_status,
            parameter: self.parameter.clone(),
            override_active: zone_override.is_some(),
            valve_protection_due,
            valve_protection_active,
            on_off_actuators_only,
            window_open_by_temperature,
        };
        let mut decision = decide(&situation);
        if let Some(replacement) = replacement {
            decision.reason = format!(
                "{} Ersatzquelle aktiv: {}.",
                decision.reason,
                replacement.device_name.as_deref().unwrap_or("None")
            );
        }

        let pi = self.pi_outcome(&PiSituation {
            situation: &situation,
            decision: &decision,
            setpoint: &setpoint,
            zone_override,
            vacation,
            phase_started_by,
            emergency: stage != Stage::Normal,
        })?;
        if decision.reason_code == ReasonCode::BlockedMinimumDuration
            && pi.report.effective_controller == Controller::Pi
        {
            // The hysteresis minimum does not govern PI, so its reason would be wrong here.
            decision.reason_code = if pi.heating {
                ReasonCode::Heating
            } else {
                ReasonCode::Off
            };
            decision.reason = pi.note.unwrap_or_default();
        } else if let Some(note) = pi.note {
            decision.reason = format!("{} {note}", decision.reason);
        }
        decision.heating = pi.heating;

        if let Some(failure) = &failure
            && stage.is_emergency()
        {
            self.plan_emergency_actuators(failure)?;
        }
        if replacement.is_none() && sensor_status == SensorStatus::Ok {
            let timeout = self.parameter.sensor_timeout_seconds;
            let room = ingest::zone_room(self.state, zone, now, timeout);
            if room.total_count > 1 {
                decision.reason = format!(
                    "{} Raumtemperatur: Mittelwert aus {} von {} Fühlern.",
                    decision.reason, room.usable_count, room.total_count
                );
            }
        }
        remember_heating(
            &mut self.zone_state,
            decision.heating,
            decision.reason_code,
            now,
        );
        self.record(DecisionRecord {
            id: 0,
            zone_id: zone.id,
            decided_at: now,
            temperature_c: measured_c,
            setpoint_c: Some(setpoint_c),
            setpoint_reason: situation.setpoint_reason,
            scheduled_setpoint_c: Some(setpoint.temperature_c),
            solar_setback_k,
            would_heat: decision.heating,
            previous_would_heat,
            outcome_code: decision.reason_code,
            reason: decision.reason,
            controller: pi.report,
        });
        Ok(())
    }
}
