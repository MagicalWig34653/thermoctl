//! Values written the way pydantic writes them.

use jiff::civil::DateTime;
use thermoctl_devices::pyjson::Json;
use thermoctl_types::Decimal;

pub fn integer(value: i64) -> Json {
    Json::Int(value)
}

pub fn text(value: impl Into<String>) -> Json {
    Json::Str(value.into())
}

pub fn decimal(value: Decimal) -> Json {
    Json::Str(value.to_string())
}

/// A naive moment; microseconds only if there are any.
pub fn moment(value: DateTime) -> Json {
    let mut written = format!(
        "{:04}-{:02}-{:02}T{:02}:{:02}:{:02}",
        value.year(),
        value.month(),
        value.day(),
        value.hour(),
        value.minute(),
        value.second()
    );
    let micros = value.subsec_nanosecond() / 1000;
    if micros != 0 {
        written.push_str(&format!(".{micros:06}"));
    }
    Json::Str(written)
}

pub fn optional<T>(value: Option<T>, write: impl FnOnce(T) -> Json) -> Json {
    value.map_or(Json::Null, write)
}

pub fn boolean_or_null(value: Option<bool>) -> Json {
    optional(value, Json::Bool)
}
