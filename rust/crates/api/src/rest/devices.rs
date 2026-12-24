//! Devices and the log of the commands sent towards them.

use thermoctl_db::Tx;
use thermoctl_devices::pyjson::Json;
use thermoctl_domain::command_log::{self, Entry, Filter};
use thermoctl_domain::pi::reason_for;
use thermoctl_domain::{Error, devices};

use super::body::object;
use super::{Call, Refusal, Reply};
use crate::json::Value;
use crate::output::{decimal, integer, moment, optional, text};
use crate::validate::{self, Errors, Loc};

pub(super) async fn list(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let listed = devices::list(tx, &call.principal).await?;
    let devices = listed
        .into_iter()
        .map(|entry| {
            let health = entry.health.as_ref();
            object(vec![
                ("id", integer(entry.device.id)),
                ("external_id", text(entry.device.external_id)),
                ("display_name", text(entry.device.display_name)),
                ("integration", text(entry.integration)),
                ("model", optional(entry.device.model, text)),
                ("is_group", Json::Bool(entry.device.is_group)),
                (
                    "capabilities",
                    Json::List(entry.capabilities.into_iter().map(text).collect()),
                ),
                (
                    "last_payload_at",
                    optional(health.map(|h| h.last_payload_at), moment),
                ),
                (
                    "battery_percent",
                    optional(health.and_then(|h| h.battery_percent), decimal),
                ),
                (
                    "link_quality",
                    optional(health.and_then(|h| h.link_quality), integer),
                ),
                (
                    "availability",
                    optional(health.and_then(|h| h.availability.clone()), text),
                ),
                (
                    "zones",
                    Json::List(entry.zones.into_iter().map(text).collect()),
                ),
            ])
        })
        .collect();
    Ok(Reply::ok(Json::List(devices)))
}

fn entry_json(entry: Entry, reason: Option<String>) -> Json {
    let sent_at = match moment(entry.sent_at) {
        Json::Str(naive) => Json::Str(format!("{naive}Z")),
        other => other,
    };
    object(vec![
        ("id", integer(entry.id)),
        ("sent_at", sent_at),
        ("source", text(entry.source)),
        ("zone", text(entry.zone_name)),
        ("device", text(entry.device_name)),
        ("command", text(entry.command)),
        ("payload", text(entry.payload)),
        ("outcome", text(entry.outcome)),
        ("error", optional(entry.error, text)),
        ("reason", optional(reason, text)),
        ("entry_kind", text(entry.entry_kind)),
        ("simulated", Json::Bool(entry.simulated)),
    ])
}

/// The query parameters; an unparsable moment or limit is collected with its place.
struct Query {
    filter: Filter,
    limit: i64,
    /// A moment that has no UTC equivalent.
    outside: bool,
}

fn query(call: &Call) -> Result<Query, Refusal> {
    let mut errors = Errors::default();
    let value = |name: &str| call.query(name).map(|text| Value::Str(text.to_owned()));
    let mut outside = false;
    let mut moment_of = |name: &'static str, errors: &mut Errors| {
        let input = value(name)?;
        match validate::datetime(&input) {
            Ok(moment) => moment.naive_utc().or_else(|| {
                outside = true;
                None
            }),
            Err(problem) => {
                errors.push(
                    &[Loc::Name("query"), Loc::Name(name)],
                    problem,
                    Some(&input),
                );
                None
            }
        }
    };
    let from_at = moment_of("from_at", &mut errors);
    let to_at = moment_of("to_at", &mut errors);
    let limit = match value("limit") {
        None => command_log::DEFAULT_LIMIT,
        Some(input) => validate::integer(&input).unwrap_or_else(|problem| {
            errors.push(
                &[Loc::Name("query"), Loc::Name("limit")],
                problem,
                Some(&input),
            );
            0
        }),
    };
    if !errors.is_empty() {
        return Err(Refusal::Invalid(errors));
    }
    Ok(Query {
        filter: Filter {
            zone_name: call.query("zone").map(str::to_owned),
            from_at,
            to_at,
            outcome: call.query("outcome").map(str::to_owned),
        },
        limit,
        outside,
    })
}

pub(super) async fn commands(tx: &mut Tx<'_>, call: &Call) -> Result<Reply, Refusal> {
    let query = query(call)?;
    let scope = command_log::scope(&call.principal)?;
    command_log::check_limit(query.limit)?;
    if query.outside {
        return Err(Error::invalid("limit", "Zeitpunkt außerhalb des gültigen Bereichs").into());
    }
    let entries = command_log::list(tx, scope.as_deref(), &query.filter, query.limit).await?;
    Ok(Reply::ok(Json::List(
        entries
            .into_iter()
            .map(|entry| {
                let reason = entry
                    .reason
                    .as_deref()
                    .map(|reason| reason_for(&call.principal, reason));
                entry_json(entry, reason)
            })
            .collect(),
    )))
}
