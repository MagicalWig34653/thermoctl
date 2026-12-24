//! Emergency state, health and the remote output test.

use jiff::civil::DateTime;
use thermoctl_db::Tx;
use thermoctl_devices::pyjson::Json;
use thermoctl_domain::probe::{self, Bolts};
use thermoctl_domain::{Actor, emergency, health};

use super::body::{Fields, object};
use super::{Api, Call, Refusal, Reply};
use crate::json::Value;
use crate::output::{decimal, integer, moment, optional, text};
use crate::validate::{self, Checked, Problem};

/// A moment Python marks as UTC.
fn utc(value: DateTime) -> Json {
    match moment(value) {
        Json::Str(naive) => Json::Str(format!("{naive}Z")),
        other => other,
    }
}

fn actuator_json(actuator: &emergency::Actuator) -> Json {
    object(vec![
        ("device_id", integer(actuator.device_id)),
        ("device_name", text(actuator.device_name.clone())),
        ("kind", text(actuator.kind)),
        ("phase", optional(actuator.phase.clone(), text)),
        (
            "phase_deadline_at",
            optional(actuator.phase_deadline_at, moment),
        ),
        ("on_seconds", optional(actuator.on_seconds, integer)),
        ("off_seconds", optional(actuator.off_seconds, integer)),
        (
            "cycle_source",
            optional(actuator.cycle_source.clone(), text),
        ),
        (
            "handover_attempted",
            Json::Bool(actuator.handover_attempted),
        ),
        (
            "handover_result",
            optional(actuator.handover_result.clone(), text),
        ),
        (
            "handover_status_text",
            text(actuator.handover_status_text.clone()),
        ),
        ("restore_attempted", Json::Bool(actuator.restore_attempted)),
        (
            "restore_result",
            optional(actuator.restore_result.clone(), text),
        ),
        (
            "restore_status_text",
            text(actuator.restore_status_text.clone()),
        ),
    ])
}

fn comparison_json(comparison: &emergency::Comparison) -> Json {
    object(vec![
        ("device_id", integer(comparison.device_id)),
        ("device_name", text(comparison.device_name.clone())),
        ("sample_count", integer(comparison.sample_count)),
        ("mean_deviation_k", decimal(comparison.mean_deviation_k)),
        (
            "suggested_offset_text",
            text(comparison.suggested_offset_text.clone()),
        ),
    ])
}

pub(super) async fn emergency_state(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let mut fields = Fields::new();
    let id = fields.path(call, 0, "zone_id");
    fields.finish()?;
    let view = emergency::view(tx, &call.principal, id).await?;
    Ok(Reply::ok(emergency_json(&view)))
}

pub(crate) fn emergency_json(view: &emergency::View) -> Json {
    let banner = view.banner.as_ref();
    object(vec![
        ("zone_id", integer(view.zone_id)),
        ("zone_name", text(view.zone_name.clone())),
        ("stage", text(view.stage.clone())),
        ("stage_label", text(view.stage_label.clone())),
        ("episode_id", optional(view.episode_id, integer)),
        (
            "failure_started_at",
            optional(view.failure_started_at, moment),
        ),
        (
            "active_source_device_id",
            optional(view.active_source_device_id, integer),
        ),
        (
            "active_source_device_name",
            optional(view.active_source_device_name.clone(), text),
        ),
        (
            "source_measured_at",
            optional(view.source_measured_at, moment),
        ),
        (
            "sensor_timeout_seconds",
            optional(view.sensor_timeout_seconds, integer),
        ),
        (
            "recovery_started_at",
            optional(view.recovery_started_at, moment),
        ),
        ("recovery_sample_count", integer(view.recovery_sample_count)),
        ("recovery_samples", optional(view.recovery_samples, integer)),
        (
            "emergency_setpoint_c",
            optional(view.emergency_setpoint_c, decimal),
        ),
        ("outdoor_c", optional(view.outdoor_c, decimal)),
        ("outdoor_status", text(view.outdoor_status)),
        (
            "banner_headline",
            optional(banner.map(|(headline, _)| headline.clone()), text),
        ),
        (
            "banner_detail",
            optional(banner.map(|(_, detail)| detail.clone()), text),
        ),
        (
            "actuators",
            Json::List(view.actuators.iter().map(actuator_json).collect()),
        ),
        (
            "comparisons",
            Json::List(view.comparisons.iter().map(comparison_json).collect()),
        ),
    ])
}

pub(super) async fn health(api: &Api, tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let bridge = api.bridge.read().map(|bridge| *bridge).unwrap_or_default();
    let report = health::report(tx, &call.principal, bridge).await?;
    let per_device = report
        .per_device
        .into_iter()
        .map(|values| {
            object(vec![
                ("device_id", text(values.device_id)),
                ("battery_percent", optional(values.battery_percent, integer)),
                ("signal_quality", optional(values.signal_quality, integer)),
            ])
        })
        .collect();
    let faults = report
        .open_faults
        .into_iter()
        .map(|fault| {
            object(vec![
                ("kind", text(fault.kind)),
                ("since", utc(fault.since)),
                ("zone", text(fault.zone)),
            ])
        })
        .collect();
    Ok(Reply::ok(object(vec![
        ("version", text(api.version.clone())),
        ("mode", text(if report.armed { "armed" } else { "dry_run" })),
        (
            "control",
            object(vec![
                ("last_decision", optional(report.last_decision, utc)),
                ("zones", integer(report.zones)),
                (
                    "zones_with_heat_demand",
                    integer(report.zones_with_heat_demand),
                ),
                (
                    "zones_without_reading",
                    integer(report.zones_without_reading),
                ),
            ]),
        ),
        (
            "devices",
            object(vec![
                ("zigbee_bridge", text(report.zigbee_bridge)),
                (
                    "weakest_battery_percent",
                    optional(report.weakest_battery_percent, integer),
                ),
                (
                    "worst_signal_quality",
                    optional(report.worst_signal_quality, integer),
                ),
                ("silent_devices", integer(report.silent_devices)),
                ("per_device", Json::List(per_device)),
            ]),
        ),
        ("open_faults", Json::List(faults)),
    ])))
}

/// A string that has to match a pattern, reported with the pattern Python declares.
fn matching(
    value: &Value,
    pattern: &'static str,
    matches: impl Fn(&str) -> bool,
    bounds: Option<(usize, usize)>,
) -> Checked<String> {
    let text = validate::string(value)?;
    if let Some((minimum, maximum)) = bounds {
        validate::length(&text, minimum, maximum)?;
    }
    if !matches(&text) {
        return Err(Problem::new(
            "string_pattern_mismatch",
            format!("String should match pattern '{pattern}'"),
        )
        .with("pattern", Json::text(pattern)));
    }
    Ok(text)
}

pub(super) async fn start_probe(api: &Api, tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let mut fields = Fields::new();
    fields.object(call);
    let output = fields.required("output", |value| {
        let number = validate::integer(value)?;
        validate::at_least(number, 1)?;
        Ok(number)
    });
    let person = fields.required("person", |value| {
        let printable = |text: &str| !text.is_empty() && !text.chars().any(char::is_control);
        matching(
            value,
            r"^[^\x00-\x1f\x7f-\x9f]+$",
            printable,
            Some((1, 255)),
        )
    });
    let grant = fields.required("grant_id", |value| {
        let hex = |text: &str| {
            text.len() == 32 && text.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
        };
        matching(value, "^[0-9a-f]{32}$", hex, None)
    });
    fields.forbid_others(&["output", "person", "grant_id"]);
    let ((output, person), grant) = fields.done(output.zip(person).zip(grant))?;
    let actor = Actor {
        principal: &call.principal,
        source: "api",
    };
    let bolts = Bolts {
        sending_allowed: api.sending_allowed,
        instance: &api.instance,
    };
    let start = probe::start(tx, actor, bolts, output, &person, &grant).await?;
    Ok(Reply::ok(object(vec![
        ("accepted", Json::Bool(start.rejection.is_none())),
        ("rejection", optional(start.rejection, text)),
        ("ends_at", optional(start.ends_at, utc)),
    ])))
}

pub(super) async fn probe_status(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let status = probe::status(tx, &call.principal).await?;
    Ok(Reply::ok(object(vec![
        (
            "outputs",
            Json::List(status.outputs.into_iter().map(integer).collect()),
        ),
        ("active_output", optional(status.active_output, integer)),
        ("active_until", optional(status.active_until, utc)),
        ("last_switch", optional(status.last_switch, text)),
    ])))
}
