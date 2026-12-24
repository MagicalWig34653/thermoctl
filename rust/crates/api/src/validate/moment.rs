//! Dates and times as pydantic (speedate) reads them.

use jiff::civil::{Date, DateTime, Time};
use jiff::tz::{Offset, TimeZone};
use jiff::{SignedDuration, Timestamp};

use super::{Checked, Problem};
use crate::json::Value;
use thermoctl_devices::pyjson::Json;

/// Seconds beyond which a number counts as milliseconds.
const MILLISECONDS_ABOVE: f64 = 2e10;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Moment {
    pub wall: DateTime,
    /// Seconds east of UTC, if the input named a zone.
    pub offset: Option<i32>,
}

fn two(bytes: &[u8], at: usize, error: &'static str) -> Result<u32, &'static str> {
    let digit = |index: usize| -> Result<u32, &'static str> {
        let byte = bytes.get(index).ok_or("input is too short")?;
        byte.is_ascii_digit()
            .then(|| u32::from(byte - b'0'))
            .ok_or(error)
    };
    Ok(digit(at)? * 10 + digit(at + 1)?)
}

fn calendar(bytes: &[u8]) -> Result<Date, &'static str> {
    const SEPARATOR: &str = "invalid date separator, expected `-`";
    if bytes.len() < 10 {
        return Err("input is too short");
    }
    let year = two(bytes, 0, "invalid character in year")? * 100
        + two(bytes, 2, "invalid character in year")?;
    if bytes[4] != b'-' {
        return Err(SEPARATOR);
    }
    let month = two(bytes, 5, "invalid character in month")?;
    if bytes[7] != b'-' {
        return Err(SEPARATOR);
    }
    let day = two(bytes, 8, "invalid character in day")?;
    if year == 0 {
        return Err("year 0 is out of range");
    }
    if !(1..=12).contains(&month) {
        return Err("month value is outside expected range of 1-12");
    }
    Date::new(year as i16, month as i8, day as i8)
        .map_err(|_| "day value is outside expected range")
}

/// A whole date-time string. Text after the time that is no zone is refused.
fn date_and_time(text: &str) -> Result<Moment, &'static str> {
    const EXTRA: &str = "unexpected extra characters at the end of the input";
    let bytes = text.as_bytes();
    let date = calendar(bytes)?;
    if bytes.len() == 10 {
        return Ok(Moment {
            wall: date.to_datetime(Time::midnight()),
            offset: None,
        });
    }
    if !matches!(bytes[10], b'T' | b't' | b' ' | b'_') {
        return Err("invalid datetime separator, expected `T`, `t`, `_` or space");
    }
    let rest = &bytes[11..];
    if rest.len() < 5 {
        return Err("input is too short");
    }
    let hour = two(rest, 0, "invalid character in hour")?;
    if rest[2] != b':' {
        return Err("invalid time separator, expected `:`");
    }
    let minute = two(rest, 3, "invalid character in minute")?;
    if hour > 23 {
        return Err("hour value is outside expected range of 0-23");
    }
    if minute > 59 {
        return Err("minute value is outside expected range of 0-59");
    }
    let mut at = 5;
    let mut second = 0;
    let mut micro = 0;
    if rest.get(at) == Some(&b':') {
        second = two(rest, at + 1, "invalid character in second")?;
        if second > 59 {
            return Err("second value is outside expected range of 0-59");
        }
        at += 3;
        if matches!(rest.get(at), Some(b'.' | b',')) {
            let digits = rest[at + 1..]
                .iter()
                .take_while(|b| b.is_ascii_digit())
                .count();
            if digits > 0 {
                for index in 0..6 {
                    let digit = if index < digits {
                        u32::from(rest[at + 1 + index] - b'0')
                    } else {
                        0
                    };
                    micro = micro * 10 + digit;
                }
                at += 1 + digits;
            }
        }
    }
    let zone = &text[11 + at..];
    let offset = match zone {
        "" => None,
        "Z" | "z" => Some(0),
        _ => Some(offset(zone).ok_or(EXTRA)?),
    };
    let time = Time::new(
        hour as i8,
        minute as i8,
        second as i8,
        (micro * 1000) as i32,
    )
    .map_err(|_| "second value is outside expected range of 0-59")?;
    Ok(Moment {
        wall: date.to_datetime(time),
        offset,
    })
}

fn offset(zone: &str) -> Option<i32> {
    let (sign, rest) = if let Some(rest) = zone.strip_prefix('+') {
        (1, rest)
    } else {
        (
            -1,
            zone.strip_prefix('-').or_else(|| zone.strip_prefix('−'))?,
        )
    };
    let rest = rest.as_bytes();
    let minutes_at = match rest.len() {
        4 => 2,
        5 if rest[2] == b':' => 3,
        _ => return None,
    };
    let hours = two(rest, 0, "").ok()?;
    let minutes = two(rest, minutes_at, "").ok()?;
    (hours < 24 && minutes < 60).then(|| sign * (hours * 3600 + minutes * 60) as i32)
}

/// Seconds or milliseconds since 1970, in UTC.
fn from_epoch(number: f64) -> Result<Moment, &'static str> {
    let seconds = if number.abs() > MILLISECONDS_ABOVE {
        number / 1000.0
    } else {
        number
    };
    let micros = (seconds * 1e6).round();
    if !micros.is_finite() || micros.abs() > 2.6e17 {
        return Err("dates after 9999 are not supported as unix timestamps");
    }
    let moment = Timestamp::UNIX_EPOCH
        .checked_add(SignedDuration::from_micros(micros as i64))
        .map_err(|_| "dates after 9999 are not supported as unix timestamps")?;
    let wall = moment.to_zoned(TimeZone::UTC).datetime();
    if wall.year() < 1 {
        return Err("year 0 is out of range");
    }
    Ok(Moment {
        wall,
        offset: Some(0),
    })
}

/// A plain number in a string, which counts as a timestamp.
fn numeric(text: &str) -> Option<f64> {
    let digits = text.strip_prefix(['+', '-']).unwrap_or(text);
    let (whole, fraction) = digits.split_once('.').unwrap_or((digits, "0"));
    let all = |part: &str| !part.is_empty() && part.bytes().all(|b| b.is_ascii_digit());
    // A whole part beyond 64 bits is not read as a number.
    (all(whole) && all(fraction) && whole.parse::<i64>().is_ok())
        .then(|| text.parse().ok())
        .flatten()
}

fn parse(value: &Value) -> Option<Result<Moment, &'static str>> {
    Some(match value {
        Value::Str(text) => match numeric(text) {
            Some(number) => from_epoch(number),
            None => date_and_time(text),
        },
        Value::Int(literal) => match literal.parse::<i64>() {
            Ok(_) => from_epoch(literal.parse().unwrap_or(f64::MAX)),
            Err(_) if literal.starts_with('-') => {
                Err("dates before 0000 are not supported as unix timestamps")
            }
            Err(_) => Err("dates after 9999 are not supported as unix timestamps"),
        },
        Value::Float(number) if *number == f64::NEG_INFINITY => {
            Err("dates before 0000 are not supported as unix timestamps")
        }
        Value::Float(number) if number.is_nan() => Err("NaN values not permitted"),
        Value::Float(number) => from_epoch(*number),
        _ => return None,
    })
}

pub fn datetime(value: &Value) -> Checked<Moment> {
    match parse(value) {
        None => Err(Problem::new(
            "datetime_type",
            "Input should be a valid datetime",
        )),
        Some(Ok(moment)) => Ok(moment),
        Some(Err(error)) => {
            // An integer beyond 64 bits gets an error of its own.
            let (kind, expected) = match value {
                Value::Int(literal) if literal.parse::<i64>().is_err() => {
                    ("datetime_parsing", "datetime")
                }
                Value::Float(number) if !number.is_finite() => ("datetime_parsing", "datetime"),
                _ => ("datetime_from_date_parsing", "datetime or date"),
            };
            Err(
                Problem::new(kind, format!("Input should be a valid {expected}, {error}"))
                    .with("error", Json::text(error)),
            )
        }
    }
}

pub fn date(value: &Value) -> Checked<Date> {
    match parse(value) {
        None => Err(Problem::new("date_type", "Input should be a valid date")),
        Some(Ok(moment)) if moment.wall.time() == Time::midnight() => Ok(moment.wall.date()),
        Some(Ok(_)) => Err(Problem::new(
            "date_from_datetime_inexact",
            "Datetimes provided to dates should have zero time - e.g. be exact dates",
        )),
        Some(Err(error)) => Err(if error == "year 0 is out of range" {
            Problem::new(
                "date_parsing",
                format!("Input should be a valid date in the format YYYY-MM-DD, {error}"),
            )
        } else {
            Problem::new(
                "date_from_datetime_parsing",
                format!("Input should be a valid date or datetime, {error}"),
            )
        }
        .with("error", Json::text(error))),
    }
}

impl Moment {
    /// `time.naive_utc`; `None` where Python's `datetime` cannot hold the result.
    pub fn naive_utc(self) -> Option<DateTime> {
        let Some(seconds) = self.offset else {
            return Some(self.wall);
        };
        let offset = Offset::from_seconds(seconds).ok()?;
        let utc = offset
            .to_timestamp(self.wall)
            .ok()?
            .to_zoned(TimeZone::UTC)
            .datetime();
        (utc.year() >= 1 && utc.year() <= 9999).then_some(utc)
    }
}
