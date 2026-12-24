//! The weekly schedule, overrides, boost and vacation.

use thermoctl_db::Tx;
use thermoctl_db::models::{Vacation, ZoneOverride};
use thermoctl_devices::pyjson::Json;
use thermoctl_domain::Actor;
use thermoctl_domain::overrides::{self, Duration};
use thermoctl_domain::schedule::{self, Point};

use super::body::{Fields, object};
use super::{Call, Refusal, Reply};
use crate::json::Value;
use crate::output::{decimal, integer, moment, optional, text};
use crate::validate::{self, Bounds, Checked, Limit, Number};

fn actor(call: &Call) -> Actor<'_> {
    Actor {
        principal: &call.principal,
        source: "api",
    }
}

fn point_json(entry: &Point) -> Json {
    object(vec![
        ("id", integer(entry.point.id)),
        ("weekday", integer(entry.point.weekday)),
        ("minute_of_day", integer(entry.point.minute_of_day)),
        ("mode_id", integer(entry.mode.id)),
        ("mode_name", text(entry.mode.name.clone())),
    ])
}

fn zone_id(call: &Call) -> Result<i64, Refusal> {
    let mut fields = Fields::new();
    let id = fields.path(call, 0, "zone_id");
    fields.finish()?;
    Ok(id)
}

pub(super) async fn list(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let points = schedule::list(tx, &call.principal, zone_id(call)?).await?;
    Ok(Reply::ok(Json::List(
        points.iter().map(point_json).collect(),
    )))
}

fn within(minimum: i64, maximum: i64) -> impl Fn(&Value) -> Checked<i64> {
    move |value| {
        let number = validate::integer(value)?;
        validate::at_least(number, minimum)?;
        validate::at_most(number, maximum)?;
        Ok(number)
    }
}

pub(super) async fn create(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let mut fields = Fields::new();
    let zone = fields.path(call, 0, "zone_id");
    fields.object(call);
    let weekday = fields.required("weekday", within(1, 7));
    let minute = fields.required("minute_of_day", within(0, 1439));
    let mode = fields.required("mode_id", validate::integer);
    let ((weekday, minute), mode) = fields.done(weekday.zip(minute).zip(mode))?;
    let point = schedule::create(tx, actor(call), zone, weekday, minute, mode).await?;
    Ok(Reply::created(point_json(&point)))
}

pub(super) async fn move_point(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let mut fields = Fields::new();
    let zone = fields.path(call, 0, "zone_id");
    let point = fields.path(call, 1, "point_id");
    fields.object(call);
    let weekday = fields.required("weekday", within(1, 7));
    let minute = fields.required("minute_of_day", within(0, 1439));
    let (weekday, minute) = fields.done(weekday.zip(minute))?;
    let moved = schedule::move_point(tx, actor(call), zone, point, weekday, minute).await?;
    Ok(Reply::ok(point_json(&moved)))
}

pub(super) async fn delete(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let mut fields = Fields::new();
    let zone = fields.path(call, 0, "zone_id");
    let point = fields.path(call, 1, "point_id");
    fields.finish()?;
    // `delete_view` passes no source to the domain, so the entry says `web`.
    let actor = Actor {
        source: "web",
        ..actor(call)
    };
    schedule::delete(tx, actor, zone, point).await?;
    Ok(Reply::no_content())
}

pub(super) async fn boost(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let boost = overrides::boost(tx, actor(call), zone_id(call)?).await?;
    Ok(Reply::created(object(vec![
        ("zone_id", integer(boost.zone_id)),
        ("mode_code", text(boost.mode_code)),
        ("temperature_c", decimal(boost.temperature_c)),
        ("gilt_bis", moment(boost.ends_at)),
    ])))
}

/// A temperature of a request: the bounds of the domain, shown in the schema.
fn temperature(value: &Value) -> Checked<Number> {
    let bounds = Bounds {
        minimum: Some((-200, "-20.0", Limit::Float(-20.0))),
        maximum: Some((350, "35.0", Limit::Float(35.0))),
        places: Some(1),
    };
    validate::decimal(value, bounds)
}

fn override_json(row: &ZoneOverride) -> Json {
    object(vec![
        ("id", integer(row.id)),
        ("zone_id", integer(row.zone_id)),
        ("temperature_c", optional(row.temperature_c, decimal)),
        ("starts_at", moment(row.starts_at)),
        ("ends_at", optional(row.ends_at, moment)),
        ("cancelled_at", optional(row.cancelled_at, moment)),
    ])
}

pub(super) async fn override_zone(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let mut fields = Fields::new();
    let zone = fields.path(call, 0, "zone_id");
    fields.object(call);
    let temperature_c = fields.required("temperature_c", temperature);
    let minutes = fields.nullable("duration_minutes", |value| {
        let minutes = validate::integer(value)?;
        validate::greater_than(minutes, 0)?;
        Ok(minutes)
    });
    let until = fields.optional("until_next_switch", validate::boolean);
    let temperature_c = fields.done(temperature_c)?;
    let duration = Duration {
        minutes,
        until_next_switch: until.unwrap_or(false),
    };
    let row =
        overrides::create(tx, actor(call), zone, temperature_c.to_decimal(), duration).await?;
    Ok(Reply::created(override_json(&row)))
}

pub(super) async fn cancel_override(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    overrides::cancel(tx, &call.principal, zone_id(call)?).await?;
    Ok(Reply::no_content())
}

fn vacation_json(row: &Vacation) -> Json {
    object(vec![
        ("id", integer(row.id)),
        ("starts_at", moment(row.starts_at)),
        ("ends_at", moment(row.ends_at)),
        ("setback_temperature_c", decimal(row.setback_temperature_c)),
        ("cancelled_at", optional(row.cancelled_at, moment)),
    ])
}

pub(super) async fn vacation(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let row = overrides::vacation(tx, &call.principal).await?;
    Ok(Reply::ok(row.as_ref().map_or(Json::Null, vacation_json)))
}

pub(super) async fn create_vacation(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let mut fields = Fields::new();
    fields.object(call);
    let start = fields.required("start_date", validate::date);
    let end = fields.required("end_date", validate::date);
    let setback = fields.required("setback_temperature_c", temperature);
    let ((start, end), setback) = fields.done(start.zip(end).zip(setback))?;
    let row = overrides::create_vacation(tx, actor(call), start, end, setback.to_decimal()).await?;
    Ok(Reply::created(vacation_json(&row)))
}

pub(super) async fn cancel_vacation(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    overrides::cancel_vacation(tx, actor(call)).await?;
    Ok(Reply::no_content())
}
