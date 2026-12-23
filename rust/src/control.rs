//! The control decision (`thermoctl/domain/control_decision.py`).

use serde::Deserialize;

use crate::Case;

/// Decimals stay strings until the port picks a decimal type.
#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Situation {
    pub measured_c: Option<String>,
    pub setpoint_c: String,
    pub setpoint_reason: String,
    pub frost_c: String,
    pub operating_mode: String,
    pub heating_now: bool,
    pub held_for_s: Option<i64>,
    pub window_open: bool,
    pub window_closed_for_s: Option<i64>,
    pub sensor_status: String,
    pub parameter: serde_json::Map<String, serde_json::Value>,
    pub override_active: bool,
    pub valve_protection_due: bool,
    pub valve_protection_active: bool,
    pub on_off_actuators_only: bool,
    pub window_open_by_temperature: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Decision {
    pub heating: bool,
    pub reason_code: String,
    pub reason: String,
}

pub trait ControlCore {
    /// `None` means: not ported.
    fn decide(&self, situation: &Situation) -> Option<Decision>;
}

/// Stage 1 state of the port.
pub struct Unported;

impl ControlCore for Unported {
    fn decide(&self, _: &Situation) -> Option<Decision> {
        None
    }
}

/// Names of the cases in which the core differs from today's behaviour.
pub fn mismatches<'a>(
    core: &impl ControlCore,
    cases: &'a [Case<Situation, Decision>],
) -> Vec<&'a str> {
    cases
        .iter()
        .filter(|case| core.decide(&case.input).as_ref() != Some(&case.expected))
        .map(|case| case.name.as_str())
        .collect()
}
