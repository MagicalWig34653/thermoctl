//! What emergency operation intends for one actuator
//! (`thermoctl/domain/emergency_actuator_plan.py`). A plan is a value; nothing here can send it.

use serde::Serialize;
use thermoctl_types::{Decimal, Timestamp};

use super::cycle::{CycleCode, CycleInput, CycleOutput, CycleState, advance};
use crate::codes::codes;
use crate::text::temperature;

codes!(Action {
    NoWrite = "no_write",
    SwitchOn = "switch_on",
    SwitchOff = "switch_off",
    Handover = "handover",
    Restore = "restore",
});

codes!(PlanCode {
    Handover = "sensorausfall_uebergabe",
    AlreadyDone = "sensorausfall_schweigen",
    NoDeviceContract = "sensorausfall_kein_geraetevertrag",
    Restore = "sensorausfall_rueckstellung",
    RestoreUnknown = "sensorausfall_rueckstellung_unbekannt",
});

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct ThermostatDecision {
    pub action: Action,
    pub reason_code: PlanCode,
    pub reason: String,
    /// `None` leaves the stored moment as it is.
    pub handover_attempted_at: Option<Timestamp>,
}

/// One handover until the thermostat is restored, then silence.
pub fn plan_thermostat(
    already_attempted: bool,
    now: Timestamp,
    device_name: &str,
    emergency_setpoint_c: Decimal,
    capable: bool,
) -> ThermostatDecision {
    if !capable {
        return ThermostatDecision {
            action: Action::NoWrite,
            reason_code: PlanCode::NoDeviceContract,
            reason: format!(
                "{device_name}: kein bestätigter Gerätevertrag für operating_mode=manual und \
                 Notsollwert — keine Übergabe, nur Schweigen."
            ),
            handover_attempted_at: None,
        };
    }
    if already_attempted {
        return ThermostatDecision {
            action: Action::NoWrite,
            reason_code: PlanCode::AlreadyDone,
            reason: format!(
                "{device_name}: bereits übergeben (Notsollwert, operating_mode=manual) — keine \
                 weiteren Schreibbefehle für diese Störung."
            ),
            handover_attempted_at: None,
        };
    }
    ThermostatDecision {
        action: Action::Handover,
        reason_code: PlanCode::Handover,
        reason: format!(
            "{device_name}: Notbetrieb-Übergabe — operating_mode=manual, Notsollwert {} \
             (einmalig für diese Störung).",
            temperature(emergency_setpoint_c)
        ),
        handover_attempted_at: Some(now),
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct RestoreDecision {
    pub action: Action,
    pub reason_code: PlanCode,
    pub reason: String,
    /// `None` leaves the stored moment as it is.
    pub restore_attempted_at: Option<Timestamp>,
}

/// Python's `repr()` of a text, for printable text.
fn quoted(text: &str) -> String {
    let quote = if text.contains('\'') && !text.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut result = String::from(quote);
    for character in text.chars() {
        match character {
            '\\' => result.push_str("\\\\"),
            '\n' => result.push_str("\\n"),
            '\r' => result.push_str("\\r"),
            '\t' => result.push_str("\\t"),
            _ if character == quote => result.extend(['\\', quote]),
            _ if character.is_ascii_control() => {
                result.push_str(&format!("\\x{:02x}", character as u32));
            }
            _ => result.push(character),
        }
    }
    result.push(quote);
    result
}

/// Puts back the operating mode the valve reported before the handover, once.
pub fn plan_restore(
    already_attempted: bool,
    now: Timestamp,
    device_name: &str,
    previous_operating_mode: Option<&str>,
) -> RestoreDecision {
    if already_attempted {
        return RestoreDecision {
            action: Action::NoWrite,
            reason_code: PlanCode::AlreadyDone,
            reason: format!(
                "{device_name}: Rückstellung bereits abgeschlossen (operating_mode) — keine \
                 weiteren Schreibbefehle für diese Rückkehr."
            ),
            restore_attempted_at: None,
        };
    }
    let Some(previous) = previous_operating_mode else {
        return RestoreDecision {
            action: Action::NoWrite,
            reason_code: PlanCode::RestoreUnknown,
            reason: format!(
                "{device_name}: Vorwert von operating_mode vor der Notbetrieb-Übergabe unbekannt \
                 — keine Rückstellung, nur Schweigen."
            ),
            restore_attempted_at: Some(now),
        };
    };
    RestoreDecision {
        action: Action::Restore,
        reason_code: PlanCode::Restore,
        reason: format!(
            "{device_name}: Rückkehr — operating_mode wird auf den vor der Übergabe gemeldeten \
             Wert {} zurückgesetzt (einmalig).",
            quoted(previous)
        ),
        restore_attempted_at: Some(now),
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct SwitchDecision {
    pub action: Action,
    pub reason_code: CycleCode,
    pub reason: String,
    pub cycle: CycleOutput,
}

/// Runs in every mode and with the window open.
pub fn plan_switch(prior: Option<&CycleState>, cycle: &CycleInput) -> SwitchDecision {
    let cycle = advance(prior, cycle);
    SwitchDecision {
        action: if cycle.decision.heating_requested {
            Action::SwitchOn
        } else {
            Action::SwitchOff
        },
        reason_code: cycle.decision.reason_code,
        reason: cycle.decision.reason.clone(),
        cycle,
    }
}
