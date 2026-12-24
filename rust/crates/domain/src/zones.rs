//! Zones and their input sensors (`domain/zones.py`, `domain/device_assignment.py`, and the
//! sensor handling of `api/routes.py`).

use thermoctl_auth::audit::{self, Entry};
use thermoctl_auth::authz;
use thermoctl_db::models::{
    Device, DeviceCapability, DeviceCapabilityLink, SensorStatus, Zone, ZoneState,
    ZoneTemperatureSource,
};
use thermoctl_db::{Query, Tx};
use thermoctl_types::Decimal;

use crate::{Actor, Error, Principal, Result};

const NOT_FOUND: &str = "Zone nicht gefunden";
const NAME_TAKEN: &str = "Dieser Name ist bereits vergeben.";
const SENSORS: &str = "temperature_source_device_ids";

/// What a zone is created or changed with.
#[derive(Debug, Clone)]
pub struct ZoneInput {
    pub name: String,
    pub display_name: String,
    pub operating_mode_id: i64,
    pub sort_order: i64,
    pub solar_gain_factor: Decimal,
    /// `None` leaves the input sensors as they are.
    pub sensors: Option<Vec<i64>>,
    /// `None` leaves the switch as it is.
    pub fault_notifications_enabled: Option<bool>,
}

pub async fn list(tx: &mut Tx<'_>, principal: &Principal) -> Result<Vec<Zone>> {
    Ok(authz::visible_zones(tx, principal, "zone.read").await?)
}

/// The zone if the caller may see it.
pub async fn visible(tx: &mut Tx<'_>, principal: &Principal, zone_id: i64) -> Result<Zone> {
    authz::visible_zone(tx, principal, zone_id, "zone.read")
        .await?
        .ok_or_else(|| Error::NotFound(NOT_FOUND.to_owned()))
}

/// The derived state of a visible zone with the code of its sensor state; `None` before the
/// first cycle.
pub async fn state(
    tx: &mut Tx<'_>,
    principal: &Principal,
    zone_id: i64,
) -> Result<(Zone, Option<(ZoneState, Option<String>)>)> {
    let zone = visible(tx, principal, zone_id).await?;
    let Some(row) = tx
        .first(Query::<ZoneState>::new().eq("zone_id", zone_id))
        .await?
    else {
        return Ok((zone, None));
    };
    let sensor = tx.get::<SensorStatus>(row.sensor_status_id).await?;
    Ok((zone, Some((row, sensor.map(|sensor| sensor.code)))))
}

async fn capabilities(tx: &mut Tx<'_>, device_id: i64) -> Result<Vec<String>> {
    let links = tx
        .select(Query::<DeviceCapabilityLink>::new().eq("device_id", device_id))
        .await?;
    let ids: Vec<i64> = links.iter().map(|link| link.capability_id).collect();
    if ids.is_empty() {
        return Ok(Vec::new());
    }
    let rows = tx
        .select(Query::<DeviceCapability>::new().one_of("id", ids))
        .await?;
    Ok(rows.into_iter().map(|row| row.code).collect())
}

/// A zone's input sensor has to measure a temperature and must not be a thermostat: thermoctl
/// writes the room temperature to a thermostat itself, which would come back as the reading.
async fn check_sensor(tx: &mut Tx<'_>, device: &Device) -> Result<()> {
    let held = capabilities(tx, device.id).await?;
    // A device that names no capability at all is let through: only what is known to be
    // wrong is refused.
    if !held.is_empty() && !held.iter().any(|code| code == "temperature") {
        let label = tx
            .first(Query::<DeviceCapability>::new().eq("code", "temperature"))
            .await?
            .map_or_else(|| "temperature".to_owned(), |row| row.label);
        return Err(Error::invalid(
            SENSORS,
            format!(
                "'{}' misst keine Temperatur — für diese Stelle wird '{label}' gebraucht.",
                device.display_name
            ),
        ));
    }
    if held.iter().any(|code| code == "thermostat") {
        return Err(Error::invalid(
            SENSORS,
            format!(
                "'{}' ist ein Thermostat -- dessen Raumtemperatur ist keine Messquelle \
                 (Echo-Rückkopplung: thermoctl schreibt sie ja selbst ans Ventil). Als \
                 Messquelle dient nur ein reiner Fühler.",
                device.display_name
            ),
        ));
    }
    Ok(())
}

/// The requested input sensors, checked before anything is written.
async fn checked_sensors(tx: &mut Tx<'_>, ids: Option<&[i64]>) -> Result<Option<Vec<Device>>> {
    let Some(ids) = ids else {
        return Ok(None);
    };
    let mut seen = ids.to_vec();
    seen.sort_unstable();
    seen.dedup();
    if seen.len() != ids.len() {
        return Err(Error::invalid(
            SENSORS,
            "Ein Gerät steht doppelt in der Liste.",
        ));
    }
    let mut devices = Vec::new();
    for &id in ids {
        let device = tx
            .get::<Device>(id)
            .await?
            .ok_or_else(|| Error::invalid(SENSORS, format!("Gerät {id} ist nicht bekannt.")))?;
        check_sensor(tx, &device).await?;
        devices.push(device);
    }
    Ok(Some(devices))
}

async fn sources(tx: &mut Tx<'_>, zone_id: i64) -> Result<Vec<ZoneTemperatureSource>> {
    let query = Query::<ZoneTemperatureSource>::new()
        .eq("zone_id", zone_id)
        .ascending("sort_order")
        .ascending("id");
    Ok(tx.select(query).await?)
}

/// Makes the zone's input sensors exactly `devices`; unchanged ones stay untouched.
async fn replace_sensors(
    tx: &mut Tx<'_>,
    zone: &Zone,
    actor: Actor<'_>,
    devices: Option<Vec<Device>>,
) -> Result<()> {
    let Some(devices) = devices else {
        return Ok(());
    };
    let current = sources(tx, zone.id).await?;
    for entry in &current {
        if devices.iter().any(|device| device.id == entry.device_id) {
            continue;
        }
        let gone = tx
            .get::<Device>(entry.device_id)
            .await?
            .ok_or(Error::Internal("a sensor without a device"))?;
        tx.delete(entry).await?;
        sensor_audit(
            tx,
            zone,
            actor,
            "unassign",
            format!(
                "Messquelle '{}' von '{}' gelöst",
                gone.display_name, zone.display_name
            ),
        )
        .await?;
    }
    for device in devices {
        if current.iter().any(|entry| entry.device_id == device.id) {
            continue;
        }
        let last = sources(tx, zone.id)
            .await?
            .iter()
            .map(|entry| entry.sort_order)
            .max();
        let mut entry = ZoneTemperatureSource::new(zone.id, device.id);
        entry.sort_order = last.map_or(0, |last| last.saturating_add(1));
        tx.insert(&entry).await?;
        sensor_audit(
            tx,
            zone,
            actor,
            "assign",
            format!(
                "Messquelle '{}' zu '{}' hinzugefügt",
                device.display_name, zone.display_name
            ),
        )
        .await?;
    }
    Ok(())
}

/// Python records these with the user alone, without the token.
async fn sensor_audit(
    tx: &mut Tx<'_>,
    zone: &Zone,
    actor: Actor<'_>,
    action: &str,
    summary: String,
) -> Result<()> {
    audit::record(
        tx,
        Entry {
            source: "web",
            action,
            object_type: "zone_temperature_source",
            object_id: Some(zone.id.to_string()),
            summary,
            user_id: Some(actor.principal.user_id),
            ..Entry::default()
        },
    )
    .await?;
    Ok(())
}

async fn zone_audit(
    tx: &mut Tx<'_>,
    actor: Actor<'_>,
    action: &str,
    zone_id: i64,
    summary: String,
) -> Result<()> {
    audit::record(
        tx,
        Entry {
            // `zones.create_zone` and its siblings default to `web`; REST passes nothing.
            source: "web",
            action,
            object_type: "zone",
            object_id: Some(zone_id.to_string()),
            summary,
            user_id: Some(actor.principal.user_id),
            token_id: actor.principal.token_id,
            detail: None,
        },
    )
    .await?;
    Ok(())
}

async fn name_taken(tx: &mut Tx<'_>, name: &str, except: Option<i64>) -> Result<bool> {
    let mut query = Query::<Zone>::new().eq("name", name);
    if let Some(id) = except {
        query = query.ne("id", id);
    }
    Ok(tx.first(query).await?.is_some())
}

async fn fault_notifications(
    tx: &mut Tx<'_>,
    zone: &mut Zone,
    actor: Actor<'_>,
    enabled: Option<bool>,
) -> Result<()> {
    let Some(enabled) = enabled else {
        return Ok(());
    };
    if zone.fault_notifications_enabled == enabled {
        return Ok(());
    }
    let before = zone.clone();
    zone.fault_notifications_enabled = enabled;
    tx.update(&before, zone).await?;
    let state = if enabled { "an" } else { "aus" };
    audit::record(
        tx,
        Entry {
            source: actor.source,
            action: "update",
            object_type: "zone_settings",
            object_id: Some(zone.id.to_string()),
            summary: format!(
                "Ausfallbenachrichtigungen für Zone '{}' auf „{state}“ gestellt",
                zone.display_name
            ),
            user_id: Some(actor.principal.user_id),
            token_id: actor.principal.token_id,
            detail: None,
        },
    )
    .await?;
    Ok(())
}

/// Needs `zone.manage` for the whole plant.
pub async fn create(tx: &mut Tx<'_>, actor: Actor<'_>, input: ZoneInput) -> Result<Zone> {
    authz::require(actor.principal, "zone.manage", None)?;
    let sensors = checked_sensors(tx, input.sensors.as_deref()).await?;
    if name_taken(tx, &input.name, None).await? {
        return Err(Error::invalid("name", NAME_TAKEN));
    }
    let mut zone = Zone::new(input.name, input.display_name, input.operating_mode_id);
    zone.sort_order = input.sort_order;
    zone.solar_gain_factor = input.solar_gain_factor;
    zone.id = tx
        .insert(&zone)
        .await
        .map_err(|error| Error::on_integrity(error, "name", NAME_TAKEN))?;
    let summary = format!("Zone {} angelegt", zone.name);
    zone_audit(tx, actor, "create", zone.id, summary).await?;
    replace_sensors(tx, &zone, actor, sensors).await?;
    fault_notifications(tx, &mut zone, actor, input.fault_notifications_enabled).await?;
    Ok(zone)
}

pub async fn update(
    tx: &mut Tx<'_>,
    actor: Actor<'_>,
    zone_id: i64,
    input: ZoneInput,
) -> Result<Zone> {
    let before = visible(tx, actor.principal, zone_id).await?;
    authz::require(actor.principal, "zone.manage", Some(zone_id))?;
    let sensors = checked_sensors(tx, input.sensors.as_deref()).await?;
    if name_taken(tx, &input.name, Some(zone_id)).await? {
        return Err(Error::invalid("name", NAME_TAKEN));
    }
    let mut zone = before.clone();
    zone.name = input.name;
    zone.display_name = input.display_name;
    zone.operating_mode_id = input.operating_mode_id;
    zone.sort_order = input.sort_order;
    zone.solar_gain_factor = input.solar_gain_factor;
    tx.update(&before, &zone)
        .await
        .map_err(|error| Error::on_integrity(error, "name", NAME_TAKEN))?;
    let summary = format!("Zone {} geändert", zone.name);
    zone_audit(tx, actor, "update", zone.id, summary).await?;
    replace_sensors(tx, &zone, actor, sensors).await?;
    fault_notifications(tx, &mut zone, actor, input.fault_notifications_enabled).await?;
    Ok(zone)
}

pub async fn delete(tx: &mut Tx<'_>, actor: Actor<'_>, zone_id: i64) -> Result<()> {
    let zone = visible(tx, actor.principal, zone_id).await?;
    authz::require(actor.principal, "zone.manage", Some(zone_id))?;
    tx.delete(&zone).await?;
    let summary = format!("Zone {} gelöscht", zone.name);
    zone_audit(tx, actor, "delete", zone.id, summary).await
}
