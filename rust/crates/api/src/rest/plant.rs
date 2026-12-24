//! The plant's operating state and global defaults.

use thermoctl_db::Tx;
use thermoctl_db::models::Setting;
use thermoctl_devices::pyjson::Json;
use thermoctl_domain::Actor;
use thermoctl_domain::plant::{self, Defaults};
use thermoctl_types::Decimal;

use super::body::{Fields, object};
use super::{Call, Refusal, Reply};
use crate::json::Value;
use crate::output::{decimal, integer, optional, text};
use crate::validate::{self, Checked};

fn actor(call: &Call) -> Actor<'_> {
    Actor {
        principal: &call.principal,
        source: "api",
    }
}

fn control_json(row: &Setting) -> Json {
    object(vec![
        ("control_armed", Json::Bool(row.control_armed)),
        ("timezone", text(row.timezone.clone())),
        (
            "polling_interval_seconds",
            integer(row.polling_interval_seconds),
        ),
        (
            "shadow_interval_seconds",
            integer(row.shadow_interval_seconds),
        ),
        ("default_hysteresis_k", decimal(row.default_hysteresis_k)),
        (
            "default_min_on_seconds",
            integer(row.default_min_on_seconds),
        ),
        (
            "default_min_off_seconds",
            integer(row.default_min_off_seconds),
        ),
        (
            "default_sensor_timeout_seconds",
            integer(row.default_sensor_timeout_seconds),
        ),
        (
            "default_window_resume_delay_seconds",
            integer(row.default_window_resume_delay_seconds),
        ),
        ("stuck_reading_hours", integer(row.stuck_reading_hours)),
        (
            "measurement_retention_days",
            integer(row.measurement_retention_days),
        ),
        (
            "shadow_decision_retention_days",
            integer(row.shadow_decision_retention_days),
        ),
        (
            "command_log_retention_days",
            integer(row.command_log_retention_days),
        ),
        ("command_log_max_mb", integer(row.command_log_max_mb)),
        (
            "session_lifetime_seconds",
            integer(row.session_lifetime_seconds),
        ),
        (
            "default_solar_setback_max_k",
            decimal(row.default_solar_setback_max_k),
        ),
        (
            "solar_setback_lookahead_hours",
            integer(row.solar_setback_lookahead_hours),
        ),
        (
            "assumed_relay_lifetime_operations",
            integer(row.assumed_relay_lifetime_operations),
        ),
        (
            "solar_forecast_enabled",
            Json::Bool(row.solar_forecast_enabled),
        ),
        (
            "solar_forecast_latitude",
            optional(row.solar_forecast_latitude, decimal),
        ),
        (
            "solar_forecast_longitude",
            optional(row.solar_forecast_longitude, decimal),
        ),
    ])
}

pub(super) async fn read(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let row = plant::read(tx, &call.principal).await?;
    Ok(Reply::ok(control_json(&row)))
}

pub(super) async fn arm(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let mut fields = Fields::new();
    fields.object(call);
    let armed = fields.required("armed", validate::boolean);
    let reason = fields.optional("reason", validate::string);
    let armed = fields.done(armed)?;
    let row = plant::arm(tx, actor(call), armed, &reason.unwrap_or_default()).await?;
    Ok(Reply::ok(control_json(&row)))
}

fn number(value: &Value) -> Checked<Decimal> {
    validate::number(value).map(|number| number.to_decimal())
}

fn timezone(value: &Value) -> Checked<String> {
    let text = validate::string(value)?;
    validate::length(&text, 1, 64)?;
    Ok(text)
}

pub(super) async fn save_defaults(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let mut fields = Fields::new();
    fields.object(call);
    let zone = fields.required("timezone", timezone);
    let mut whole = |name| fields.required(name, validate::integer);
    let polling = whole("polling_interval_seconds");
    let shadow = whole("shadow_interval_seconds");
    let hysteresis = fields.required("default_hysteresis_k", number);
    let mut whole = |name| fields.required(name, validate::integer);
    let min_on = whole("default_min_on_seconds");
    let min_off = whole("default_min_off_seconds");
    let sensor_timeout = whole("default_sensor_timeout_seconds");
    let window_resume = whole("default_window_resume_delay_seconds");
    let stuck = whole("stuck_reading_hours");
    let measurements = whole("measurement_retention_days");
    let decisions = whole("shadow_decision_retention_days");
    let commands = whole("command_log_retention_days");
    let command_mb = whole("command_log_max_mb");
    let session = whole("session_lifetime_seconds");
    let solar = fields.required("default_solar_setback_max_k", number);
    let mut whole = |name| fields.required(name, validate::integer);
    let lookahead = whole("solar_setback_lookahead_hours");
    let relay = whole("assumed_relay_lifetime_operations");
    fields.finish()?;
    // Without errors every required field was read.
    let missing = || Refusal::Domain(thermoctl_domain::Error::Internal("a field was not read"));
    let defaults = Defaults {
        polling_interval_seconds: polling.ok_or_else(missing)?,
        shadow_interval_seconds: shadow.ok_or_else(missing)?,
        default_hysteresis_k: hysteresis.ok_or_else(missing)?,
        default_min_on_seconds: min_on.ok_or_else(missing)?,
        default_min_off_seconds: min_off.ok_or_else(missing)?,
        default_sensor_timeout_seconds: sensor_timeout.ok_or_else(missing)?,
        default_window_resume_delay_seconds: window_resume.ok_or_else(missing)?,
        stuck_reading_hours: stuck.ok_or_else(missing)?,
        measurement_retention_days: measurements.ok_or_else(missing)?,
        shadow_decision_retention_days: decisions.ok_or_else(missing)?,
        command_log_retention_days: commands.ok_or_else(missing)?,
        command_log_max_mb: command_mb.ok_or_else(missing)?,
        session_lifetime_seconds: session.ok_or_else(missing)?,
        default_solar_setback_max_k: solar.ok_or_else(missing)?,
        solar_setback_lookahead_hours: lookahead.ok_or_else(missing)?,
        assumed_relay_lifetime_operations: relay.ok_or_else(missing)?,
    };
    let zone = zone.ok_or_else(missing)?;
    let row = plant::save_defaults(tx, actor(call), &zone, &defaults).await?;
    Ok(Reply::ok(control_json(&row)))
}

pub(super) async fn save_solar_location(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let mut fields = Fields::new();
    fields.object(call);
    let enabled = fields.required("enabled", validate::boolean);
    let latitude = fields.optional("latitude", validate::string);
    let longitude = fields.optional("longitude", validate::string);
    let enabled = fields.done(enabled)?;
    let row = plant::save_solar_location(
        tx,
        actor(call),
        enabled,
        &latitude.unwrap_or_default(),
        &longitude.unwrap_or_default(),
    )
    .await?;
    Ok(Reply::ok(control_json(&row)))
}
