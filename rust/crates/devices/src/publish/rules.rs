//! Which device gets which command (`domain/self_regulating.py`, `domain/switch_commands.py`,
//! `services/emergency_prior.py`, `services/control_probe.py`, the command notice of
//! `domain/fault_notice.py`).

use jiff::SignedDuration;
use serde_json::Value;
use thermoctl_control::config::ThermostatMode;
use thermoctl_control::emergency::cycle::PriorPhaseHint;
use thermoctl_types::{Decimal, Timestamp};

use super::store::{Actuator, Device, Notice, Probe, Property, ZoneView};

pub const WIRED_INTEGRATIONS: [&str; 2] = ["zigbee2mqtt", "meross"];
pub const SETPOINT_PROPERTY: &str = "occupied_heating_setpoint";
pub const OPERATING_MODE_PROPERTY: &str = "operating_mode";
const TEMPERATURE_PROPERTIES: [&str; 4] = [
    "external_temperature_input",
    "external_temperature",
    "remote_temperature",
    "external_measured_room_sensor",
];

fn in_range(property: &Property, value: Decimal) -> bool {
    property
        .description
        .min_value
        .is_none_or(|min| value >= min)
        && property
            .description
            .max_value
            .is_none_or(|max| value <= max)
}

pub fn handover_capable(device: &Device) -> bool {
    if device.writable(SETPOINT_PROPERTY).is_none() {
        return false;
    }
    let Some(mode) = device.writable(OPERATING_MODE_PROPERTY) else {
        return false;
    };
    let allowed = &mode.description.values;
    allowed.is_empty() || allowed.iter().any(|v| v == "manual")
}

#[derive(Debug, Clone)]
pub struct ValveCommand<'a> {
    pub device: &'a Device,
    pub setpoint_c: Option<Decimal>,
    pub temperature: Option<(&'static str, Decimal)>,
    pub reason: String,
}

/// What the self-regulating and reading-only valves are told.
pub fn valve_commands<'a>(actuators: &'a [Actuator], view: &ZoneView) -> Vec<ValveCommand<'a>> {
    let (setpoint, reason) = if view.window_open {
        (view.frost_protection_c, "Fenster offen — Frostschutz")
    } else {
        (view.setpoint_c, view.setpoint_reason.as_str())
    };
    let mut commands = Vec::new();
    for actuator in actuators {
        if !actuator.device.can("thermostat")
            && actuator.thermostat_mode == ThermostatMode::Controlled
        {
            continue;
        }
        let sets_setpoint = match actuator.thermostat_mode {
            ThermostatMode::SelfRegulating => true,
            ThermostatMode::ReadingOnly => false,
            ThermostatMode::Controlled => continue,
        };
        let device = &actuator.device;
        let target = device.writable(SETPOINT_PROPERTY);
        if sets_setpoint && target.is_none_or(|t| !in_range(t, setpoint)) {
            continue;
        }
        let temperature = TEMPERATURE_PROPERTIES
            .iter()
            .find_map(|name| device.writable(name).map(|p| (*name, p)))
            .zip(view.temperature_c)
            .filter(|((_, property), value)| in_range(property, *value))
            .map(|((name, _), value)| (name, value));
        if !sets_setpoint && temperature.is_none() {
            continue;
        }
        commands.push(ValveCommand {
            device,
            setpoint_c: sets_setpoint.then_some(setpoint),
            temperature,
            reason: if sets_setpoint {
                reason.to_owned()
            } else {
                "Nur Raumtemperatur (Sollwert bleibt am Gerät)".to_owned()
            },
        });
    }
    commands
}

/// The relays switched on and off.
pub fn switch_devices(actuators: &[Actuator]) -> impl Iterator<Item = &Device> {
    actuators
        .iter()
        .filter(|a| a.thermostat_mode == ThermostatMode::Controlled && a.device.can("switch"))
        .map(|a| &a.device)
}

/// Thermostatic valves thermoctl switches itself, with whether they know `system_mode`.
pub fn thermostat_devices(actuators: &[Actuator]) -> impl Iterator<Item = (&Device, bool)> {
    actuators
        .iter()
        .filter(|a| {
            a.thermostat_mode == ThermostatMode::Controlled
                && a.device.can("thermostat")
                && !a.device.can("switch")
        })
        .map(|a| (&a.device, a.device.writable("system_mode").is_some()))
}

/// `ON`/`OFF` of a command log payload; unknown shapes stay unknown.
fn switch_state(payload: &str) -> Option<bool> {
    let value: Value = serde_json::from_str(payload).ok()?;
    match value.get("state").and_then(Value::as_str) {
        Some("ON") => return Some(true),
        Some("OFF") => return Some(false),
        _ => {}
    }
    // Python compares with `==`: `true` and `1.0` are 1.
    match value.get("togglex")?.get("onoff")? {
        Value::Bool(on) => Some(*on),
        Value::Number(n) if n.as_f64() == Some(1.0) => Some(true),
        Value::Number(n) if n.as_f64() == Some(0.0) => Some(false),
        _ => None,
    }
}

/// What the command log knows about a relay when an emergency begins.
pub fn entry_prior_hint(
    last: Option<(Timestamp, String)>,
    now: Timestamp,
    min_on_seconds: i64,
) -> Option<PriorPhaseHint> {
    let (sent_at, payload) = last?;
    let on = switch_state(&payload)?;
    // Python truncates towards zero.
    let elapsed_seconds = now.duration_since(sent_at).as_secs();
    if elapsed_seconds < 0 || (on && elapsed_seconds >= min_on_seconds) {
        return None;
    }
    Some(PriorPhaseHint {
        on,
        elapsed_seconds,
    })
}

const PROBE_MINUTES: i64 = 5;
const PERSON_IN_REASON: usize = 80;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Output {
    pub heating: bool,
    pub reason: String,
    /// The probe whose switch result is to be stored.
    pub probe_id: Option<i64>,
    /// The first call past the end of the probe: store that it returned, with this state.
    pub returning: Option<i64>,
}

/// The output of a relay that may be under a remote output test.
pub fn probe_output(
    probe: Option<&(Probe, i64)>,
    heating: bool,
    reason: &str,
    now: Timestamp,
) -> Output {
    let plain = |heating: bool, reason: String| Output {
        heating,
        reason,
        probe_id: None,
        returning: None,
    };
    let Some((probe, min_off_s)) = probe else {
        return plain(heating, reason.to_owned());
    };
    let returning = (now >= probe.ends_at && probe.returned_at.is_none()).then_some(probe.id);
    let (returned_at, returned_heating) = match returning {
        Some(_) => (Some(now), Some(heating)),
        None => (probe.returned_at, probe.returned_heating),
    };
    let result = if now < probe.started_at {
        heating
    } else if now < probe.ends_at {
        true
    } else {
        // Held off for the minimum off time after the test.
        !(heating
            && returned_heating == Some(false)
            && returned_at
                .is_some_and(|at| now.duration_since(at) < SignedDuration::from_secs(*min_off_s)))
            && heating
    };
    if now < probe.ends_at {
        let person = if probe.person.chars().count() <= PERSON_IN_REASON {
            probe.person.clone()
        } else {
            let cut: String = probe.person.chars().take(PERSON_IN_REASON - 1).collect();
            format!("{cut}…")
        };
        return Output {
            probe_id: Some(probe.id),
            ..plain(
                result,
                format!(
                    "Stellprobe aus der Ferne (Wartung: {person}): Ausgang für höchstens \
                     {PROBE_MINUTES} Minuten an, danach wieder Regelbetrieb."
                ),
            )
        };
    }
    if returning.is_some() {
        return Output {
            returning,
            ..plain(
                result,
                format!("Stellprobe beendet — Rückkehr in den Regelbetrieb. {reason}"),
            )
        };
    }
    if result != heating {
        return plain(
            result,
            format!(
                "Nach der Stellprobe gilt die Mindest-Ausschaltdauer von {min_off_s} s — der \
                 Ausgang bleibt aus. {reason}"
            ),
        );
    }
    plain(result, reason.to_owned())
}

/// Only the transition into and out of failing commands is reported.
pub fn command_failure_notice(
    device: &Device,
    failed_before: Option<bool>,
    failed: bool,
) -> Option<Notice> {
    let name = &device.name;
    let notice = |severity, title, text| {
        Some(Notice {
            key: format!("schaltbefehl:{}", device.id),
            severity,
            title,
            text,
            kind: "command_failure",
        })
    };
    match (failed_before, failed) {
        (Some(true), false) => notice(
            "entwarnung",
            format!("Schaltbefehl an {name} geht wieder durch"),
            format!("Schaltbefehle an {name} werden wieder erfolgreich ausgeführt."),
        ),
        (Some(true), true) | (_, false) => None,
        (_, true) => notice(
            "stoerung",
            format!("Schaltbefehl an {name} gescheitert"),
            format!(
                "Ein Schaltbefehl an {name} ist fehlgeschlagen. Jeder weitere Regelzyklus \
                 versucht es erneut, bis er wieder durchgeht."
            ),
        ),
    }
}
