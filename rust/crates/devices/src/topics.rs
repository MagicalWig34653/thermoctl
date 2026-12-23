//! The topics of thermoctl and of Zigbee2MQTT (`domain/mqtt_topics.py`,
//! `integrations/mqtt/zigbee2mqtt.py`). State and commands live in separate subtrees.

use std::fmt;

use serde::Serialize;
use thermoctl_control::reading::device_of;

/// A topic cannot be built from these values.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TopicError(pub String);

impl fmt::Display for TopicError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for TopicError {}

pub fn prefix_of(prefix: &str) -> Result<&str, TopicError> {
    let cleaned = prefix.trim_matches('/');
    if cleaned.is_empty() || cleaned.contains(['+', '#', '\0']) {
        return Err(TopicError(
            "Das MQTT-Präfix muss gültig sein und darf keine Wildcards enthalten".to_owned(),
        ));
    }
    Ok(cleaned)
}

pub fn zone_base(zone_id: i64, prefix: &str) -> Result<String, TopicError> {
    if zone_id < 1 {
        return Err(TopicError(
            "Die Zonenkennung muss größer als null sein".to_owned(),
        ));
    }
    Ok(format!("{}/zones/{zone_id}", prefix_of(prefix)?))
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct StateTopics {
    pub current_temperature: String,
    pub setpoint: String,
    pub operating_mode: String,
    pub sensor_state: String,
    pub would_heat: String,
    pub last_switch: String,
    pub next_switch: String,
    pub override_active: String,
    pub window_open_by_temperature: String,
}

pub fn state_topics(zone_id: i64, prefix: &str) -> Result<StateTopics, TopicError> {
    let base = format!("{}/state", zone_base(zone_id, prefix)?);
    let topic = |name: &str| format!("{base}/{name}");
    Ok(StateTopics {
        current_temperature: topic("current_temperature"),
        setpoint: topic("setpoint"),
        operating_mode: topic("operating_mode"),
        sensor_state: topic("sensor_state"),
        would_heat: topic("would_heat"),
        last_switch: topic("last_switch"),
        next_switch: topic("next_switch"),
        override_active: topic("override_active"),
        window_open_by_temperature: topic("window_open_by_temperature"),
    })
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CommandTopics {
    pub setpoint: String,
    pub temporary_setpoint: String,
    pub operating_mode: String,
    pub boost: String,
    pub cancel_override: String,
}

pub fn command_topics(zone_id: i64, prefix: &str) -> Result<CommandTopics, TopicError> {
    let base = format!("{}/command", zone_base(zone_id, prefix)?);
    let topic = |name: &str| format!("{base}/{name}");
    Ok(CommandTopics {
        setpoint: topic("setpoint"),
        temporary_setpoint: topic("temporary_setpoint"),
        operating_mode: topic("operating_mode"),
        boost: topic("boost"),
        cancel_override: topic("cancel_override"),
    })
}

/// A persistent problem entity: its state and its attributes.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct NoticeTopics {
    pub state: String,
    pub attributes: String,
}

fn notice_topics(zone_id: i64, prefix: &str, name: &str) -> Result<NoticeTopics, TopicError> {
    let state = format!("{}/state/{name}", zone_base(zone_id, prefix)?);
    let attributes = format!("{state}/attributes");
    Ok(NoticeTopics { state, attributes })
}

pub fn fault_notice_topics(zone_id: i64, prefix: &str) -> Result<NoticeTopics, TopicError> {
    notice_topics(zone_id, prefix, "sensor_fault")
}

pub fn window_alarm_topics(zone_id: i64, prefix: &str) -> Result<NoticeTopics, TopicError> {
    notice_topics(zone_id, prefix, "window_alarm")
}

pub fn outdoor_topic(prefix: &str) -> Result<String, TopicError> {
    Ok(format!("{}/state/outdoor_temperature", prefix_of(prefix)?))
}

pub fn armed_topic(prefix: &str) -> Result<String, TopicError> {
    Ok(format!("{}/state/armed", prefix_of(prefix)?))
}

pub fn availability_topic(prefix: &str) -> Result<String, TopicError> {
    Ok(format!("{}/availability", prefix_of(prefix)?))
}

/// State and command of the setpoint of one mode of a zone.
pub fn mode_topics(
    zone_id: i64,
    mode_id: i64,
    prefix: &str,
) -> Result<(String, String), TopicError> {
    if mode_id < 1 {
        return Err(TopicError(
            "Die Moduskennung muss größer als null sein".to_owned(),
        ));
    }
    let base = zone_base(zone_id, prefix)?;
    Ok((
        format!("{base}/state/mode/{mode_id}"),
        format!("{base}/command/mode/{mode_id}"),
    ))
}

pub(crate) fn is_parameter_name(name: &str) -> bool {
    name.starts_with(|c: char| c.is_ascii_lowercase())
        && name
            .chars()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '_')
}

/// State and command of one control parameter of a zone.
pub fn parameter_topics(
    zone_id: i64,
    name: &str,
    prefix: &str,
) -> Result<(String, String), TopicError> {
    if !is_parameter_name(name) {
        return Err(TopicError(format!(
            "Kein gültiger Parametername: {}",
            crate::pyjson::quoted(name)
        )));
    }
    let base = zone_base(zone_id, prefix)?;
    Ok((
        format!("{base}/state/parameter/{name}"),
        format!("{base}/command/parameter/{name}"),
    ))
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub enum MessageKind {
    #[serde(rename = "geraeteliste")]
    DeviceList,
    #[serde(rename = "brueckenzustand")]
    BridgeState,
    #[serde(rename = "geraetezustand")]
    DeviceState,
    #[serde(rename = "erreichbarkeit")]
    Availability,
    #[serde(rename = "netzkarte")]
    NetworkMap,
    #[serde(rename = "unbekannt")]
    Unknown,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct TopicCut {
    pub kind: MessageKind,
    pub device_name: Option<String>,
}

/// Maps exactly the subscribed read topics to a message kind.
pub fn trim(topic: &str, base: &str) -> TopicCut {
    let cut = |kind, name: Option<&str>| TopicCut {
        kind,
        device_name: name.map(str::to_owned),
    };
    let base = base.trim_matches('/');
    let Some(rest) = topic.strip_prefix(base).and_then(|r| {
        // An empty base is one empty part, which only a leading slash matches.
        r.strip_prefix('/').or_else(|| r.is_empty().then_some(""))
    }) else {
        return cut(MessageKind::Unknown, None);
    };
    match rest {
        "bridge/devices" => return cut(MessageKind::DeviceList, None),
        "bridge/state" => return cut(MessageKind::BridgeState, None),
        "bridge/response/networkmap" => return cut(MessageKind::NetworkMap, None),
        _ => {}
    }
    if rest.split('/').next() == Some("bridge") {
        return cut(MessageKind::Unknown, None);
    }
    if let Some(name) = device_of(topic, base) {
        return cut(MessageKind::DeviceState, Some(name));
    }
    match rest.split_once('/') {
        Some((name, "availability")) if !name.is_empty() => {
            cut(MessageKind::Availability, Some(name))
        }
        _ => cut(MessageKind::Unknown, None),
    }
}

/// The five deliberately narrow Zigbee2MQTT subscriptions.
pub fn subscriptions(base: &str) -> Vec<String> {
    let base = base.trim_matches('/');
    [
        "bridge/devices",
        "bridge/state",
        "+",
        "+/availability",
        "bridge/response/networkmap",
    ]
    .iter()
    .map(|suffix| format!("{base}/{suffix}"))
    .collect()
}

/// Asks Zigbee2MQTT for its network map: a request, not a command.
pub fn network_map_request_topic(base: &str) -> String {
    format!("{}/bridge/request/networkmap", base.trim_matches('/'))
}

pub fn health_request_topic(base: &str) -> String {
    format!("{}/bridge/request/health_check", base.trim_matches('/'))
}

pub fn health_response_topic(base: &str) -> String {
    format!("{}/bridge/response/health_check", base.trim_matches('/'))
}

/// The text and object forms of `bridge/state`.
pub fn bridge_reachable(payload: &[u8]) -> Option<bool> {
    let value: serde_json::Value = serde_json::from_slice(payload).ok()?;
    let state = value.as_str().or_else(|| value.get("state")?.as_str())?;
    match state {
        "online" => Some(true),
        "offline" => Some(false),
        _ => None,
    }
}
