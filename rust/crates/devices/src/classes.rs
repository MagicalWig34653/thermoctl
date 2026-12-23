//! What a device can do, read from the Zigbee2MQTT device list (`domain/device_classes.py`).

use std::collections::{BTreeSet, HashSet};
use std::fmt;

use serde_json::{Map, Value};
use thermoctl_types::Decimal;

use crate::pyjson::python_str;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DeviceDescription {
    pub name: String,
    pub address: Option<String>,
    pub model: Option<String>,
    pub manufacturer: Option<String>,
    pub is_group: bool,
    pub capabilities: BTreeSet<String>,
    pub properties: Vec<PropertyDescription>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PropertyDescription {
    pub name: String,
    pub value_type: String,
    pub unit: Option<String>,
    pub min_value: Option<Decimal>,
    pub max_value: Option<Decimal>,
    pub is_readable: bool,
    pub is_writable: bool,
    pub values: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DeviceListError(pub &'static str);

impl fmt::Display for DeviceListError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.0)
    }
}

impl std::error::Error for DeviceListError {}

/// A setpoint that accepts commands is what makes a valve; `system_mode` is not required.
const THERMOSTAT_SETPOINT: &str = "occupied_heating_setpoint";

fn capability(feature: &str) -> Option<&'static str> {
    Some(match feature {
        "temperature" | "local_temperature" => "temperature",
        "humidity" => "humidity",
        "battery" => "battery",
        "linkquality" => "link_quality",
        "illuminance" | "illuminance_lux" => "illuminance",
        "occupancy" => "occupancy",
        "contact" => "contact",
        "current_heating_setpoint" | "occupied_heating_setpoint" => "setpoint",
        "position" | "valve_position" | "pi_heating_demand" => "valve_position",
        "power" => "power",
        "energy" => "energy",
        "running_state" => "running_state",
        "window_open" => "window_open",
        _ => return None,
    })
}

fn text<'a>(entry: &'a Map<String, Value>, key: &str) -> Option<&'a str> {
    entry.get(key)?.as_str()
}

/// `access` bit 2: the value can be set. Without `access` it cannot.
fn access(entry: &Map<String, Value>) -> Option<i64> {
    match entry.get("access")? {
        // Python counts a boolean as an integer.
        Value::Bool(value) => Some((*value).into()),
        Value::Number(number) => number.as_i64(),
        _ => None,
    }
}

fn collect(entries: &[Value], inside_switch: bool, result: &mut BTreeSet<String>) {
    for entry in entries.iter().filter_map(Value::as_object) {
        let kind = text(entry, "type");
        let property = text(entry, "property").filter(|p| !p.is_empty()).or(kind);
        if let Some(found) = property.and_then(capability) {
            result.insert(found.to_owned());
        }
        if inside_switch && kind == Some("binary") && property == Some("state") {
            result.insert("switch".to_owned());
        }
        if let Some(Value::Array(features)) = entry.get("features") {
            collect(features, inside_switch || kind == Some("switch"), result);
        }
    }
}

fn is_thermostat(entries: &[Value]) -> bool {
    entries.iter().filter_map(Value::as_object).any(|entry| {
        let Some(Value::Array(branch)) = entry.get("features") else {
            return false;
        };
        let settable = branch.iter().filter_map(Value::as_object).any(|feature| {
            text(feature, "property") == Some(THERMOSTAT_SETPOINT)
                && access(feature).is_some_and(|a| a & 2 != 0)
        });
        settable || is_thermostat(branch)
    })
}

pub fn capabilities(exposes: &[Value]) -> BTreeSet<String> {
    let mut result = BTreeSet::new();
    collect(exposes, false, &mut result);
    if is_thermostat(exposes) {
        result.insert("thermostat".to_owned());
    }
    result
}

fn decimal(value: Option<&Value>) -> Option<Decimal> {
    match value? {
        Value::Null => None,
        other => python_str(other).trim().replace('_', "").parse().ok(),
    }
}

fn visit(entries: &[Value], seen: &mut HashSet<String>, result: &mut Vec<PropertyDescription>) {
    for entry in entries.iter().filter_map(Value::as_object) {
        let name = text(entry, "property");
        let kind =
            text(entry, "type").filter(|k| matches!(*k, "numeric" | "binary" | "enum" | "text"));
        if let (Some(name), Some(kind), Some(bits)) = (name, kind, access(entry)) {
            // The first occurrence wins; a second one of this name brings nothing, not even
            // its children.
            if !seen.insert(name.to_owned()) {
                continue;
            }
            result.push(PropertyDescription {
                name: name.to_owned(),
                value_type: kind.to_owned(),
                unit: text(entry, "unit").map(str::to_owned),
                min_value: decimal(entry.get("value_min")),
                max_value: decimal(entry.get("value_max")),
                is_readable: bits & 1 != 0,
                is_writable: bits & 2 != 0,
                values: entry
                    .get("values")
                    .and_then(Value::as_array)
                    .map(|values| values.iter().map(python_str).collect())
                    .unwrap_or_default(),
            });
        }
        if let Some(Value::Array(children)) = entry.get("features") {
            visit(children, seen, result);
        }
    }
}

pub fn properties(exposes: &[Value]) -> Vec<PropertyDescription> {
    let mut result = Vec::new();
    visit(exposes, &mut HashSet::new(), &mut result);
    result
}

/// The device descriptions of `bridge/devices`.
pub fn from_bridge_list(payload: &[u8]) -> Result<Vec<DeviceDescription>, DeviceListError> {
    let list: Value = serde_json::from_slice(payload)
        .map_err(|_| DeviceListError("Geraeteliste ist kein gueltiges JSON"))?;
    let Value::Array(list) = list else {
        return Err(DeviceListError("Geraeteliste muss eine JSON-Liste sein"));
    };
    let empty = Map::new();
    Ok(list
        .iter()
        .filter_map(Value::as_object)
        .filter_map(|entry| {
            let name = text(entry, "friendly_name")?;
            if text(entry, "type") == Some("Coordinator")
                || matches!(name, "Coordinator" | "bridge")
            {
                return None;
            }
            let address = text(entry, "ieee_address").map(str::to_owned);
            let definition = entry
                .get("definition")
                .and_then(Value::as_object)
                .unwrap_or(&empty);
            let exposes = definition
                .get("exposes")
                .and_then(Value::as_array)
                .map_or(&[][..], Vec::as_slice);
            Some(DeviceDescription {
                name: name.to_owned(),
                is_group: address.is_none(),
                address,
                model: text(definition, "model").map(str::to_owned),
                manufacturer: text(definition, "vendor").map(str::to_owned),
                capabilities: capabilities(exposes),
                properties: properties(exposes),
            })
        })
        .collect())
}
