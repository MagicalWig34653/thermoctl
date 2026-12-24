//! The read-only view of one zone's emergency operation (`services/emergency_state.py`,
//! `domain/emergency_display.py`, `domain/outdoor.py`).

use std::collections::BTreeMap;

use jiff::SignedDuration;
use jiff::civil::DateTime;
use thermoctl_control::sensor::{FUTURE_TOLERANCE_SECONDS, sensor_state};
use thermoctl_db::models::{
    ActuatorEmergencyState, Device, DeviceCapability, DeviceCapabilityLink, DeviceRole,
    Measurement, SensorFailureEpisode, SensorFailureSourceComparison, Zone, ZoneDevice,
    ZoneSensorFailureState,
};
use thermoctl_db::{Query, Tx, utcnow};
use thermoctl_types::Decimal;

use crate::setup::setting;
use crate::time::instant;
use crate::{Error, Principal, Result, zones};

const COMPARISON_WINDOW_DAYS: i64 = 7;
const THERMOSTAT: &str = "thermostat";
const SWITCH: &str = "switch";

#[derive(Debug, Clone)]
pub struct Actuator {
    pub device_id: i64,
    pub device_name: String,
    pub kind: &'static str,
    pub phase: Option<String>,
    pub phase_deadline_at: Option<DateTime>,
    pub on_seconds: Option<i64>,
    pub off_seconds: Option<i64>,
    pub cycle_source: Option<String>,
    pub handover_attempted: bool,
    pub handover_result: Option<String>,
    pub handover_status_text: String,
    pub restore_attempted: bool,
    pub restore_result: Option<String>,
    pub restore_status_text: String,
}

#[derive(Debug, Clone)]
pub struct Comparison {
    pub device_id: i64,
    pub device_name: String,
    pub sample_count: i64,
    pub mean_deviation_k: Decimal,
    pub suggested_offset_text: String,
}

#[derive(Debug, Clone)]
pub struct View {
    pub zone_id: i64,
    pub zone_name: String,
    pub stage: String,
    pub stage_label: String,
    pub episode_id: Option<i64>,
    pub failure_started_at: Option<DateTime>,
    pub active_source_device_id: Option<i64>,
    pub active_source_device_name: Option<String>,
    pub source_measured_at: Option<DateTime>,
    pub sensor_timeout_seconds: Option<i64>,
    pub recovery_started_at: Option<DateTime>,
    pub recovery_sample_count: i64,
    pub recovery_samples: Option<i64>,
    pub emergency_setpoint_c: Option<Decimal>,
    pub outdoor_c: Option<Decimal>,
    pub outdoor_status: &'static str,
    /// Headline and detail, while the zone is not normal.
    pub banner: Option<(String, String)>,
    pub actuators: Vec<Actuator>,
    pub comparisons: Vec<Comparison>,
}

fn status_text(attempted: bool, result: Option<&str>) -> String {
    match result {
        _ if !attempted => "nicht versucht",
        None => "versucht, Ergebnis unbekannt",
        Some("executed") => "erfolgreich",
        Some("failed") => "fehlgeschlagen",
        Some(other) => other,
    }
    .to_owned()
}

/// Whole minutes, halves to the even one.
fn minutes(seconds: Option<i64>) -> i64 {
    let seconds = seconds.unwrap_or(0);
    let (whole, rest) = (seconds.div_euclid(60), seconds.rem_euclid(60));
    whole + i64::from(rest > 30 || (rest == 30 && whole.rem_euclid(2) != 0))
}

fn cycle_parts(actuator: &Actuator) -> (i64, i64, &'static str) {
    let outdoor = if actuator.cycle_source.as_deref() == Some("kennlinie") {
        ", passend zur Außentemperatur"
    } else {
        ""
    };
    (
        minutes(actuator.on_seconds),
        minutes(actuator.off_seconds),
        outdoor,
    )
}

fn banner(view: &View) -> Option<(String, String)> {
    let thermostat = view.actuators.iter().find(|a| a.kind == THERMOSTAT);
    // A zone with a thermostat and a floor switch does both at once.
    let (primary, switch) = match thermostat {
        Some(found) => (
            Some(found),
            view.actuators
                .iter()
                .find(|a| a.kind == SWITCH && a.phase.is_some()),
        ),
        None => (view.actuators.first(), None),
    };
    let source = view.active_source_device_name.as_deref();
    match view.stage.as_str() {
        "normal" => None,
        "ersatzquelle" => {
            let name = source
                .filter(|name| !name.is_empty())
                .unwrap_or("ein anderes Thermostat");
            Some((
                format!("Fühler ohne Wert, {name} misst"),
                format!(
                    "Die übliche Temperaturmessung dieses Raums liefert gerade keinen aktuellen \
                     Wert. {name} übernimmt sie, bis sie sich wieder meldet."
                ),
            ))
        }
        "rueckkehrpruefung" => {
            let samples = view.recovery_samples.filter(|&n| n != 0).unwrap_or(2);
            let subject = source.filter(|name| !name.is_empty()).map_or_else(
                || "Die übliche Temperaturmessung".to_owned(),
                |name| format!("Die Temperaturmessung über {name}"),
            );
            Some((
                format!(
                    "Fühler wieder da, wird geprüft ({} von {samples} Messwerten)",
                    view.recovery_sample_count
                ),
                format!(
                    "{subject} liefert wieder Werte. Sobald sich das eine Weile bestätigt, \
                     übernimmt die normale Regelung wieder."
                ),
            ))
        }
        _ => Some(emergency_banner(view, primary, switch)),
    }
}

fn emergency_banner(
    view: &View,
    primary: Option<&Actuator>,
    switch: Option<&Actuator>,
) -> (String, String) {
    match primary {
        Some(actuator) if actuator.kind == THERMOSTAT => {
            let setpoint = view.emergency_setpoint_c.unwrap_or(Decimal::from(20));
            let mut headline = format!("Thermostat regelt selbst (Notsollwert {setpoint} °C)");
            let mut detail = format!(
                "Kein Temperaturwert verfügbar. Das Thermostat hält selbst {setpoint} °C, bis \
                 wieder ein Messwert da ist."
            );
            if let Some(switch) = switch {
                let (on, off, outdoor) = cycle_parts(switch);
                headline =
                    format!("Thermostat regelt selbst; Fußboden {on} Min. an, {off} Min. aus");
                detail.push_str(&format!(
                    " Der Fußboden taktet in festen Abständen ({on} Min. an, {off} Min. \
                     aus{outdoor})."
                ));
            }
            (headline, detail)
        }
        Some(actuator) if actuator.kind == SWITCH && actuator.phase.is_some() => {
            let (on, off, outdoor) = cycle_parts(actuator);
            (
                format!("Notbetrieb: Fußboden {on} Min. an, {off} Min. aus"),
                format!(
                    "Der Raumfühler meldet gerade keinen Wert. Die Fußbodenheizung läuft deshalb \
                     in festen Abständen ({on} Min. an, {off} Min. aus{outdoor}), bis wieder ein \
                     Messwert da ist."
                ),
            )
        }
        _ => (
            "Notbetrieb aktiv".to_owned(),
            "Kein Temperaturwert verfügbar. Die Heizung läuft nach einem festen Zeitplan, bis \
             wieder ein Messwert da ist."
                .to_owned(),
        ),
    }
}

async fn actuators(tx: &mut Tx<'_>, zone_id: i64) -> Result<Vec<Actuator>> {
    let Some(role) = tx
        .first(Query::<DeviceRole>::new().eq("code", "actuator"))
        .await?
    else {
        return Ok(Vec::new());
    };
    let query = Query::<ZoneDevice>::new()
        .eq("zone_id", zone_id)
        .eq("device_role_id", role.id)
        .ascending("sort_order")
        .ascending("id");
    let mut found = Vec::new();
    for assignment in tx.select(query).await? {
        // A valve that is only read is left alone.
        if assignment.thermostat_mode == "reading_only" {
            continue;
        }
        let links = tx
            .select(Query::<DeviceCapabilityLink>::new().eq("device_id", assignment.device_id))
            .await?;
        let mut codes = Vec::new();
        for link in links {
            if let Some(capability) = tx.get::<DeviceCapability>(link.capability_id).await? {
                codes.push(capability.code);
            }
        }
        let kind = if codes.iter().any(|code| code == SWITCH) {
            SWITCH
        } else if codes.iter().any(|code| code == THERMOSTAT) {
            THERMOSTAT
        } else {
            continue;
        };
        let device = tx
            .get::<Device>(assignment.device_id)
            .await?
            .ok_or(Error::Internal("an assignment without a device"))?;
        let row = tx
            .first(Query::<ActuatorEmergencyState>::new().eq("zone_device_id", assignment.id))
            .await?;
        let handover = row
            .as_ref()
            .is_some_and(|r| r.handover_attempted_at.is_some());
        let restore = row
            .as_ref()
            .is_some_and(|r| r.restore_attempted_at.is_some());
        let handover_result = row.as_ref().and_then(|r| r.handover_result.clone());
        let restore_result = row.as_ref().and_then(|r| r.restore_result.clone());
        found.push(Actuator {
            device_id: device.id,
            device_name: device.display_name,
            kind,
            phase: row.as_ref().and_then(|r| r.phase.clone()),
            phase_deadline_at: row.as_ref().and_then(|r| r.phase_deadline_at),
            on_seconds: row.as_ref().and_then(|r| r.on_seconds),
            off_seconds: row.as_ref().and_then(|r| r.off_seconds),
            cycle_source: row.as_ref().and_then(|r| r.cycle_source.clone()),
            handover_attempted: handover,
            handover_status_text: status_text(handover, handover_result.as_deref()),
            handover_result,
            restore_attempted: restore,
            restore_status_text: status_text(restore, restore_result.as_deref()),
            restore_result,
        });
    }
    Ok(found)
}

/// The mean deviation of each substitute thermostat from the wall probe over the last days.
async fn comparisons(
    tx: &mut Tx<'_>,
    zone_id: i64,
    now: DateTime,
    actuators: &[Actuator],
) -> Result<Vec<Comparison>> {
    let since = now
        .checked_sub(SignedDuration::from_hours(COMPARISON_WINDOW_DAYS * 24))
        .map_err(|_| Error::Internal("a clock out of range"))?;
    let query = Query::<SensorFailureSourceComparison>::new()
        .eq("zone_id", zone_id)
        .ge("measured_at", since)
        .eq("usable", true)
        .eq("echo", false)
        .not_null("wall_probe_c")
        .not_null("raw_c")
        .not_null("device_id");
    let mut sums: BTreeMap<i64, (String, i64, Decimal)> = BTreeMap::new();
    for row in tx.select(query).await? {
        let (Some(device), Some(wall), Some(raw)) = (row.device_id, row.wall_probe_c, row.raw_c)
        else {
            continue;
        };
        let entry = sums
            .entry(device)
            .or_insert_with(|| (row.device_name.clone(), 0, Decimal::new(0, -2)));
        if row.device_name > entry.0 {
            entry.0 = row.device_name;
        }
        entry.1 += 1;
        entry.2 = entry.2 + (raw - wall);
    }
    let mut found = Vec::new();
    for (device_id, (name, count, sum)) in sums {
        let mean = sum
            .checked_div(Decimal::from(count))
            .ok_or(Error::Internal("a mean out of range"))?;
        let sign = if mean >= Decimal::ZERO { "+" } else { "" };
        found.push(Comparison {
            device_id,
            device_name: actuators
                .iter()
                .find(|actuator| actuator.device_id == device_id)
                .map_or(name, |actuator| actuator.device_name.clone()),
            sample_count: count,
            mean_deviation_k: mean,
            suggested_offset_text: format!("vorgeschlagener Ausgleichswert ≈ {sign}{mean} K"),
        });
    }
    found.sort_by(|a, b| a.device_name.cmp(&b.device_name));
    Ok(found)
}

/// The outdoor temperature as it stands now, and whether it can be trusted.
async fn outdoor(tx: &mut Tx<'_>, now: DateTime) -> Result<(Option<Decimal>, &'static str)> {
    let settings = setting(tx).await?;
    let mut latest = None;
    if let Some(device) = settings.outdoor_temperature_source_device_id {
        let capability = tx
            .first(Query::<DeviceCapability>::new().eq("code", "temperature"))
            .await?;
        if let Some(capability) = capability {
            let horizon = now
                .checked_add(SignedDuration::from_secs(FUTURE_TOLERANCE_SECONDS))
                .map_err(|_| Error::Internal("a clock out of range"))?;
            let query = Query::<Measurement>::new()
                .eq("device_id", device)
                .eq("capability_id", capability.id)
                .le("measured_at", horizon)
                .descending("measured_at")
                .descending("id")
                .limit(1);
            latest = tx.first(query).await?;
        }
    }
    let measured = latest
        .as_ref()
        .map(|row| instant(row.measured_at))
        .transpose()?;
    let status = sensor_state(
        measured,
        instant(now)?,
        settings.default_sensor_timeout_seconds,
    );
    Ok((latest.and_then(|row| row.value_numeric), status.as_str()))
}

/// Needs `zone.read` for the zone.
pub async fn view(tx: &mut Tx<'_>, principal: &Principal, zone_id: i64) -> Result<View> {
    let zone: Zone = zones::visible(tx, principal, zone_id).await?;
    let now = utcnow();
    let state = tx
        .first(Query::<ZoneSensorFailureState>::new().eq("zone_id", zone.id))
        .await?;
    let episode = match state.as_ref().and_then(|state| state.episode_id) {
        Some(id) => tx.get::<SensorFailureEpisode>(id).await?,
        None => None,
    };
    let source = match state
        .as_ref()
        .and_then(|state| state.active_source_device_id)
    {
        Some(id) => tx.get::<Device>(id).await?,
        None => None,
    };
    let stage = state
        .as_ref()
        .map_or_else(|| "normal".to_owned(), |state| state.stage.clone());
    let stage_label = match stage.as_str() {
        "normal" => "Normal",
        "ersatzquelle" => "Ersatzquelle",
        "notbetrieb" => "Notbetrieb",
        "rueckkehrpruefung" => "Rückkehrprüfung",
        other => other,
    }
    .to_owned();
    let actuators = actuators(tx, zone.id).await?;
    let comparisons = comparisons(tx, zone.id, now, &actuators).await?;
    let (outdoor_c, outdoor_status) = outdoor(tx, now).await?;
    let mut view = View {
        zone_id: zone.id,
        zone_name: zone.display_name,
        stage,
        stage_label,
        episode_id: episode.as_ref().map(|episode| episode.id),
        failure_started_at: state.as_ref().and_then(|state| state.failure_started_at),
        active_source_device_id: state
            .as_ref()
            .and_then(|state| state.active_source_device_id),
        active_source_device_name: source.map(|device| device.display_name),
        source_measured_at: state.as_ref().and_then(|state| state.source_measured_at),
        sensor_timeout_seconds: episode.as_ref().map(|e| e.sensor_timeout_seconds),
        recovery_started_at: state.as_ref().and_then(|state| state.recovery_started_at),
        recovery_sample_count: state
            .as_ref()
            .map_or(0, |state| state.recovery_sample_count),
        recovery_samples: episode.as_ref().map(|e| e.recovery_samples),
        emergency_setpoint_c: episode.as_ref().map(|e| e.emergency_setpoint_c),
        outdoor_c,
        outdoor_status,
        banner: None,
        actuators,
        comparisons,
    };
    view.banner = banner(&view);
    Ok(view)
}
