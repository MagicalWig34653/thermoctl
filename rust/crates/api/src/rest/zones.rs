//! Zones, modes, setpoints, state and the caller.

use thermoctl_auth::authz;
use thermoctl_db::models::{SensorStatus, SetpointMode, Zone, ZoneState};
use thermoctl_db::{Query, Tx};
use thermoctl_devices::pyjson::Json;
use thermoctl_domain::modes::{self, Setpoint};
use thermoctl_domain::zones::{self, ZoneInput};
use thermoctl_domain::{Actor, Error};
use thermoctl_types::Decimal;

use super::body::{Fields, not_an_object, object};
use super::{Call, Refusal, Reply};
use crate::json::Value;
use crate::output::{boolean_or_null, decimal, integer, moment, optional, text};
use crate::validate::{self, Bounds, Limit, Loc, Problem};

fn actor(call: &Call) -> Actor<'_> {
    Actor {
        principal: &call.principal,
        source: "api",
    }
}

fn zone_json(zone: &Zone) -> Json {
    object(vec![
        ("id", integer(zone.id)),
        ("name", text(zone.name.clone())),
        ("display_name", text(zone.display_name.clone())),
        ("solar_gain_factor", decimal(zone.solar_gain_factor)),
        (
            "fault_notifications_enabled",
            Json::Bool(zone.fault_notifications_enabled),
        ),
    ])
}

pub(super) async fn list(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let zones = zones::list(tx, &call.principal).await?;
    Ok(Reply::ok(Json::List(zones.iter().map(zone_json).collect())))
}

pub(super) async fn one(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let mut fields = Fields::new();
    let id = fields.path(call, 0, "zone_id");
    fields.finish()?;
    let zone = zones::visible(tx, &call.principal, id).await?;
    Ok(Reply::ok(zone_json(&zone)))
}

const ZONE_FIELDS: &[&str] = &[
    "name",
    "display_name",
    "operating_mode_id",
    "sort_order",
    "temperature_source_device_ids",
    "solar_gain_factor",
    "fault_notifications_enabled",
];

/// `WriteZone`.
fn zone_input(mut fields: Fields<'_>) -> Result<ZoneInput, Refusal> {
    let bounded = |maximum: usize| {
        move |value: &Value| {
            let text = validate::string(value)?;
            validate::length(&text, 1, maximum)?;
            Ok(text)
        }
    };
    let name = fields.required("name", bounded(64));
    let display_name = fields.required("display_name", bounded(128));
    let operating_mode_id = fields.required("operating_mode_id", validate::integer);
    let sort_order = fields.optional("sort_order", validate::integer);
    let sensors = fields
        .list("temperature_source_device_ids", true, false)
        .map(|items| {
            items
                .iter()
                .enumerate()
                .filter_map(|(index, item)| match validate::integer(item) {
                    Ok(id) => Some(id),
                    Err(problem) => {
                        let loc = [
                            Loc::Name("body"),
                            Loc::Name("temperature_source_device_ids"),
                            Loc::Index(index as i64),
                        ];
                        fields.item_error(&loc, problem, item);
                        None
                    }
                })
                .collect()
        });
    let solar = fields.optional("solar_gain_factor", |value| {
        let bounds = Bounds {
            minimum: Some((0, "0", Limit::Int(0))),
            maximum: Some((10, "1", Limit::Int(1))),
            places: None,
        };
        validate::decimal(value, bounds)
    });
    let notifications = fields.nullable("fault_notifications_enabled", validate::boolean);
    fields.forbid_others(ZONE_FIELDS);
    let input = match (name, display_name, operating_mode_id) {
        (Some(name), Some(display_name), Some(operating_mode_id)) => Some(ZoneInput {
            name,
            display_name,
            operating_mode_id,
            sort_order: sort_order.unwrap_or(0),
            solar_gain_factor: solar.map_or(Decimal::ZERO, |number| number.to_decimal()),
            sensors,
            fault_notifications_enabled: notifications,
        }),
        _ => None,
    };
    fields.done(input)
}

pub(super) async fn create(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let mut fields = Fields::new();
    fields.object(call);
    let input = zone_input(fields)?;
    let zone = zones::create(tx, actor(call), input).await?;
    Ok(Reply::created(zone_json(&zone)))
}

pub(super) async fn save(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let mut fields = Fields::new();
    let id = fields.path(call, 0, "zone_id");
    fields.object(call);
    let input = zone_input(fields)?;
    let zone = zones::update(tx, actor(call), id, input).await?;
    Ok(Reply::ok(zone_json(&zone)))
}

pub(super) async fn delete(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let mut fields = Fields::new();
    let id = fields.path(call, 0, "zone_id");
    fields.finish()?;
    zones::delete(tx, actor(call), id).await?;
    Ok(Reply::no_content())
}

fn mode_json(mode: &SetpointMode) -> Json {
    object(vec![
        ("id", integer(mode.id)),
        ("code", text(mode.code.clone())),
        ("name", text(mode.name.clone())),
        ("sort_order", integer(mode.sort_order)),
        ("is_builtin", Json::Bool(mode.is_builtin)),
    ])
}

pub(super) async fn modes(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let modes = modes::list(tx, &call.principal).await?;
    Ok(Reply::ok(Json::List(modes.iter().map(mode_json).collect())))
}

pub(super) async fn create_mode(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let mut fields = Fields::new();
    fields.object(call);
    let code = fields.required("code", validate::string);
    let name = fields.required("name", validate::string);
    let sort_order = fields.optional("sort_order", validate::integer);
    let (code, name) = fields.done(code.zip(name))?;
    let mode = modes::create(tx, actor(call), &code, &name, sort_order.unwrap_or(0)).await?;
    Ok(Reply::created(mode_json(&mode)))
}

fn setpoints_json(setpoints: &[Setpoint]) -> Json {
    Json::List(
        setpoints
            .iter()
            .map(|entry| {
                object(vec![
                    ("mode_id", integer(entry.mode.id)),
                    ("mode_code", text(entry.mode.code.clone())),
                    ("mode_name", text(entry.mode.name.clone())),
                    ("temperature_c", optional(entry.temperature_c, decimal)),
                ])
            })
            .collect(),
    )
}

pub(super) async fn setpoints(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let mut fields = Fields::new();
    let id = fields.path(call, 0, "zone_id");
    fields.finish()?;
    let setpoints = modes::setpoints(tx, &call.principal, id).await?;
    Ok(Reply::ok(setpoints_json(&setpoints)))
}

/// One item of `WriteSetpoints`.
fn setpoint_entry(
    fields: &mut Fields<'_>,
    index: usize,
    item: &Value,
) -> Option<(i64, Option<Decimal>)> {
    let at = |name: &'static str| {
        [
            Loc::Name("body"),
            Loc::Name("setpoints"),
            Loc::Index(index as i64),
            Loc::Name(name),
        ]
    };
    if !matches!(item, Value::Object(_)) {
        let loc = [
            Loc::Name("body"),
            Loc::Name("setpoints"),
            Loc::Index(index as i64),
        ];
        fields.item_error(&loc, not_an_object(), item);
        return None;
    }
    let missing = || Problem::new("missing", "Field required");
    let mode = match item.get("mode_id") {
        None => {
            fields.item_error(&at("mode_id"), missing(), item);
            None
        }
        Some(value) => validate::integer(value)
            .map_err(|problem| fields.item_error(&at("mode_id"), problem, value))
            .ok(),
    };
    let temperature = match item.get("temperature_c") {
        None => {
            fields.item_error(&at("temperature_c"), missing(), item);
            None
        }
        Some(Value::Null) => Some(None),
        Some(value) => validate::number(value)
            .map(|number| Some(number.to_decimal()))
            .map_err(|problem| fields.item_error(&at("temperature_c"), problem, value))
            .ok(),
    };
    mode.zip(temperature)
}

pub(super) async fn save_setpoints(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let mut fields = Fields::new();
    let id = fields.path(call, 0, "zone_id");
    fields.object(call);
    let entries = fields.list("setpoints", false, true).map(|items| {
        items
            .iter()
            .enumerate()
            .filter_map(|(index, item)| setpoint_entry(&mut fields, index, item))
            .collect::<Vec<_>>()
    });
    let entries = fields.done(entries)?;
    let setpoints = modes::update_setpoints(tx, actor(call), id, &entries).await?;
    Ok(Reply::ok(setpoints_json(&setpoints)))
}

pub(super) async fn state(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let mut fields = Fields::new();
    let id = fields.path(call, 0, "zone_id");
    fields.finish()?;
    zones::visible(tx, &call.principal, id).await?;
    let missing = || Refusal::from(Error::NotFound("Zonenzustand nicht gefunden".to_owned()));
    let state = tx
        .first(Query::<ZoneState>::new().eq("zone_id", id))
        .await?
        .ok_or_else(missing)?;
    let sensor = tx
        .get::<SensorStatus>(state.sensor_status_id)
        .await?
        .ok_or_else(missing)?;
    Ok(Reply::ok(object(vec![
        ("zone_id", integer(state.zone_id)),
        ("temperature_c", optional(state.temperature_c, decimal)),
        ("measured_at", optional(state.measured_at, moment)),
        ("sensor_status", text(sensor.code)),
        ("sensor_stuck", Json::Bool(state.sensor_stuck)),
        ("window_open", boolean_or_null(state.window_open)),
        ("updated_at", moment(state.updated_at)),
    ])))
}

pub(super) fn me(call: &Call) -> Result<Reply, Refusal> {
    authz::require(&call.principal, "token.self", None).map_err(Error::from)?;
    let token = &call.token;
    Ok(Reply::ok(object(vec![
        ("id", integer(token.id)),
        ("name", text(token.name.clone())),
        ("prefix", text(token.prefix.clone())),
        ("user_id", integer(token.user_id)),
        ("expires_at", optional(token.expires_at, moment)),
    ])))
}
