//! What a device reports (`thermoctl/domain/reading.py`), reduced to the values the rules use.

use std::fmt;

use jiff::Timestamp;
use serde::de::{Deserializer, MapAccess, Visitor};
use serde::{Deserialize, Serialize};
use serde_json::value::RawValue;
use thermoctl_types::Decimal;

use crate::clock::{elapsed, seconds, to_microseconds};
use crate::sensor::FUTURE_TOLERANCE_SECONDS;
use crate::storage::stored_float;

/// Every number without a range of its own only has to fit the columns it is stored in.
const LARGEST_NUMBER: Decimal = Decimal::new(1, 8);

/// Whether `number` can be a real value of this capability (`None`: any other field). Anything
/// else is a transmission or sensor fault: as "no value" the sensor simply ages out.
pub fn plausible_number(capability: Option<&str>, number: Decimal) -> bool {
    let (low, high) = match capability {
        Some("temperature") => (Decimal::new(-60, 0), Decimal::new(125, 0)),
        Some("battery") => (Decimal::ZERO, Decimal::new(100, 0)),
        Some("link_quality") => (Decimal::ZERO, Decimal::new(10_000, 0)),
        _ => return number.abs() < LARGEST_NUMBER,
    };
    low <= number && number <= high
}

/// The name of the device in `<base>/<name>`; `None` for every other topic.
pub fn device_of<'a>(topic: &'a str, base: &str) -> Option<&'a str> {
    let base = base.trim_matches('/');
    let name = topic.strip_prefix(base)?.strip_prefix('/')?;
    (!name.is_empty() && !name.contains('/') && name != "bridge").then_some(name)
}

/// The fields of a JSON object in their order. A repeated name keeps its first place and its
/// last value, as in Python.
struct Fields(Vec<(String, Box<RawValue>)>);

impl<'de> Deserialize<'de> for Fields {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        struct FieldsVisitor;

        impl<'de> Visitor<'de> for FieldsVisitor {
            type Value = Fields;

            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("an object")
            }

            fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Fields, A::Error> {
                let mut fields: Vec<(String, Box<RawValue>)> = Vec::new();
                while let Some((name, value)) = map.next_entry::<String, Box<RawValue>>()? {
                    // Unknown fields do not matter, and dropping them keeps this linear.
                    if !matches!(
                        name.as_str(),
                        "temperature" | "local_temperature" | "contact" | "last_seen"
                    ) {
                        continue;
                    }
                    match fields.iter_mut().find(|(known, _)| *known == name) {
                        Some(field) => field.1 = value,
                        None => fields.push((name, value)),
                    }
                }
                Ok(Fields(fields))
            }
        }

        deserializer.deserialize_map(FieldsVisitor)
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum Value {
    /// `None`: the device sent something that is no number.
    Temperature(Option<Decimal>),
    /// `true` is closed, as Zigbee2MQTT reports it. `None`: neither open nor closed.
    Contact(Option<bool>),
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Readings {
    pub measured_at: Timestamp,
    pub values: Vec<Value>,
}

/// An ISO 8601 instant with an offset. Without one the zone is unknown, and a wrong time is
/// worse than the time of receipt.
fn instant(text: &str) -> Option<Timestamp> {
    let foreign = |c: char| !(c.is_ascii_digit() || "+-:.,TZ ".contains(c));
    let (_, time) = text.split_once(['T', ' '])?;
    if text.contains(foreign) || time.split(['+', '-', 'Z']).next()?.ends_with(":60") {
        return None;
    }
    text.parse().ok().map(to_microseconds)
}

fn measured_at(last_seen: Option<&str>, received_at: Timestamp) -> Timestamp {
    last_seen
        .and_then(|raw| serde_json::from_str::<String>(raw).ok())
        .and_then(|text| instant(&text))
        .filter(|measured| elapsed(received_at, *measured) <= seconds(FUTURE_TOLERANCE_SECONDS))
        .unwrap_or(received_at)
}

/// The readings of a state message. `None`: not a usable message.
pub fn readings(payload: &str, received_at: Timestamp) -> Option<Readings> {
    let payload = payload.strip_prefix('\u{feff}').unwrap_or(payload);
    let Fields(fields) = serde_json::from_str(payload).ok()?;
    let last_seen = fields.iter().find(|(name, _)| name == "last_seen");
    let measured_at = measured_at(last_seen.map(|(_, raw)| raw.get()), received_at);

    let mut values = Vec::new();
    for (name, raw) in &fields {
        let raw = raw.get();
        let is_number = raw.starts_with(|c: char| c == '-' || c.is_ascii_digit());
        if name == "last_seen" || raw == "null" || raw.starts_with(['{', '[']) {
            continue;
        }
        values.push(if name == "contact" {
            let text = serde_json::from_str::<String>(raw);
            Value::Contact(match text.as_deref().unwrap_or(raw) {
                "true" => Some(true),
                "false" => Some(false),
                _ => None,
            })
        } else if is_number {
            let plausible = raw
                .parse()
                .is_ok_and(|number| plausible_number(Some("temperature"), number));
            if !plausible {
                continue;
            }
            Value::Temperature(Some(stored_float(raw.parse().ok()?, 3)?))
        } else {
            Value::Temperature(None)
        });
    }
    Some(Readings {
        measured_at,
        values,
    })
}
