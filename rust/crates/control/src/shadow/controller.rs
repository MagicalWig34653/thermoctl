//! What PI contributes to a decision. It may only replace the ordinary hysteresis answer; every
//! rule before it keeps its precedence.

use thermoctl_types::{Decimal, OperatingMode, ReasonCode, SensorStatus, Timestamp};

use super::ZoneCycle;
use super::outcome::{ControllerReport, DroppedRequest};
use crate::RuleError;
use crate::clock::{HOUR, shift, whole_seconds};
use crate::decision::{Decision, Situation};
use crate::feedforward::{OUTDOOR_TIMEOUT_SECONDS, feedforward_duty, smoothed_outdoor};
use crate::pi::{
    IntegratorAction, ModulatorState, PULSE_GUARD_SURPLUS_K, PiCode, PiCycleInput, PiCycleOutput,
    PiState, integral_expired_without_heating, pi_cycle, pi_eligible, reset_pi_state,
};
use crate::schedule::{Override, Setpoint, Vacation};
use crate::sensor::FUTURE_TOLERANCE_SECONDS;
use crate::state::{Controller, PiRequest, ZoneState};
use crate::text::{difference, percent};

pub(super) struct PiSituation<'a> {
    pub situation: &'a Situation,
    pub decision: &'a Decision,
    pub setpoint: &'a Setpoint,
    pub zone_override: Option<&'a Override>,
    pub vacation: Option<&'a Vacation>,
    /// The controller that began the phase the zone is in.
    pub phase_started_by: Option<Controller>,
    /// A sensor failure is being handled, even if a replacement delivers values.
    pub emergency: bool,
}

pub(super) struct PiOutcome {
    pub heating: bool,
    /// Follows the reason of the decision.
    pub note: Option<String>,
    pub report: ControllerReport,
}

/// The integral carried through a cycle in which PI does not calculate.
struct Carried {
    stored: Decimal,
    kept: Decimal,
    dropped: bool,
}

impl Carried {
    fn describe(&self, report: &mut ControllerReport, reason: PiCode) {
        report.pi_integral_before = Some(self.stored);
        report.pi_integral_after = Some(self.kept);
        report.pi_reset_reason = Some(if self.dropped {
            PiCode::NoHeating
        } else {
            reason
        });
        report.pi_integrator_action = Some(if self.dropped {
            IntegratorAction::Reset
        } else {
            IntegratorAction::Hold
        });
    }
}

/// The setpoint context, only for diagnosis.
fn context_key(pi: &PiSituation) -> Result<String, RuleError> {
    if let Some(entry) = pi.zone_override {
        return Ok(format!("override:{}", entry.id));
    }
    if let Some(vacation) = pi.vacation {
        return Ok(format!("urlaub:{}", vacation.id));
    }
    let mode_id = pi
        .setpoint
        .mode_id
        .ok_or(RuleError("a setpoint of the schedule without a mode"))?;
    Ok(format!("zeitplan:{mode_id}"))
}

/// The rule that keeps PI from deciding, if any.
///
/// Everything but valve protection is read from the situation, not from the reason code: a
/// running minimum duration hides the other codes.
fn gate(pi: &PiSituation, frost_effective: bool) -> Option<PiCode> {
    let situation = pi.situation;
    let sensor_failed =
        situation.sensor_status != SensorStatus::Ok || situation.measured_c.is_none();
    let delay = situation.parameter.window_resume_delay_seconds;
    let window_governs = situation.window_open
        || situation
            .window_closed_for_s
            .is_some_and(|closed_for| closed_for < delay);
    if sensor_failed || pi.emergency {
        Some(PiCode::SensorFailure)
    } else if window_governs && !situation.on_off_actuators_only {
        Some(PiCode::WindowOpen)
    } else if pi.decision.reason_code == ReasonCode::ValveProtection {
        Some(PiCode::ValveProtection)
    } else if frost_effective {
        Some(PiCode::Frost)
    } else {
        None
    }
}

/// A phase begun under hysteresis lasts for the hysteresis minimum, whoever decides later.
fn hysteresis_phase_holds(pi: &PiSituation) -> bool {
    let situation = pi.situation;
    let minimum = if situation.heating_now {
        situation.parameter.min_on_seconds
    } else {
        situation.parameter.min_off_seconds
    };
    pi.phase_started_by == Some(Controller::Hysteresis)
        && situation
            .held_for_s
            .is_some_and(|held_for| held_for < minimum)
}

fn load(state: &ZoneState) -> PiState {
    let held_for_s = match (state.pi_last_switch_at, state.pi_last_evaluated_at) {
        (Some(switched_at), Some(evaluated_at)) => Some(whole_seconds(switched_at, evaluated_at)),
        _ => None,
    };
    PiState {
        integral: state.pi_integral,
        last_evaluated_at: state.pi_last_evaluated_at,
        setpoint_context_key: state.pi_setpoint_context_key.clone(),
        modulator: ModulatorState {
            on: state.pi_last_switch_heating.unwrap_or(false),
            held_for_s,
            remainder_s: state.pi_time_balance_seconds,
            window_start: state.pi_window_started_at,
            frozen_duty: state.pi_window_duty,
        },
        awaiting_boundary_until: state.pi_awaiting_boundary_until,
        last_reset_reason: state.pi_last_reset_reason,
    }
}

fn save(state: &mut ZoneState, output: &PiCycleOutput, now: Timestamp) {
    let next = &output.state;
    state.pi_integral = next.integral;
    state.pi_last_evaluated_at = next.last_evaluated_at;
    state.pi_setpoint_context_key = next.setpoint_context_key.clone();
    state.pi_window_started_at = next.modulator.window_start;
    state.pi_window_duty = next.modulator.frozen_duty;
    state.pi_time_balance_seconds = next.modulator.remainder_s;
    if next.modulator.held_for_s.is_none() {
        state.pi_last_switch_at = None;
        state.pi_last_switch_heating = None;
    } else {
        state.pi_last_switch_heating = Some(next.modulator.on);
        if output.switched || state.pi_last_switch_at.is_none() {
            state.pi_last_switch_at = Some(now);
        }
    }
    state.pi_awaiting_boundary_until = next.awaiting_boundary_until;
    state.pi_last_reset_reason = next.last_reset_reason;
}

impl ZoneCycle<'_> {
    /// The PI outcome including a change of the integral somebody requested.
    pub(super) fn pi_outcome(&mut self, pi: &PiSituation) -> Result<PiOutcome, RuleError> {
        let mut request = self.memory.pi_request.take();
        let previous = self.zone_state.pi_integral;
        if let Some(waiting) = request {
            if self.parameter.pi_enabled {
                self.zone_state.pi_integral = waiting.integral;
            } else {
                self.drop_request(waiting, "PI nicht aktiv");
                request = None;
            }
        }
        let mut outcome = self.pi_decision(pi, request.is_some())?;
        if let Some(request) = request {
            if outcome.report.controller_fallback_reason == Some(PiCode::Ineligible) {
                self.drop_request(request, "PI für diesen Raum nicht geeignet");
            } else {
                outcome.report.pi_integral_before = Some(previous);
                outcome.report.pi_reset_reason = Some(request.reason);
                outcome.report.pi_integrator_action = Some(match request.reason {
                    PiCode::ManualReset => IntegratorAction::Reset,
                    _ => IntegratorAction::Set,
                });
            }
        }
        Ok(outcome)
    }

    fn drop_request(&mut self, request: PiRequest, why: &str) {
        self.outcome.dropped_requests.push(DroppedRequest {
            zone_id: self.zone.id,
            summary: format!(
                "Angeforderter Eingriff in den I-Anteil von {} verworfen",
                self.zone.display_name
            ),
            detail: format!("{}, Wert {}: {why}", request.reason, request.integral),
        });
    }

    /// More than a day without heating drops the integral.
    fn carried_integral(&self, pi: &PiSituation, keep: bool) -> Carried {
        let stored = self.zone_state.pi_integral;
        let last_heating_at = || {
            self.history
                .newest_first()
                .find(|past| past.would_heat)
                .map(|past| past.decided_at)
        };
        let dropped = stored > Decimal::ZERO
            && !keep
            && integral_expired_without_heating(
                self.cycle.now,
                last_heating_at(),
                self.history.oldest().map(|past| past.decided_at),
                pi.decision.heating,
            );
        Carried {
            stored,
            kept: if dropped { Decimal::ZERO } else { stored },
            dropped,
        }
    }

    /// `keep_integral`: it was just set by hand and is exempt from expiring this once.
    fn pi_decision(
        &mut self,
        pi: &PiSituation,
        keep_integral: bool,
    ) -> Result<PiOutcome, RuleError> {
        let now = self.cycle.now;
        let settings = &self.cycle.configuration.settings;
        let mut report = ControllerReport::new(if self.parameter.pi_enabled {
            Controller::Pi
        } else {
            Controller::Hysteresis
        });
        let hysteresis = |note: Option<String>, report| {
            Ok(PiOutcome {
                heating: pi.decision.heating,
                note,
                report,
            })
        };

        if !self.parameter.pi_enabled {
            self.zone_state.clear_pi();
            return hysteresis(None, report);
        }
        if let Err(why) = pi_eligible(
            &self.cycle.configuration.actuator_profiles(self.zone),
            settings.shadow_interval_seconds.into(),
            self.parameter.pi_min_on_seconds,
            self.parameter.pi_min_off_seconds,
        ) {
            self.zone_state.clear_pi();
            report.controller_fallback_reason = Some(PiCode::Ineligible);
            return hysteresis(Some(format!("PI-Rückfall: {why}")), report);
        }

        let carried = self.carried_integral(pi, keep_integral);
        let armed = settings.control_armed;
        let previously_armed = self.zone_state.pi_last_control_armed.replace(armed);
        let unsafe_start = match previously_armed {
            None => Some(PiCode::InvalidState),
            Some(false) if armed => Some(PiCode::Arming),
            Some(_) => None,
        };
        let frost_effective = self.zone.operating_mode == OperatingMode::Off
            || pi.setpoint.mode_id == Some(settings.frost_protection_mode_id);
        let blocked = if unsafe_start.is_some() {
            unsafe_start
        } else if let Some(reason) = gate(pi, frost_effective) {
            Some(reason)
        } else if hysteresis_phase_holds(pi) {
            Some(PiCode::HysteresisMinimum)
        } else {
            None
        };
        if let Some(reason) = blocked {
            let waits = unsafe_start.is_some();
            let reset = reset_pi_state(reason, now, carried.kept, waits);
            self.zone_state.write_pi_reset(reset, now);
            carried.describe(&mut report, reason);
            let note = if waits {
                report.controller_fallback_reason = Some(reason);
                Some(format!(
                    "PI-Rückfall: {reason}, wartet auf die nächste Fenstergrenze."
                ))
            } else if reason == PiCode::HysteresisMinimum {
                Some(
                    "PI hält: die aktuelle Phase hat unter Hysterese begonnen und deren \
                     Mindestdauer läuft noch."
                        .to_owned(),
                )
            } else {
                None
            };
            return hysteresis(note, report);
        }

        let measured_c = pi
            .situation
            .measured_c
            .ok_or(RuleError("PI needs a reading"))?;
        if carried.dropped {
            self.zone_state.pi_integral = carried.kept;
        }
        let before = load(&self.zone_state);
        let error_k = pi.situation.setpoint_c - (measured_c + self.parameter.temperature_offset_k);
        let guard = self.parameter.pi_pulse_guard_enabled;
        let output = pi_cycle(
            &before,
            &PiCycleInput {
                now,
                error_k,
                setpoint_context_key: context_key(pi)?,
                expected_cycle_seconds: settings.shadow_interval_seconds.into(),
                gain_per_k: self.parameter.pi_gain_per_k,
                integral_time_minutes: self.parameter.pi_integral_time_minutes.into(),
                pi_min_on_seconds: self.parameter.pi_min_on_seconds,
                pi_min_off_seconds: self.parameter.pi_min_off_seconds,
                surplus_decay_factor: self.parameter.pi_surplus_decay_factor,
                integral_separation_k: self.parameter.pi_integral_separation_k,
                feedforward_duty: self.feedforward(pi.setpoint.temperature_c)?,
                surplus_block_k: guard.then_some(PULSE_GUARD_SURPLUS_K),
                live_duty: guard,
                pulse_credit: guard,
            },
        )?;
        save(&mut self.zone_state, &output, now);

        report.pi_error_k = Some(error_k);
        report.pi_proportional_term = Some(self.parameter.pi_gain_per_k * error_k);
        report.describe(&before, &output);
        if carried.dropped {
            report.pi_integral_before = Some(carried.stored);
            report.pi_integrator_action = Some(IntegratorAction::Reset);
            report.pi_reset_reason = Some(PiCode::NoHeating);
        }
        let (Some(heating), Some(duty)) = (output.heating, output.duty_raw) else {
            report.controller_fallback_reason = output.reason_code;
            return hysteresis(None, report);
        };
        report.pi_min_duration_decision = output.reason_code;
        report.effective_controller = Controller::Pi;
        let reason = output
            .reason_code
            .map_or_else(|| "None".to_owned(), |code| code.to_string());
        Ok(PiOutcome {
            heating,
            note: Some(format!(
                "PI-Regelung: Abweichung {}, Tastgrad {}, {reason} -> {}.",
                difference(error_k),
                percent(duty * Decimal::from(100)),
                if heating { "Heizen" } else { "Aus" },
            )),
            report,
        })
    }

    /// The share of the outdoor temperature, from the setpoint before any solar setback.
    fn feedforward(&self, setpoint_c: Decimal) -> Result<Decimal, RuleError> {
        let settings = &self.cycle.configuration.settings;
        let source = settings
            .outdoor_temperature_source_device_id
            .filter(|_| self.parameter.pi_feedforward_enabled);
        let Some(source) = source else {
            return Ok(Decimal::ZERO);
        };
        let now = self.cycle.now;
        let hours = self.parameter.pi_feedforward_smoothing_hours;
        let since = shift(now, -(hours * HOUR + OUTDOOR_TIMEOUT_SECONDS));
        let until = shift(now, FUTURE_TOLERANCE_SECONDS);
        let samples: Vec<(Timestamp, Option<Decimal>)> = self
            .state
            .devices
            .get(&source)
            .map(|device| {
                device
                    .temperatures
                    .between(since, until)
                    .iter()
                    .map(|reading| (reading.measured_at, reading.value))
                    .collect()
            })
            .unwrap_or_default();
        let outdoor_c = smoothed_outdoor(&samples, now, hours)?;
        Ok(feedforward_duty(
            self.parameter.pi_feedforward_gain,
            setpoint_c,
            outdoor_c,
        ))
    }
}
