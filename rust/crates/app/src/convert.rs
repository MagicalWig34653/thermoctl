//! Between the values of the database layer and those of the core.

use jiff::Timestamp;
use jiff::civil::DateTime;
use jiff::tz::TimeZone;
use serde::Serialize;
use serde::de::DeserializeOwned;
use serde_json::Value;

use crate::error::{AppError, Result};

/// The database holds naive UTC.
pub fn instant(value: DateTime) -> Result<Timestamp> {
    value
        .to_zoned(TimeZone::UTC)
        .map(|zoned| zoned.timestamp())
        .map_err(|_| AppError::data("timestamp out of range"))
}

pub fn instant_option(value: Option<DateTime>) -> Result<Option<Timestamp>> {
    value.map(instant).transpose()
}

pub use thermoctl_db::naive_utc as civil;

pub fn civil_option(value: Option<Timestamp>) -> Option<DateTime> {
    value.map(civil)
}

/// A code of the core as the text the column holds.
pub fn code<T: Serialize>(value: T) -> String {
    match serde_json::to_value(value) {
        Ok(Value::String(text)) => text,
        _ => String::new(),
    }
}

pub fn parse<T: DeserializeOwned>(text: &str) -> Result<T> {
    serde_json::from_value(Value::from(text))
        .map_err(|_| AppError::data(format!("unknown code {text:?} in the database")))
}

pub fn parse_option<T: DeserializeOwned>(text: Option<&str>) -> Result<Option<T>> {
    text.map(parse).transpose()
}
