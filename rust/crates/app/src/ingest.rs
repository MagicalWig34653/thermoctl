//! Writes a received Zigbee2MQTT message into the database (`services/ingest.py`,
//! `domain/reading.py`, `domain/wall_controller.py`, `apply_read_channels`). One message, one
//! transaction of the caller.

use std::collections::{BTreeSet, HashSet};
use std::fmt;

use jiff::Timestamp;
use serde::de::{MapAccess, Visitor};
use serde::{Deserialize, Deserializer};
use serde_json::value::RawValue;
use thermoctl_control::reading::plausible_number;
use thermoctl_control::sensor::FUTURE_TOLERANCE_SECONDS;
use thermoctl_db::models::{
    ChannelKind, ControllerBinding, ControllerChannel, ControllerCommand, Device, DeviceCapability,
    DeviceCapabilityLink, DeviceHealth, DeviceProperty, DevicePropertyValue, DeviceRole,
    Integration, Measurement, Zone, ZoneDevice, ZoneTemperatureSource,
};
use thermoctl_db::{Query, Tx, Value as Column};
use thermoctl_devices::classes::{self, DeviceDescription};
use thermoctl_devices::identity::namespaced_device_id;
use thermoctl_devices::topics::{MessageKind, trim};
use thermoctl_types::{Decimal, Rounding};

use crate::commands::{self, Rejected};
use crate::convert::{civil, instant, instant_option};
use crate::error::{AppError, Result};
use crate::log;

const LOGGER: &str = "thermoctl.services.ingest";
const READING_LOGGER: &str = "thermoctl.domain.reading";
const BUTTON_LOGGER: &str = "thermoctl.domain.wall_controller";
const CHANNEL_LOGGER: &str = "thermoctl.domain.wall_controller_channels";
const TEXT_MAX_LENGTH: usize = 191;
const DISPLAY_NAME_LENGTH: usize = 128;
const EXTERNAL_SUFFIX: &str = " (extern)";

/// The fields of a state message that are readings.
fn capability_of(field: &str) -> Option<&'static str> {
    Some(match field {
        "action" => "action",
        "battery" => "battery",
        "contact" => "contact",
        "current_heating_setpoint" => "setpoint",
        "energy" => "energy",
        "humidity" => "humidity",
        "illuminance" => "illuminance",
        "linkquality" => "link_quality",
        "local_temperature" | "temperature" => "temperature",
        "occupancy" => "occupancy",
        "position" => "valve_position",
        "power" => "power",
        "running_state" => "running_state",
        "soil_moisture" => "soil_moisture",
        "state" => "switch",
        "window_open" => "window_open",
        _ => return None,
    })
}

/// One value of a state message.
#[derive(Debug, Clone, PartialEq, Eq)]
enum Raw {
    Number(Decimal),
    Flag(bool),
    Text(String),
    Null,
    /// A list or an object.
    Composite,
}

impl Raw {
    fn read(raw: &str) -> Option<Self> {
        Some(match raw.bytes().next()? {
            b'{' | b'[' => Self::Composite,
            b'"' => Self::Text(serde_json::from_str(raw).ok()?),
            b't' => Self::Flag(true),
            b'f' => Self::Flag(false),
            b'n' => Self::Null,
            _ => Self::Number(raw.parse().ok()?),
        })
    }

    /// Python's `str()` of the value.
    fn python(&self) -> String {
        match self {
            Self::Number(n) => n.to_string(),
            Self::Flag(true) => "True".to_owned(),
            Self::Flag(false) => "False".to_owned(),
            Self::Text(t) => t.clone(),
            Self::Null => "None".to_owned(),
            Self::Composite => "{...}".to_owned(),
        }
    }
}

/// The entries in the order of the message; a repeated key keeps its place and its last value,
/// as in a Python dictionary.
struct Fields(Vec<(String, Box<RawValue>)>);

impl<'de> Deserialize<'de> for Fields {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> std::result::Result<Self, D::Error> {
        struct Ordered;
        impl<'de> Visitor<'de> for Ordered {
            type Value = Fields;
            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("an object")
            }
            fn visit_map<A: MapAccess<'de>>(
                self,
                mut map: A,
            ) -> std::result::Result<Fields, A::Error> {
                let mut entries: Vec<(String, Box<RawValue>)> = Vec::new();
                while let Some((key, value)) = map.next_entry::<String, Box<RawValue>>()? {
                    match entries.iter_mut().find(|(name, _)| *name == key) {
                        Some(entry) => entry.1 = value,
                        None => entries.push((key, value)),
                    }
                }
                Ok(Fields(entries))
            }
        }
        deserializer.deserialize_map(Ordered)
    }
}

struct Reading {
    capability: &'static str,
    number: Option<Decimal>,
    text: Option<String>,
}

struct Message {
    measured_at: Timestamp,
    values: Vec<(String, Raw)>,
    readings: Vec<Reading>,
}

/// `None`: no state message.
fn message(payload: &[u8], received_at: Timestamp) -> Option<Message> {
    let text = std::str::from_utf8(payload)
        .ok()
        .map(|t| t.strip_prefix('\u{feff}').unwrap_or(t));
    let Some(text) = text.filter(|t| serde_json::from_str::<&RawValue>(t).is_ok()) else {
        log!(
            Warning,
            READING_LOGGER,
            "Zigbee2MQTT payload is not valid JSON"
        );
        return None;
    };
    let Fields(fields) = serde_json::from_str(text).ok()?;
    // The time rules are those of the control core; it sees only the time field.
    let last_seen = fields
        .iter()
        .find(|(name, _)| name == "last_seen")
        .map_or_else(|| "null".to_owned(), |(_, raw)| raw.get().to_owned());
    let measured_at = thermoctl_control::reading::readings(
        &format!("{{\"last_seen\":{last_seen}}}"),
        received_at,
    )
    .map_or(received_at, |r| r.measured_at);
    let values: Vec<(String, Raw)> = fields
        .into_iter()
        .filter_map(|(name, raw)| Some((name, Raw::read(raw.get())?)))
        .filter(|(name, raw)| {
            let Raw::Number(number) = raw else {
                return true;
            };
            let plausible = plausible_number(capability_of(name), *number);
            if !plausible {
                log!(Warning, READING_LOGGER, "Unplausibler Messwert verworfen",
                    "feld" => name);
            }
            plausible
        })
        .collect();
    let readings = values
        .iter()
        .filter_map(|(name, raw)| {
            let capability = capability_of(name)?;
            let (number, text) = match raw {
                Raw::Number(n) => (Some(*n), None),
                Raw::Flag(flag) => (None, Some(flag.to_string())),
                Raw::Text(t) => (None, Some(t.clone())),
                Raw::Null | Raw::Composite => return None,
            };
            Some(Reading {
                capability,
                number,
                text,
            })
        })
        .collect();
    Some(Message {
        measured_at,
        values,
        readings,
    })
}

fn display_name(name: &str, prefix: &str) -> String {
    if prefix.is_empty() {
        return name.to_owned();
    }
    let keep = DISPLAY_NAME_LENGTH - EXTERNAL_SUFFIX.chars().count();
    let head: String = name.chars().take(keep).collect();
    format!("{head}{EXTERNAL_SUFFIX}")
}

async fn integration(tx: &mut Tx<'_>) -> Result<i64> {
    tx.first(Query::<Integration>::new().eq("code", "zigbee2mqtt"))
        .await?
        .map(|row| row.id)
        .ok_or_else(|| AppError::data("the zigbee2mqtt integration is missing"))
}

async fn by_external_id(
    tx: &mut Tx<'_>,
    integration_id: i64,
    external_id: &str,
    prefix: &str,
) -> Result<Option<Device>> {
    Ok(tx
        .first(
            Query::<Device>::new()
                .eq("integration_id", integration_id)
                .eq("external_id", external_id)
                .eq("is_external_zigbee", !prefix.is_empty()),
        )
        .await?)
}

async fn row(tx: &mut Tx<'_>, id: i64) -> Result<Device> {
    tx.get::<Device>(id)
        .await?
        .ok_or_else(|| AppError::data("the device is gone"))
}

/// The row of this name, created on first sight.
async fn device(tx: &mut Tx<'_>, name: &str, now: Timestamp, prefix: &str) -> Result<Device> {
    let integration_id = integration(tx).await?;
    let external_id = namespaced_device_id(prefix, name);
    if let Some(found) = by_external_id(tx, integration_id, &external_id, prefix).await? {
        return Ok(found);
    }
    let mut new = Device::new(integration_id, external_id, display_name(name, prefix));
    new.is_external_zigbee = !prefix.is_empty();
    new.first_seen_at = Some(civil(now));
    let id = tx.insert(&new).await?;
    row(tx, id).await
}

/// Whether a device list has ever described this row.
async fn described(tx: &mut Tx<'_>, id: i64) -> Result<bool> {
    let property = tx
        .first(Query::<DeviceProperty>::new().eq("device_id", id).limit(1))
        .await?;
    let link = tx
        .first(
            Query::<DeviceCapabilityLink>::new()
                .eq("device_id", id)
                .limit(1),
        )
        .await?;
    Ok(property.is_some() || link.is_some())
}

/// Whether someone has assigned this device to anything.
async fn configured(tx: &mut Tx<'_>, id: i64) -> Result<bool> {
    macro_rules! used {
        ($table:ty, $column:literal) => {
            tx.first(Query::<$table>::new().eq($column, id).limit(1))
                .await?
                .is_some()
        };
    }
    Ok(used!(ZoneDevice, "device_id")
        || used!(ZoneTemperatureSource, "device_id")
        || used!(ControllerChannel, "device_id")
        || used!(ControllerChannel, "source_device_id")
        || used!(ControllerBinding, "device_id"))
}

/// Takes a row off a name that now belongs to other hardware.
async fn move_aside(tx: &mut Tx<'_>, device: &Device) -> Result<()> {
    let mut after = device.clone();
    after.external_id = format!("~{}~{}", device.id, device.external_id)
        .chars()
        .take(TEXT_MAX_LENGTH)
        .collect();
    tx.update(device, &after).await?;
    Ok(())
}

async fn delete_description(tx: &mut Tx<'_>, device_id: i64) -> Result<()> {
    tx.delete_where(Query::<DeviceCapabilityLink>::new().eq("device_id", device_id))
        .await?;
    let properties = tx
        .select(Query::<DeviceProperty>::new().eq("device_id", device_id))
        .await?;
    for property in &properties {
        tx.delete_where(Query::<DevicePropertyValue>::new().eq("property_id", property.id))
            .await?;
    }
    tx.delete_where(Query::<DeviceProperty>::new().eq("device_id", device_id))
        .await?;
    Ok(())
}

/// Removes an unconfigured second row of the same hardware, keeping its readings.
async fn absorb(tx: &mut Tx<'_>, keep: &Device, drop: &Device) -> Result<()> {
    tx.update_where(
        Query::<Measurement>::new().eq("device_id", drop.id),
        &[("device_id", Column::from(keep.id))],
    )
    .await?;
    delete_description(tx, drop.id).await?;
    tx.delete_where(Query::<DeviceHealth>::new().eq("device_id", drop.id))
        .await?;
    tx.delete(drop).await?;
    Ok(())
}

async fn set_address(tx: &mut Tx<'_>, device: &Device, address: &str) -> Result<i64> {
    let mut after = device.clone();
    after.ieee_address = Some(address.to_owned());
    tx.update(device, &after).await?;
    Ok(device.id)
}

/// The row of this hardware, carried over to the name it has now. `external_id` is where
/// commands go, so it must never point at other hardware.
async fn identified_device(
    tx: &mut Tx<'_>,
    name: &str,
    address: &str,
    present: &BTreeSet<&str>,
    now: Timestamp,
    prefix: &str,
) -> Result<i64> {
    let integration_id = integration(tx).await?;
    let external_id = namespaced_device_id(prefix, name);
    let holder = by_external_id(tx, integration_id, &external_id, prefix).await?;
    let known = tx
        .first(
            Query::<Device>::new()
                .eq("integration_id", integration_id)
                .eq("is_external_zigbee", !prefix.is_empty())
                .eq("ieee_address", address)
                .ascending("id")
                .limit(1),
        )
        .await?;
    // The hardware of the name's current row is not in the list any more (or unknown).
    let holder_gone = holder.as_ref().is_some_and(|h| {
        h.ieee_address
            .as_deref()
            .is_none_or(|a| !present.contains(a))
    });
    let Some(known) = known else {
        if let Some(holder) = &holder {
            if holder_gone {
                return set_address(tx, holder, address).await;
            }
            move_aside(tx, holder).await?;
        }
        let created = device(tx, name, now, prefix).await?;
        return set_address(tx, &created, address).await;
    };
    if let Some(holder) = holder.filter(|h| h.id != known.id) {
        let stub = holder.ieee_address.is_none() && holder.model.is_none();
        if stub && !described(tx, holder.id).await? && !configured(tx, holder.id).await? {
            // A state message under the new name arrived before the device list.
            absorb(tx, &known, &holder).await?;
        } else if holder_gone
            && configured(tx, holder.id).await?
            && !configured(tx, known.id).await?
        {
            // Someone gave the hardware back the name of the configured entry.
            absorb(tx, &holder, &known).await?;
            return set_address(tx, &holder, address).await;
        } else {
            move_aside(tx, &holder).await?;
        }
    }
    if known.external_id != external_id {
        log!(Info, LOGGER, "Zigbee device renamed",
            "device" => name, "previous" => known.display_name);
        let mut after = known.clone();
        after.external_id = external_id;
        tx.update(&known, &after).await?;
    }
    Ok(known.id)
}

async fn capabilities(tx: &mut Tx<'_>) -> Result<Vec<DeviceCapability>> {
    Ok(tx.select(Query::<DeviceCapability>::new()).await?)
}

async fn save_description(
    tx: &mut Tx<'_>,
    description: &DeviceDescription,
    present: &BTreeSet<&str>,
    now: Timestamp,
    known: &[DeviceCapability],
    unknown: &mut BTreeSet<String>,
    prefix: &str,
) -> Result<()> {
    let id = match &description.address {
        // A group has no hardware address.
        None => device(tx, &description.name, now, prefix).await?.id,
        Some(address) => {
            identified_device(tx, &description.name, address, present, now, prefix).await?
        }
    };
    let before = row(tx, id).await?;
    let mut after = before.clone();
    after.display_name = display_name(&description.name, prefix);
    after.model = description.model.clone();
    after.is_group = description.is_group;
    after.first_seen_at.get_or_insert(civil(now));
    tx.update(&before, &after).await?;

    delete_description(tx, id).await?;
    for code in &description.capabilities {
        match known.iter().find(|c| c.code == *code) {
            Some(capability) => {
                tx.insert(&DeviceCapabilityLink::new(id, capability.id))
                    .await?;
            }
            None => {
                unknown.insert(code.clone());
            }
        }
    }
    for property in &description.properties {
        let mut new = DeviceProperty::new(
            id,
            property.name.clone(),
            property.value_type.clone(),
            property.is_readable,
            property.is_writable,
        );
        new.unit = property.unit.clone();
        new.min_value = property.min_value;
        new.max_value = property.max_value;
        let property_id = tx.insert(&new).await?;
        for (order, value) in (0_i64..).zip(&property.values) {
            let mut row = DevicePropertyValue::new(property_id, value.clone());
            row.sort_order = order;
            tx.insert(&row).await?;
        }
    }
    Ok(())
}

async fn device_list(
    tx: &mut Tx<'_>,
    payload: &[u8],
    now: Timestamp,
    names: Option<&[String]>,
    prefix: &str,
) -> Result<()> {
    let Ok(descriptions) = classes::from_bridge_list(payload) else {
        log!(Warning, LOGGER, "Zigbee2MQTT device list is invalid");
        return Ok(());
    };
    let known = capabilities(tx).await?;
    let mut unknown = BTreeSet::new();
    // From the whole list, not only the selected names: a renamed device is still there.
    let present: BTreeSet<&str> = descriptions
        .iter()
        .filter_map(|d| d.address.as_deref())
        .filter(|a| !a.is_empty())
        .collect();
    for description in &descriptions {
        if names.is_none_or(|names| names.contains(&description.name)) {
            save_description(tx, description, &present, now, &known, &mut unknown, prefix).await?;
        }
    }
    for code in unknown {
        log!(Warning, LOGGER, "device capability is missing in the lookup table",
            "capability_code" => code);
    }
    Ok(())
}

/// When this device last reported a button press: the guard against executing a redelivered
/// message again.
async fn last_pressed(
    tx: &mut Tx<'_>,
    device_id: i64,
    now: Timestamp,
) -> Result<Option<Timestamp>> {
    let Some(action) = tx
        .first(Query::<DeviceCapability>::new().eq("code", "action"))
        .await?
    else {
        return Ok(None);
    };
    let limit = now
        .checked_add(jiff::SignedDuration::from_secs(FUTURE_TOLERANCE_SECONDS))
        .map_err(|_| AppError::data("time out of range"))?;
    let row = tx
        .first(
            Query::<Measurement>::new()
                .eq("device_id", device_id)
                .eq("capability_id", action.id)
                .le("measured_at", civil(limit))
                .descending("measured_at")
                .descending("id")
                .limit(1),
        )
        .await?;
    row.map(|r| instant(r.measured_at)).transpose()
}

/// Executes what is bound to this button in every zone the device controls.
async fn execute_action(
    tx: &mut Tx<'_>,
    base_topic: &str,
    device: &Device,
    action: &str,
    now: Timestamp,
) -> Result<()> {
    let Some(binding) = tx
        .first(
            Query::<ControllerBinding>::new()
                .eq("device_id", device.id)
                .eq("action_code", action),
        )
        .await?
    else {
        return Ok(());
    };
    let command = tx
        .get::<ControllerCommand>(binding.command_id)
        .await?
        .ok_or_else(|| AppError::data("the binding names a command that does not exist"))?;
    let mut zones = Vec::new();
    if let Some(role) = tx
        .first(Query::<DeviceRole>::new().eq("code", "controller"))
        .await?
    {
        for assignment in tx
            .select(
                Query::<ZoneDevice>::new()
                    .eq("device_id", device.id)
                    .eq("device_role_id", role.id)
                    .ascending("zone_id"),
            )
            .await?
        {
            zones.push(assignment.zone_id);
        }
    }
    if zones.is_empty() {
        log!(Info, BUTTON_LOGGER, "button press without a zone discarded",
            "device" => device.display_name, "action" => action);
        return Ok(());
    }
    for zone_id in zones {
        let zone = zone(tx, zone_id).await?;
        match commands::button(tx, base_topic, &zone, &command.code, binding.step_k, now).await {
            Ok(()) => log!(Info, BUTTON_LOGGER, "button press executed",
                "device" => device.display_name,
                "action" => action,
                "command" => command.code,
                "zone_id" => zone_id),
            Err(Rejected::Refused(why)) => {
                log!(Info, BUTTON_LOGGER, "button press in a locked zone discarded",
                    "device" => device.display_name, "zone_id" => zone_id, "reason" => why);
            }
            // A value the setpoint may not take. The message's readings must survive it too.
            Err(Rejected::Invalid(why)) => {
                log!(Info, BUTTON_LOGGER, "button press with an invalid setpoint discarded",
                    "device" => device.display_name, "zone_id" => zone_id, "reason" => why);
            }
            // As in Python, anything else takes the whole message with it.
            Err(Rejected::Failed(error)) => return Err(error),
        }
    }
    Ok(())
}

async fn zone(tx: &mut Tx<'_>, id: i64) -> Result<Zone> {
    tx.get::<Zone>(id)
        .await?
        .ok_or_else(|| AppError::data("the zone is gone"))
}

/// Every read channel of this device whose field has changed in this message.
async fn apply_read_channels(
    tx: &mut Tx<'_>,
    base_topic: &str,
    device: &Device,
    changed: &[(String, Raw)],
    now: Timestamp,
) -> Result<()> {
    let channels = tx
        .select(
            Query::<ControllerChannel>::new()
                .eq("device_id", device.id)
                .eq("direction", "read")
                .ascending("id"),
        )
        .await?;
    for channel in channels {
        let value = changed
            .iter()
            .find(|(name, _)| *name == channel.property_name);
        let (Some((_, value)), Some(zone_id)) = (value, channel.zone_id) else {
            continue;
        };
        let zone = zone(tx, zone_id).await?;
        let Some(kind) = tx.get::<ChannelKind>(channel.kind_id).await? else {
            continue;
        };
        let written = match kind.code.as_str() {
            "zone_setpoint" => match value.python().trim().parse::<Decimal>() {
                Ok(temperature) => {
                    commands::set_setpoint(tx, base_topic, &zone, temperature, now).await
                }
                // The message's readings must survive it, as with any refused value.
                Err(_) => {
                    log!(Warning, CHANNEL_LOGGER, "value from a controller channel rejected",
                        "device" => device.display_name,
                        "property" => channel.property_name,
                        "error" => "not a number");
                    continue;
                }
            },
            "operating_mode" => commands::set_operating_mode(tx, &zone, &value.python()).await,
            _ => Ok(()),
        };
        match written {
            Ok(()) => {}
            Err(Rejected::Refused(why) | Rejected::Invalid(why)) => {
                log!(Warning, CHANNEL_LOGGER, "value from a controller channel rejected",
                    "device" => device.display_name,
                    "property" => channel.property_name,
                    "error" => why);
            }
            Err(Rejected::Failed(error)) => return Err(error),
        }
    }
    Ok(())
}

async fn health(tx: &mut Tx<'_>, device_id: i64) -> Result<Option<DeviceHealth>> {
    Ok(tx
        .first(Query::<DeviceHealth>::new().eq("device_id", device_id))
        .await?)
}

fn number_of(readings: &[Reading], capability: &str) -> Option<Decimal> {
    readings
        .iter()
        .find_map(|r| r.number.filter(|_| r.capability == capability))
}

/// The receiver of messages; remembers which over-long texts it has warned about.
#[derive(Default)]
pub struct Ingest {
    warned_overlong: HashSet<(String, String)>,
}

/// Where a message came from.
pub struct Source<'a> {
    /// Base topic of the Zigbee2MQTT it was received from.
    pub base: &'a str,
    /// Only these devices, for an external Zigbee2MQTT.
    pub device_names: Option<&'a [String]>,
    /// `external_id` prefix of an external Zigbee2MQTT; empty for the local one.
    pub device_prefix: &'a str,
    /// Stored by the broker, which sends it again on every connection.
    pub retained: bool,
}

impl Ingest {
    async fn properties(
        &mut self,
        tx: &mut Tx<'_>,
        name: &str,
        device_id: i64,
        message: &Message,
    ) -> Result<Vec<(String, Raw)>> {
        let mut changed = Vec::new();
        for before in tx
            .select(
                Query::<DeviceProperty>::new()
                    .eq("device_id", device_id)
                    .ascending("id"),
            )
            .await?
        {
            let Some((_, raw)) = message.values.iter().find(|(n, _)| *n == before.name) else {
                continue;
            };
            let newer =
                instant_option(before.last_value_at)?.is_none_or(|last| message.measured_at > last);
            if newer {
                changed.push((before.name.clone(), raw.clone()));
            }
            // Python has no branch for null, lists and objects: the stored value stays.
            let replaced = match raw {
                Raw::Number(n) => Some((Some(*n), None)),
                Raw::Flag(flag) => Some((None, Some(flag.to_string()))),
                Raw::Text(text) => {
                    let length = text.chars().count();
                    if length <= TEXT_MAX_LENGTH {
                        Some((None, Some(text.clone())))
                    } else {
                        if self
                            .warned_overlong
                            .insert((name.to_owned(), before.name.clone()))
                        {
                            let start: String = text.chars().take(20).collect();
                            log!(Warning, LOGGER,
                                "text value too long for the column, not stored",
                                "device" => name,
                                "property" => before.name,
                                "length" => length,
                                "max_length" => TEXT_MAX_LENGTH,
                                "start" => start);
                        }
                        Some((None, None))
                    }
                }
                Raw::Null | Raw::Composite => None,
            };
            let mut after = before.clone();
            if let Some((number, text)) = replaced {
                after.last_value_number = number;
                after.last_value_text = text;
            }
            after.last_value_at = Some(civil(message.measured_at));
            tx.update(&before, &after).await?;
        }
        Ok(changed)
    }

    async fn state(
        &mut self,
        tx: &mut Tx<'_>,
        base_topic: &str,
        name: &str,
        payload: &[u8],
        now: Timestamp,
        source: &Source<'_>,
    ) -> Result<()> {
        let Some(message) = message(payload, now).filter(|m| !m.readings.is_empty()) else {
            return Ok(());
        };
        let device = device(tx, name, now, source.device_prefix).await?;
        // Read before inserting: afterwards our own reading would be the newest one.
        let pressed = last_pressed(tx, device.id, now).await?;
        let changed = self.properties(tx, name, device.id, &message).await?;
        let known = capabilities(tx).await?;
        let mut unknown = BTreeSet::new();
        for reading in &message.readings {
            let Some(capability) = known.iter().find(|c| c.code == reading.capability) else {
                unknown.insert(reading.capability);
                continue;
            };
            let mut row = Measurement::new(
                device.id,
                capability.id,
                civil(message.measured_at),
                civil(now),
            );
            row.value_numeric = reading.number;
            row.value_text = reading.text.clone();
            tx.insert(&row).await?;
        }
        for code in unknown {
            log!(Warning, LOGGER, "measurement capability is missing in the lookup table",
                "capability_code" => code);
        }

        let before = health(tx, device.id).await?;
        let mut after = before
            .clone()
            .unwrap_or_else(|| DeviceHealth::new(device.id, civil(now), 0));
        after.last_payload_at = civil(now);
        after.payload_count += 1;
        if let Some(quality) = number_of(&message.readings, "link_quality") {
            after.link_quality = quality
                .quantize(0, Rounding::Down)
                .and_then(|v| v.to_string().parse().ok());
        }
        if let Some(battery) = number_of(&message.readings, "battery") {
            after.battery_percent = Some(battery);
        }
        match &before {
            Some(before) => {
                tx.update(before, &after).await?;
            }
            None => {
                tx.insert(&after).await?;
            }
        }
        let mut seen = device.clone();
        seen.last_seen_at = Some(civil(now));
        tx.update(&device, &seen).await?;
        if source.retained {
            // The device's last known state, but nobody pressed or turned anything just now.
            return Ok(());
        }

        let press = message
            .readings
            .iter()
            .find(|r| r.capability == "action" && r.text.as_deref().is_some_and(|t| !t.is_empty()));
        if let Some(action) = press.and_then(|r| r.text.as_deref()) {
            if pressed.is_some_and(|last| message.measured_at <= last) {
                log!(Debug, LOGGER, "button press already handled, skipped",
                    "device" => seen.display_name, "action" => action);
            } else {
                execute_action(tx, base_topic, &seen, action, now).await?;
            }
        }
        apply_read_channels(tx, base_topic, &seen, &changed, now).await
    }

    async fn availability(
        tx: &mut Tx<'_>,
        name: &str,
        payload: &[u8],
        now: Timestamp,
        prefix: &str,
    ) -> Result<()> {
        let Ok(data) = serde_json::from_slice::<serde_json::Value>(payload) else {
            log!(
                Warning,
                LOGGER,
                "Zigbee2MQTT availability is not valid JSON"
            );
            return Ok(());
        };
        let Some(state) = data.get("state").and_then(serde_json::Value::as_str) else {
            log!(Warning, LOGGER, "Zigbee2MQTT availability holds no state");
            return Ok(());
        };
        let device = device(tx, name, now, prefix).await?;
        match health(tx, device.id).await? {
            Some(before) => {
                let mut after = before.clone();
                after.availability = Some(state.to_owned());
                tx.update(&before, &after).await?;
            }
            None => {
                let mut row = DeviceHealth::new(device.id, civil(now), 0);
                row.availability = Some(state.to_owned());
                tx.insert(&row).await?;
            }
        }
        Ok(())
    }

    /// `base_topic` is the local Zigbee2MQTT's, for the rules a button or dial consults.
    pub async fn process(
        &mut self,
        tx: &mut Tx<'_>,
        base_topic: &str,
        topic: &str,
        payload: &[u8],
        source: &Source<'_>,
        now: Timestamp,
    ) -> Result<()> {
        let cut = trim(topic, source.base);
        if let (Some(names), Some(name)) = (source.device_names, &cut.device_name)
            && !names.contains(name)
        {
            return Ok(());
        }
        let prefix = source.device_prefix;
        match (cut.kind, cut.device_name) {
            (MessageKind::DeviceList, _) => {
                device_list(tx, payload, now, source.device_names, prefix).await
            }
            (MessageKind::DeviceState, Some(name)) => {
                self.state(tx, base_topic, &name, payload, now, source)
                    .await
            }
            (MessageKind::Availability, Some(name)) => {
                Self::availability(tx, &name, payload, now, prefix).await
            }
            (kind, _) => {
                log!(Info, LOGGER, "Zigbee2MQTT message is not processed",
                    "message_kind" => kind, "topic" => topic);
                Ok(())
            }
        }
    }
}
