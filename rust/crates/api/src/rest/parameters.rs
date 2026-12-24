//! The control parameters of a zone.

use thermoctl_db::Tx;
use thermoctl_devices::pyjson::Json;
use thermoctl_domain::Actor;
use thermoctl_domain::parameters::{self, Parameters};
use thermoctl_types::Decimal;

use super::body::{Fields, object};
use super::{Call, Refusal, Reply};
use crate::json::Value;
use crate::output::{decimal, integer, optional};
use crate::validate::{self, Bounds, Checked, Limit};

fn actor(call: &Call) -> Actor<'_> {
    Actor {
        principal: &call.principal,
        source: "api",
    }
}

fn parameters_json(values: &Parameters) -> Json {
    object(vec![
        ("hysteresis_k", optional(values.hysteresis_k, decimal)),
        ("min_on_seconds", optional(values.min_on_seconds, integer)),
        ("min_off_seconds", optional(values.min_off_seconds, integer)),
        (
            "sensor_timeout_seconds",
            optional(values.sensor_timeout_seconds, integer),
        ),
        (
            "temperature_offset_k",
            optional(values.temperature_offset_k, decimal),
        ),
        (
            "window_resume_delay_seconds",
            optional(values.window_resume_delay_seconds, integer),
        ),
        (
            "solar_setback_max_k",
            optional(values.solar_setback_max_k, decimal),
        ),
        (
            "valve_protection_enabled",
            Json::Bool(values.valve_protection_enabled),
        ),
        (
            "valve_protection_interval_days",
            integer(values.valve_protection_interval_days),
        ),
        (
            "valve_protection_duration_minutes",
            integer(values.valve_protection_duration_minutes),
        ),
        ("pi_enabled", Json::Bool(values.pi_enabled)),
        ("pi_gain_per_k", decimal(values.pi_gain_per_k)),
        (
            "pi_integral_time_minutes",
            integer(values.pi_integral_time_minutes),
        ),
        ("pi_min_on_seconds", integer(values.pi_min_on_seconds)),
        ("pi_min_off_seconds", integer(values.pi_min_off_seconds)),
        (
            "pi_surplus_decay_factor",
            decimal(values.pi_surplus_decay_factor),
        ),
        (
            "pi_integral_separation_k",
            decimal(values.pi_integral_separation_k),
        ),
        (
            "pi_feedforward_enabled",
            Json::Bool(values.pi_feedforward_enabled),
        ),
        ("pi_feedforward_gain", decimal(values.pi_feedforward_gain)),
        (
            "pi_feedforward_smoothing_hours",
            integer(values.pi_feedforward_smoothing_hours),
        ),
        (
            "pi_pulse_guard_enabled",
            Json::Bool(values.pi_pulse_guard_enabled),
        ),
    ])
}

/// A decimal that must not be negative.
fn positive(value: &Value) -> Checked<Decimal> {
    let bounds = Bounds {
        minimum: Some((0, "0", Limit::Int(0))),
        maximum: None,
        places: None,
    };
    validate::decimal(value, bounds).map(|number| number.to_decimal())
}

fn not_negative(value: &Value) -> Checked<i64> {
    let number = validate::integer(value)?;
    validate::at_least(number, 0)?;
    Ok(number)
}

fn above_zero(maximum: i64) -> impl Fn(&Value) -> Checked<i64> {
    move |value| {
        let number = validate::integer(value)?;
        validate::greater_than(number, 0)?;
        validate::at_most(number, maximum)?;
        Ok(number)
    }
}

/// `WriteControlParameters`, the fields checked in the order the model names them.
fn parameters_input(fields: &mut Fields<'_>) -> Parameters {
    let hysteresis_k = fields.nullable("hysteresis_k", positive);
    let min_on_seconds = fields.nullable("min_on_seconds", not_negative);
    let min_off_seconds = fields.nullable("min_off_seconds", not_negative);
    let sensor_timeout_seconds = fields.nullable("sensor_timeout_seconds", not_negative);
    let temperature_offset_k = fields.nullable("temperature_offset_k", |value| {
        validate::number(value).map(|number| number.to_decimal())
    });
    let window_resume_delay_seconds = fields.nullable("window_resume_delay_seconds", not_negative);
    let solar_setback_max_k = fields.nullable("solar_setback_max_k", positive);
    let valve_protection_enabled = fields.optional("valve_protection_enabled", validate::boolean);
    let interval = fields.optional("valve_protection_interval_days", above_zero(3650));
    let duration = fields.optional("valve_protection_duration_minutes", above_zero(5_256_000));
    let pi_enabled = fields.optional("pi_enabled", validate::boolean);
    let pi_gain_per_k = fields.optional("pi_gain_per_k", positive);
    let pi_integral_time_minutes = fields.optional("pi_integral_time_minutes", not_negative);
    let pi_min_on_seconds = fields.optional("pi_min_on_seconds", not_negative);
    let pi_min_off_seconds = fields.optional("pi_min_off_seconds", not_negative);
    let pi_surplus_decay_factor = fields.optional("pi_surplus_decay_factor", positive);
    let pi_integral_separation_k = fields.optional("pi_integral_separation_k", positive);
    let pi_feedforward_enabled = fields.optional("pi_feedforward_enabled", validate::boolean);
    let pi_pulse_guard_enabled = fields.optional("pi_pulse_guard_enabled", validate::boolean);
    let pi_feedforward_gain = fields.optional("pi_feedforward_gain", positive);
    let pi_feedforward_smoothing_hours =
        fields.optional("pi_feedforward_smoothing_hours", not_negative);
    Parameters {
        hysteresis_k,
        min_on_seconds,
        min_off_seconds,
        sensor_timeout_seconds,
        temperature_offset_k,
        window_resume_delay_seconds,
        solar_setback_max_k,
        valve_protection_enabled: valve_protection_enabled.unwrap_or(false),
        valve_protection_interval_days: interval.unwrap_or(30),
        valve_protection_duration_minutes: duration.unwrap_or(10),
        pi_enabled: pi_enabled.unwrap_or(false),
        pi_gain_per_k: pi_gain_per_k.unwrap_or(Decimal::new(25, -2)),
        pi_integral_time_minutes: pi_integral_time_minutes.unwrap_or(180),
        pi_min_on_seconds: pi_min_on_seconds.unwrap_or(60),
        pi_min_off_seconds: pi_min_off_seconds.unwrap_or(60),
        pi_surplus_decay_factor: pi_surplus_decay_factor.unwrap_or(Decimal::new(100, -2)),
        pi_integral_separation_k: pi_integral_separation_k.unwrap_or(Decimal::new(0, -1)),
        pi_feedforward_enabled: pi_feedforward_enabled.unwrap_or(false),
        pi_feedforward_gain: pi_feedforward_gain.unwrap_or(Decimal::new(20, -3)),
        pi_feedforward_smoothing_hours: pi_feedforward_smoothing_hours.unwrap_or(3),
        pi_pulse_guard_enabled: pi_pulse_guard_enabled.unwrap_or(false),
    }
}

pub(super) async fn read(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let mut fields = Fields::new();
    let zone = fields.path(call, 0, "zone_id");
    fields.finish()?;
    let values = parameters::effective(tx, &call.principal, zone).await?;
    Ok(Reply::ok(parameters_json(&values)))
}

pub(super) async fn save(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let mut fields = Fields::new();
    let zone = fields.path(call, 0, "zone_id");
    fields.object(call);
    let input = parameters_input(&mut fields);
    fields.finish()?;
    let values = parameters::replace(tx, actor(call), zone, &input).await?;
    Ok(Reply::ok(parameters_json(&values)))
}

pub(super) async fn save_one(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let mut fields = Fields::new();
    let zone = fields.path(call, 0, "zone_id");
    fields.object(call);
    let value = fields.required("value", validate::number);
    let value = fields.done(value)?;
    let name = call.path.get(1).map_or("", String::as_str);
    let values = parameters::set_one(tx, actor(call), zone, name, value.to_decimal()).await?;
    Ok(Reply::ok(parameters_json(&values)))
}
