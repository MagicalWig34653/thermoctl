//! Values exchanged with controllers (`domain/wall_controller_channels.py`): which channel may
//! be written at all, what goes along with it and whether it arrived.

use thermoctl_types::Decimal;

use crate::publish::store::{ChannelValue, Device};

pub const REMOTE_DISPLAY_PROPERTIES: [&str; 3] =
    ["remote_temperature", "remote_humidity", "remote_pressure"];
pub const REMOTE_DISPLAY_SWITCH: &str = "remote_sensors_state";
pub const REMOTE_DISPLAY_SWITCH_ON: &str = "enable";
/// Capabilities that move or regulate something.
pub const MOVING_CAPABILITIES: [&str; 4] = ["switch", "thermostat", "setpoint", "valve_position"];

/// The same by field name (also with an endpoint suffix such as `_l1`), for devices whose list
/// names no known capability.
const MOVING_FIELDS: [&str; 8] = [
    "occupied_",
    "unoccupied_",
    "current_heating_setpoint",
    "system_mode",
    "operating_mode",
    "preset",
    "state",
    "position",
];

/// The unit a source of this kind delivers, and what it is called; `None` for a fixed value.
pub fn source_unit(kind: &str) -> Option<(&'static str, &'static str)> {
    match kind {
        "sensor_temperature" | "zone_temperature" | "zone_setpoint" => {
            Some(("°C", "eine Temperatur"))
        }
        "sensor_humidity" => Some(("%", "eine Luftfeuchtigkeit")),
        _ => None,
    }
}

pub fn moves_something(device: &Device) -> bool {
    MOVING_CAPABILITIES.iter().any(|c| device.can(c))
}

fn is_moving_field(property_name: &str) -> bool {
    MOVING_FIELDS.iter().any(|f| property_name.starts_with(f))
}

/// Whether a value in this field can move or regulate something, not just be shown. Such a
/// value is sent like a command: never in the dry run.
pub fn field_moves(device: &Device, property_name: &str) -> bool {
    !REMOTE_DISPLAY_PROPERTIES.contains(&property_name)
        && (is_moving_field(property_name) || moves_something(device))
}

/// A display value may go to a device that is an actuator nowhere and is a controller or
/// moves nothing (into this field, if named).
pub fn may_be_written(device: &Device, property_name: Option<&str>) -> bool {
    let moves = property_name.is_some_and(is_moving_field) || moves_something(device);
    device.actuator_zones.is_empty() && (device.is_controller || !moves)
}

/// Why this field gets no value from a sensor or a room.
pub fn source_problem(device: &Device, property_name: &str, kind: &str) -> Option<String> {
    let (unit, delivers) = source_unit(kind)?;
    if moves_something(device) {
        return Some(
            "Das Gerät hat ein Ventil, einen Stellantrieb oder ein Relais – Werte aus Fühlern \
             und Räumen schickt thermoctl nur an Geräte, die nichts bewegen."
                .to_owned(),
        );
    }
    let own = device
        .property(property_name)
        .and_then(|p| p.description.unit.as_deref());
    if own == Some(unit) {
        return None;
    }
    let expects = match own.filter(|u| !u.is_empty()) {
        Some(own) => format!("erwartet aber einen Wert in {own}"),
        None => "hat aber keine Einheit".to_owned(),
    };
    Some(format!(
        "Das passt nicht zusammen: Die Quelle liefert {delivers} in {unit}, dieses Feld {expects}."
    ))
}

fn and(parts: &[String]) -> String {
    match parts {
        [rest @ .., last] if !rest.is_empty() => format!("{} und {last}", rest.join(", ")),
        _ => parts.concat(),
    }
}

/// "Not sent" because the device is an actuator: where, naming only visible zones, and the way
/// out.
pub fn not_sent_actuator_text(device_name: &str, visible: &[String], hidden: usize) -> String {
    let mut places = Vec::new();
    if !visible.is_empty() {
        let names = and(&visible.iter().map(|n| format!("„{n}“")).collect::<Vec<_>>());
        places.push(if visible.len() == 1 {
            format!("in Zone {names}")
        } else {
            format!("in den Zonen {names}")
        });
    }
    match hidden {
        0 => {}
        1 => places.push("in einer anderen Zone".to_owned()),
        _ => places.push("in anderen Zonen".to_owned()),
    }
    let mut ways = Vec::new();
    if !visible.is_empty() {
        let lines: Vec<_> = visible
            .iter()
            .map(|zone| format!("„{zone}: Heizbefehl → {device_name}“"))
            .collect();
        let plural = if visible.len() > 1 { "n" } else { "" };
        ways.push(format!(
            "In der Gerätekarte die Linie{plural} {} trennen",
            and(&lines)
        ));
    }
    if hidden > 0 {
        let other = if hidden == 1 {
            "der anderen Zone"
        } else {
            "den anderen Zonen"
        };
        let article = if visible.is_empty() { "D" } else { "d" };
        ways.push(format!(
            "{article}ie Linie „Heizbefehl → {device_name}“ in {other} trennt, wer dort Geräte \
             verwalten darf"
        ));
    }
    format!(
        "Nicht gesendet: {device_name} ist {} als Aktor eingetragen – auf einen Aktor schreibt \
         thermoctl keine Anzeigewerte. Ausweg: {}; danach geht der Wert beim nächsten Melden des \
         Geräts hinaus.",
        places.join(" und "),
        ways.join("; ")
    )
}

pub const NOT_SENT_NO_CONTROLLER: &str = "Nicht gesendet: Das Gerät ist kein Bediengerät mehr – \
                                          thermoctl schreibt nur Bediengeräten Anzeigewerte.";

/// Why a stored write channel is not sent. `visible_zones` may be named to the viewer.
pub fn write_block(
    device: &Device,
    property_name: &str,
    kind: &str,
    visible_zones: &[i64],
) -> Option<String> {
    if !may_be_written(device, Some(property_name)) {
        if device.actuator_zones.is_empty() {
            return Some(NOT_SENT_NO_CONTROLLER.to_owned());
        }
        let visible: Vec<String> = device
            .actuator_zones
            .iter()
            .filter(|(id, _)| visible_zones.contains(id))
            .map(|(_, name)| name.clone())
            .collect();
        let hidden = device.actuator_zones.len() - visible.len();
        return Some(not_sent_actuator_text(&device.name, &visible, hidden));
    }
    let problem = match device.property(property_name) {
        None => Some("Das Gerät meldet dieses Feld nicht mehr.".to_owned()),
        Some(p) if !p.description.is_writable => {
            Some("Das Gerät meldet dieses Feld nicht mehr als beschreibbar.".to_owned())
        }
        Some(_) => source_problem(device, property_name, kind),
    };
    problem.map(|p| format!("Nicht gesendet: {p}"))
}

/// What goes along with these display values: `remote_sensors_state: enable`, unless an own
/// channel holds that switch.
pub fn display_companion(
    device: &Device,
    property_names: &[&str],
    has_own_switch_channel: bool,
) -> Option<(&'static str, &'static str)> {
    if has_own_switch_channel
        || property_names.contains(&REMOTE_DISPLAY_SWITCH)
        || !property_names
            .iter()
            .any(|n| REMOTE_DISPLAY_PROPERTIES.contains(n))
    {
        return None;
    }
    let switch = device.writable(REMOTE_DISPLAY_SWITCH)?;
    let allowed = &switch.description.values;
    (allowed.is_empty() || allowed.iter().any(|v| v == REMOTE_DISPLAY_SWITCH_ON))
        .then_some((REMOTE_DISPLAY_SWITCH, REMOTE_DISPLAY_SWITCH_ON))
}

/// Whether Zigbee2MQTT reported this value back as the state of the device.
pub fn echoed(device: &Device, property_name: &str, value: &ChannelValue) -> bool {
    let Some(property) = device.property(property_name) else {
        return false;
    };
    let (Some(_), Some(reported)) = (property.last_value_at, property.last_value_number) else {
        return false;
    };
    let tolerance = if property_name == "remote_humidity" {
        Decimal::new(5, -1)
    } else {
        Decimal::new(5, -2)
    };
    matches!(value, ChannelValue::Number(value) if (reported - *value).abs() <= tolerance)
}
