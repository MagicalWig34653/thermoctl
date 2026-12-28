//! Fault notices of a cycle and who gets them (`domain/fault_notice.py`,
//! `services/fault_dispatch.py`, `services/notice_routing.py`).

use std::collections::BTreeMap;

use thermoctl_db::models::{
    ActuatorEmergencyState, Device, DeviceCapabilityLink, DeviceRole, SensorFailureEpisode,
    SensorStatus, Setting, Zone, ZoneDevice, ZoneSensorFailureState, ZoneSetpoint, ZoneState,
};
use thermoctl_db::{Query, Tx};
use thermoctl_types::Decimal;

use crate::audit;
use crate::error::Result;

pub const SENSOR_FAULT: &str = "sensor_fault";
pub const BRIDGE_FAULT: &str = "bridge_fault";
pub const COMMAND_FAILURE: &str = "command_failure";
pub const STUCK_SENSOR: &str = "stuck_sensor";
pub const WINDOW_ALARM: &str = "window_alarm";

pub const EMERGENCY_PREFIX: &str = "notbetrieb:";
const COMMAND_PREFIX: &str = "schaltbefehl:";
const DEACTIVATED: &str = "sensorausfall_deaktiviert";

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Notice {
    pub key: String,
    /// `stoerung` or `entwarnung`.
    pub severity: &'static str,
    pub title: String,
    pub text: String,
    pub kind: &'static str,
}

impl Notice {
    fn new(key: String, fault: bool, title: String, text: String, kind: &'static str) -> Self {
        Self {
            key,
            severity: if fault { "stoerung" } else { "entwarnung" },
            title,
            text,
            kind,
        }
    }

    pub fn devices(&self) -> thermoctl_devices::notification::Notice {
        thermoctl_devices::notification::Notice {
            key: self.key.clone(),
            severity: self.severity.to_owned(),
            title: self.title.clone(),
            text: self.text.clone(),
        }
    }
}

fn faulty(status: &str) -> bool {
    matches!(status, "veraltet" | "keine_quelle")
}

pub fn sensor(
    key: String,
    zone_name: &str,
    before: Option<&str>,
    after: &str,
    frost_c: Decimal,
) -> Option<Notice> {
    if before.is_some_and(|before| before != after) && faulty(after) {
        let text = if after == "veraltet" {
            format!(
                "Der Temperaturwert ist veraltet. Die Zone regelt die Heizung bis auf Weiteres \
                 gegen den Frostschutz-Sollwert von {frost_c} °C."
            )
        } else {
            format!(
                "Der Zone ist keine Temperaturquelle zugeordnet. Ohne Temperaturwert kann sie \
                 die Heizung nicht gegen den Frostschutz-Sollwert von {frost_c} °C regeln."
            )
        };
        let title = format!("Sensorstörung in {zone_name}");
        return Some(Notice::new(key, true, title, text, SENSOR_FAULT));
    }
    (after == "ok" && before.is_some_and(faulty)).then(|| {
        Notice::new(
            key,
            false,
            format!("Sensor in {zone_name} wieder in Ordnung"),
            "Die Temperaturquelle liefert wieder aktuelle Werte. Die Zone regelt die Heizung \
             wieder normal."
                .to_owned(),
            SENSOR_FAULT,
        )
    })
}

pub fn stuck(key: String, zone_name: &str, before: Option<bool>, after: bool) -> Option<Notice> {
    if after && before != Some(true) {
        return Some(Notice::new(
            key,
            true,
            format!("Messwert in {zone_name} bewegt sich nicht mehr"),
            "Der Temperaturwert hat sich über die eingestellte Dauer nicht verändert. Das kann \
             ein hängender Sensor sein oder ein tatsächlich sehr stabiler Raum — die Zone regelt \
             unverändert mit diesem Wert weiter, es findet kein Wechsel in den Frostschutz statt."
                .to_owned(),
            STUCK_SENSOR,
        ));
    }
    (!after && before == Some(true)).then(|| {
        Notice::new(
            key,
            false,
            format!("Messwert in {zone_name} bewegt sich wieder"),
            "Der Temperaturwert verändert sich wieder — kein Hinweis mehr auf einen \
             festhängenden Sensor."
                .to_owned(),
            STUCK_SENSOR,
        )
    })
}

pub fn window_alarm(
    key: String,
    zone_name: &str,
    before: Option<bool>,
    after: Option<bool>,
) -> Option<Notice> {
    let after = after?;
    if after && before != Some(true) {
        return Some(Notice::new(
            key,
            true,
            format!("Fenster in {zone_name} vergessen offen"),
            "Ein Fenster steht seit Längerem offen, während es draußen kalt genug ist, um den \
             Raum in Richtung Frostschutz auskühlen zu lassen."
                .to_owned(),
            WINDOW_ALARM,
        ));
    }
    (!after && before == Some(true)).then(|| {
        Notice::new(
            key,
            false,
            format!("Fenster in {zone_name} nicht mehr auffällig"),
            "Entweder ist das Fenster wieder zu, oder die Außentemperatur liegt wieder über der \
             eingestellten Schwelle."
                .to_owned(),
            WINDOW_ALARM,
        )
    })
}

pub fn bridge(reachable_before: Option<bool>, reachable: bool) -> Option<Notice> {
    let key = "zigbee2mqtt:brücke".to_owned();
    if !reachable && reachable_before != Some(false) {
        return Some(Notice::new(
            key,
            true,
            "Zigbee2MQTT-Brücke nicht erreichbar".to_owned(),
            "Die Verbindung zur Zigbee2MQTT-Brücke ist ausgefallen.".to_owned(),
            BRIDGE_FAULT,
        ));
    }
    (reachable && reachable_before == Some(false)).then(|| {
        Notice::new(
            key,
            false,
            "Zigbee2MQTT-Brücke wieder erreichbar".to_owned(),
            "Die Verbindung zur Zigbee2MQTT-Brücke ist wiederhergestellt.".to_owned(),
            BRIDGE_FAULT,
        )
    })
}

fn emergency(episode: i64, fault: bool, zone_name: &str, text: String) -> Notice {
    let title = if fault {
        format!("Notbetrieb in {zone_name}")
    } else {
        format!("Notbetrieb in {zone_name} beendet")
    };
    let key = format!("{EMERGENCY_PREFIX}{episode}");
    // Under the switch of the sensor faults.
    Notice::new(key, fault, title, text, SENSOR_FAULT)
}

fn resolved(episode: i64, zone_name: &str) -> Notice {
    let text = "Die Temperaturmessung hat sich erholt und sich über die eingestellte Zeit \
                bestätigt. Die normale Regelung übernimmt wieder.";
    emergency(episode, false, zone_name, text.to_owned())
}

/// The switch of the kind for the whole installation.
fn plant_enabled(kind: &str, setting: &Setting) -> bool {
    match kind {
        SENSOR_FAULT => setting.notify_sensor_faults,
        BRIDGE_FAULT => setting.notify_bridge_faults,
        COMMAND_FAILURE => setting.notify_command_failures,
        STUCK_SENSOR => setting.notify_stuck_sensor,
        WINDOW_ALARM => setting.notify_window_alarm,
        _ => true,
    }
}

/// The switches of the zones a notice belongs to; an unknown one delivers.
fn zones_allow(kind: &str, flags: &[bool]) -> bool {
    let zone_scoped = [SENSOR_FAULT, STUCK_SENSOR, WINDOW_ALARM, COMMAND_FAILURE];
    !zone_scoped.contains(&kind) || flags.is_empty() || flags.contains(&true)
}

async fn zone_flags(tx: &mut Tx<'_>, key: &str) -> Result<Vec<bool>> {
    let number = |prefix: &str| {
        key.strip_prefix(prefix)
            .filter(|rest| !rest.is_empty() && rest.bytes().all(|b| b.is_ascii_digit()))
            .and_then(|rest| rest.parse::<i64>().ok())
    };
    let mut zones = Vec::new();
    if let Some(id) = number("sensor:").or_else(|| number("fenster:")) {
        zones.push(id);
    } else if let Some(id) = number(EMERGENCY_PREFIX) {
        let episode = tx.get::<SensorFailureEpisode>(id).await?;
        zones.extend(episode.and_then(|episode| episode.zone_id));
    } else if let Some(id) = number(COMMAND_PREFIX)
        && let Some(role) = tx
            .first(Query::<DeviceRole>::new().eq("code", "actuator"))
            .await?
    {
        let query = Query::<ZoneDevice>::new()
            .eq("device_id", id)
            .eq("device_role_id", role.id);
        zones.extend(tx.select(query).await?.into_iter().map(|a| a.zone_id));
        zones.sort_unstable();
        zones.dedup();
    }
    let mut flags = Vec::new();
    for id in zones {
        if let Some(zone) = tx.get::<Zone>(id).await? {
            flags.push(zone.fault_notifications_enabled);
        }
    }
    Ok(flags)
}

/// Whether the webhook gets it; without a settings row the plant switch is taken as on.
pub async fn deliverable(
    tx: &mut Tx<'_>,
    notice: &Notice,
    setting: Option<&Setting>,
) -> Result<bool> {
    let flags = zone_flags(tx, &notice.key).await?;
    Ok(setting.is_none_or(|s| plant_enabled(notice.kind, s)) && zones_allow(notice.kind, &flags))
}

/// Every notice is in the audit log; the action says whether it was let through.
pub async fn audit(tx: &mut Tx<'_>, notice: &Notice, setting: Option<&Setting>) -> Result<()> {
    let action = if deliverable(tx, notice, setting).await? {
        "notification.sent"
    } else {
        "notification.suppressed"
    };
    audit::record(
        tx,
        audit::Entry {
            source: "system",
            action,
            object_type: "fault",
            object_id: Some(notice.key.clone()),
            summary: notice.title.clone(),
            detail: Some(notice.text.clone()),
        },
    )
    .await
}

async fn status_codes(tx: &mut Tx<'_>) -> Result<BTreeMap<i64, String>> {
    Ok(tx
        .select(Query::<SensorStatus>::new())
        .await?
        .into_iter()
        .map(|status| (status.id, status.code))
        .collect())
}

/// The notices about sensors, stuck readings and forgotten windows, in that order, each audited.
/// `before` are the zone states before this cycle wrote them.
pub async fn zone_notices(
    tx: &mut Tx<'_>,
    before: &BTreeMap<i64, ZoneState>,
    setting: Option<&Setting>,
) -> Result<Vec<Notice>> {
    let codes = status_codes(tx).await?;
    let after: BTreeMap<i64, ZoneState> = tx
        .select(Query::<ZoneState>::new())
        .await?
        .into_iter()
        .map(|row| (row.zone_id, row))
        .collect();
    let zones = tx.select(Query::<Zone>::new().ascending("id")).await?;
    let mut notices = Vec::new();
    for zone in &zones {
        // A zone with emergency operation reports its sensor through the episode.
        if zone.sensor_failure_enabled {
            continue;
        }
        let Some(row) = after.get(&zone.id) else {
            continue;
        };
        let status = |row: &ZoneState| codes.get(&row.sensor_status_id).map(String::as_str);
        let frost = match setting {
            Some(setting) => tx
                .first(
                    Query::<ZoneSetpoint>::new()
                        .eq("zone_id", zone.id)
                        .eq("setpoint_mode_id", setting.frost_protection_mode_id),
                )
                .await?
                .map(|row| row.temperature_c),
            None => None,
        };
        // As Python: a stored 0 is taken for "none" too.
        let frost = frost
            .filter(|c| *c != Decimal::ZERO)
            .unwrap_or(Decimal::new(160, -1));
        let notice = sensor(
            format!("sensor:{}", zone.id),
            &zone.name,
            before.get(&zone.id).and_then(status),
            status(row).unwrap_or_default(),
            frost,
        );
        if let Some(notice) = notice {
            audit(tx, &notice, setting).await?;
            notices.push(notice);
        }
    }
    for zone in &zones {
        let Some(row) = after.get(&zone.id) else {
            continue;
        };
        let notice = stuck(
            format!("sensor:{}", zone.id),
            &zone.name,
            before.get(&zone.id).map(|row| row.sensor_stuck),
            row.sensor_stuck,
        );
        if let Some(notice) = notice {
            audit(tx, &notice, setting).await?;
            notices.push(notice);
        }
    }
    for zone in &zones {
        let Some(row) = after.get(&zone.id) else {
            continue;
        };
        let notice = window_alarm(
            format!("fenster:{}", zone.id),
            &zone.name,
            row.window_alarm_previous_known,
            row.window_alarm,
        );
        if let Some(notice) = notice {
            audit(tx, &notice, setting).await?;
            notices.push(notice);
        }
    }
    Ok(notices)
}

/// One notice of an emergency episode and what becomes of the episode once it was tried.
#[derive(Debug, Clone)]
pub struct Dispatch {
    pub notice: Notice,
    pub episode_id: i64,
    pub final_state: &'static str,
    /// The one repetition after a crash or a failed first attempt.
    pub is_retry: bool,
}

/// `domain.emergency_display` and `services.emergency_state.entered_notice_text`.
async fn entered_text(tx: &mut Tx<'_>, zone: &Zone) -> Result<String> {
    let state = tx
        .first(Query::<ZoneSensorFailureState>::new().eq("zone_id", zone.id))
        .await?;
    let source = match state.as_ref().and_then(|s| s.active_source_device_id) {
        Some(id) => tx.get::<Device>(id).await?.map(|d| d.display_name),
        None => None,
    };
    if state.as_ref().is_some_and(|s| s.stage == "ersatzquelle") {
        let name = source.unwrap_or_else(|| "ein anderes Thermostat".to_owned());
        return Ok(format!(
            "Der Wandfühler liefert keinen aktuellen Wert mehr. Die Zone regelt vorübergehend \
             nach der Temperatur von {name}."
        ));
    }
    let episode = match state.and_then(|s| s.episode_id) {
        Some(id) => tx.get::<SensorFailureEpisode>(id).await?,
        None => None,
    };
    let mut lines =
        vec!["Kein Temperaturwert verfügbar. Die Heizung läuft im Notbetrieb:".to_owned()];
    let role = tx
        .first(Query::<DeviceRole>::new().eq("code", "actuator"))
        .await?;
    let query = Query::<ZoneDevice>::new()
        .eq("zone_id", zone.id)
        .eq("device_role_id", role.map_or(0, |r| r.id))
        .ascending("sort_order")
        .ascending("id");
    for assignment in tx.select(query).await? {
        if assignment.thermostat_mode == "reading_only" {
            continue;
        }
        let capabilities: Vec<i64> = tx
            .select(Query::<DeviceCapabilityLink>::new().eq("device_id", assignment.device_id))
            .await?
            .into_iter()
            .map(|link| link.capability_id)
            .collect();
        let mut has = Vec::new();
        for id in capabilities {
            if let Some(c) = tx.get::<thermoctl_db::models::DeviceCapability>(id).await? {
                has.push(c.code);
            }
        }
        let is_switch = has.iter().any(|c| c == "switch");
        if !is_switch && !has.iter().any(|c| c == "thermostat") {
            continue;
        }
        let Some(device) = tx.get::<Device>(assignment.device_id).await? else {
            continue;
        };
        if is_switch {
            let row = tx
                .first(Query::<ActuatorEmergencyState>::new().eq("zone_device_id", assignment.id))
                .await?;
            let minutes = |seconds: Option<i64>| {
                // Python's `round`: halves to the even minute.
                (seconds.unwrap_or(0) as f64 / 60.0).round_ties_even() as i64
            };
            let curve = row
                .as_ref()
                .is_some_and(|r| r.cycle_source.as_deref() == Some("kennlinie"));
            lines.push(format!(
                "- {}: taktet {}/{} min ({}).",
                device.display_name,
                minutes(row.as_ref().and_then(|r| r.on_seconds)),
                minutes(row.as_ref().and_then(|r| r.off_seconds)),
                if curve {
                    "Kennlinie"
                } else {
                    "fester Rhythmus"
                }
            ));
        } else {
            let setpoint = episode
                .as_ref()
                .map(|e| format!(" von {} °C.", e.emergency_setpoint_c))
                .unwrap_or_else(|| ".".to_owned());
            lines.push(format!(
                "- {}: regelt selbst auf einen Notsollwert{setpoint}",
                device.display_name
            ));
        }
    }
    if lines.len() == 1 {
        lines.push("- noch kein Aktor zugeordnet.".to_owned());
    }
    Ok(lines.join("\n"))
}

async fn entered(tx: &mut Tx<'_>, episode: &SensorFailureEpisode) -> Result<Notice> {
    let zone = match episode.zone_id {
        Some(id) => tx.get::<Zone>(id).await?,
        None => None,
    };
    let text = match zone {
        Some(zone) => entered_text(tx, &zone).await?,
        None => "Kein Temperaturwert verfügbar. Die Heizung läuft im Notbetrieb.".to_owned(),
    };
    Ok(emergency(episode.id, true, &episode.zone_name, text))
}

async fn move_to(tx: &mut Tx<'_>, episode: &SensorFailureEpisode, state: &str) -> Result<()> {
    let mut after = episode.clone();
    after.notification_state = state.to_owned();
    tx.update(episode, &after).await?;
    Ok(())
}

fn episodes_in(state: &str) -> Query<SensorFailureEpisode> {
    Query::<SensorFailureEpisode>::new()
        .eq("notification_state", state)
        .ascending("id")
}

/// `_emergency_notices`: the intermediate state is committed with the cycle before anything is
/// sent. `in_flight` are the episodes whose send of this process still runs.
pub async fn emergency_dispatches(
    tx: &mut Tx<'_>,
    setting: Option<&Setting>,
    in_flight: &dyn Fn(i64) -> bool,
) -> Result<Vec<Dispatch>> {
    let mut dispatches = Vec::new();
    let pending = tx
        .select(
            Query::<SensorFailureEpisode>::new()
                .one_of("notification_state", ["melden_laeuft", "entwarnung_laeuft"])
                .ascending("id"),
        )
        .await?;
    for episode in pending {
        if in_flight(episode.id) {
            continue;
        }
        let (notice, final_state) = if episode.notification_state == "melden_laeuft" {
            (entered(tx, &episode).await?, "gemeldet")
        } else {
            (
                resolved(episode.id, &episode.zone_name),
                "entwarnung_gesendet",
            )
        };
        dispatches.push(Dispatch {
            notice,
            episode_id: episode.id,
            final_state,
            is_retry: true,
        });
    }
    for episode in tx.select(episodes_in("offen")).await? {
        let notice = entered(tx, &episode).await?;
        move_to(tx, &episode, "melden_laeuft").await?;
        audit(tx, &notice, setting).await?;
        dispatches.push(Dispatch {
            notice,
            episode_id: episode.id,
            final_state: "gemeldet",
            is_retry: false,
        });
    }
    for episode in tx
        .select(episodes_in("gemeldet").not_null("ended_at"))
        .await?
    {
        if episode.ended_reason_code.as_deref() == Some(DEACTIVATED) {
            move_to(tx, &episode, "entwarnung_gesendet").await?;
            continue;
        }
        let notice = resolved(episode.id, &episode.zone_name);
        move_to(tx, &episode, "entwarnung_laeuft").await?;
        audit(tx, &notice, setting).await?;
        dispatches.push(Dispatch {
            notice,
            episode_id: episode.id,
            final_state: "entwarnung_gesendet",
            is_retry: false,
        });
    }
    Ok(dispatches)
}
