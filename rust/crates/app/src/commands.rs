//! Writes that come from outside: command topics, dials and wall buttons
//! (`app._execute_command`, `domain/remote_control.py`, `zones.set_operating_mode`,
//! `modes.update_setpoints`, `zone_settings.set_parameter`).

use std::fmt;

use jiff::Timestamp;
use jiff::tz::TimeZone;
use thermoctl_control::pi::{ActuatorProfile, pi_eligible};
use thermoctl_control::schedule::{
    current_point, resolved_setpoint, running_override, running_vacation, schedule_clock,
};
use thermoctl_db::models::{
    ActorSource, ChangeLog, ChangeLogField, DeviceCapability, DeviceCapabilityLink, DeviceRole,
    OperatingMode, SensorFailureProfile, SetpointMode, Setting, Zone, ZoneDevice, ZoneOverride,
    ZoneSensorFailureState, ZoneSetpoint,
};
use thermoctl_db::{Query, Tx, rules, utcnow};
use thermoctl_devices::commands::{self, Command, Kind};
use thermoctl_devices::parameters::{self, Group};
use thermoctl_devices::remote;
use thermoctl_types::{Decimal, Rounding};

use crate::audit;
use crate::convert::{civil, instant};
use crate::error::AppError;
use crate::load::{self, LoadedConfiguration};
use crate::log;
use crate::next_switch::next_switch;

const APP_LOGGER: &str = "thermoctl.app";
const REMOTE_LOGGER: &str = "thermoctl.domain.remote_control";
/// `change_log.REASON_OVERRIDE_CANCEL`
const NOT_RESTORED: &str = "Eine beendete Übersteuerung wird nicht wiederhergestellt; legen Sie sie \
     bei Bedarf neu an.";
const DEFAULT_PROFILE_NAME: &str = "Notbetrieb Vorgabe";

/// Why nothing was written.
#[derive(Debug)]
pub enum Rejected {
    /// Python's `RemoteControlError`: the zone or the plant cannot do this now.
    Refused(String),
    /// An unusable value or name (`DomainError` and its relatives).
    Invalid(String),
    Failed(AppError),
}

impl fmt::Display for Rejected {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Refused(text) | Self::Invalid(text) => f.write_str(text),
            Self::Failed(error) => error.fmt(f),
        }
    }
}

impl From<AppError> for Rejected {
    fn from(error: AppError) -> Self {
        Self::Failed(error)
    }
}

impl From<thermoctl_db::Error> for Rejected {
    fn from(error: thermoctl_db::Error) -> Self {
        Self::Failed(error.into())
    }
}

fn invalid(text: impl Into<String>) -> Rejected {
    Rejected::Invalid(text.into())
}

type Result<T = ()> = std::result::Result<T, Rejected>;

fn refused(text: impl Into<String>) -> Rejected {
    Rejected::Refused(text.into())
}

/// Python's `isoformat()` of a naive UTC time.
fn naive_isoformat(value: Timestamp) -> String {
    let time = value.to_zoned(TimeZone::UTC).datetime();
    let micro = time.subsec_nanosecond() / 1000;
    let fraction = if micro == 0 {
        String::new()
    } else {
        format!(".{micro:06}")
    };
    format!("{}{fraction}", time.strftime("%Y-%m-%dT%H:%M:%S"))
}

/// -20 to 35 °C with at most one decimal place, returned with exactly one.
fn check_temperature(temperature: Decimal) -> Result<Decimal> {
    if temperature < Decimal::new(-200, -1) || temperature > Decimal::new(350, -1) {
        return Err(invalid(
            "Die Temperatur muss zwischen -20,0 und 35,0 °C liegen.",
        ));
    }
    let too_fine = || invalid("Die Temperatur darf höchstens eine Nachkommastelle haben.");
    let text = temperature.to_string();
    if text.contains("E-") || text.split_once('.').is_some_and(|(_, f)| f.len() > 1) {
        return Err(too_fine());
    }
    temperature
        .quantize(1, Rounding::HalfEven)
        .ok_or_else(too_fine)
}

/// `modes.FROST_ZERO_REFUSED`: 0 °C reads as "not set" in one place and as 0 °C in another.
const FROST_ZERO_REFUSED: &str = "0 °C geht beim Frostschutz nicht: Die Heizung behandelt 0 teils als \
     „nicht eingestellt“ und hält dann 16 °C. Bitte einen anderen Wert eintragen, zum Beispiel 5 °C.";

async fn is_frost_mode(tx: &mut Tx<'_>, mode_id: i64) -> Result<bool> {
    let setting = tx.first(Query::<Setting>::new()).await?;
    Ok(setting.is_some_and(|setting| setting.frost_protection_mode_id == mode_id))
}

struct Context<'c> {
    loaded: LoadedConfiguration,
    zone: &'c Zone,
}

async fn loaded(tx: &mut Tx<'_>, base_topic: &str) -> Result<LoadedConfiguration> {
    load::configuration(tx, base_topic)
        .await?
        .ok_or_else(|| refused(remote::SETUP_INCOMPLETE))
}

async fn context<'c>(tx: &mut Tx<'_>, base_topic: &str, zone: &'c Zone) -> Result<Context<'c>> {
    Ok(Context {
        loaded: loaded(tx, base_topic).await?,
        zone,
    })
}

impl Context<'_> {
    fn time_zone(&self) -> Result<TimeZone> {
        TimeZone::get(&self.loaded.setting.timezone)
            .map_err(|_| Rejected::Failed(AppError::data("unknown time zone")))
    }

    fn core(&self) -> Result<&thermoctl_control::config::Zone> {
        self.loaded
            .core_zones
            .get(&self.zone.id)
            .ok_or_else(|| Rejected::Failed(AppError::data("the zone is gone")))
    }

    fn next_switch(&self, now: Timestamp) -> Result<Option<Timestamp>> {
        Ok(next_switch(&self.core()?.schedule, now, &self.time_zone()?))
    }

    async fn setpoint(
        &self,
        tx: &mut Tx<'_>,
        now: Timestamp,
    ) -> Result<thermoctl_control::schedule::Setpoint> {
        let overrides = load::overrides(tx, now).await?;
        let vacations = load::vacations(tx, now).await?;
        Ok(resolved_setpoint(
            &self.loaded.configuration,
            self.core()?,
            running_override(&overrides, self.zone.id, now),
            running_vacation(&vacations, now),
            now,
        ))
    }
}

/// Refuses a zone nothing can be changed about from outside: off, or in emergency operation.
async fn refuse_if_locked(tx: &mut Tx<'_>, zone: &Zone) -> Result {
    let mode = load::lookups(tx)
        .await?
        .operating_mode
        .remove(&zone.operating_mode_id)
        .unwrap_or_default();
    let stage = tx
        .first(Query::<ZoneSensorFailureState>::new().eq("zone_id", zone.id))
        .await?
        .map(|row| row.stage);
    match remote::lock(&mode, stage.as_deref()) {
        Some(lock) => Err(refused(lock.notice())),
        None => Ok(()),
    }
}

async fn system_source(tx: &mut Tx<'_>) -> Result<ActorSource> {
    tx.first(Query::<ActorSource>::new().eq("code", "system"))
        .await?
        .ok_or_else(|| Rejected::Failed(AppError::data("unknown source system")))
}

async fn create_override(
    tx: &mut Tx<'_>,
    zone_id: i64,
    temperature: Decimal,
    ends_at: Option<Timestamp>,
    now: Timestamp,
) -> Result {
    let temperature = check_temperature(temperature)?;
    let source = system_source(tx).await?;
    let mut row = ZoneOverride::new(zone_id, civil(now), source.id);
    row.temperature_c = Some(temperature);
    row.ends_at = ends_at.map(civil);
    tx.insert(&row).await?;
    Ok(())
}

async fn update_setpoint(
    tx: &mut Tx<'_>,
    zone: &Zone,
    mode_id: i64,
    temperature: Decimal,
) -> Result {
    let temperature = check_temperature(temperature)?;
    if temperature.is_zero() && is_frost_mode(tx, mode_id).await? {
        return Err(invalid(FROST_ZERO_REFUSED));
    }
    let stored = tx
        .first(
            Query::<ZoneSetpoint>::new()
                .eq("zone_id", zone.id)
                .eq("setpoint_mode_id", mode_id),
        )
        .await?;
    if stored.is_some_and(|row| row.temperature_c == temperature) {
        return Ok(());
    }
    rules::write_setpoint(tx, zone.id, mode_id, temperature).await?;
    audit::record(
        tx,
        audit::Entry {
            source: "system",
            action: "update",
            object_type: "zone_setpoint",
            object_id: Some(zone.id.to_string()),
            summary: format!("Sollwerte für Zone '{}' geändert", zone.display_name),
            detail: None,
        },
    )
    .await?;
    Ok(())
}

pub async fn set_operating_mode(tx: &mut Tx<'_>, zone: &Zone, code: &str) -> Result {
    let kinds = tx.select(Query::<OperatingMode>::new()).await?;
    let kind = kinds
        .iter()
        .find(|kind| kind.code == code)
        .ok_or_else(|| invalid(format!("Die Betriebsart '{code}' gibt es nicht.")))?;
    if zone.operating_mode_id == kind.id {
        return Ok(());
    }
    let before = kinds
        .iter()
        .find(|k| k.id == zone.operating_mode_id)
        .map(|k| k.label.clone())
        .unwrap_or_default();
    let mut after = zone.clone();
    after.operating_mode_id = kind.id;
    tx.update(zone, &after).await?;
    audit::record(
        tx,
        audit::Entry {
            source: "system",
            action: "update",
            object_type: "zone",
            object_id: Some(zone.id.to_string()),
            summary: format!(
                "Betriebsart von '{}' auf {} gesetzt",
                zone.display_name, kind.label
            ),
            detail: Some(format!("{before} → {}", kind.label)),
        },
    )
    .await?;
    Ok(())
}

/// Sets the setpoint of the mode in effect; an override without a mode is replaced instead.
pub async fn set_setpoint(
    tx: &mut Tx<'_>,
    base_topic: &str,
    zone: &Zone,
    temperature: Decimal,
    now: Timestamp,
) -> Result {
    refuse_if_locked(tx, zone).await?;
    let context = context(tx, base_topic, zone).await?;
    let in_effect = context.setpoint(tx, now).await?;
    let overrides = load::overrides(tx, now).await?;
    let running_end = running_override(&overrides, zone.id, now).and_then(|o| o.ends_at);
    match remote::setpoint_write(in_effect.mode_id, running_end) {
        remote::SetpointWrite::Mode(mode) => update_setpoint(tx, zone, mode, temperature).await,
        remote::SetpointWrite::Override { ends_at } => {
            create_override(tx, zone.id, temperature, ends_at, now).await
        }
    }
}

/// A dial's override: ends by itself and replaces the ones running now, except an absence's.
pub async fn set_temporary_setpoint(
    tx: &mut Tx<'_>,
    base_topic: &str,
    zone: &Zone,
    temperature: Decimal,
    now: Timestamp,
) -> Result {
    refuse_if_locked(tx, zone).await?;
    let temperature = check_temperature(temperature)?;
    let context = context(tx, base_topic, zone).await?;
    let setting = &context.loaded.setting;
    let ends_at = remote::temporary_end(
        now,
        setting.temporary_setpoint_until_next_switch != 0,
        context.next_switch(now)?,
        setting.temporary_setpoint_minutes,
    );
    // The zone first, then its overrides: two turns of one dial queue up here.
    tx.select(Query::<Zone>::new().eq("id", zone.id).for_update())
        .await?;
    let running = tx
        .select(
            Query::<ZoneOverride>::new()
                .eq("zone_id", zone.id)
                .is_null("absence_id")
                .is_null("cancelled_at")
                .le("starts_at", civil(now))
                .for_update(),
        )
        .await?;
    let mut replaced = 0;
    for row in running {
        if let Some(end) = row.ends_at
            && instant(end)? <= now
        {
            continue;
        }
        let mut after = row.clone();
        after.cancelled_at = Some(civil(now));
        tx.update(&row, &after).await?;
        replaced += 1;
    }
    create_override(tx, zone.id, temperature, Some(ends_at), now).await?;
    audit::record(
        tx,
        audit::Entry {
            source: "system",
            action: "update",
            object_type: "zone_setpoint",
            object_id: Some(zone.id.to_string()),
            summary: format!(
                "Sollwert für Zone '{}' vorübergehend auf {} °C gesetzt",
                zone.display_name,
                temperature.to_string().replace('.', ",")
            ),
            detail: Some(format!(
                "bis {}, {replaced} laufende Übersteuerung(en) ersetzt",
                naive_isoformat(ends_at)
            )),
        },
    )
    .await?;
    log!(Info, REMOTE_LOGGER, "temporary setpoint set",
        "zone_id" => zone.id,
        "temperature" => temperature.to_string(),
        "until" => naive_isoformat(ends_at));
    Ok(())
}

/// Brings the next schedule point forward.
pub async fn boost(tx: &mut Tx<'_>, base_topic: &str, zone: &Zone, now: Timestamp) -> Result {
    refuse_if_locked(tx, zone).await?;
    let context = context(tx, base_topic, zone).await?;
    let points = &context.core()?.schedule;
    if points.is_empty() {
        return Err(refused(remote::NO_SCHEDULE));
    }
    let ends_at = context
        .next_switch(now)?
        .ok_or_else(|| refused("Die nächste Schaltung lässt sich nicht bestimmen."))?;
    let upcoming = current_point(points, schedule_clock(ends_at, &context.time_zone()?))
        .ok_or_else(|| refused("Die nächste Schaltung lässt sich nicht bestimmen."))?;
    let mode = tx.get::<SetpointMode>(upcoming.setpoint_mode_id).await?;
    let temperature = tx
        .first(
            Query::<ZoneSetpoint>::new()
                .eq("zone_id", zone.id)
                .eq("setpoint_mode_id", upcoming.setpoint_mode_id),
        )
        .await?
        .map(|row| row.temperature_c);
    let (Some(mode), Some(temperature)) = (mode, temperature) else {
        return Err(refused(remote::NO_TEMPERATURE));
    };
    create_override(tx, zone.id, temperature, Some(ends_at), now).await?;
    log!(Info, REMOTE_LOGGER, "next switch brought forward",
        "zone_id" => zone.id,
        "mode" => mode.code,
        "until" => naive_isoformat(ends_at));
    Ok(())
}

/// Ends the override running now; nothing running is not an error.
async fn cancel_override(tx: &mut Tx<'_>, zone: &Zone, now: Timestamp) -> Result {
    let overrides = load::overrides(tx, now).await?;
    let Some(running) = running_override(&overrides, zone.id, now) else {
        return Ok(());
    };
    if let Some(row) = tx.get::<ZoneOverride>(running.id).await? {
        let mut after = row.clone();
        after.cancelled_at = Some(civil(now));
        tx.update(&row, &after).await?;
        record_cancelled(tx, zone, &row, now).await?;
    }
    Ok(())
}

/// The entry of `change_log.cancel_override`: who ended it must be traceable.
async fn record_cancelled(
    tx: &mut Tx<'_>,
    zone: &Zone,
    ended: &ZoneOverride,
    now: Timestamp,
) -> Result {
    let source = system_source(tx).await?;
    // Python's `canonical`: no trailing zeros, no fraction of a second.
    let temperature = ended
        .temperature_c
        .map_or_else(|| "None".to_owned(), |value| value.normalize().to_string());
    let mut entry = ChangeLog::new(
        source.id,
        "override_cancel".to_owned(),
        format!(
            "Übersteuerung der Zone „{}“ ({temperature} °C) beendet",
            zone.display_name
        ),
        false,
    );
    entry.occurred_at = utcnow();
    entry.zone_id = Some(zone.id);
    entry.zone_name = Some(zone.display_name.clone());
    entry.object_ref = Some(ended.id.to_string());
    entry.not_revertible_reason = Some(NOT_RESTORED.to_owned());
    let change_id = tx.insert(&entry).await?;
    let mut field = ChangeLogField::new(change_id, "cancelled_at".to_owned());
    let at = now.to_zoned(TimeZone::UTC).datetime();
    field.after_value = Some(at.strftime("%Y-%m-%dT%H:%M:%SZ").to_string());
    tx.insert(&field).await?;
    Ok(())
}

async fn resolved_value(
    tx: &mut Tx<'_>,
    base_topic: &str,
    zone: &Zone,
    now: Timestamp,
) -> Result<Decimal> {
    let context = context(tx, base_topic, zone).await?;
    Ok(context.setpoint(tx, now).await?.temperature_c)
}

/// What a bound wall button does in one zone (`wall_controller._apply_to_zone`).
pub async fn button(
    tx: &mut Tx<'_>,
    base_topic: &str,
    zone: &Zone,
    command: &str,
    step: Option<Decimal>,
    now: Timestamp,
) -> Result {
    let current = match command {
        "setpoint_up" | "setpoint_down" => resolved_value(tx, base_topic, zone, now).await?,
        _ => Decimal::ZERO,
    };
    match remote::button(command, step, current) {
        Some(remote::Button::Setpoint(value)) => {
            set_setpoint(tx, base_topic, zone, value, now).await
        }
        Some(remote::Button::Boost) => boost(tx, base_topic, zone, now).await,
        Some(remote::Button::OperatingMode(code)) => set_operating_mode(tx, zone, code).await,
        None => Err(Rejected::Failed(AppError::data(remote::unknown_command(
            command,
        )))),
    }
}

async fn actuator_profiles(tx: &mut Tx<'_>, zone_id: i64) -> Result<Vec<ActuatorProfile>> {
    let Some(role) = tx
        .first(Query::<DeviceRole>::new().eq("code", "actuator"))
        .await?
    else {
        return Ok(Vec::new());
    };
    let capabilities = tx.select(Query::<DeviceCapability>::new()).await?;
    let id = |code: &str| capabilities.iter().find(|c| c.code == code).map(|c| c.id);
    let (switch, thermostat) = (id("switch"), id("thermostat"));
    let rows = tx
        .select(
            Query::<ZoneDevice>::new()
                .eq("zone_id", zone_id)
                .eq("device_role_id", role.id),
        )
        .await?;
    let mut profiles = Vec::new();
    for row in rows {
        let links = tx
            .select(Query::<DeviceCapabilityLink>::new().eq("device_id", row.device_id))
            .await?;
        let has = |id: Option<i64>| links.iter().any(|l| Some(l.capability_id) == id);
        profiles.push(ActuatorProfile {
            switched_by_us: row.thermostat_mode == "controlled",
            has_switch: has(switch),
            has_thermostat: has(thermostat),
        });
    }
    Ok(profiles)
}

/// Fixed on and off times of emergency operation must cover the minimum times and one cycle.
async fn check_zone_timing(tx: &mut Tx<'_>, setting: &Setting, zone: &Zone) -> Result {
    let profile = match zone
        .sensor_failure_profile_id
        .or(setting.sensor_failure_default_profile_id)
    {
        Some(id) => tx.get::<SensorFailureProfile>(id).await?,
        None => {
            tx.first(
                Query::<SensorFailureProfile>::new()
                    .eq("name", DEFAULT_PROFILE_NAME)
                    .ascending("id")
                    .limit(1),
            )
            .await?
        }
    }
    .ok_or_else(|| invalid("there is no profile for emergency operation"))?;
    for (phase, minimum, pi_minimum, fixed) in [
        (
            "on",
            zone.min_on_seconds
                .unwrap_or(setting.default_min_on_seconds),
            zone.pi_min_on_seconds,
            profile.fixed_on_seconds,
        ),
        (
            "off",
            zone.min_off_seconds
                .unwrap_or(setting.default_min_off_seconds),
            zone.pi_min_off_seconds,
            profile.fixed_off_seconds,
        ),
    ] {
        let mut required = minimum.max(setting.shadow_interval_seconds);
        if zone.pi_enabled {
            required = required.max(pi_minimum);
        }
        if fixed < required {
            return Err(invalid(format!(
                "Zone '{}': fester Rhythmus ({phase}) muss mindestens {required} Sekunden gemäß \
                 Mindestzeiten/Regelintervall dauern.",
                zone.display_name
            )));
        }
    }
    Ok(())
}

/// One parameter of the zone from a Home Assistant dial; the others stay as stored.
async fn set_parameter(tx: &mut Tx<'_>, zone: &Zone, name: &str, value: Decimal) -> Result {
    let description = parameters::by_name(name)
        .ok_or_else(|| invalid(format!("Den Regelparameter '{name}' gibt es nicht.")))?;
    parameters::check_value(description, value).map_err(invalid)?;
    let whole = || -> Result<i64> {
        value
            .quantize(0, Rounding::Down)
            .and_then(|v| v.to_string().parse().ok())
            .ok_or_else(|| invalid(format!("{} ist keine ganze Zahl.", description.label)))
    };
    let mut after = zone.clone();
    match name {
        "hysteresis_k" => after.hysteresis_k = Some(value),
        "temperature_offset_k" => after.temperature_offset_k = Some(value),
        "solar_setback_max_k" => after.solar_setback_max_k = Some(value),
        "min_on_seconds" => after.min_on_seconds = Some(whole()?),
        "min_off_seconds" => after.min_off_seconds = Some(whole()?),
        "sensor_timeout_seconds" => after.sensor_timeout_seconds = Some(whole()?),
        "window_resume_delay_seconds" => after.window_resume_delay_seconds = Some(whole()?),
        "valve_protection_enabled" => after.valve_protection_enabled = whole()? != 0,
        "valve_protection_interval_days" => after.valve_protection_interval_days = whole()?,
        "valve_protection_duration_minutes" => after.valve_protection_duration_minutes = whole()?,
        "pi_enabled" => after.pi_enabled = whole()? != 0,
        "pi_gain_per_k" => after.pi_gain_per_k = value,
        "pi_integral_time_minutes" => after.pi_integral_time_minutes = whole()?,
        "pi_min_on_seconds" => after.pi_min_on_seconds = whole()?,
        "pi_min_off_seconds" => after.pi_min_off_seconds = whole()?,
        "pi_surplus_decay_factor" => after.pi_surplus_decay_factor = value,
        "pi_integral_separation_k" => after.pi_integral_separation_k = value,
        "pi_feedforward_enabled" => after.pi_feedforward_enabled = whole()? != 0,
        "pi_feedforward_gain" => after.pi_feedforward_gain = value,
        "pi_feedforward_smoothing_hours" => after.pi_feedforward_smoothing_hours = whole()?,
        "pi_pulse_guard_enabled" => after.pi_pulse_guard_enabled = whole()? != 0,
        _ => {
            return Err(invalid(format!(
                "Den Regelparameter '{name}' gibt es nicht."
            )));
        }
    }

    let (interval, duration) = (
        after.valve_protection_interval_days,
        after.valve_protection_duration_minutes,
    );
    let limit = |name: &str| parameters::by_name(name).map_or(Decimal::ZERO, |d| d.maximum);
    let above = |value: i64, name: &str| Decimal::from(value) > limit(name);
    if interval <= 0 {
        return Err(invalid(
            "Ventilschutz-Abstand muss mindestens 1 Tag betragen.",
        ));
    }
    if above(interval, "valve_protection_interval_days") {
        return Err(invalid(format!(
            "Ventilschutz-Abstand darf höchstens {} Tage betragen.",
            limit("valve_protection_interval_days")
        )));
    }
    if duration <= 0 {
        return Err(invalid(
            "Ventilschutz-Dauer muss mindestens 1 Minute betragen.",
        ));
    }
    if above(duration, "valve_protection_duration_minutes") {
        return Err(invalid(format!(
            "Ventilschutz-Dauer darf höchstens {} Minuten betragen.",
            limit("valve_protection_duration_minutes")
        )));
    }
    if duration > interval.saturating_mul(24 * 60) {
        return Err(invalid(
            "Ventilschutz-Dauer darf nicht länger als der Abstand sein.",
        ));
    }
    // The hysteresis is checked even when it is inherited or unchanged.
    if let Some(stored) = after.hysteresis_k
        && let Some(hysteresis) = parameters::by_name("hysteresis_k")
    {
        parameters::check_value(hysteresis, stored).map_err(invalid)?;
    }
    let pi_values = [
        ("pi_gain_per_k", after.pi_gain_per_k),
        (
            "pi_integral_time_minutes",
            after.pi_integral_time_minutes.into(),
        ),
        ("pi_min_on_seconds", after.pi_min_on_seconds.into()),
        ("pi_min_off_seconds", after.pi_min_off_seconds.into()),
        ("pi_surplus_decay_factor", after.pi_surplus_decay_factor),
        ("pi_integral_separation_k", after.pi_integral_separation_k),
        ("pi_feedforward_gain", after.pi_feedforward_gain),
        (
            "pi_feedforward_smoothing_hours",
            after.pi_feedforward_smoothing_hours.into(),
        ),
    ];
    for description in parameters::PARAMETERS
        .iter()
        .filter(|d| d.group == Group::Pi)
    {
        if let Some((_, stored)) = pi_values.iter().find(|(n, _)| *n == description.name) {
            parameters::check_value(description, *stored).map_err(invalid)?;
        }
    }
    let setting = tx
        .get::<Setting>(1)
        .await?
        .ok_or_else(|| refused(remote::SETUP_INCOMPLETE))?;
    if after.pi_enabled {
        let profiles = actuator_profiles(tx, zone.id).await?;
        pi_eligible(
            &profiles,
            setting.shadow_interval_seconds,
            after.pi_min_on_seconds,
            after.pi_min_off_seconds,
        )
        .map_err(|why| {
            invalid(format!(
                "PI-Regelung (Beta) kann für diese Zone nicht eingeschaltet werden: {why}"
            ))
        })?;
    }
    if zone.sensor_failure_enabled {
        check_zone_timing(tx, &setting, &after).await?;
    }
    tx.update(zone, &after).await?;
    audit::record(
        tx,
        audit::Entry {
            source: "system",
            action: "update",
            object_type: "zone_settings",
            object_id: Some(zone.id.to_string()),
            summary: format!("Regelparameter für Zone '{}' geändert", zone.display_name),
            detail: None,
        },
    )
    .await?;
    Ok(())
}

async fn apply(
    tx: &mut Tx<'_>,
    base_topic: &str,
    zone: &Zone,
    command: Command,
    now: Timestamp,
) -> Result {
    match (command.kind, command.temperature) {
        (Kind::OperatingMode, _) => match &command.operating_mode {
            Some(code) => set_operating_mode(tx, zone, code).await,
            None => Ok(()),
        },
        (Kind::Setpoint, Some(value)) => set_setpoint(tx, base_topic, zone, value, now).await,
        (Kind::TemporarySetpoint, Some(value)) => {
            set_temporary_setpoint(tx, base_topic, zone, value, now).await
        }
        (Kind::Boost, _) => boost(tx, base_topic, zone, now).await,
        (Kind::CancelOverride, _) => cancel_override(tx, zone, now).await,
        (Kind::Mode, Some(value)) => match command.mode_id.filter(|id| *id != 0) {
            Some(mode) => {
                refuse_if_locked(tx, zone).await?;
                update_setpoint(tx, zone, mode, value).await
            }
            None => Ok(()),
        },
        (Kind::Parameter, _) => match (&command.parameter, command.number) {
            (Some(name), Some(number)) => set_parameter(tx, zone, name, number).await,
            _ => Ok(()),
        },
        _ => Ok(()),
    }
}

/// One command from outside. Returns the zone to report back, also after a refusal; `None` for
/// an unusable message or an unknown zone.
pub async fn execute(
    tx: &mut Tx<'_>,
    base_topic: &str,
    prefix: &str,
    topic: &str,
    payload: &[u8],
    now: Timestamp,
) -> std::result::Result<Option<i64>, AppError> {
    let command = match commands::parse(topic, payload, prefix) {
        Ok(command) => command,
        Err(error) => {
            let message = format!("unusable command discarded: {error}");
            log!(Warning, APP_LOGGER, &message, "topic" => topic);
            return Ok(None);
        }
    };
    let Some(zone) = tx.get::<Zone>(command.zone_id).await? else {
        log!(Warning, APP_LOGGER, "command for an unknown zone discarded", "topic" => topic);
        return Ok(None);
    };
    match apply(tx, base_topic, &zone, command, now).await {
        Ok(()) => {}
        Err(Rejected::Refused(text) | Rejected::Invalid(text)) => {
            let message = format!("command rejected: {text}");
            log!(Warning, APP_LOGGER, &message, "topic" => topic, "zone_id" => zone.id);
        }
        Err(Rejected::Failed(error)) => return Err(error),
    }
    Ok(Some(zone.id))
}
