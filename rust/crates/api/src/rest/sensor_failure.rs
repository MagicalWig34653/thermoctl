//! Emergency operation: the plant's profile and the zones' own settings.

use thermoctl_db::Tx;
use thermoctl_devices::pyjson::Json;
use thermoctl_domain::Actor;
use thermoctl_domain::sensor_failure::{
    self, CurvePoint, PlantDefaults, PlantInput, ZoneInput, ZonePolicy,
};
use thermoctl_types::Decimal;

use super::body::{Fields, not_an_object, object};
use super::{Call, Refusal, Reply};
use crate::json::Value;
use crate::output::{decimal, integer, optional, text};
use crate::validate::{self, Checked, Loc, Problem};

fn actor(call: &Call) -> Actor<'_> {
    Actor {
        principal: &call.principal,
        source: "api",
    }
}

fn number(value: &Value) -> Checked<Decimal> {
    validate::number(value).map(|number| number.to_decimal())
}

pub(crate) fn defaults_json(defaults: &PlantDefaults) -> Json {
    let points = defaults
        .curve_points
        .iter()
        .map(|point| {
            object(vec![
                ("outdoor_c", decimal(point.outdoor_c)),
                ("on_seconds", integer(point.on_seconds)),
                ("off_seconds", integer(point.off_seconds)),
            ])
        })
        .collect();
    object(vec![
        ("profile_id", integer(defaults.profile_id)),
        ("profile_name", text(defaults.profile_name.clone())),
        ("fixed_on_seconds", integer(defaults.fixed_on_seconds)),
        ("fixed_off_seconds", integer(defaults.fixed_off_seconds)),
        ("recovery_seconds", integer(defaults.recovery_seconds)),
        ("recovery_samples", integer(defaults.recovery_samples)),
        (
            "warm_restart_hysteresis_k",
            decimal(defaults.warm_restart_hysteresis_k),
        ),
        ("curve_points", Json::List(points)),
        (
            "emergency_setpoint_c",
            decimal(defaults.emergency_setpoint_c),
        ),
    ])
}

pub(crate) fn policy_json(policy: &ZonePolicy) -> Json {
    let offsets = policy
        .backup_offsets
        .iter()
        .map(|entry| {
            object(vec![
                ("zone_device_id", integer(entry.zone_device_id)),
                ("device_name", text(entry.device_name.clone())),
                ("temperature_backup_offset_k", decimal(entry.offset_k)),
            ])
        })
        .collect();
    object(vec![
        ("enabled", Json::Bool(policy.enabled)),
        ("profile_id", optional(policy.profile_id, integer)),
        ("effective_profile_id", integer(policy.effective_profile_id)),
        ("profile_source", text(policy.profile_source)),
        (
            "emergency_setpoint_c",
            optional(policy.emergency_setpoint_c, decimal),
        ),
        (
            "effective_emergency_setpoint_c",
            decimal(policy.effective_emergency_setpoint_c),
        ),
        ("setpoint_source", text(policy.setpoint_source)),
        ("backup_offsets", Json::List(offsets)),
    ])
}

pub(super) async fn defaults(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let defaults = sensor_failure::plant_defaults(tx, &call.principal).await?;
    Ok(Reply::ok(defaults_json(&defaults)))
}

/// One `WriteCurvePoint`.
fn curve_point(fields: &mut Fields<'_>, index: usize, item: &Value) -> Option<CurvePoint> {
    let here = [
        Loc::Name("body"),
        Loc::Name("curve_points"),
        Loc::Index(index as i64),
    ];
    if !matches!(item, Value::Object(_)) {
        fields.item_error(&here, not_an_object(), item);
        return None;
    }
    let mut read = |name: &'static str, check: fn(&Value) -> Checked<Decimal>| {
        let at = [
            Loc::Name("body"),
            Loc::Name("curve_points"),
            Loc::Index(index as i64),
            Loc::Name(name),
        ];
        match item.get(name) {
            None => {
                let missing = Problem::new("missing", "Field required");
                fields.item_error(&at, missing, item);
                None
            }
            Some(value) => check(value)
                .map_err(|problem| fields.item_error(&at, problem, value))
                .ok(),
        }
    };
    let outdoor = read("outdoor_c", number);
    let mut whole = |name: &'static str| {
        let at = [
            Loc::Name("body"),
            Loc::Name("curve_points"),
            Loc::Index(index as i64),
            Loc::Name(name),
        ];
        match item.get(name) {
            None => {
                let missing = Problem::new("missing", "Field required");
                fields.item_error(&at, missing, item);
                None
            }
            Some(value) => validate::integer(value)
                .map_err(|problem| fields.item_error(&at, problem, value))
                .ok(),
        }
    };
    let on = whole("on_seconds");
    let off = whole("off_seconds");
    Some(CurvePoint {
        outdoor_c: outdoor?,
        on_seconds: on?,
        off_seconds: off?,
    })
}

pub(super) async fn save_defaults(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let mut fields = Fields::new();
    fields.object(call);
    let profile_name = fields.nullable("profile_name", validate::string);
    let fixed_on = fields.required("fixed_on_seconds", validate::integer);
    let fixed_off = fields.required("fixed_off_seconds", validate::integer);
    let recovery_seconds = fields.required("recovery_seconds", validate::integer);
    let recovery_samples = fields.required("recovery_samples", validate::integer);
    let warm = fields.required("warm_restart_hysteresis_k", number);
    let points: Vec<CurvePoint> = fields
        .list("curve_points", false, false)
        .map(|items| {
            items
                .iter()
                .enumerate()
                .filter_map(|(index, item)| curve_point(&mut fields, index, item))
                .collect()
        })
        .unwrap_or_default();
    let setpoint = fields.required("emergency_setpoint_c", number);
    fields.finish()?;
    let missing = || Refusal::Domain(thermoctl_domain::Error::Internal("a field was not read"));
    let input = PlantInput {
        profile_name,
        fixed_on_seconds: fixed_on.ok_or_else(missing)?,
        fixed_off_seconds: fixed_off.ok_or_else(missing)?,
        recovery_seconds: recovery_seconds.ok_or_else(missing)?,
        recovery_samples: recovery_samples.ok_or_else(missing)?,
        warm_restart_hysteresis_k: warm.ok_or_else(missing)?,
        curve_points: points,
        emergency_setpoint_c: setpoint.ok_or_else(missing)?,
    };
    let defaults = sensor_failure::save_plant_defaults(tx, actor(call), &input).await?;
    Ok(Reply::ok(defaults_json(&defaults)))
}

pub(super) async fn zone(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let mut fields = Fields::new();
    let id = fields.path(call, 0, "zone_id");
    fields.finish()?;
    let policy = sensor_failure::zone_policy(tx, &call.principal, id).await?;
    Ok(Reply::ok(policy_json(&policy)))
}

/// `dict[int, Decimal | None]`: the keys are read from their texts.
fn backup_offsets(fields: &mut Fields<'_>, value: &Value) -> Vec<(i64, Option<Decimal>)> {
    const NAME: &str = "backup_offsets";
    let Value::Object(entries) = value else {
        let problem = Problem::new("dict_type", "Input should be a valid dictionary");
        fields.item_error(&[Loc::Name("body"), Loc::Name(NAME)], problem, value);
        return Vec::new();
    };
    let mut read: Vec<(i64, Option<Decimal>)> = Vec::new();
    for (key, value) in entries {
        let text = Value::Str(key.clone());
        let id = validate::integer(&text)
            .map_err(|problem| {
                let at = [
                    Loc::Name("body"),
                    Loc::Name(NAME),
                    Loc::Name(key),
                    Loc::Name("[key]"),
                ];
                fields.item_error(&at, problem, &text);
            })
            .ok();
        let offset = match value {
            Value::Null => Some(None),
            other => number(other)
                .map(Some)
                .map_err(|problem| {
                    let at = [Loc::Name("body"), Loc::Name(NAME), Loc::Name(key)];
                    fields.item_error(&at, problem, other);
                })
                .ok(),
        };
        if let Some((id, offset)) = id.zip(offset) {
            // Two spellings of one number are one key of the dict.
            match read.iter_mut().find(|(known, _)| *known == id) {
                Some(entry) => entry.1 = offset,
                None => read.push((id, offset)),
            }
        }
    }
    read
}

pub(super) async fn save_zone(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let mut fields = Fields::new();
    let id = fields.path(call, 0, "zone_id");
    fields.object(call);
    let enabled = fields.required("enabled", validate::boolean);
    let profile_id = fields.nullable("profile_id", validate::integer);
    let setpoint = fields.nullable("emergency_setpoint_c", number);
    let offsets = fields
        .present("backup_offsets")
        .map(|value| backup_offsets(&mut fields, value));
    let enabled = fields.done(enabled)?;
    let input = ZoneInput {
        enabled,
        profile_id,
        emergency_setpoint_c: setpoint,
        backup_offsets: offsets,
    };
    let policy = sensor_failure::save_zone_policy(tx, actor(call), id, &input).await?;
    Ok(Reply::ok(policy_json(&policy)))
}
