//! `/openapi.json`: the recorded document itself, so that the two cannot differ.

use axum::http::StatusCode;
use axum::response::Response;
use thermoctl_devices::pyjson::Json;

use super::{internal, json_response};
use crate::json::{self, Value};

const RECORDED: &str = include_str!("../../../../../contracts/documents/openapi.json");

pub(super) fn document(version: &str) -> Response {
    match json::parse(RECORDED.as_bytes()) {
        Ok(recorded) => json_response(StatusCode::OK, &convert(recorded, version, "")),
        Err(_) => internal(),
    }
}

/// The recording carries a placeholder where the running version belongs.
fn convert(value: Value, version: &str, at: &str) -> Json {
    match value {
        Value::Null | Value::Surrogate(_) => Json::Null,
        Value::Bool(value) => Json::Bool(value),
        Value::Int(literal) => literal.parse().map_or(Json::Null, Json::Int),
        Value::Float(value) => Json::Float(value),
        Value::Str(_) if at == "/info/version" => Json::text(version),
        Value::Str(text) => Json::text(text),
        Value::List(items) => Json::List(
            items
                .into_iter()
                .map(|item| convert(item, version, ""))
                .collect(),
        ),
        Value::Object(fields) => Json::Object(
            fields
                .into_iter()
                .map(|(key, value)| {
                    // Only the two levels that lead to the version matter.
                    let path = match (at, key.as_str()) {
                        ("", "info") => "/info",
                        ("/info", "version") => "/info/version",
                        _ => "-",
                    };
                    let value = convert(value, version, path);
                    (key, value)
                })
                .collect(),
        ),
    }
}
