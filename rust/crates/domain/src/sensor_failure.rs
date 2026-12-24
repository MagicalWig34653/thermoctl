//! Emergency operation when a sensor fails (`domain/sensor_failure_policy.py`).

use thermoctl_auth::audit::{self, Entry};
use thermoctl_auth::authz;
use thermoctl_db::models::{
    Device, DeviceCapability, DeviceCapabilityLink, DeviceRole, SensorFailureCurvePoint,
    SensorFailureProfile, Setting, Zone, ZoneDevice,
};
use thermoctl_db::{Query, Tx};
use thermoctl_types::{Decimal, Rounding};

use crate::setup::setting;
use crate::{Actor, Error, Principal, Result, zones};

const MIGRATION_PROFILE: &str = "Notbetrieb Vorgabe";

/// The profile the zone's emergency operation uses: its own, the plant's, or the one the
/// migration created.
pub(crate) async fn effective_profile(
    tx: &mut Tx<'_>,
    settings: &Setting,
    zone: &Zone,
) -> Result<SensorFailureProfile> {
    let chosen = zone
        .sensor_failure_profile_id
        .or(settings.sensor_failure_default_profile_id);
    let profile = match chosen {
        Some(id) => tx.get::<SensorFailureProfile>(id).await?,
        None => {
            let query = Query::<SensorFailureProfile>::new()
                .eq("name", MIGRATION_PROFILE)
                .ascending("id");
            Some(tx.first(query).await?.ok_or_else(|| {
                Error::invalid(
                    "sensor_failure_default_profile_id",
                    "Das Vorgabeprofil „Notbetrieb Vorgabe“ fehlt; bitte ein Profil wählen.",
                )
            })?)
        }
    };
    profile
        .ok_or_else(|| Error::invalid("profile_id", "Das Notbetriebsprofil wurde nicht gefunden."))
}

/// A zone's phases of fixed cycling have to cover its minimum switching times, at least one
/// control cycle and, under PI, the PI minimum times.
/// `settings` are the plant's defaults as they would be after the write that is checked.
pub(crate) async fn validate_zone_timing(
    tx: &mut Tx<'_>,
    settings: &Setting,
    zone: &Zone,
) -> Result<()> {
    let profile = effective_profile(tx, settings, zone).await?;
    check_timing(settings, zone, &profile)
}

fn check_timing(settings: &Setting, zone: &Zone, profile: &SensorFailureProfile) -> Result<()> {
    let phases = [
        (
            "on",
            zone.min_on_seconds
                .unwrap_or(settings.default_min_on_seconds),
            zone.pi_min_on_seconds,
            profile.fixed_on_seconds,
        ),
        (
            "off",
            zone.min_off_seconds
                .unwrap_or(settings.default_min_off_seconds),
            zone.pi_min_off_seconds,
            profile.fixed_off_seconds,
        ),
    ];
    for (phase, minimum, pi_minimum, fixed) in phases {
        let mut required = minimum.max(settings.shadow_interval_seconds);
        if zone.pi_enabled {
            required = required.max(pi_minimum);
        }
        if fixed < required {
            return Err(Error::invalid(
                format!("fixed_{phase}_seconds"),
                format!(
                    "Zone '{}': Festtakt ({phase}) muss mindestens {required} Sekunden gemäß \
                     Mindestzeiten/Regelintervall dauern.",
                    zone.display_name
                ),
            ));
        }
    }
    Ok(())
}

/// Every zone with emergency operation against changed defaults of the plant.
pub(crate) async fn validate_active_zones(tx: &mut Tx<'_>, settings: &Setting) -> Result<()> {
    let zones = tx
        .select(Query::<Zone>::new().eq("sensor_failure_enabled", true))
        .await?;
    for zone in &zones {
        validate_zone_timing(tx, settings, zone).await?;
    }
    Ok(())
}

/// A point of the curve over the outdoor temperature.
#[derive(Debug, Clone, Copy)]
pub struct CurvePoint {
    pub outdoor_c: Decimal,
    pub on_seconds: i64,
    pub off_seconds: i64,
}

/// The plant's profile and emergency setpoint.
#[derive(Debug, Clone)]
pub struct PlantDefaults {
    pub profile_id: i64,
    pub profile_name: String,
    pub fixed_on_seconds: i64,
    pub fixed_off_seconds: i64,
    pub recovery_seconds: i64,
    pub recovery_samples: i64,
    pub warm_restart_hysteresis_k: Decimal,
    /// Coldest first.
    pub curve_points: Vec<CurvePoint>,
    pub emergency_setpoint_c: Decimal,
}

/// What is written to the plant's profile; `None` keeps its name.
#[derive(Debug, Clone)]
pub struct PlantInput {
    pub profile_name: Option<String>,
    pub fixed_on_seconds: i64,
    pub fixed_off_seconds: i64,
    pub recovery_seconds: i64,
    pub recovery_samples: i64,
    pub warm_restart_hysteresis_k: Decimal,
    pub curve_points: Vec<CurvePoint>,
    pub emergency_setpoint_c: Decimal,
}

/// A thermostat actuator of a zone with its correction of the backup temperature.
#[derive(Debug, Clone)]
pub struct BackupOffset {
    pub zone_device_id: i64,
    pub device_name: String,
    pub offset_k: Decimal,
}

/// A zone's own settings and what follows from them.
#[derive(Debug, Clone)]
pub struct ZonePolicy {
    pub enabled: bool,
    pub profile_id: Option<i64>,
    pub effective_profile_id: i64,
    pub profile_source: &'static str,
    pub emergency_setpoint_c: Option<Decimal>,
    pub effective_emergency_setpoint_c: Decimal,
    pub setpoint_source: &'static str,
    pub backup_offsets: Vec<BackupOffset>,
}

#[derive(Debug, Clone)]
pub struct ZoneInput {
    pub enabled: bool,
    pub profile_id: Option<i64>,
    pub emergency_setpoint_c: Option<Decimal>,
    /// Assignment and value, in the order given; `None` leaves all as they are.
    pub backup_offsets: Option<Vec<(i64, Option<Decimal>)>>,
}

async fn default_profile(tx: &mut Tx<'_>, settings: &Setting) -> Result<SensorFailureProfile> {
    // A zone that names no profile of its own.
    let plant = Zone::new(String::new(), String::new(), 0);
    // Python does not catch this refusal outside a write.
    effective_profile(tx, settings, &plant).await
}

async fn curve(tx: &mut Tx<'_>, profile_id: i64) -> Result<Vec<SensorFailureCurvePoint>> {
    let query = Query::<SensorFailureCurvePoint>::new()
        .eq("profile_id", profile_id)
        .ascending("outdoor_c");
    Ok(tx.select(query).await?)
}

fn plant_view(
    profile: SensorFailureProfile,
    curve_points: Vec<CurvePoint>,
    emergency_setpoint_c: Decimal,
) -> PlantDefaults {
    PlantDefaults {
        profile_id: profile.id,
        profile_name: profile.name,
        fixed_on_seconds: profile.fixed_on_seconds,
        fixed_off_seconds: profile.fixed_off_seconds,
        recovery_seconds: profile.recovery_seconds,
        recovery_samples: profile.recovery_samples,
        warm_restart_hysteresis_k: profile.warm_restart_hysteresis_k,
        curve_points,
        emergency_setpoint_c,
    }
}

/// A missing profile is a fault of the configuration when only reading.
fn as_fault(error: Error) -> Error {
    match error {
        Error::Invalid { .. } => Error::Internal("there is no profile for emergency operation"),
        other => other,
    }
}

pub async fn plant_defaults(tx: &mut Tx<'_>, principal: &Principal) -> Result<PlantDefaults> {
    authz::require(principal, "zone.read", None)?;
    read_plant(tx).await
}

async fn read_plant(tx: &mut Tx<'_>) -> Result<PlantDefaults> {
    let settings = setting(tx).await?;
    let profile = default_profile(tx, &settings).await.map_err(as_fault)?;
    let points = curve(tx, profile.id)
        .await?
        .into_iter()
        .map(|row| CurvePoint {
            outdoor_c: row.outdoor_c,
            on_seconds: row.on_seconds,
            off_seconds: row.off_seconds,
        })
        .collect();
    Ok(plant_view(
        profile,
        points,
        settings.sensor_failure_default_emergency_setpoint_c,
    ))
}

fn integer(field: &str, value: i64, minimum: i64, maximum: i64) -> Result<()> {
    if (minimum..=maximum).contains(&value) {
        return Ok(());
    }
    Err(Error::invalid(
        field,
        format!("{field}: ganze Zahl zwischen {minimum} und {maximum} erforderlich."),
    ))
}

/// Refused rather than rounded by the database.
fn decimal(
    field: &str,
    value: Decimal,
    minimum: Decimal,
    maximum: Decimal,
    step: Decimal,
) -> Result<()> {
    if value < minimum || value > maximum {
        return Err(Error::invalid(
            field,
            format!("{field}: Wert zwischen {minimum} und {maximum} erforderlich."),
        ));
    }
    // The remainder, not the quotient: a quotient is rounded to 28 digits.
    let whole = value
        .checked_div(step)
        .and_then(|steps| steps.quantize(0, Rounding::Down));
    if whole.map(|steps| value - steps * step) != Some(Decimal::ZERO) {
        return Err(Error::invalid(
            field,
            format!("{field}: Schritte von {step} erforderlich."),
        ));
    }
    Ok(())
}

fn emergency_setpoint(value: Decimal) -> Result<()> {
    decimal(
        "emergency_setpoint_c",
        value,
        Decimal::from(5),
        Decimal::from(30),
        Decimal::new(5, -1),
    )
}

const LARGEST: i64 = i32::MAX as i64;

fn check_curve(points: &[CurvePoint]) -> Result<()> {
    let refuse = |notice: &str| Err(Error::invalid("curve_points", notice));
    for (index, point) in points.iter().enumerate() {
        let prefix = format!("curve_points[{index}]");
        decimal(
            &format!("{prefix}.outdoor_c"),
            point.outdoor_c,
            Decimal::new(-99999, -2),
            Decimal::new(99999, -2),
            Decimal::new(1, -2),
        )?;
        let shortest = if point.on_seconds == 0 { 0 } else { 60 };
        integer(
            &format!("{prefix}.on_seconds"),
            point.on_seconds,
            shortest,
            7200,
        )?;
        integer(
            &format!("{prefix}.off_seconds"),
            point.off_seconds,
            60,
            7200,
        )?;
    }
    if points.is_empty() {
        return Ok(());
    }
    if points.len() < 2 {
        return refuse("Kennlinie: mindestens zwei Kurvenpunkte erforderlich.");
    }
    let mut sorted = points.to_vec();
    sorted.sort_by_key(|point| point.outdoor_c);
    if sorted.windows(2).any(|pair| match pair {
        [cold, warm] => cold.outdoor_c == warm.outdoor_c,
        _ => false,
    }) {
        return refuse("Kennlinie: doppelte Außentemperaturen sind unzulässig.");
    }
    let off_points = sorted.iter().filter(|point| point.on_seconds == 0).count();
    if off_points != 1 || sorted.last().is_some_and(|point| point.on_seconds != 0) {
        return refuse("Kennlinie: genau ein oberer Aus-Punkt erforderlich.");
    }
    for pair in sorted.windows(2) {
        // Cross multiplication: no rounding of the duty cycle.
        if let [cold, warm] = pair
            && warm.on_seconds * cold.off_seconds > cold.on_seconds * warm.off_seconds
        {
            return refuse(
                "Kennlinie: Tastgrad darf mit steigender Außentemperatur nicht steigen.",
            );
        }
    }
    Ok(())
}

fn check_profile(profile: &SensorFailureProfile, points: &[CurvePoint]) -> Result<()> {
    if crate::modes::strip(&profile.name).is_empty() || profile.name.chars().count() > 128 {
        return Err(Error::invalid(
            "name",
            "Profilname: 1 bis 128 Zeichen erforderlich.",
        ));
    }
    integer("fixed_on_seconds", profile.fixed_on_seconds, 60, 7200)?;
    integer("fixed_off_seconds", profile.fixed_off_seconds, 60, 7200)?;
    integer("recovery_seconds", profile.recovery_seconds, 0, LARGEST)?;
    integer("recovery_samples", profile.recovery_samples, 1, LARGEST)?;
    decimal(
        "warm_restart_hysteresis_k",
        profile.warm_restart_hysteresis_k,
        Decimal::ZERO,
        Decimal::new(9999, -2),
        Decimal::new(1, -4),
    )?;
    check_curve(points)
}

async fn record(
    tx: &mut Tx<'_>,
    actor: Actor<'_>,
    object_type: &str,
    object_id: i64,
    summary: String,
) -> Result<()> {
    audit::record(
        tx,
        Entry {
            source: actor.source,
            action: "update",
            object_type,
            object_id: Some(object_id.to_string()),
            summary,
            user_id: Some(actor.principal.user_id),
            token_id: actor.principal.token_id,
            detail: None,
        },
    )
    .await?;
    Ok(())
}

/// Writes the plant's profile and emergency setpoint as one unit. Needs `setting.manage`.
pub async fn save_plant_defaults(
    tx: &mut Tx<'_>,
    actor: Actor<'_>,
    input: &PlantInput,
) -> Result<PlantDefaults> {
    authz::require(actor.principal, "setting.manage", None)?;
    let settings = setting(tx).await?;
    let before = default_profile(tx, &settings).await.map_err(as_fault)?;
    emergency_setpoint(input.emergency_setpoint_c)?;
    let mut profile = before.clone();
    if let Some(name) = input.profile_name.as_ref().filter(|name| !name.is_empty()) {
        profile.name.clone_from(name);
    }
    profile.fixed_on_seconds = input.fixed_on_seconds;
    profile.fixed_off_seconds = input.fixed_off_seconds;
    profile.recovery_seconds = input.recovery_seconds;
    profile.recovery_samples = input.recovery_samples;
    profile.warm_restart_hysteresis_k = input.warm_restart_hysteresis_k;
    check_profile(&profile, &input.curve_points)?;

    // The zones against the new phases: a zone with its own profile is checked against it,
    // unless that is the profile being changed.
    let zones = tx
        .select(Query::<Zone>::new().eq("sensor_failure_enabled", true))
        .await?;
    for zone in &zones {
        let mut effective = effective_profile(tx, &settings, zone).await?;
        if effective.id == profile.id {
            effective = profile.clone();
        }
        check_timing(&settings, zone, &effective)?;
    }

    profile.version = profile.version.saturating_add(1);
    tx.update(&before, &profile).await?;
    tx.delete_where(Query::<SensorFailureCurvePoint>::new().eq("profile_id", profile.id))
        .await?;
    for point in &input.curve_points {
        let row = SensorFailureCurvePoint::new(
            profile.id,
            point.outdoor_c,
            point.on_seconds,
            point.off_seconds,
        );
        tx.insert(&row).await?;
    }
    let summary = format!("Notbetriebsprofil „{}“ geändert", profile.name);
    record(tx, actor, "sensor_failure_profile", profile.id, summary).await?;

    // Second half, as `save_defaults`: every zone without a profile now inherits this one.
    for zone in &zones {
        let effective = if zone.sensor_failure_profile_id.is_none() {
            profile.clone()
        } else {
            effective_profile(tx, &settings, zone).await?
        };
        check_timing(&settings, zone, &effective)?;
    }
    let mut row = settings.clone();
    row.sensor_failure_default_profile_id = Some(profile.id);
    row.sensor_failure_default_emergency_setpoint_c = input.emergency_setpoint_c;
    tx.update(&settings, &row).await?;
    record(
        tx,
        actor,
        "setting",
        1,
        "Anlagenweite Notbetriebsvorgaben geändert".to_owned(),
    )
    .await?;

    read_plant(tx).await
}

async fn capability_codes(tx: &mut Tx<'_>, device_id: i64) -> Result<Vec<String>> {
    let links = tx
        .select(Query::<DeviceCapabilityLink>::new().eq("device_id", device_id))
        .await?;
    let mut codes = Vec::with_capacity(links.len());
    for link in links {
        if let Some(capability) = tx.get::<DeviceCapability>(link.capability_id).await? {
            codes.push(capability.code);
        }
    }
    Ok(codes)
}

/// Whether the assignment is a thermostat that is not a switch as well.
async fn takes_offset(tx: &mut Tx<'_>, assignment: &ZoneDevice) -> Result<bool> {
    let held = capability_codes(tx, assignment.device_id).await?;
    Ok(held.iter().any(|code| code == "thermostat") && !held.iter().any(|code| code == "switch"))
}

async fn actuator_role(tx: &mut Tx<'_>) -> Result<Option<i64>> {
    let query = Query::<DeviceRole>::new().eq("code", "actuator");
    Ok(tx.first(query).await?.map(|role| role.id))
}

async fn backup_offsets(tx: &mut Tx<'_>, zone_id: i64) -> Result<Vec<BackupOffset>> {
    let Some(role) = actuator_role(tx).await? else {
        return Ok(Vec::new());
    };
    let query = Query::<ZoneDevice>::new()
        .eq("zone_id", zone_id)
        .eq("device_role_id", role)
        .ascending("sort_order")
        .ascending("id");
    let mut found = Vec::new();
    for assignment in tx.select(query).await? {
        if !takes_offset(tx, &assignment).await? {
            continue;
        }
        let device = tx
            .get::<Device>(assignment.device_id)
            .await?
            .ok_or(Error::Internal("an assignment without a device"))?;
        found.push(BackupOffset {
            zone_device_id: assignment.id,
            device_name: device.display_name,
            offset_k: assignment
                .temperature_backup_offset_k
                .unwrap_or(Decimal::ZERO),
        });
    }
    Ok(found)
}

async fn policy_of(tx: &mut Tx<'_>, zone: &Zone) -> Result<ZonePolicy> {
    let settings = setting(tx).await?;
    let profile = effective_profile(tx, &settings, zone)
        .await
        .map_err(as_fault)?;
    let profile_source = if zone.sensor_failure_profile_id.is_some() {
        "Zone"
    } else if settings.sensor_failure_default_profile_id.is_some() {
        "Anlage"
    } else {
        "Vorgabe"
    };
    let own = zone.sensor_failure_emergency_setpoint_c;
    Ok(ZonePolicy {
        enabled: zone.sensor_failure_enabled,
        profile_id: zone.sensor_failure_profile_id,
        effective_profile_id: profile.id,
        profile_source,
        emergency_setpoint_c: own,
        effective_emergency_setpoint_c: own
            .unwrap_or(settings.sensor_failure_default_emergency_setpoint_c),
        setpoint_source: if own.is_some() { "Zone" } else { "Anlage" },
        backup_offsets: backup_offsets(tx, zone.id).await?,
    })
}

pub async fn zone_policy(
    tx: &mut Tx<'_>,
    principal: &Principal,
    zone_id: i64,
) -> Result<ZonePolicy> {
    let zone = zones::visible(tx, principal, zone_id).await?;
    authz::require(principal, "zone.read", None)?;
    policy_of(tx, &zone).await
}

/// Needs `zone.manage`, and `device.manage` for backup offsets.
pub async fn save_zone_policy(
    tx: &mut Tx<'_>,
    actor: Actor<'_>,
    zone_id: i64,
    input: &ZoneInput,
) -> Result<ZonePolicy> {
    let before = zones::visible(tx, actor.principal, zone_id).await?;
    authz::require(actor.principal, "zone.manage", Some(zone_id))?;
    let offsets = input.backup_offsets.as_deref().unwrap_or_default();
    if !offsets.is_empty() {
        authz::require(actor.principal, "device.manage", Some(zone_id))?;
        let candidates = backup_offsets(tx, zone_id).await?;
        let mut unknown: Vec<i64> = offsets
            .iter()
            .map(|(id, _)| *id)
            .filter(|id| !candidates.iter().any(|c| c.zone_device_id == *id))
            .collect();
        unknown.sort_unstable();
        if !unknown.is_empty() {
            let listed: Vec<String> = unknown.iter().map(i64::to_string).collect();
            return Err(Error::NotFound(format!(
                "Zuordnung(en) [{}] gehören nicht zu dieser Zone oder sind kein \
                 Thermostat-Aktor.",
                listed.join(", ")
            )));
        }
    }

    let mut zone = before.clone();
    let unchanged = before.sensor_failure_enabled == input.enabled
        && before.sensor_failure_profile_id == input.profile_id
        && before.sensor_failure_emergency_setpoint_c == input.emergency_setpoint_c;
    zone.sensor_failure_enabled = input.enabled;
    zone.sensor_failure_profile_id = input.profile_id;
    zone.sensor_failure_emergency_setpoint_c = input.emergency_setpoint_c;
    if !unchanged {
        if let Some(value) = input.emergency_setpoint_c {
            emergency_setpoint(value)?;
        }
        let settings = setting(tx).await?;
        let profile = effective_profile(tx, &settings, &zone).await?;
        let points: Vec<CurvePoint> = curve(tx, profile.id)
            .await?
            .into_iter()
            .map(|row| CurvePoint {
                outdoor_c: row.outdoor_c,
                on_seconds: row.on_seconds,
                off_seconds: row.off_seconds,
            })
            .collect();
        check_profile(&profile, &points)?;
        if input.enabled {
            check_timing(&settings, &zone, &profile)?;
        }
        tx.update(&before, &zone).await?;
        let summary = format!(
            "Notbetriebsparameter für Zone '{}' geändert",
            zone.display_name
        );
        record(tx, actor, "zone_settings", zone.id, summary).await?;
    }

    for &(id, value) in offsets {
        let assignment = tx.get::<ZoneDevice>(id).await?.ok_or_else(|| {
            Error::invalid(
                "zone_device_id",
                "Die Geräte-Zuordnung wurde nicht gefunden.",
            )
        })?;
        if let Some(value) = value {
            decimal(
                "temperature_backup_offset_k",
                value,
                Decimal::new(-9999, -2),
                Decimal::new(9999, -2),
                Decimal::new(1, -2),
            )?;
        }
        let mut changed = assignment.clone();
        changed.temperature_backup_offset_k = value;
        tx.update(&assignment, &changed).await?;
        record(
            tx,
            actor,
            "zone_device",
            id,
            "Temperaturausgleich einer Thermostat-Zuordnung geändert".to_owned(),
        )
        .await?;
    }

    // The zone answers with what was written, the rest as stored.
    policy_of(tx, if unchanged { &before } else { &zone }).await
}

/// As the MCP server reads it: `zone.read` for this zone is enough, where [`zone_policy`] asks
/// for the whole plant like the REST route.
pub async fn visible_zone_policy(
    tx: &mut Tx<'_>,
    principal: &Principal,
    zone_id: i64,
) -> Result<ZonePolicy> {
    let zone = zones::visible(tx, principal, zone_id).await?;
    authz::require(principal, "zone.read", Some(zone_id))?;
    policy_of(tx, &zone).await
}
