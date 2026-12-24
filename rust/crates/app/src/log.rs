//! Structured log lines with the field names of `thermoctl/logging.py`: operators search for them.

use std::io::Write;
use std::sync::atomic::{AtomicU8, Ordering};

use jiff::Timestamp;
use serde_json::{Map, Value};

use crate::config::LogFormat;

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Level {
    Debug,
    Info,
    Warning,
    Error,
    Critical,
}

impl Level {
    pub fn parse(text: &str) -> Option<Self> {
        match text.to_ascii_uppercase().as_str() {
            "DEBUG" | "NOTSET" => Some(Self::Debug),
            "INFO" => Some(Self::Info),
            "WARNING" | "WARN" => Some(Self::Warning),
            "ERROR" => Some(Self::Error),
            "CRITICAL" | "FATAL" => Some(Self::Critical),
            _ => None,
        }
    }

    fn name(self) -> &'static str {
        match self {
            Self::Debug => "DEBUG",
            Self::Info => "INFO",
            Self::Warning => "WARNING",
            Self::Error => "ERROR",
            Self::Critical => "CRITICAL",
        }
    }
}

static MINIMUM: AtomicU8 = AtomicU8::new(1);
static TEXT: AtomicU8 = AtomicU8::new(0);

pub fn configure(level: Level, format: LogFormat) {
    MINIMUM.store(level as u8, Ordering::Relaxed);
    TEXT.store(u8::from(format == LogFormat::Text), Ordering::Relaxed);
}

const SENSITIVE: [&str; 8] = [
    "password",
    "passwort",
    "secret",
    "token",
    "credential",
    "cookie",
    "authorization",
    "apikey",
];

/// A key is sensitive if one of its `_`, `-`, `.` or camel-case segments is such a word.
fn is_sensitive(key: &str) -> bool {
    let mut segments = String::new();
    let mut previous = ' ';
    for c in key.chars() {
        if c.is_ascii_uppercase() && (previous.is_ascii_lowercase() || previous.is_ascii_digit()) {
            segments.push('_');
        }
        segments.push(c.to_ascii_lowercase());
        previous = c;
    }
    segments
        .split(['_', '-', '.'])
        .any(|segment| SENSITIVE.contains(&segment))
}

fn mask(value: Value) -> Value {
    match value {
        Value::Object(map) => Value::Object(
            map.into_iter()
                .map(|(key, value)| {
                    let value = if is_sensitive(&key) {
                        Value::from("***")
                    } else {
                        mask(value)
                    };
                    (key, value)
                })
                .collect(),
        ),
        Value::Array(items) => Value::Array(items.into_iter().map(mask).collect()),
        other => other,
    }
}

/// One finished line without the line break.
pub fn line(
    now: Timestamp,
    level: Level,
    logger: &str,
    message: &str,
    fields: &[(&str, Value)],
    text: bool,
) -> String {
    let fields: Map<String, Value> = fields
        .iter()
        .map(|(key, value)| ((*key).to_owned(), value.clone()))
        .collect();
    let Value::Object(fields) = mask(Value::Object(fields)) else {
        return String::new();
    };
    if text {
        let stamp = now
            .to_zoned(jiff::tz::TimeZone::system())
            .strftime("%Y-%m-%d %H:%M:%S,%3f")
            .to_string();
        let mut out = format!("{stamp} {:<8} {logger}: {message}", level.name());
        if !fields.is_empty() {
            out.push_str(" |");
            for (key, value) in &fields {
                let shown = value
                    .as_str()
                    .map_or_else(|| value.to_string(), str::to_owned);
                out.push_str(&format!(" {key}={shown}"));
            }
        }
        return out;
    }
    let mut data = Map::new();
    let stamp = now.strftime("%Y-%m-%dT%H:%M:%S.%6f+00:00").to_string();
    data.insert("timestamp".to_owned(), stamp.into());
    data.insert("level".to_owned(), level.name().into());
    data.insert("logger".to_owned(), logger.into());
    data.insert("message".to_owned(), message.into());
    data.extend(fields);
    Value::Object(data).to_string()
}

pub fn write(level: Level, logger: &str, message: &str, fields: &[(&str, Value)]) {
    if (level as u8) < MINIMUM.load(Ordering::Relaxed) {
        return;
    }
    let text = TEXT.load(Ordering::Relaxed) == 1;
    let line = line(Timestamp::now(), level, logger, message, fields, text);
    // A closed standard output must not stop the heating.
    let _ = writeln!(std::io::stdout().lock(), "{line}");
}

/// `log!(Info, "thermoctl.services.shadow_loop", "message", "zone_id" => id)`
#[macro_export]
macro_rules! log {
    ($level:ident, $logger:expr, $message:expr $(, $key:literal => $value:expr)* $(,)?) => {
        $crate::log::write(
            $crate::log::Level::$level,
            $logger,
            $message,
            &[$(($key, ::serde_json::json!($value))),*],
        )
    };
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_line_has_the_fields_of_python_and_masks_secrets() {
        let now: Timestamp = "2026-01-02T03:04:05.5Z".parse().unwrap();
        let fields = [
            ("zone_id", Value::from(3)),
            ("mqttPassword", Value::from("x")),
            ("username", Value::from("u")),
        ];
        let text = line(now, Level::Warning, "a.b", "Ärger", &fields, false);
        assert_eq!(
            serde_json::from_str::<Value>(&text).unwrap(),
            serde_json::json!({
                "timestamp": "2026-01-02T03:04:05.500000+00:00", "level": "WARNING",
                "logger": "a.b", "message": "Ärger", "zone_id": 3,
                "mqttPassword": "***", "username": "u",
            })
        );
        assert!(text.contains("Ärger"));
    }
}
