//! Home Assistant discovery messages (`integrations/mqtt/publication.py`). The payload is the
//! same in dry run and armed; the entity id follows from the first appearance.

use serde::Serialize;
use thermoctl_types::Decimal;
use unicode_normalization::UnicodeNormalization as _;

use crate::pyjson::{Json, quoted};
use crate::topics::{
    TopicError, armed_topic, availability_topic, command_topics, fault_notice_topics, mode_topics,
    outdoor_topic, parameter_topics, prefix_of, state_topics, window_alarm_topics, zone_base,
};

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Message {
    pub topic: String,
    pub payload: String,
}

const MINIMUM_TEMPERATURE_C: f64 = -20.0;
const MAXIMUM_TEMPERATURE_C: f64 = 35.0;

/// The prefix, reduced to what may appear in a discovery id.
fn identifier(prefix: &str) -> Result<String, TopicError> {
    let mut out = String::new();
    let mut replaced = false;
    for c in prefix_of(prefix)?.nfkd().filter(char::is_ascii) {
        if c.is_ascii_alphanumeric() || c == '_' || c == '-' {
            out.push(c);
            replaced = false;
        } else if !replaced {
            out.push('_');
            replaced = true;
        }
    }
    let identifier = out.trim_matches('_').to_lowercase();
    if identifier.is_empty() {
        return Err(TopicError(
            "Das MQTT-Präfix ergibt keine gültige Discovery-Kennung".to_owned(),
        ));
    }
    Ok(identifier)
}

fn object_id(zone_id: i64, prefix: &str) -> Result<String, TopicError> {
    zone_base(zone_id, prefix)?;
    Ok(format!("{}_zone_{zone_id}", identifier(prefix)?))
}

type Fields = Vec<(String, Json)>;

fn extend<const N: usize>(fields: &mut Fields, more: [(&str, Json); N]) {
    fields.extend(more.into_iter().map(|(k, v)| (k.to_owned(), v)));
}

fn message(component: &str, object_id: &str, fields: Fields) -> Message {
    Message {
        topic: format!("homeassistant/{component}/{object_id}/config"),
        payload: Json::Object(fields).compact_sorted(),
    }
}

fn availability(prefix: &str) -> Result<Fields, TopicError> {
    let mut fields = Fields::new();
    extend(
        &mut fields,
        [
            (
                "availability_topic",
                Json::text(availability_topic(prefix)?),
            ),
            ("payload_available", Json::text("online")),
            ("payload_not_available", Json::text("offline")),
        ],
    );
    Ok(fields)
}

/// What every entity of a zone carries: one Home Assistant device per zone.
fn zone_entity(
    zone_id: i64,
    zone_name: &str,
    prefix: &str,
    object_id: &str,
) -> Result<Fields, TopicError> {
    let service = format!("thermoctl:{}", prefix_of(prefix)?);
    let mut fields = availability(prefix)?;
    extend(
        &mut fields,
        [
            (
                "device",
                Json::object([
                    (
                        "identifiers",
                        Json::List(vec![Json::text(format!("{service}:zone:{zone_id}"))]),
                    ),
                    ("name", Json::text(zone_name)),
                    ("manufacturer", Json::text("thermoctl")),
                    ("via_device", Json::text(service)),
                ]),
            ),
            ("unique_id", Json::text(object_id)),
            ("object_id", Json::text(object_id)),
        ],
    );
    Ok(fields)
}

pub fn config_topic(zone_id: i64, prefix: &str) -> Result<String, TopicError> {
    Ok(format!(
        "homeassistant/climate/{}/config",
        object_id(zone_id, prefix)?
    ))
}

pub fn zone(zone_id: i64, zone_name: &str, prefix: &str) -> Result<Message, TopicError> {
    if zone_name.trim().is_empty() {
        return Err(TopicError("Der Zonenname darf nicht leer sein".to_owned()));
    }
    let state = state_topics(zone_id, prefix)?;
    let command = command_topics(zone_id, prefix)?;
    let id = object_id(zone_id, prefix)?;
    let mut fields = zone_entity(zone_id, zone_name, prefix, &id)?;
    extend(
        &mut fields,
        [
            ("name", Json::Null),
            (
                "current_temperature_topic",
                Json::text(state.current_temperature),
            ),
            ("temperature_state_topic", Json::text(state.setpoint)),
            ("temperature_command_topic", Json::text(command.setpoint)),
            ("mode_state_topic", Json::text(state.operating_mode)),
            ("mode_command_topic", Json::text(command.operating_mode)),
            (
                "mode_state_template",
                Json::text("{{ 'heat' if value == 'manual' else value }}"),
            ),
            (
                "mode_command_template",
                Json::text("{{ 'manual' if value == 'heat' else value }}"),
            ),
            ("action_topic", Json::text(state.would_heat)),
            (
                "action_template",
                Json::text("{{ 'heating' if value == 'true' else 'idle' }}"),
            ),
            (
                "modes",
                Json::List(["auto", "heat", "off"].map(Json::text).to_vec()),
            ),
            ("min_temp", Json::Float(MINIMUM_TEMPERATURE_C)),
            ("max_temp", Json::Float(MAXIMUM_TEMPERATURE_C)),
            ("temp_step", Json::Float(0.5)),
            ("temperature_unit", Json::text("C")),
        ],
    );
    Ok(Message {
        topic: config_topic(zone_id, prefix)?,
        payload: Json::Object(fields).compact_sorted(),
    })
}

/// A zone entity named `<zone object id>_<suffix>`.
fn entity<const N: usize>(
    component: &str,
    zone_id: i64,
    zone_name: &str,
    prefix: &str,
    suffix: &str,
    more: [(&str, Json); N],
) -> Result<Message, TopicError> {
    let id = format!("{}_{suffix}", object_id(zone_id, prefix)?);
    let mut fields = zone_entity(zone_id, zone_name, prefix, &id)?;
    extend(&mut fields, more);
    Ok(message(component, &id, fields))
}

pub fn boost(zone_id: i64, zone_name: &str, prefix: &str) -> Result<Message, TopicError> {
    let topic = command_topics(zone_id, prefix)?.boost;
    entity(
        "button",
        zone_id,
        zone_name,
        prefix,
        "boost",
        [
            ("name", Json::text("Boost")),
            ("command_topic", Json::text(topic)),
            ("payload_press", Json::text("boost")),
            ("icon", Json::text("mdi:fast-forward")),
        ],
    )
}

pub fn cancel_override(zone_id: i64, zone_name: &str, prefix: &str) -> Result<Message, TopicError> {
    let topic = command_topics(zone_id, prefix)?.cancel_override;
    entity(
        "button",
        zone_id,
        zone_name,
        prefix,
        "uebersteuerung_aufheben",
        [
            ("name", Json::text("Übersteuerung aufheben")),
            ("command_topic", Json::text(topic)),
            ("payload_press", Json::text("cancel_override")),
            ("icon", Json::text("mdi:cancel")),
        ],
    )
}

pub fn override_active(zone_id: i64, zone_name: &str, prefix: &str) -> Result<Message, TopicError> {
    let topic = state_topics(zone_id, prefix)?.override_active;
    entity(
        "binary_sensor",
        zone_id,
        zone_name,
        prefix,
        "uebersteuerung_aktiv",
        [
            ("name", Json::text("Übersteuerung aktiv")),
            ("state_topic", Json::text(topic)),
            ("payload_on", Json::text("true")),
            ("payload_off", Json::text("false")),
            ("entity_category", Json::text("diagnostic")),
        ],
    )
}

pub fn window_temperature_detected(
    zone_id: i64,
    zone_name: &str,
    prefix: &str,
) -> Result<Message, TopicError> {
    let topic = state_topics(zone_id, prefix)?.window_open_by_temperature;
    entity(
        "binary_sensor",
        zone_id,
        zone_name,
        prefix,
        "fenster_temperatur_vermutet",
        [
            ("name", Json::text("Fenster vermutlich offen (Temperatur)")),
            ("state_topic", Json::text(topic)),
            ("payload_on", Json::text("true")),
            ("payload_off", Json::text("false")),
            ("device_class", Json::text("window")),
            ("entity_category", Json::text("diagnostic")),
        ],
    )
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Moment {
    LastSwitch,
    NextSwitch,
}

impl Moment {
    pub fn parse(kind: &str) -> Result<Self, TopicError> {
        match kind {
            "last_switch" => Ok(Self::LastSwitch),
            "next_switch" => Ok(Self::NextSwitch),
            other => Err(TopicError(format!(
                "Unbekannte Zeitstempelart: {}",
                quoted(other)
            ))),
        }
    }
}

pub fn timestamp(
    zone_id: i64,
    zone_name: &str,
    moment: Moment,
    label: &str,
    prefix: &str,
) -> Result<Message, TopicError> {
    let state = state_topics(zone_id, prefix)?;
    let (kind, topic) = match moment {
        Moment::LastSwitch => ("last_switch", state.last_switch),
        Moment::NextSwitch => ("next_switch", state.next_switch),
    };
    entity(
        "sensor",
        zone_id,
        zone_name,
        prefix,
        kind,
        [
            ("name", Json::text(label)),
            ("state_topic", Json::text(topic)),
            ("device_class", Json::text("timestamp")),
        ],
    )
}

fn problem(
    zone_id: i64,
    zone_name: &str,
    prefix: &str,
    suffix: &str,
    name: &str,
    state: String,
    attributes: String,
) -> Result<Message, TopicError> {
    entity(
        "binary_sensor",
        zone_id,
        zone_name,
        prefix,
        suffix,
        [
            ("name", Json::text(name)),
            ("state_topic", Json::text(state)),
            ("json_attributes_topic", Json::text(attributes)),
            ("payload_on", Json::text("ON")),
            ("payload_off", Json::text("OFF")),
            ("device_class", Json::text("problem")),
        ],
    )
}

pub fn fault_notice(zone_id: i64, zone_name: &str, prefix: &str) -> Result<Message, TopicError> {
    let t = fault_notice_topics(zone_id, prefix)?;
    problem(
        zone_id,
        zone_name,
        prefix,
        "sensorstoerung",
        "Sensorstörung",
        t.state,
        t.attributes,
    )
}

pub fn window_alarm(zone_id: i64, zone_name: &str, prefix: &str) -> Result<Message, TopicError> {
    let t = window_alarm_topics(zone_id, prefix)?;
    problem(
        zone_id,
        zone_name,
        prefix,
        "fensteralarm",
        "Fenster vergessen offen",
        t.state,
        t.attributes,
    )
}

/// The setpoint of one mode as a number input.
pub fn mode(
    zone_id: i64,
    zone_name: &str,
    mode_id: i64,
    mode_name: &str,
    prefix: &str,
) -> Result<Message, TopicError> {
    let (state, command) = mode_topics(zone_id, mode_id, prefix)?;
    entity(
        "number",
        zone_id,
        zone_name,
        prefix,
        &format!("modus_{mode_id}"),
        [
            ("name", Json::text(format!("Sollwert {mode_name}"))),
            ("state_topic", Json::text(state)),
            ("command_topic", Json::text(command)),
            ("min", Json::Float(MINIMUM_TEMPERATURE_C)),
            ("max", Json::Float(MAXIMUM_TEMPERATURE_C)),
            ("step", Json::Float(0.5)),
            ("unit_of_measurement", Json::text("°C")),
            ("device_class", Json::text("temperature")),
            ("mode", Json::text("box")),
        ],
    )
}

/// What a control parameter's number input shows.
#[derive(Debug, Clone, Copy)]
pub struct Parameter<'a> {
    pub name: &'a str,
    pub label: &'a str,
    pub minimum: Decimal,
    pub maximum: Decimal,
    pub step: Decimal,
    pub unit: Option<&'a str>,
}

pub fn parameter(
    zone_id: i64,
    zone_name: &str,
    p: Parameter<'_>,
    prefix: &str,
) -> Result<Message, TopicError> {
    let (state, command) = parameter_topics(zone_id, p.name, prefix)?;
    let id = format!("{}_parameter_{}", object_id(zone_id, prefix)?, p.name);
    let mut fields = zone_entity(zone_id, zone_name, prefix, &id)?;
    extend(
        &mut fields,
        [
            ("name", Json::text(p.label)),
            ("state_topic", Json::text(state)),
            ("command_topic", Json::text(command)),
            ("min", Json::number(p.minimum)),
            ("max", Json::number(p.maximum)),
            ("step", Json::number(p.step)),
            ("mode", Json::text("box")),
            ("entity_category", Json::text("config")),
        ],
    );
    if let Some(unit) = p.unit {
        extend(&mut fields, [("unit_of_measurement", Json::text(unit))]);
    }
    Ok(message("number", &id, fields))
}

/// An entity of the whole service.
fn service<const N: usize>(
    component: &str,
    suffix: &str,
    prefix: &str,
    more: [(&str, Json); N],
) -> Result<Message, TopicError> {
    let id = format!("{}_{suffix}", identifier(prefix)?);
    let mut fields = availability(prefix)?;
    extend(
        &mut fields,
        [
            (
                "device",
                Json::object([
                    (
                        "identifiers",
                        Json::List(vec![Json::text(format!(
                            "thermoctl:{}",
                            prefix_of(prefix)?
                        ))]),
                    ),
                    ("name", Json::text("thermoctl")),
                    ("manufacturer", Json::text("thermoctl")),
                ]),
            ),
            ("unique_id", Json::text(id.clone())),
            ("object_id", Json::text(id.clone())),
        ],
    );
    extend(&mut fields, more);
    Ok(message(component, &id, fields))
}

pub fn armed(prefix: &str) -> Result<Message, TopicError> {
    let topic = armed_topic(prefix)?;
    service(
        "binary_sensor",
        "scharf",
        prefix,
        [
            ("name", Json::text("Regelung eingeschaltet")),
            ("state_topic", Json::text(topic)),
            ("payload_on", Json::text("true")),
            ("payload_off", Json::text("false")),
            ("device_class", Json::text("running")),
        ],
    )
}

pub fn outdoor(prefix: &str) -> Result<Message, TopicError> {
    let topic = outdoor_topic(prefix)?;
    service(
        "sensor",
        "aussentemperatur",
        prefix,
        [
            ("name", Json::text("Außentemperatur")),
            ("state_topic", Json::text(topic)),
            ("unit_of_measurement", Json::text("°C")),
            ("device_class", Json::text("temperature")),
        ],
    )
}
