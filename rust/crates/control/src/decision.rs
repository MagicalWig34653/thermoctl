//! The control decision (`thermoctl/domain/control_decision.py`): a situation becomes a decision with its reason.

use serde::{Deserialize, Serialize};
use thermoctl_types::{Decimal, OperatingMode, ReasonCode, SensorStatus};

use crate::text::{difference, temperature};

/// The effective parameters of one zone, inheritance already resolved.
#[derive(Debug, Clone, Deserialize)]
pub struct ControlParameters {
    pub hysteresis_k: Decimal,
    pub min_on_seconds: i64,
    pub min_off_seconds: i64,
    pub sensor_timeout_seconds: i64,
    pub temperature_offset_k: Decimal,
    pub window_resume_delay_seconds: i64,
    pub solar_setback_max_k: Decimal,
    pub valve_protection_enabled: bool,
    pub valve_protection_duration_minutes: i64,
    pub pi_enabled: bool,
    pub pi_gain_per_k: Decimal,
    pub pi_integral_time_minutes: i64,
    pub pi_min_on_seconds: i64,
    pub pi_min_off_seconds: i64,
    pub pi_surplus_decay_factor: Decimal,
    pub pi_integral_separation_k: Decimal,
    pub pi_feedforward_enabled: bool,
    pub pi_feedforward_gain: Decimal,
    pub pi_feedforward_smoothing_hours: i64,
    pub pi_pulse_guard_enabled: bool,
}

/// Everything the decision sees.
#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Situation {
    pub measured_c: Option<Decimal>,
    pub setpoint_c: Decimal,
    pub setpoint_reason: String,
    pub frost_c: Decimal,
    pub operating_mode: OperatingMode,
    pub heating_now: bool,
    /// How long the current state has held; unknown without history.
    pub held_for_s: Option<i64>,
    pub window_open: bool,
    /// `None`: no pending resume delay.
    pub window_closed_for_s: Option<i64>,
    pub sensor_status: SensorStatus,
    pub parameter: ControlParameters,
    pub override_active: bool,
    pub valve_protection_due: bool,
    pub valve_protection_active: bool,
    /// All actuators are plain on/off valves, too slow for a shutoff by an open window.
    pub on_off_actuators_only: bool,
    /// The open window is inferred from the temperature. Changes only the reason.
    pub window_open_by_temperature: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Decision {
    pub heating: bool,
    pub reason_code: ReasonCode,
    pub reason: String,
}

/// The first matching rule wins; the order of the rules is the contract.
pub fn decide(situation: &Situation) -> Decision {
    let parameter = &situation.parameter;

    // Rule 1: without any value there is nothing to control against.
    let measured_c = match situation.measured_c {
        Some(value) if situation.sensor_status != SensorStatus::NoSource => {
            value + parameter.temperature_offset_k
        }
        _ => {
            return Decision {
                heating: false,
                reason_code: ReasonCode::NoSource,
                reason: "Keine verwertbare Messung für die Zone — es gibt nichts, woran zu regeln \
                         wäre. Die Heizanforderung bleibt aus."
                    .to_owned(),
            };
        }
    };
    let measured = temperature(measured_c);
    let frost = temperature(situation.frost_c);
    let h = parameter.hysteresis_k;
    let hysteresis = difference(h);

    // A stale sensor controls against the frost setpoint with the last known value.
    // Operating mode "off" arrives here with the frost setpoint already resolved.
    let sensor_failed = situation.sensor_status == SensorStatus::Stale;
    let (mut setpoint_c, mut setpoint_reason) = if sensor_failed {
        let normal = temperature(situation.setpoint_c);
        (
            situation.frost_c,
            format!("Sensorwert veraltet — Frostschutz {frost} statt {normal}"),
        )
    } else {
        (situation.setpoint_c, situation.setpoint_reason.clone())
    };

    let window_note = if situation.window_open && situation.window_open_by_temperature {
        " Fenster wegen eines Temperatursturzes vermutet."
    } else {
        ""
    };
    let on_off_note = if situation.window_open && situation.on_off_actuators_only {
        " EIN/AUS-Aktor — Fensteröffnung wirkt hier nicht abschaltend."
    } else {
        ""
    };
    let notes = format!("{on_off_note}{window_note}");

    // Rule 3: an open window means off, unless the room falls below the frost setpoint.
    let mut frost_override = false;
    if situation.window_open && !situation.on_off_actuators_only {
        // An on-state left by a valve protection run is no evidence of frost heating.
        let already_engaged = situation.heating_now
            && !situation.valve_protection_active
            && measured_c <= situation.frost_c + h;
        if !(measured_c < situation.frost_c - h || already_engaged) {
            let setpoint = temperature(setpoint_c);
            return Decision {
                heating: false,
                reason_code: ReasonCode::WindowOpen,
                reason: format!(
                    "Fenster offen — Ist {measured}, Soll {setpoint} ({setpoint_reason}).{window_note}"
                ),
            };
        }
        setpoint_c = situation.frost_c;
        setpoint_reason = if sensor_failed {
            format!(
                "{setpoint_reason} Zusätzlich Ausnahmeregel: Fenster offen, aber Frostschutz \
                 {frost} unterschritten — es wird trotzdem geheizt."
            )
        } else {
            format!(
                "Fenster offen, aber Frostschutz {frost} unterschritten — Ausnahmeregel: es wird \
                 trotz offenem Fenster geheizt, um ein Einfrieren zu vermeiden."
            )
        };
        frost_override = true;
    }
    let setpoint = temperature(setpoint_c);

    // Rule 4: resume delay after the window was closed.
    if let Some(closed) = situation.window_closed_for_s {
        let delay = parameter.window_resume_delay_seconds;
        if !situation.on_off_actuators_only && closed < delay {
            return Decision {
                heating: false,
                reason_code: ReasonCode::Off,
                reason: format!(
                    "Fenster seit {closed}s zu, Wiederanlauf erst nach {delay}s — Raum kühlt noch nach."
                ),
            };
        }
    }

    let protection_allowed = parameter.valve_protection_enabled
        && situation.sensor_status == SensorStatus::Ok
        && situation.operating_mode != OperatingMode::Off
        && !situation.override_active
        && situation.valve_protection_due;

    // Rule 5: minimum switch duration. An on-state from a protection run never holds; an
    // off-state is exempt only while the run would still win.
    let (minimum, protection_exempt, state) = if situation.heating_now {
        (
            parameter.min_on_seconds,
            situation.valve_protection_active,
            "Heizen",
        )
    } else {
        (
            parameter.min_off_seconds,
            situation.valve_protection_active && protection_allowed,
            "Aus",
        )
    };
    if let Some(held) = situation.held_for_s
        && !protection_exempt
        && held < minimum
    {
        return Decision {
            heating: situation.heating_now,
            reason_code: ReasonCode::BlockedMinimumDuration,
            reason: format!(
                "Zustand '{state}' erst seit {held}s, Mindestdauer {minimum}s — die \
                 Heizanforderung bleibt unverändert.{notes}"
            ),
        };
    }

    // Rule 6: hysteresis. The on-state of a protection run counts as off here.
    let regular_heating_now = situation.heating_now && !situation.valve_protection_active;
    let code = |regular| {
        if sensor_failed {
            ReasonCode::FrostSensorFailure
        } else if frost_override {
            ReasonCode::FrostOverridesWindow
        } else {
            regular
        }
    };
    let below = format!(
        "Ist {measured} unter Soll {setpoint} minus Hysterese {hysteresis} ({setpoint_reason})"
    );
    let above = format!(
        "Ist {measured} über Soll {setpoint} plus Hysterese {hysteresis} ({setpoint_reason})"
    );
    let within = format!(
        "Ist {measured} innerhalb der Hysterese um Soll {setpoint} ± {hysteresis} ({setpoint_reason})"
    );
    let too_cold = measured_c < setpoint_c - h;
    let too_warm = measured_c > setpoint_c + h;
    if !regular_heating_now && too_cold {
        return Decision {
            heating: true,
            reason_code: code(ReasonCode::Heating),
            reason: format!("{below}.{notes}"),
        };
    }
    if regular_heating_now {
        let (heating, reason_code, reason) = if too_warm {
            (false, ReasonCode::Off, format!("{above}."))
        } else if too_cold {
            (
                true,
                code(ReasonCode::Unchanged),
                format!("{below} — Heizung läuft bereits, Zustand bleibt."),
            )
        } else {
            (
                true,
                code(ReasonCode::Unchanged),
                format!("{within} — Zustand bleibt."),
            )
        };
        return Decision {
            heating,
            reason_code,
            reason: reason + &notes,
        };
    }

    // Rule 7: valve protection, only when nothing else asked for anything.
    if protection_allowed {
        let minutes = parameter.valve_protection_duration_minutes;
        return Decision {
            heating: true,
            reason_code: ReasonCode::ValveProtection,
            reason: format!(
                "Ventilschutzlauf — die Regelung entscheidet unabhängig von der Raumregelung für \
                 {minutes} Minuten auf Heizen. Im Trockenlauf wird die Entscheidung nur \
                 protokolliert; im scharfen Betrieb nach einem Neustart geht sie an den \
                 zugeordneten Aktor.{notes}"
            ),
        };
    }
    Decision {
        heating: false,
        reason_code: if sensor_failed {
            ReasonCode::FrostSensorFailure
        } else {
            ReasonCode::Unchanged
        },
        reason: if too_warm {
            format!("{above} — Heizung ist bereits aus, Zustand bleibt.{notes}")
        } else {
            format!("{within} — Zustand bleibt.{notes}")
        },
    }
}
