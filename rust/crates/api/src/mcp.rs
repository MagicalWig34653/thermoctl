//! The MCP server (`thermoctl/mcp/server.py`): JSON-RPC over the tools, one message at a time.
//!
//! Own code rather than `rmcp`: the SDK would derive the schemas from Rust types, while the
//! recorded document and pydantic's argument errors have to be reproduced exactly.
//!
//! Only reading tools are carried out. Every other tool of the document is refused.

use thermoctl_auth::bearer;
use thermoctl_auth::secret::Token;
use thermoctl_db::models::OperatingMode;
use thermoctl_db::{Db, Tx};
use thermoctl_devices::pyjson::Json;
use thermoctl_domain::command_log::{self, Entry, Filter};
use thermoctl_domain::pi::{self, reason_for};
use thermoctl_domain::{
    Error, Principal, decisions, devices, emergency, modes, overrides, parameters, plant, schedule,
    sensor_failure, zones,
};
use thermoctl_types::{Decimal, Rounding};
use tokio::io::{AsyncBufRead, AsyncBufReadExt, AsyncWrite, AsyncWriteExt};

use crate::json::{self, Value};
use crate::output::{decimal, integer, moment, optional, text};
use crate::rest::{monitoring, sensor_failure as failure_json};
use crate::validate::{self, Problem};

const RECORDED: &str = include_str!("../../../../contracts/documents/mcp_tools.json");

/// The revisions reachable through `initialize`, newest last.
const VERSIONS: [&str; 4] = ["2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"];

const LINE_LIMIT: u64 = 1 << 20;

/// `json.dumps` of an object from name and value pairs.
fn object(fields: Vec<(&str, Json)>) -> Json {
    Json::Object(
        fields
            .into_iter()
            .map(|(name, value)| (name.to_owned(), value))
            .collect(),
    )
}

#[derive(Debug, Clone, Copy)]
enum Kind {
    Int,
    OptText,
    OptMoment,
}

#[derive(Debug, Clone, Copy)]
struct Param {
    name: &'static str,
    kind: Kind,
    required: bool,
}

const fn param(name: &'static str, kind: Kind, required: bool) -> Param {
    Param {
        name,
        kind,
        required,
    }
}

const ZONE: &[Param] = &[param("zone_id", Kind::Int, true)];
const DECISIONS: &[Param] = &[
    param("zone_id", Kind::Int, true),
    param("count", Kind::Int, false),
];
const COMMANDS: &[Param] = &[
    param("zone", Kind::OptText, false),
    param("outcome", Kind::OptText, false),
    param("from_at", Kind::OptMoment, false),
    param("to_at", Kind::OptMoment, false),
    param("limit", Kind::Int, false),
];

/// The parameters of a tool that is carried out.
fn signature(tool: &str) -> Option<&'static [Param]> {
    Some(match tool {
        "list_zones"
        | "list_devices"
        | "read_vacation"
        | "read_control"
        | "read_sensor_failure_defaults" => &[],
        "zone_state"
        | "read_schedule"
        | "read_setpoints"
        | "read_emergency_state"
        | "read_control_parameters"
        | "read_pi_state"
        | "read_sensor_failure_policy" => ZONE,
        "shadow_decisions" => DECISIONS,
        "device_commands" => COMMANDS,
        _ => return None,
    })
}

#[derive(Debug, Default)]
struct Arguments {
    zone_id: i64,
    count: Option<i64>,
    limit: Option<i64>,
    zone: Option<String>,
    outcome: Option<String>,
    from_at: Option<validate::Moment>,
    to_at: Option<validate::Moment>,
}

/// `pre_parse_json` of the SDK: a text holding `null`, a list or an object stands for it.
fn unwrapped(value: &Value, kind: Kind) -> Value {
    if let (Kind::Int | Kind::OptMoment, Value::Str(text)) = (kind, value)
        && let Ok(parsed @ (Value::Null | Value::List(_) | Value::Object(_))) =
            json::parse(text.as_bytes())
    {
        return parsed;
    }
    value.clone()
}

/// Unknown arguments are ignored, as the SDK does.
fn arguments(tool: &str, given: &Value) -> Result<Arguments, String> {
    let mut read = Arguments::default();
    let mut errors: Vec<(&str, Problem)> = Vec::new();
    for param in signature(tool).unwrap_or_default() {
        let Some(value) = given.get(param.name) else {
            if param.required {
                errors.push((param.name, Problem::new("missing", "Field required")));
            }
            continue;
        };
        let value = unwrapped(value, param.kind);
        let optional = !matches!(param.kind, Kind::Int);
        if optional && value == Value::Null {
            continue;
        }
        let outcome = match param.kind {
            Kind::Int => validate::integer(&value).map(|number| match param.name {
                "zone_id" => read.zone_id = number,
                "count" => read.count = Some(number),
                _ => read.limit = Some(number),
            }),
            Kind::OptText => validate::string(&value).map(|text| match param.name {
                "zone" => read.zone = Some(text),
                _ => read.outcome = Some(text),
            }),
            Kind::OptMoment => validate::datetime(&value).map(|moment| match param.name {
                "from_at" => read.from_at = Some(moment),
                _ => read.to_at = Some(moment),
            }),
        };
        if let Err(problem) = outcome {
            errors.push((param.name, problem));
        }
    }
    if errors.is_empty() {
        return Ok(read);
    }
    let plural = if errors.len() == 1 { "" } else { "s" };
    let mut written = format!(
        "{} validation error{plural} for mcp_{tool}Arguments",
        errors.len()
    );
    for (name, problem) in errors {
        let kind = problem.kind;
        written.push_str(&format!(
            "\n{name}\n  {} [type={kind}]\n    For further information visit \
             https://errors.pydantic.dev/2.14/v/{kind}",
            problem.message
        ));
    }
    Err(written)
}

/// Why a call failed; `Some` is a text the client may read.
struct Refused(Option<String>);

impl From<Error> for Refused {
    fn from(error: Error) -> Self {
        match error {
            Error::Db(_) | Error::Internal(_) => Refused(None),
            other => Refused(Some(other.to_string())),
        }
    }
}

impl From<thermoctl_db::Error> for Refused {
    fn from(_: thermoctl_db::Error) -> Self {
        Refused(None)
    }
}

/// What a tool returns, by the shape of its output schema.
enum Output {
    One(Json),
    Many(Vec<Json>),
    Maybe(Option<Json>),
}

impl Output {
    fn result(self) -> Json {
        let content = |items: &[Json]| {
            Json::List(
                items
                    .iter()
                    .map(|item| {
                        object(vec![("type", text("text")), ("text", text(item.compact()))])
                    })
                    .collect(),
            )
        };
        let (content, structured) = match self {
            Output::One(value) => (content(std::slice::from_ref(&value)), value),
            // The SDK writes an empty list as one item holding it.
            Output::Many(items) if items.is_empty() => (
                content(&[Json::List(Vec::new())]),
                object(vec![("result", Json::List(items))]),
            ),
            Output::Many(items) => (content(&items), object(vec![("result", Json::List(items))])),
            Output::Maybe(value) => (
                content(value.as_slice()),
                object(vec![("result", value.unwrap_or(Json::Null))]),
            ),
        };
        object(vec![
            ("content", content),
            ("isError", Json::Bool(false)),
            ("structuredContent", structured),
        ])
    }
}

fn failed(message: String) -> Json {
    let content = object(vec![("type", text("text")), ("text", text(message))]);
    object(vec![
        ("content", Json::List(vec![content])),
        ("isError", Json::Bool(true)),
    ])
}

/// `datetime.isoformat()` of a moment in UTC.
fn utc(value: jiff::civil::DateTime) -> Json {
    match moment(value) {
        Json::Str(naive) => Json::Str(format!("{naive}+00:00")),
        other => other,
    }
}

fn command(principal: &Principal, entry: Entry) -> Json {
    object(vec![
        ("sent_at", utc(entry.sent_at)),
        ("source", text(entry.source)),
        ("zone", text(entry.zone_name)),
        ("device", text(entry.device_name)),
        ("command", text(entry.command)),
        ("payload", text(entry.payload)),
        ("outcome", text(entry.outcome)),
        ("error", optional(entry.error, text)),
        (
            "reason",
            optional(entry.reason, |reason| text(reason_for(principal, &reason))),
        ),
        ("entry_kind", text(entry.entry_kind)),
        ("simulated", Json::Bool(entry.simulated)),
    ])
}

async fn run(
    tx: &mut Tx<'_>,
    principal: &Principal,
    tool: &str,
    arguments: Arguments,
) -> Result<Output, Refused> {
    let id = arguments.zone_id;
    Ok(match tool {
        "list_zones" => {
            let mut listed = Vec::new();
            let visible = zones::list(tx, principal).await?;
            if visible.is_empty() {
                thermoctl_auth::authz::require(principal, "zone.read", None)
                    .map_err(Error::from)?;
            }
            for zone in visible {
                let mode = tx
                    .get::<OperatingMode>(zone.operating_mode_id)
                    .await?
                    .ok_or(Refused(None))?;
                let factor = zone
                    .solar_gain_factor
                    .quantize(2, Rounding::HalfEven)
                    .ok_or(Refused(None))?;
                listed.push(object(vec![
                    ("name", text(zone.name)),
                    ("display_name", text(zone.display_name)),
                    ("operating_mode", text(mode.code)),
                    ("solar_gain_factor", text(factor.to_string())),
                    (
                        "fault_notifications_enabled",
                        Json::Bool(zone.fault_notifications_enabled),
                    ),
                ]));
            }
            Output::Many(listed)
        }
        "zone_state" => {
            let (_, state) = zones::state(tx, principal, id).await?;
            let (row, sensor) = match state {
                Some((row, sensor)) => (Some(row), sensor),
                None => (None, None),
            };
            let row = row.as_ref();
            Output::One(object(vec![
                (
                    "temperature_c",
                    optional(row.and_then(|row| row.temperature_c), decimal),
                ),
                (
                    "measured_at",
                    optional(row.and_then(|row| row.measured_at), moment),
                ),
                ("sensor_state", optional(sensor, text)),
                (
                    "sensor_stuck",
                    Json::Bool(row.is_some_and(|row| row.sensor_stuck)),
                ),
            ]))
        }
        "read_schedule" => Output::Many(
            schedule::list(tx, principal, id)
                .await?
                .into_iter()
                .map(|listed| {
                    object(vec![
                        ("weekday", integer(listed.point.weekday)),
                        ("minute_of_day", integer(listed.point.minute_of_day)),
                        ("mode", text(listed.mode.name)),
                    ])
                })
                .collect(),
        ),
        "read_setpoints" => Output::Many(
            modes::setpoints(tx, principal, id)
                .await?
                .into_iter()
                .filter_map(|setpoint| {
                    let temperature = setpoint.temperature_c?;
                    Some(object(vec![
                        ("mode", text(setpoint.mode.name)),
                        ("temperature_c", decimal(temperature)),
                    ]))
                })
                .collect(),
        ),
        "list_devices" => {
            let mut listed = devices::list(tx, principal).await?;
            listed.sort_by(|a, b| {
                (&a.device.display_name, &a.device.external_id)
                    .cmp(&(&b.device.display_name, &b.device.external_id))
            });
            Output::Many(
                listed
                    .into_iter()
                    .map(|entry| {
                        let health = entry.health.as_ref();
                        let battery: Option<Decimal> = health.and_then(|h| h.battery_percent);
                        object(vec![
                            ("name", text(entry.device.display_name)),
                            ("integration", text(entry.integration)),
                            (
                                "capabilities",
                                Json::List(entry.capabilities.into_iter().map(text).collect()),
                            ),
                            (
                                "letzte_nachricht",
                                optional(health.map(|h| h.last_payload_at), moment),
                            ),
                            ("batterie_prozent", optional(battery, decimal)),
                        ])
                    })
                    .collect(),
            )
        }
        "shadow_decisions" => {
            let count = arguments.count.unwrap_or(10);
            let numbers = principal.ui_profile == thermoctl_auth::principal::UiProfile::Admin;
            let pi = |value: Option<Decimal>| optional(value.filter(|_| numbers), decimal);
            Output::Many(
                decisions::latest(tx, principal, id, count)
                    .await?
                    .into_iter()
                    .map(|row| {
                        object(vec![
                            ("moment", moment(row.decided_at)),
                            ("ist_c", optional(row.temperature_c, decimal)),
                            ("soll_c", optional(row.setpoint_c, decimal)),
                            ("setpoint_reason", text(row.setpoint_reason)),
                            ("would_heat", Json::Bool(row.would_heat)),
                            ("outcome", text(row.outcome_code)),
                            ("reason", text(reason_for(principal, &row.reason))),
                            ("requested_controller", text(row.requested_controller)),
                            ("effective_controller", text(row.effective_controller)),
                            ("pi_integral_before", pi(row.pi_integral_before)),
                            ("pi_integral_after", pi(row.pi_integral_after)),
                            ("pi_raw_duty", pi(row.pi_raw_duty)),
                            ("pi_frozen_duty", pi(row.pi_frozen_duty)),
                            ("pi_feedforward_duty", pi(row.pi_feedforward_duty)),
                        ])
                    })
                    .collect(),
            )
        }
        "device_commands" => {
            let scope = command_log::scope(principal)?;
            let limit = arguments.limit.unwrap_or(command_log::DEFAULT_LIMIT);
            // Python's refusal here is not one whose text reaches the client.
            command_log::check_limit(limit).map_err(|_| Refused(None))?;
            let naive = |moment: Option<validate::Moment>| match moment {
                Some(moment) => moment.naive_utc().map(Some).ok_or(Refused(None)),
                None => Ok(None),
            };
            let filter = Filter {
                zone_name: arguments.zone,
                outcome: arguments.outcome,
                from_at: naive(arguments.from_at)?,
                to_at: naive(arguments.to_at)?,
            };
            let entries = command_log::list(tx, scope.as_deref(), &filter, limit).await?;
            Output::Many(
                entries
                    .into_iter()
                    .map(|entry| command(principal, entry))
                    .collect(),
            )
        }
        "read_emergency_state" => Output::One(monitoring::emergency_json(
            &emergency::view(tx, principal, id).await?,
        )),
        "read_vacation" => Output::Maybe(overrides::vacation(tx, principal).await?.map(|entry| {
            object(vec![
                ("starts_at", moment(entry.starts_at)),
                ("ends_at", moment(entry.ends_at)),
                (
                    "setback_temperature_c",
                    decimal(entry.setback_temperature_c),
                ),
            ])
        })),
        "read_control_parameters" => {
            let (zone, listed) = parameters::described(tx, principal, id).await?;
            let listed = listed
                .into_iter()
                .map(|entry| {
                    let description = entry.description;
                    object(vec![
                        ("name", text(description.name)),
                        ("label", text(description.label)),
                        ("unit", optional(description.unit, text)),
                        ("value", text(entry.value)),
                        ("own_value", Json::Bool(entry.own)),
                        ("minimum", text(description.minimum.to_string())),
                        ("maximum", text(description.maximum.to_string())),
                    ])
                })
                .collect();
            Output::One(object(vec![
                ("zone", text(zone.name)),
                ("parameter", Json::List(listed)),
            ]))
        }
        "read_pi_state" => {
            let zone = zones::visible(tx, principal, id).await?;
            let state = pi::read(tx, principal, id).await?;
            Output::One(object(vec![
                ("zone", text(zone.name)),
                ("zone_id", integer(state.zone_id)),
                ("pi_enabled", Json::Bool(state.enabled)),
                ("integral", optional(state.integral, decimal)),
                (
                    "pending",
                    optional(state.pending, |pending| {
                        object(vec![
                            ("reason", text(pending.reason)),
                            ("integral", decimal(pending.integral)),
                        ])
                    }),
                ),
                (
                    "last_reset",
                    optional(state.last_reset, |reset| {
                        object(vec![
                            ("at", utc(reset.at)),
                            ("reason", optional(reset.reason, text)),
                        ])
                    }),
                ),
            ]))
        }
        "read_control" => {
            let row = plant::read(tx, principal).await?;
            let seconds = |value: i64| text(value.to_string());
            let number = |value: Decimal| text(value.to_string());
            Output::One(object(vec![
                ("armed", Json::Bool(row.control_armed)),
                ("mqtt_startup_latch_state", text("unknown_from_mcp_process")),
                ("timezone", text(row.timezone)),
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
                (
                    "polling_interval_seconds",
                    seconds(row.polling_interval_seconds),
                ),
                (
                    "shadow_interval_seconds",
                    seconds(row.shadow_interval_seconds),
                ),
                ("default_hysteresis_k", number(row.default_hysteresis_k)),
                (
                    "default_min_on_seconds",
                    seconds(row.default_min_on_seconds),
                ),
                (
                    "default_min_off_seconds",
                    seconds(row.default_min_off_seconds),
                ),
                (
                    "default_sensor_timeout_seconds",
                    seconds(row.default_sensor_timeout_seconds),
                ),
                (
                    "default_window_resume_delay_seconds",
                    seconds(row.default_window_resume_delay_seconds),
                ),
                ("stuck_reading_hours", seconds(row.stuck_reading_hours)),
                (
                    "measurement_retention_days",
                    seconds(row.measurement_retention_days),
                ),
                (
                    "shadow_decision_retention_days",
                    seconds(row.shadow_decision_retention_days),
                ),
                (
                    "command_log_retention_days",
                    seconds(row.command_log_retention_days),
                ),
                ("command_log_max_mb", seconds(row.command_log_max_mb)),
                (
                    "session_lifetime_seconds",
                    seconds(row.session_lifetime_seconds),
                ),
                (
                    "default_solar_setback_max_k",
                    number(row.default_solar_setback_max_k),
                ),
                (
                    "solar_setback_lookahead_hours",
                    seconds(row.solar_setback_lookahead_hours),
                ),
                (
                    "assumed_relay_lifetime_operations",
                    seconds(row.assumed_relay_lifetime_operations),
                ),
            ]))
        }
        "read_sensor_failure_defaults" => Output::One(failure_json::defaults_json(
            &sensor_failure::plant_defaults(tx, principal).await?,
        )),
        "read_sensor_failure_policy" => {
            let zone = zones::visible(tx, principal, id).await?;
            let policy = sensor_failure::visible_zone_policy(tx, principal, id).await?;
            let Json::Object(mut fields) = failure_json::policy_json(&policy) else {
                return Err(Refused(None));
            };
            fields.insert(0, ("zone".to_owned(), text(zone.name)));
            Output::One(Json::Object(fields))
        }
        _ => return Err(Refused(None)),
    })
}

#[derive(Debug, Clone)]
pub struct Mcp {
    db: Db,
}

impl Mcp {
    pub fn new(db: Db) -> Self {
        Self { db }
    }

    /// One transaction per call, committed only when the tool succeeded.
    async fn call(&self, token: &Token, tool: &str, given: &Value) -> Result<Output, Refused> {
        let arguments = arguments(tool, given).map_err(|errors| Refused(Some(errors)))?;
        // Before the token is looked at, like Python.
        if tool == "shadow_decisions" && !(1..=100).contains(&arguments.count.unwrap_or(10)) {
            return Err(Refused(None));
        }
        let mut tx = self.db.begin().await?;
        let (_, principal) = bearer::mcp(&mut tx, token)
            .await
            .map_err(|error| match error {
                thermoctl_auth::error::Error::InvalidToken(reason) => {
                    Refused(Some(reason.to_owned()))
                }
                _ => Refused(None),
            })?;
        let output = run(&mut tx, &principal, tool, arguments).await?;
        tx.commit().await?;
        Ok(output)
    }

    async fn tool_call(&self, token: &Token, tool: &str, given: &Value) -> Json {
        let known = match json::parse(RECORDED.as_bytes()) {
            Ok(Value::List(tools)) => tools
                .iter()
                .any(|entry| entry.get("name") == Some(&Value::Str(tool.to_owned()))),
            _ => false,
        };
        if !known {
            return failed(format!("Unknown tool: {tool}"));
        }
        let outcome = match signature(tool) {
            Some(_) => self.call(token, tool, given).await,
            None => Err(Refused(None)),
        };
        tracing::info!(
            target: "thermoctl.mcp", event = "mcp.tool", tool,
            ok = outcome.is_ok(), "mcp.tool"
        );
        match outcome {
            Ok(output) => output.result(),
            Err(Refused(Some(reason))) => failed(format!("Error executing tool {tool}: {reason}")),
            Err(Refused(None)) => failed(format!("Error executing tool {tool}")),
        }
    }

    /// The answer to one message; `None` for a notification or anything without an id.
    pub async fn handle(&self, token: &Token, message: &[u8]) -> Option<String> {
        let message = json::parse(message).ok()?;
        let id = match message.get("id")? {
            Value::Int(literal) => Json::Int(literal.parse().ok()?),
            Value::Str(id) => Json::text(id.clone()),
            _ => return None,
        };
        let Some(Value::Str(method)) = message.get("method") else {
            return None;
        };
        let empty = Value::Object(Vec::new());
        let params = message.get("params").unwrap_or(&empty);
        let listing = |name: &str| Ok(object(vec![(name, Json::List(Vec::new()))]));
        let answer: Result<Json, (i64, &str, String)> = match method.as_str() {
            "initialize" => Ok(initialized(params)),
            "ping" => Ok(object(Vec::new())),
            "tools/list" => match json::parse(RECORDED.as_bytes()) {
                Ok(tools) => Ok(object(vec![("tools", recorded(tools))])),
                Err(_) => Err((-32603, "Internal error", String::new())),
            },
            "resources/list" => listing("resources"),
            "prompts/list" => listing("prompts"),
            "tools/call" => {
                let given = match params.get("arguments") {
                    None | Some(Value::Null) => Some(&empty),
                    Some(given @ Value::Object(_)) => Some(given),
                    Some(_) => None,
                };
                match (params.get("name"), given) {
                    (Some(Value::Str(name)), Some(given)) => {
                        Ok(self.tool_call(token, name, given).await)
                    }
                    _ => Err((-32602, "Invalid request parameters", String::new())),
                }
            }
            _ => Err((-32601, "Method not found", method.clone())),
        };
        let (name, value) = match answer {
            Ok(result) => ("result", result),
            Err((code, message, data)) => (
                "error",
                object(vec![
                    ("code", Json::Int(code)),
                    ("message", text(message)),
                    ("data", text(data)),
                ]),
            ),
        };
        Some(object(vec![("jsonrpc", text("2.0")), ("id", id), (name, value)]).compact())
    }

    /// Newline separated messages until the input ends; every call with the same token.
    pub async fn serve_stdio(
        &self,
        token: &Token,
        mut input: impl AsyncBufRead + Unpin,
        mut output: impl AsyncWrite + Unpin,
    ) -> std::io::Result<()> {
        use tokio::io::AsyncReadExt;
        loop {
            let mut line = Vec::new();
            let read = (&mut input)
                .take(LINE_LIMIT)
                .read_until(b'\n', &mut line)
                .await?;
            if read == 0 || (read as u64 == LINE_LIMIT && !line.ends_with(b"\n")) {
                return Ok(());
            }
            if let Some(mut answer) = self.handle(token, &line).await {
                answer.push('\n');
                output.write_all(answer.as_bytes()).await?;
                output.flush().await?;
            }
        }
    }
}

fn initialized(params: &Value) -> Json {
    let version = match params.get("protocolVersion") {
        Some(Value::Str(asked)) if VERSIONS.contains(&asked.as_str()) => asked.clone(),
        _ => VERSIONS[VERSIONS.len() - 1].to_owned(),
    };
    let changing = |name: &str| (name.to_owned(), Json::Bool(false));
    let capability = |fields| Json::Object(fields);
    object(vec![
        (
            "capabilities",
            object(vec![
                ("prompts", capability(vec![changing("listChanged")])),
                (
                    "resources",
                    capability(vec![changing("listChanged"), changing("subscribe")]),
                ),
                ("tools", capability(vec![changing("listChanged")])),
            ]),
        ),
        ("protocolVersion", text(version)),
        (
            "serverInfo",
            object(vec![("name", text("thermoctl")), ("version", text(""))]),
        ),
    ])
}

/// The recorded document as it is to be written again.
fn recorded(value: Value) -> Json {
    match value {
        Value::Null | Value::Surrogate(_) => Json::Null,
        Value::Bool(value) => Json::Bool(value),
        Value::Int(literal) => literal.parse().map_or(Json::Null, Json::Int),
        Value::Float(value) => Json::Float(value),
        Value::Str(text) => Json::text(text),
        Value::List(items) => Json::List(items.into_iter().map(recorded).collect()),
        Value::Object(fields) => Json::Object(
            fields
                .into_iter()
                .map(|(key, value)| (key, recorded(value)))
                .collect(),
        ),
    }
}
