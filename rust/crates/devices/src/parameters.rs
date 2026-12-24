//! What a control parameter means and which values it may take (`domain/zone_settings.py`).

use thermoctl_types::{Decimal, Rounding};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Group {
    Inherited,
    ValveProtection,
    Pi,
    Flag,
}

#[derive(Debug, Clone, Copy)]
pub struct Description {
    pub name: &'static str,
    pub label: &'static str,
    pub unit: Option<&'static str>,
    pub minimum: Decimal,
    pub maximum: Decimal,
    pub step: Decimal,
    pub group: Group,
    pub binding_step: bool,
}

const fn d(coefficient: i64, exponent: i32) -> Decimal {
    Decimal::new(coefficient, exponent)
}

macro_rules! parameter {
    ($name:literal, $label:literal, $unit:expr, $min:expr, $max:expr, $step:expr, $group:ident, $binding:literal) => {
        Description {
            name: $name,
            label: $label,
            unit: $unit,
            minimum: $min,
            maximum: $max,
            step: $step,
            group: Group::$group,
            binding_step: $binding,
        }
    };
}

/// In the order Python publishes them.
pub const PARAMETERS: [Description; 21] = [
    parameter!(
        "hysteresis_k",
        "Hysterese",
        Some("K"),
        d(1, -4),
        d(50, -1),
        d(1, -4),
        Inherited,
        true
    ),
    parameter!(
        "min_on_seconds",
        "Mindest-Einschaltdauer",
        Some("s"),
        d(30, 0),
        d(7200, 0),
        d(10, 0),
        Inherited,
        false
    ),
    parameter!(
        "min_off_seconds",
        "Mindest-Ausschaltdauer",
        Some("s"),
        d(30, 0),
        d(7200, 0),
        d(10, 0),
        Inherited,
        false
    ),
    parameter!(
        "sensor_timeout_seconds",
        "Sensorausfall nach",
        Some("s"),
        d(60, 0),
        d(86400, 0),
        d(30, 0),
        Inherited,
        false
    ),
    parameter!(
        "temperature_offset_k",
        "Sensorabgleich",
        Some("K"),
        d(-100, -1),
        d(100, -1),
        d(1, -1),
        Inherited,
        false
    ),
    parameter!(
        "window_resume_delay_seconds",
        "Nachlauf nach Fensterschluss",
        Some("s"),
        d(0, 0),
        d(3600, 0),
        d(10, 0),
        Inherited,
        false
    ),
    parameter!(
        "solar_setback_max_k",
        "Obergrenze Sonnenabsenkung",
        Some("K"),
        d(0, -1),
        d(100, -1),
        d(1, -1),
        Inherited,
        false
    ),
    parameter!(
        "valve_protection_enabled",
        "Ventilschutz eingeschaltet",
        None,
        d(0, 0),
        d(1, 0),
        d(1, 0),
        Flag,
        false
    ),
    parameter!(
        "valve_protection_interval_days",
        "Ventilschutz-Abstand",
        Some("Tage"),
        d(1, 0),
        d(3650, 0),
        d(1, 0),
        ValveProtection,
        false
    ),
    parameter!(
        "valve_protection_duration_minutes",
        "Ventilschutz-Dauer",
        Some("Minuten"),
        d(1, 0),
        d(5_256_000, 0),
        d(1, 0),
        ValveProtection,
        false
    ),
    parameter!(
        "pi_enabled",
        "PI-Regelung (Beta) eingeschaltet",
        None,
        d(0, 0),
        d(1, 0),
        d(1, 0),
        Flag,
        false
    ),
    parameter!(
        "pi_gain_per_k",
        "PI-Verstärkung Kp (Beta)",
        Some("1/K"),
        d(5, -2),
        d(300, -2),
        d(5, -2),
        Pi,
        true
    ),
    parameter!(
        "pi_integral_time_minutes",
        "PI-Nachstellzeit Ti (Beta)",
        Some("min"),
        d(60, 0),
        d(720, 0),
        d(30, 0),
        Pi,
        true
    ),
    parameter!(
        "pi_min_on_seconds",
        "PI-Mindest-Einschaltdauer (Beta)",
        Some("s"),
        d(60, 0),
        d(300, 0),
        d(30, 0),
        Pi,
        true
    ),
    parameter!(
        "pi_min_off_seconds",
        "PI-Mindest-Ausschaltdauer (Beta)",
        Some("s"),
        d(60, 0),
        d(300, 0),
        d(30, 0),
        Pi,
        true
    ),
    parameter!(
        "pi_surplus_decay_factor",
        "PI-Abbau bei Überschuss (Beta)",
        None,
        d(0, -2),
        d(100, -2),
        d(5, -2),
        Pi,
        true
    ),
    parameter!(
        "pi_integral_separation_k",
        "PI-Integraltrennung (Beta)",
        Some("K"),
        d(0, -1),
        d(20, -1),
        d(1, -1),
        Pi,
        true
    ),
    parameter!(
        "pi_feedforward_enabled",
        "PI-Vorsteuerung Außentemperatur (Beta) eingeschaltet",
        None,
        d(0, 0),
        d(1, 0),
        d(1, 0),
        Flag,
        false
    ),
    parameter!(
        "pi_pulse_guard_enabled",
        "PI-Impulsschutz eingeschaltet",
        None,
        d(0, 0),
        d(1, 0),
        d(1, 0),
        Flag,
        false
    ),
    parameter!(
        "pi_feedforward_gain",
        "PI-Vorsteuerung Faktor (Beta)",
        Some("1/K"),
        d(5, -3),
        d(50, -3),
        d(1, -3),
        Pi,
        true
    ),
    parameter!(
        "pi_feedforward_smoothing_hours",
        "PI-Vorsteuerung Glättung (Beta)",
        Some("h"),
        d(1, 0),
        d(12, 0),
        d(1, 0),
        Pi,
        true
    ),
];

pub fn by_name(name: &str) -> Option<&'static Description> {
    PARAMETERS.iter().find(|p| p.name == name)
}

/// Range first, then the step where it is binding. The text is shown to people.
pub fn check_value(description: &Description, value: Decimal) -> Result<(), String> {
    let d = description;
    if !(d.minimum <= value && value <= d.maximum) {
        return Err(format!(
            "{} muss zwischen {} und {} liegen.",
            d.label, d.minimum, d.maximum
        ));
    }
    if d.binding_step {
        let whole = (value - d.minimum)
            .checked_div(d.step)
            .and_then(|steps| steps.quantize(0, Rounding::Down).map(|w| w == steps));
        if whole != Some(true) {
            return Err(format!(
                "{} muss in Schritten von {} liegen.",
                d.label, d.step
            ));
        }
    }
    Ok(())
}
