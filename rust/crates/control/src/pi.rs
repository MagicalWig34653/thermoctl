//! PI control with a 15-minute window modulator (`thermoctl/domain/pi_control.py`).

use serde::{Deserialize, Serialize};
use thermoctl_types::{Decimal, Timestamp};

use crate::RuleError;
use crate::clock::{DAY, decimal_seconds, elapsed, seconds, shift, truncate};
use crate::codes::codes;

const WINDOW_SECONDS: i64 = 900;
const REMAINDER_LIMIT_S: Decimal = Decimal::new(900, 0);
const MAX_CONTROL_CYCLE_SECONDS: i64 = 60;
/// From this far above the setpoint no pulse starts any more.
pub const PULSE_GUARD_SURPLUS_K: Decimal = Decimal::new(1, -1);

codes!(
    /// Why PI was reset, did not decide, or switched the way it did.
    PiCode {
        WindowOpen = "fenster_offen",
        Frost = "frostschutz",
        SensorFailure = "sensorausfall",
        ValveProtection = "ventilschutz",
        // Only in rows from before a change of the setpoint context stopped resetting PI.
        ContextChange = "sollwertkontext_wechsel",
        TimeGap = "zeitluecke",
        Arming = "scharfschaltung",
        InvalidState = "ungueltiger_zustand",
        NoHeating = "keine_heizaktivitaet_24h",
        ManualReset = "manuell_reset",
        ManualSet = "manuell_gesetzt",
        Ineligible = "pi_ungeeignet",
        HysteresisMinimum = "haelt_hysterese_mindestdauer",
        Regular = "regulaer",
        Held = "gehalten_mindestdauer",
        DutyPrecedence = "pi_tastgrad_vorrang",
        SurplusBlock = "pi_ueber_soll",
    }
);

codes!(IntegratorAction {
    Continue = "weiter",
    Hold = "angehalten",
    Reset = "zurueckgesetzt",
    Set = "gesetzt",
});

fn clamp01(value: Decimal) -> Decimal {
    Decimal::ZERO.max(Decimal::ONE.min(value))
}

fn clamp_remainder(value: Decimal) -> Decimal {
    (-REMAINDER_LIMIT_S).max(REMAINDER_LIMIT_S.min(value))
}

/// The quarter hour (UTC) a moment lies in.
pub fn window_start_for(now: Timestamp) -> Timestamp {
    const WINDOW_MICROSECONDS: i64 = WINDOW_SECONDS * 1_000_000;
    let into_window = now.as_microsecond().rem_euclid(WINDOW_MICROSECONDS);
    Timestamp::from_microsecond(now.as_microsecond() - into_window).unwrap_or(now)
}

/// The time to integrate over. `None` after a gap, a clock jump or without a previous cycle.
fn cycle_duration(
    previous: Option<Timestamp>,
    now: Timestamp,
    expected_cycle_seconds: i64,
) -> Option<Decimal> {
    let dt = decimal_seconds(previous?, now);
    let longest = Decimal::from(expected_cycle_seconds.saturating_mul(2));
    (dt > Decimal::ZERO && dt <= longest).then_some(dt)
}

/// One PI step: `(duty, new integral)`.
fn arithmetic(
    integral: Decimal,
    dt: Decimal,
    cycle: &PiCycleInput,
) -> Result<(Decimal, Decimal), RuleError> {
    let (gain, error) = (cycle.gain_per_k, cycle.error_k);
    let before = clamp01(gain * error + integral + cycle.feedforward_duty);
    let stuck_high = before == Decimal::ONE && error > Decimal::ZERO;
    let stuck_low = before == Decimal::ZERO && error < Decimal::ZERO;
    let separation = cycle.integral_separation_k;
    let separated = separation > Decimal::ZERO && error > separation;
    let new_integral = if stuck_high || stuck_low || separated {
        integral
    } else {
        let integral_seconds = cycle.integral_time_minutes * Decimal::from(60);
        let mut increment = gain
            .checked_div(integral_seconds)
            .ok_or(RuleError("the integral time must not be zero"))?
            * error
            * dt;
        if error < Decimal::ZERO {
            increment = increment * clamp01(cycle.surplus_decay_factor);
        }
        clamp01(integral + increment)
    };
    let duty = clamp01(gain * error + new_integral + cycle.feedforward_duty);
    Ok((duty, new_integral))
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ModulatorState {
    pub on: bool,
    pub held_for_s: Option<i64>,
    /// Heating time owed (positive) or given in advance.
    pub remainder_s: Decimal,
    pub window_start: Option<Timestamp>,
    pub frozen_duty: Option<Decimal>,
}

impl ModulatorState {
    pub const NEUTRAL: Self = Self {
        on: false,
        held_for_s: None,
        remainder_s: Decimal::ZERO,
        window_start: None,
        frozen_duty: None,
    };
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct ModulatorResult {
    pub on: bool,
    pub state: ModulatorState,
    pub switched: bool,
    pub reason_code: PiCode,
    pub integrator_action: IntegratorAction,
}

#[derive(Debug, Clone, Deserialize)]
pub struct ModulatorInput {
    pub now: Timestamp,
    pub u_raw: Decimal,
    pub dt_seconds: Decimal,
    pub pi_min_on_seconds: i64,
    pub pi_min_off_seconds: i64,
    pub error_k: Option<Decimal>,
    pub surplus_block_k: Option<Decimal>,
    /// The duty of this cycle instead of the one frozen at the start of the window.
    #[serde(default)]
    pub live_duty: bool,
    /// A new pulse waits until the time owed covers the shortest pulse.
    #[serde(default)]
    pub pulse_credit: bool,
}

/// One cycle of the window modulator: turns a duty into on and off. The minimum durations are
/// soft: a duty of 0 or 1 and a remainder at its limit switch at once.
pub fn window_modulate(
    state: &ModulatorState,
    input: &ModulatorInput,
) -> Result<ModulatorResult, RuleError> {
    let dt = input.dt_seconds;
    if input.u_raw < Decimal::ZERO || input.u_raw > Decimal::ONE {
        return Err(RuleError("the duty must lie between 0 and 1"));
    }
    if dt <= Decimal::ZERO {
        return Err(RuleError("the duration of a cycle must be positive"));
    }

    let boundary = Some(window_start_for(input.now));
    let (window_start, duty) = match state.frozen_duty {
        Some(frozen) if !input.live_duty && state.window_start == boundary => {
            (state.window_start, frozen)
        }
        _ => (boundary, input.u_raw),
    };
    let minimum = if state.on {
        input.pi_min_on_seconds
    } else {
        input.pi_min_off_seconds
    };
    let below_minimum = state.held_for_s.is_some_and(|held| held < minimum);
    let remainder_if =
        |on: bool| state.remainder_s + duty * dt - if on { dt } else { Decimal::ZERO };

    let settle = |on: bool, reason: PiCode| {
        let switched = on != state.on;
        let mut remainder_s = clamp_remainder(remainder_if(on));
        if reason == PiCode::SurplusBlock {
            remainder_s = remainder_s.min(Decimal::ZERO);
        }
        let held_before = if switched { None } else { state.held_for_s };
        ModulatorResult {
            on,
            state: ModulatorState {
                on,
                held_for_s: Some(held_before.unwrap_or(0).saturating_add(truncate(dt))),
                remainder_s,
                window_start,
                frozen_duty: Some(duty),
            },
            switched,
            reason_code: reason,
            integrator_action: if !switched && reason == PiCode::Held {
                IntegratorAction::Hold
            } else {
                IntegratorAction::Continue
            },
        }
    };

    if duty == Decimal::ONE || duty == Decimal::ZERO {
        let target = duty == Decimal::ONE;
        let forced = target != state.on && below_minimum;
        let reason = if forced {
            PiCode::DutyPrecedence
        } else {
            PiCode::Regular
        };
        return Ok(settle(target, reason));
    }

    let surplus = match (input.surplus_block_k, input.error_k) {
        (Some(block), Some(error)) => error <= -block,
        _ => false,
    };
    if surplus && !(state.on && below_minimum) {
        return Ok(settle(false, PiCode::SurplusBlock));
    }

    if below_minimum {
        let projected = remainder_if(state.on);
        if projected > REMAINDER_LIMIT_S || projected < -REMAINDER_LIMIT_S {
            return Ok(settle(!state.on, PiCode::DutyPrecedence));
        }
        return Ok(settle(state.on, PiCode::Held));
    }

    let wants_on = if input.pulse_credit && !state.on {
        state.remainder_s >= Decimal::from(input.pi_min_on_seconds).min(REMAINDER_LIMIT_S)
    } else {
        state.remainder_s > Decimal::ZERO
    };
    Ok(settle(wants_on, PiCode::Regular))
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct PiState {
    pub integral: Decimal,
    pub last_evaluated_at: Option<Timestamp>,
    pub setpoint_context_key: Option<String>,
    pub modulator: ModulatorState,
    /// Hysteresis decides until this window boundary.
    pub awaiting_boundary_until: Option<Timestamp>,
    pub last_reset_reason: Option<PiCode>,
}

/// Resets the modulator and carries the integral over.
pub fn reset_pi_state(
    reason: PiCode,
    now: Timestamp,
    integral: Decimal,
    await_next_boundary: bool,
) -> PiState {
    PiState {
        integral: clamp01(integral),
        last_evaluated_at: Some(now),
        setpoint_context_key: None,
        modulator: ModulatorState::NEUTRAL,
        awaiting_boundary_until: await_next_boundary
            .then(|| shift(window_start_for(now), WINDOW_SECONDS)),
        last_reset_reason: Some(reason),
    }
}

/// More than a day without heating drops the integral. Without any heating in the history its
/// oldest decision is the reference.
pub fn integral_expired_without_heating(
    now: Timestamp,
    last_heating_at: Option<Timestamp>,
    earliest_decision_at: Option<Timestamp>,
    heating_now: bool,
) -> bool {
    !heating_now
        && last_heating_at
            .or(earliest_decision_at)
            .is_some_and(|reference| elapsed(reference, now) > seconds(DAY))
}

fn one() -> Decimal {
    Decimal::ONE
}

fn zero() -> Decimal {
    Decimal::ZERO
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PiCycleInput {
    pub now: Timestamp,
    /// Setpoint minus calibrated reading.
    pub error_k: Decimal,
    pub setpoint_context_key: String,
    pub expected_cycle_seconds: i64,
    pub gain_per_k: Decimal,
    pub integral_time_minutes: Decimal,
    pub pi_min_on_seconds: i64,
    pub pi_min_off_seconds: i64,
    /// Scales the unwinding above the setpoint.
    #[serde(default = "one")]
    pub surplus_decay_factor: Decimal,
    /// Freezes the integral further than this below the setpoint; 0 is off.
    #[serde(default = "zero")]
    pub integral_separation_k: Decimal,
    #[serde(default = "zero")]
    pub feedforward_duty: Decimal,
    pub surplus_block_k: Option<Decimal>,
    #[serde(default)]
    pub live_duty: bool,
    #[serde(default)]
    pub pulse_credit: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct PiCycleOutput {
    pub state: PiState,
    pub pi_available: bool,
    pub heating: Option<bool>,
    pub duty_raw: Option<Decimal>,
    pub reason_code: Option<PiCode>,
    pub integrator_action: IntegratorAction,
    pub switched: bool,
    pub feedforward_duty: Decimal,
}

pub fn pi_cycle(state: &PiState, cycle: &PiCycleInput) -> Result<PiCycleOutput, RuleError> {
    let unavailable = |state, reason_code, integrator_action| PiCycleOutput {
        state,
        pi_available: false,
        heating: None,
        duty_raw: None,
        reason_code,
        integrator_action,
        switched: false,
        feedforward_duty: Decimal::ZERO,
    };
    if let Some(boundary) = state.awaiting_boundary_until
        && cycle.now < boundary
    {
        let mut waiting = state.clone();
        waiting.last_evaluated_at = Some(cycle.now);
        return Ok(unavailable(
            waiting,
            state.last_reset_reason,
            IntegratorAction::Hold,
        ));
    }

    let Some(dt) = cycle_duration(
        state.last_evaluated_at,
        cycle.now,
        cycle.expected_cycle_seconds,
    ) else {
        // The integral survives a gap; the window does not.
        let mut restarted = reset_pi_state(PiCode::TimeGap, cycle.now, Decimal::ZERO, false);
        restarted.setpoint_context_key = Some(cycle.setpoint_context_key.clone());
        let mut action = IntegratorAction::Reset;
        if state.last_evaluated_at.is_some() {
            restarted.integral = state.integral;
            action = IntegratorAction::Hold;
        }
        return Ok(unavailable(restarted, Some(PiCode::TimeGap), action));
    };

    let (duty, new_integral) = arithmetic(state.integral, dt, cycle)?;
    let result = window_modulate(
        &state.modulator,
        &ModulatorInput {
            now: cycle.now,
            u_raw: duty,
            dt_seconds: dt,
            pi_min_on_seconds: cycle.pi_min_on_seconds,
            pi_min_off_seconds: cycle.pi_min_off_seconds,
            error_k: Some(cycle.error_k),
            surplus_block_k: cycle.surplus_block_k,
            live_duty: cycle.live_duty,
            pulse_credit: cycle.pulse_credit,
        },
    )?;
    Ok(PiCycleOutput {
        state: PiState {
            integral: if result.integrator_action == IntegratorAction::Hold {
                state.integral
            } else {
                new_integral
            },
            last_evaluated_at: Some(cycle.now),
            setpoint_context_key: Some(cycle.setpoint_context_key.clone()),
            modulator: result.state,
            awaiting_boundary_until: None,
            last_reset_reason: state.last_reset_reason,
        },
        pi_available: true,
        heating: Some(result.on),
        duty_raw: Some(duty),
        reason_code: Some(result.reason_code),
        integrator_action: result.integrator_action,
        switched: result.switched,
        feedforward_duty: cycle.feedforward_duty,
    })
}

/// What PI needs to know about one actuator of the zone.
#[derive(Debug, Clone, Copy)]
pub struct ActuatorProfile {
    /// thermoctl switches it on and off.
    pub switched_by_us: bool,
    pub has_switch: bool,
    pub has_thermostat: bool,
}

/// `Err` names why the zone may not use PI. Valves that regulate themselves are ignored: they
/// never receive an on or off.
pub fn pi_eligible(
    actuators: &[ActuatorProfile],
    control_cycle_seconds: i64,
    pi_min_on_seconds: i64,
    pi_min_off_seconds: i64,
) -> Result<(), String> {
    let mut ordinary = actuators.iter().filter(|a| a.switched_by_us).peekable();
    if ordinary.peek().is_none() {
        return Err("Kein gewöhnlicher Schaltaktor zugeordnet.".to_owned());
    }
    for actuator in ordinary {
        if actuator.has_thermostat {
            return Err(
                "Ein Gerät mit der Fähigkeit 'thermostat' ist der Zone zugeordnet.".to_owned(),
            );
        }
        if !actuator.has_switch {
            return Err(
                "Ein Aktor ohne die Fähigkeit 'switch' ist der Zone zugeordnet.".to_owned(),
            );
        }
    }
    if control_cycle_seconds <= 0 {
        return Err("Der Regelzyklus ist ungültig.".to_owned());
    }
    if control_cycle_seconds > MAX_CONTROL_CYCLE_SECONDS {
        return Err(format!(
            "Der Regelzyklus darf höchstens {MAX_CONTROL_CYCLE_SECONDS}s betragen."
        ));
    }
    if control_cycle_seconds > pi_min_on_seconds || control_cycle_seconds > pi_min_off_seconds {
        return Err("Der Regelzyklus ist länger als eine der PI-Mindestdauern.".to_owned());
    }
    Ok(())
}
