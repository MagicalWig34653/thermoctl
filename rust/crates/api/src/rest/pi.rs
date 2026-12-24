//! The PI integral of a zone.

use thermoctl_db::Tx;
use thermoctl_devices::pyjson::Json;
use thermoctl_domain::Actor;
use thermoctl_domain::pi::{self, State, Wanted};

use super::body::{Fields, object};
use super::{Call, Refusal, Reply};
use crate::json::Value;
use crate::output::{decimal, integer, moment, optional, text};
use crate::validate;

fn actor(call: &Call) -> Actor<'_> {
    Actor {
        principal: &call.principal,
        source: "api",
    }
}

fn state_json(state: &State) -> Json {
    object(vec![
        ("zone_id", integer(state.zone_id)),
        ("enabled", Json::Bool(state.enabled)),
        ("integral", optional(state.integral, decimal)),
        (
            "pending",
            optional(state.pending.as_ref(), |pending| {
                object(vec![
                    ("reason", text(pending.reason.clone())),
                    ("integral", decimal(pending.integral)),
                ])
            }),
        ),
        (
            "last_reset",
            optional(state.last_reset.as_ref(), |reset| {
                object(vec![
                    ("at", moment(reset.at)),
                    ("reason", optional(reset.reason.clone(), text)),
                ])
            }),
        ),
    ])
}

fn zone_id(call: &Call) -> Result<i64, Refusal> {
    let mut fields = Fields::new();
    let id = fields.path(call, 0, "zone_id");
    fields.finish()?;
    Ok(id)
}

pub(super) async fn read(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let state = pi::read(tx, &call.principal, zone_id(call)?).await?;
    Ok(Reply::ok(state_json(&state)))
}

pub(super) async fn reset(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let state = pi::reset(tx, actor(call), zone_id(call)?).await?;
    Ok(Reply::ok(state_json(&state)))
}

/// `pi_intervention.check_value` takes anything and reads it as `Decimal(str(raw))`.
fn wanted(value: Option<&Value>) -> Wanted {
    match value {
        None | Some(Value::Null | Value::Bool(_)) => Wanted::Unreadable,
        Some(value) => match validate::number(value) {
            Ok(number) => Wanted::Number(number.to_decimal()),
            Err(problem) if problem.kind == "finite_number" => Wanted::Infinite,
            Err(_) => Wanted::Unreadable,
        },
    }
}

pub(super) async fn set(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let mut fields = Fields::new();
    let zone = fields.path(call, 0, "zone_id");
    fields.object(call);
    let value = wanted(fields.any("value"));
    fields.finish()?;
    let state = pi::set(tx, actor(call), zone, value).await?;
    Ok(Reply::ok(state_json(&state)))
}
