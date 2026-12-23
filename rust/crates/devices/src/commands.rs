//! Commands that arrive on our own topics (`integrations/mqtt/commands.py`). Only parsing; the
//! limits of the domain apply to whatever comes out.

use std::fmt;

use serde::Serialize;
use thermoctl_types::Decimal;

use crate::pyjson::quoted;
use crate::topics::is_parameter_name;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Kind {
    Setpoint,
    TemporarySetpoint,
    OperatingMode,
    Boost,
    CancelOverride,
    Mode,
    Parameter,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Command {
    pub zone_id: i64,
    pub kind: Kind,
    pub temperature: Option<Decimal>,
    pub operating_mode: Option<String>,
    pub mode_id: Option<i64>,
    pub parameter: Option<String>,
    pub number: Option<Decimal>,
}

/// The topic is ours, but the message is unusable.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CommandError(pub String);

impl fmt::Display for CommandError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for CommandError {}

struct Parts<'a> {
    prefix: &'a str,
    zone: &'a str,
    kind: &'a str,
    key: Option<&'a str>,
}

fn parts(topic: &str) -> Option<Parts<'_>> {
    // Python's `$` also matches before one final newline.
    let topic = topic.strip_suffix('\n').unwrap_or(topic);
    let mut segments = topic.split('/');
    let prefix = segments.next().filter(|p| !p.is_empty())?;
    if segments.next()? != "zones" {
        return None;
    }
    let zone = segments.next()?;
    if segments.next()? != "command" {
        return None;
    }
    let kind = segments.next()?;
    let key = segments.next();
    let digits = |text: &str| !text.is_empty() && text.bytes().all(|b| b.is_ascii_digit());
    let word =
        |text: &str| !text.is_empty() && text.bytes().all(|b| b.is_ascii_lowercase() || b == b'_');
    let sub_key = |text: &str| {
        !text.is_empty() && text.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
    };
    (segments.next().is_none() && digits(zone) && word(kind) && key.is_none_or(sub_key)).then_some(
        Parts {
            prefix,
            zone,
            kind,
            key,
        },
    )
}

/// A zone number beyond the range of the database names no zone; it is kept as such.
fn number(text: &str) -> i64 {
    text.parse().unwrap_or(i64::MAX)
}

/// Whether this topic is addressed to us at all.
pub fn is_command(topic: &str, prefix: &str) -> bool {
    parts(topic).is_some_and(|p| p.prefix == prefix.trim_matches('/') && number(p.zone) >= 1)
}

pub fn parse(topic: &str, payload: &[u8], prefix: &str) -> Result<Command, CommandError> {
    let error = |text: String| Err(CommandError(text));
    let Some(parts) = parts(topic).filter(|p| p.prefix == prefix.trim_matches('/')) else {
        return error(format!("Kein Befehls-Topic dieses Dienstes: {topic}"));
    };
    let zone_id = number(parts.zone);
    if zone_id < 1 {
        return error(format!("Keine gueltige Zonenkennung: {zone_id}"));
    }
    let decoded = String::from_utf8_lossy(payload);
    let text = decoded.trim();
    let mut command = Command {
        zone_id,
        kind: Kind::Boost,
        temperature: None,
        operating_mode: None,
        mode_id: None,
        parameter: None,
        number: None,
    };
    let plain = matches!(
        parts.kind,
        "setpoint" | "temporary_setpoint" | "operating_mode" | "boost" | "cancel_override"
    );
    if plain && parts.key.is_some() {
        return error(format!(
            "Die Befehlsart {} kennt keinen Unterschluessel",
            quoted(parts.kind)
        ));
    }
    match parts.kind {
        "setpoint" | "temporary_setpoint" => {
            command.kind = if parts.kind == "setpoint" {
                Kind::Setpoint
            } else {
                Kind::TemporarySetpoint
            };
            command.temperature = Some(decimal(text, "Temperatur")?);
        }
        "operating_mode" => {
            if !matches!(text, "auto" | "manual" | "off") {
                return error(format!("Unbekannte Betriebsart: {}", quoted(text)));
            }
            command.kind = Kind::OperatingMode;
            command.operating_mode = Some(text.to_owned());
        }
        // A button has no value, only an event.
        "boost" => {}
        "cancel_override" => command.kind = Kind::CancelOverride,
        "mode" => {
            let id = parts
                .key
                .filter(|k| k.bytes().all(|b| b.is_ascii_digit()))
                .map(number)
                .filter(|id| *id >= 1);
            let Some(id) = id else {
                return error(format!(
                    "Keine gueltige Moduskennung: {}",
                    optional(parts.key)
                ));
            };
            command.kind = Kind::Mode;
            command.mode_id = Some(id);
            command.temperature = Some(decimal(text, "Temperatur")?);
        }
        "parameter" => {
            let Some(name) = parts.key.filter(|k| is_parameter_name(k)) else {
                return error(format!(
                    "Kein gueltiger Parametername: {}",
                    optional(parts.key)
                ));
            };
            command.kind = Kind::Parameter;
            command.parameter = Some(name.to_owned());
            command.number = Some(decimal(text, "Zahl")?);
        }
        other => return error(format!("Unbekannte Befehlsart: {}", quoted(other))),
    }
    Ok(command)
}

fn optional(text: Option<&str>) -> String {
    text.map_or_else(|| "None".to_owned(), quoted)
}

/// Home Assistant sends a period, a human sometimes a comma. Python's `Decimal` also reads
/// `NaN` and `Infinity`, which the domain rejects later; they are refused here already.
fn decimal(text: &str, what: &str) -> Result<Decimal, CommandError> {
    text.replace(',', ".")
        .replace('_', "")
        .parse()
        .map_err(|_| CommandError(format!("Keine {what}: {}", quoted(text))))
}

pub fn subscriptions(prefix: &str) -> [String; 2] {
    let base = prefix.trim_matches('/');
    [
        format!("{base}/zones/+/command/+"),
        format!("{base}/zones/+/command/+/+"),
    ]
}
