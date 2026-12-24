//! The control parameters of a zone (`domain/zone_settings.py`).

use thermoctl_auth::audit::{self, Entry};
use thermoctl_auth::authz;
use thermoctl_control::pi::{ActuatorProfile, pi_eligible};
use thermoctl_db::models::{DeviceCapability, DeviceCapabilityLink, DeviceRole, Zone, ZoneDevice};
use thermoctl_db::{Query, Tx};
use thermoctl_devices::parameters::{Description, Group, PARAMETERS, by_name, check_value};
use thermoctl_types::{Decimal, Rounding};

use crate::sensor_failure::validate_zone_timing;
use crate::setup::setting;
use crate::{Actor, Error, Principal, Result, zones};

/// The field name of everything the combined write refuses.
const ALL: &str = "control_parameters";

/// The parameters of a zone. In what is stored or requested, `None` inherits the plant's
/// default; in the effective values the inherited ones are filled in.
#[derive(Debug, Clone)]
pub struct Parameters {
    pub hysteresis_k: Option<Decimal>,
    pub min_on_seconds: Option<i64>,
    pub min_off_seconds: Option<i64>,
    pub sensor_timeout_seconds: Option<i64>,
    pub temperature_offset_k: Option<Decimal>,
    pub window_resume_delay_seconds: Option<i64>,
    pub solar_setback_max_k: Option<Decimal>,
    pub valve_protection_enabled: bool,
    pub valve_protection_interval_days: i64,
    pub valve_protection_duration_minutes: i64,
    pub pi_enabled: bool,
    pub pi_gain_per_k: Decimal,
    pub pi_integral_time_minutes: i64,
    pub pi_min_on_seconds: i64,
    pub pi_min_off_seconds: i64,
    pub pi_surplus_decay_factor: Decimal,
    pub pi_integral_separation_k: Decimal,
    pub pi_feedforward_enabled: bool,
    pub pi_feedforward_gain: Decimal,
    pub pi_feedforward_smoothing_hours: i64,
    pub pi_pulse_guard_enabled: bool,
}

impl Parameters {
    fn stored(zone: &Zone) -> Self {
        Self {
            hysteresis_k: zone.hysteresis_k,
            min_on_seconds: zone.min_on_seconds,
            min_off_seconds: zone.min_off_seconds,
            sensor_timeout_seconds: zone.sensor_timeout_seconds,
            temperature_offset_k: zone.temperature_offset_k,
            window_resume_delay_seconds: zone.window_resume_delay_seconds,
            solar_setback_max_k: zone.solar_setback_max_k,
            valve_protection_enabled: zone.valve_protection_enabled,
            valve_protection_interval_days: zone.valve_protection_interval_days,
            valve_protection_duration_minutes: zone.valve_protection_duration_minutes,
            pi_enabled: zone.pi_enabled,
            pi_gain_per_k: zone.pi_gain_per_k,
            pi_integral_time_minutes: zone.pi_integral_time_minutes,
            pi_min_on_seconds: zone.pi_min_on_seconds,
            pi_min_off_seconds: zone.pi_min_off_seconds,
            pi_surplus_decay_factor: zone.pi_surplus_decay_factor,
            pi_integral_separation_k: zone.pi_integral_separation_k,
            pi_feedforward_enabled: zone.pi_feedforward_enabled,
            pi_feedforward_gain: zone.pi_feedforward_gain,
            pi_feedforward_smoothing_hours: zone.pi_feedforward_smoothing_hours,
            pi_pulse_guard_enabled: zone.pi_pulse_guard_enabled,
        }
    }

    fn apply(&self, zone: &mut Zone) {
        zone.hysteresis_k = self.hysteresis_k;
        zone.min_on_seconds = self.min_on_seconds;
        zone.min_off_seconds = self.min_off_seconds;
        zone.sensor_timeout_seconds = self.sensor_timeout_seconds;
        zone.temperature_offset_k = self.temperature_offset_k;
        zone.window_resume_delay_seconds = self.window_resume_delay_seconds;
        zone.solar_setback_max_k = self.solar_setback_max_k;
        zone.valve_protection_enabled = self.valve_protection_enabled;
        zone.valve_protection_interval_days = self.valve_protection_interval_days;
        zone.valve_protection_duration_minutes = self.valve_protection_duration_minutes;
        zone.pi_enabled = self.pi_enabled;
        zone.pi_gain_per_k = self.pi_gain_per_k;
        zone.pi_integral_time_minutes = self.pi_integral_time_minutes;
        zone.pi_min_on_seconds = self.pi_min_on_seconds;
        zone.pi_min_off_seconds = self.pi_min_off_seconds;
        zone.pi_surplus_decay_factor = self.pi_surplus_decay_factor;
        zone.pi_integral_separation_k = self.pi_integral_separation_k;
        zone.pi_feedforward_enabled = self.pi_feedforward_enabled;
        zone.pi_feedforward_gain = self.pi_feedforward_gain;
        zone.pi_feedforward_smoothing_hours = self.pi_feedforward_smoothing_hours;
        zone.pi_pulse_guard_enabled = self.pi_pulse_guard_enabled;
    }

    /// The value of a parameter that may inherit.
    fn inherited(&self, name: &str) -> Option<Decimal> {
        match name {
            "hysteresis_k" => self.hysteresis_k,
            "min_on_seconds" => self.min_on_seconds.map(Decimal::from),
            "min_off_seconds" => self.min_off_seconds.map(Decimal::from),
            "sensor_timeout_seconds" => self.sensor_timeout_seconds.map(Decimal::from),
            "temperature_offset_k" => self.temperature_offset_k,
            "window_resume_delay_seconds" => self.window_resume_delay_seconds.map(Decimal::from),
            "solar_setback_max_k" => self.solar_setback_max_k,
            _ => None,
        }
    }

    /// The value of a PI parameter.
    fn pi(&self, name: &str) -> Option<Decimal> {
        match name {
            "pi_gain_per_k" => Some(self.pi_gain_per_k),
            "pi_integral_time_minutes" => Some(self.pi_integral_time_minutes.into()),
            "pi_min_on_seconds" => Some(self.pi_min_on_seconds.into()),
            "pi_min_off_seconds" => Some(self.pi_min_off_seconds.into()),
            "pi_surplus_decay_factor" => Some(self.pi_surplus_decay_factor),
            "pi_integral_separation_k" => Some(self.pi_integral_separation_k),
            "pi_feedforward_gain" => Some(self.pi_feedforward_gain),
            "pi_feedforward_smoothing_hours" => Some(self.pi_feedforward_smoothing_hours.into()),
            _ => None,
        }
    }

    /// Sets one parameter; `whole` is `value` cut to an integer.
    fn set(&mut self, name: &str, value: Decimal, whole: i64) -> Result<()> {
        match name {
            "hysteresis_k" => self.hysteresis_k = Some(value),
            "min_on_seconds" => self.min_on_seconds = Some(whole),
            "min_off_seconds" => self.min_off_seconds = Some(whole),
            "sensor_timeout_seconds" => self.sensor_timeout_seconds = Some(whole),
            "temperature_offset_k" => self.temperature_offset_k = Some(value),
            "window_resume_delay_seconds" => self.window_resume_delay_seconds = Some(whole),
            "solar_setback_max_k" => self.solar_setback_max_k = Some(value),
            "valve_protection_enabled" => self.valve_protection_enabled = whole != 0,
            "valve_protection_interval_days" => self.valve_protection_interval_days = whole,
            "valve_protection_duration_minutes" => self.valve_protection_duration_minutes = whole,
            "pi_enabled" => self.pi_enabled = whole != 0,
            "pi_gain_per_k" => self.pi_gain_per_k = value,
            "pi_integral_time_minutes" => self.pi_integral_time_minutes = whole,
            "pi_min_on_seconds" => self.pi_min_on_seconds = whole,
            "pi_min_off_seconds" => self.pi_min_off_seconds = whole,
            "pi_surplus_decay_factor" => self.pi_surplus_decay_factor = value,
            "pi_integral_separation_k" => self.pi_integral_separation_k = value,
            "pi_feedforward_enabled" => self.pi_feedforward_enabled = whole != 0,
            "pi_feedforward_gain" => self.pi_feedforward_gain = value,
            "pi_feedforward_smoothing_hours" => self.pi_feedforward_smoothing_hours = whole,
            "pi_pulse_guard_enabled" => self.pi_pulse_guard_enabled = whole != 0,
            _ => return Err(Error::Internal("a parameter without a column")),
        }
        Ok(())
    }
}

/// One parameter as the MCP server lists it.
#[derive(Debug, Clone)]
pub struct Described {
    pub description: &'static Description,
    /// The effective value, written like Python's `str()`.
    pub value: String,
    /// Set on the zone rather than inherited.
    pub own: bool,
}

/// Every parameter of a visible zone with its effective value and limits.
pub async fn described(
    tx: &mut Tx<'_>,
    principal: &Principal,
    zone_id: i64,
) -> Result<(Zone, Vec<Described>)> {
    let zone = zones::visible(tx, principal, zone_id).await?;
    let effective = effective_of(tx, &zone).await?;
    let stored = Parameters::stored(&zone);
    let listed = PARAMETERS
        .iter()
        .map(|description| {
            let name = description.name;
            let number = effective.inherited(name).or_else(|| effective.pi(name));
            let switch = |on: bool| Some(if on { "True" } else { "False" }.to_owned());
            let value = match name {
                "valve_protection_enabled" => switch(effective.valve_protection_enabled),
                "valve_protection_interval_days" => {
                    Some(effective.valve_protection_interval_days.to_string())
                }
                "valve_protection_duration_minutes" => {
                    Some(effective.valve_protection_duration_minutes.to_string())
                }
                "pi_enabled" => switch(effective.pi_enabled),
                "pi_feedforward_enabled" => switch(effective.pi_feedforward_enabled),
                "pi_pulse_guard_enabled" => switch(effective.pi_pulse_guard_enabled),
                _ => number.map(|number| number.to_string()),
            };
            let own =
                stored.inherited(name).is_some() || !matches!(description.group, Group::Inherited);
            Described {
                description,
                value: value.unwrap_or_else(|| "None".to_owned()),
                own,
            }
        })
        .collect();
    Ok((zone, listed))
}

/// Fills in the plant's defaults.
async fn effective_of(tx: &mut Tx<'_>, zone: &Zone) -> Result<Parameters> {
    let defaults = setting(tx).await?;
    let mut values = Parameters::stored(zone);
    values.hysteresis_k = values.hysteresis_k.or(Some(defaults.default_hysteresis_k));
    values.min_on_seconds = values
        .min_on_seconds
        .or(Some(defaults.default_min_on_seconds));
    values.min_off_seconds = values
        .min_off_seconds
        .or(Some(defaults.default_min_off_seconds));
    values.sensor_timeout_seconds = values
        .sensor_timeout_seconds
        .or(Some(defaults.default_sensor_timeout_seconds));
    values.temperature_offset_k = values.temperature_offset_k.or(Some(Decimal::new(0, -2)));
    values.window_resume_delay_seconds = values
        .window_resume_delay_seconds
        .or(Some(defaults.default_window_resume_delay_seconds));
    values.solar_setback_max_k = values
        .solar_setback_max_k
        .or(Some(defaults.default_solar_setback_max_k));
    Ok(values)
}

pub async fn effective(tx: &mut Tx<'_>, principal: &Principal, zone_id: i64) -> Result<Parameters> {
    let zone = zones::visible(tx, principal, zone_id).await?;
    effective_of(tx, &zone).await
}

/// Python's `Decimal.to_integral_value() == value` with a step of at least one.
fn integral(description: &Description) -> bool {
    description.step >= Decimal::from(1)
        && description.step.quantize(0, Rounding::Down) == Some(description.step)
}

fn checked(description: &Description, value: Decimal, field: &str) -> Result<()> {
    check_value(description, value).map_err(|notice| Error::invalid(field, notice))
}

fn validate_valve_protection(values: &Parameters, field: &str) -> Result<()> {
    let bounds = |name: &str| {
        by_name(name)
            .map(|description| description.maximum)
            .ok_or(Error::Internal("an unknown parameter"))
    };
    let interval = values.valve_protection_interval_days;
    let duration = values.valve_protection_duration_minutes;
    let longest_interval = bounds("valve_protection_interval_days")?;
    let longest_duration = bounds("valve_protection_duration_minutes")?;
    let refuse = |notice: String| Err(Error::invalid(field, notice));
    if interval <= 0 {
        return refuse("Ventilschutz-Abstand muss mindestens 1 Tag betragen.".to_owned());
    }
    if Decimal::from(interval) > longest_interval {
        return refuse(format!(
            "Ventilschutz-Abstand darf höchstens {longest_interval} Tage betragen."
        ));
    }
    if duration <= 0 {
        return refuse("Ventilschutz-Dauer muss mindestens 1 Minute betragen.".to_owned());
    }
    if Decimal::from(duration) > longest_duration {
        return refuse(format!(
            "Ventilschutz-Dauer darf höchstens {longest_duration} Minuten betragen."
        ));
    }
    if duration > interval.saturating_mul(24 * 60) {
        return refuse("Ventilschutz-Dauer darf nicht länger als der Abstand sein.".to_owned());
    }
    Ok(())
}

async fn actuator_profiles(tx: &mut Tx<'_>, zone_id: i64) -> Result<Vec<ActuatorProfile>> {
    let Some(role) = tx
        .first(Query::<DeviceRole>::new().eq("code", "actuator"))
        .await?
    else {
        return Ok(Vec::new());
    };
    let assignments = tx
        .select(
            Query::<ZoneDevice>::new()
                .eq("zone_id", zone_id)
                .eq("device_role_id", role.id),
        )
        .await?;
    let capabilities = tx.select(Query::<DeviceCapability>::new()).await?;
    let id_of = |code: &str| capabilities.iter().find(|c| c.code == code).map(|c| c.id);
    let (switch, thermostat) = (id_of("switch"), id_of("thermostat"));
    let mut profiles = Vec::with_capacity(assignments.len());
    for assignment in assignments {
        let held = tx
            .select(Query::<DeviceCapabilityLink>::new().eq("device_id", assignment.device_id))
            .await?;
        let has = |id: Option<i64>| held.iter().any(|link| Some(link.capability_id) == id);
        profiles.push(ActuatorProfile {
            switched_by_us: assignment.thermostat_mode == "controlled",
            has_switch: has(switch),
            has_thermostat: has(thermostat),
        });
    }
    Ok(profiles)
}

/// The one write of the parameters: everything is checked before the zone changes.
async fn save(
    tx: &mut Tx<'_>,
    actor: Actor<'_>,
    before: &Zone,
    values: &Parameters,
    field: &str,
) -> Result<()> {
    validate_valve_protection(values, field)?;
    let stored = Parameters::stored(before);
    for description in PARAMETERS.iter().filter(|d| d.group == Group::Inherited) {
        let Some(value) = values.inherited(description.name) else {
            continue;
        };
        // A value left as it is stored is not checked again, the hysteresis always is.
        if description.name != "hysteresis_k" && stored.inherited(description.name) == Some(value) {
            continue;
        }
        checked(description, value, field)?;
    }
    for description in PARAMETERS.iter().filter(|d| d.group == Group::Pi) {
        let value = values
            .pi(description.name)
            .ok_or(Error::Internal("a PI parameter without a value"))?;
        checked(description, value, field)?;
    }
    if values.pi_enabled {
        let cycle = setting(tx).await?.shadow_interval_seconds;
        let actuators = actuator_profiles(tx, before.id).await?;
        pi_eligible(
            &actuators,
            cycle,
            values.pi_min_on_seconds,
            values.pi_min_off_seconds,
        )
        .map_err(|reason| {
            Error::invalid(
                field,
                format!(
                    "PI-Regelung (Beta) kann für diese Zone nicht eingeschaltet werden: {reason}"
                ),
            )
        })?;
    }
    let mut zone = before.clone();
    values.apply(&mut zone);
    if zone.sensor_failure_enabled {
        let settings = setting(tx).await?;
        validate_zone_timing(tx, &settings, &zone)
            .await
            .map_err(|error| match error {
                Error::Invalid { notice, .. } => Error::invalid(field, notice),
                other => other,
            })?;
    }
    tx.update(before, &zone).await?;
    audit::record(
        tx,
        Entry {
            source: actor.source,
            action: "update",
            object_type: "zone_settings",
            object_id: Some(zone.id.to_string()),
            summary: format!("Regelparameter für Zone '{}' geändert", zone.display_name),
            user_id: Some(actor.principal.user_id),
            token_id: actor.principal.token_id,
            detail: None,
        },
    )
    .await?;
    Ok(())
}

async fn managed(tx: &mut Tx<'_>, principal: &Principal, zone_id: i64) -> Result<Zone> {
    let zone = zones::visible(tx, principal, zone_id).await?;
    authz::require(principal, "zone.manage", Some(zone_id))?;
    Ok(zone)
}

/// The effective values after a write. What was written is answered as it was given, before
/// the database rounds it.
async fn written(tx: &mut Tx<'_>, before: &Zone, values: &Parameters) -> Result<Parameters> {
    let mut zone = before.clone();
    values.apply(&mut zone);
    effective_of(tx, &zone).await
}

/// Writes all parameters at once.
pub async fn replace(
    tx: &mut Tx<'_>,
    actor: Actor<'_>,
    zone_id: i64,
    values: &Parameters,
) -> Result<Parameters> {
    let zone = managed(tx, actor.principal, zone_id).await?;
    save(tx, actor, &zone, values, ALL).await?;
    written(tx, &zone, values).await
}

/// Writes one parameter and leaves the others, inherited ones included, as they are.
pub async fn set_one(
    tx: &mut Tx<'_>,
    actor: Actor<'_>,
    zone_id: i64,
    name: &str,
    value: Decimal,
) -> Result<Parameters> {
    let zone = managed(tx, actor.principal, zone_id).await?;
    let Some(description) = by_name(name) else {
        let known: Vec<&str> = PARAMETERS.iter().map(|d| d.name).collect();
        return Err(Error::NotFound(format!(
            "Den Regelparameter '{name}' gibt es nicht. Möglich sind: {}.",
            known.join(", ")
        )));
    };
    checked(description, value, name)?;
    let whole = value
        .quantize(0, Rounding::Down)
        .and_then(|whole| whole.to_fixed(0).parse::<i64>().ok())
        .ok_or(Error::Internal("a parameter beyond the integers"))?;
    let value = if integral(description) {
        Decimal::from(whole)
    } else {
        value
    };
    let mut values = Parameters::stored(&zone);
    values.set(name, value, whole)?;
    save(tx, actor, &zone, &values, name).await?;
    written(tx, &zone, &values).await
}
