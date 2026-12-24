//! Everything an operator can set, as plain values. The field names are those of the database
//! columns, so a dump of the rows can be read directly.

use std::collections::{BTreeMap, BTreeSet};
use std::fmt;

use jiff::tz::{TimeZone, TimeZoneDatabase};
use serde::Deserialize;
use thermoctl_types::{Decimal, OperatingMode, Timestamp};

use crate::RuleError;
use crate::codes::codes;
use crate::decision::ControlParameters;
use crate::emergency::cycle::{CurvePoint, CycleProfile};
use crate::pi::ActuatorProfile;
use crate::storage::{bounded, bounded_option};

const DEFAULT_PROFILE_NAME: &str = "Notbetrieb Vorgabe";

codes!(ThermostatMode {
    Controlled = "controlled",
    SelfRegulating = "self_regulating",
    ReadingOnly = "reading_only",
});

codes!(DeviceRole {
    Actuator = "actuator",
    WindowContact = "window_contact",
    Controller = "controller",
});

#[derive(Debug, Clone, Deserialize)]
pub struct Settings {
    pub timezone: String,
    pub control_armed: bool,
    pub shadow_interval_seconds: i32,
    pub frost_protection_mode_id: i64,
    pub outdoor_temperature_source_device_id: Option<i64>,
    #[serde(deserialize_with = "bounded")]
    pub default_hysteresis_k: Decimal,
    pub default_min_on_seconds: i32,
    pub default_min_off_seconds: i32,
    pub default_sensor_timeout_seconds: i32,
    pub default_window_resume_delay_seconds: i32,
    #[serde(deserialize_with = "bounded")]
    pub default_solar_setback_max_k: Decimal,
    pub solar_setback_lookahead_hours: i32,
    pub sensor_failure_default_profile_id: Option<i64>,
    #[serde(deserialize_with = "bounded")]
    pub sensor_failure_default_emergency_setpoint_c: Decimal,
    pub stuck_reading_hours: i32,
    pub window_alarm_open_minutes: i32,
    #[serde(deserialize_with = "bounded")]
    pub window_alarm_outdoor_threshold_c: Decimal,
    pub window_temp_drop_window_minutes: i32,
    #[serde(deserialize_with = "bounded")]
    pub window_temp_drop_threshold_k: Decimal,
    pub window_temp_drop_heating_off_minutes: i32,
    pub window_temp_drop_max_suspected_minutes: i32,
    pub window_temp_drop_silence_minutes: i32,
    pub measurement_retention_days: i32,
    pub shadow_decision_retention_days: i32,
    #[serde(default = "command_log_retention_days")]
    pub command_log_retention_days: i32,
}

/// The default of the column.
fn command_log_retention_days() -> i32 {
    1095
}

#[derive(Debug, Clone, Deserialize)]
pub struct SetpointMode {
    pub id: i64,
    pub code: String,
    pub name: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Device {
    pub id: i64,
    /// Topic below the base topic.
    pub external_id: String,
    pub display_name: String,
    pub capabilities: BTreeSet<String>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct ProfilePoint {
    #[serde(deserialize_with = "bounded")]
    pub outdoor_c: Decimal,
    pub on_seconds: i32,
    pub off_seconds: i32,
}

#[derive(Debug, Clone, Deserialize)]
pub struct SensorFailureProfile {
    pub id: i64,
    pub name: String,
    pub version: i64,
    pub fixed_on_seconds: i32,
    pub fixed_off_seconds: i32,
    pub recovery_seconds: i32,
    pub recovery_samples: i32,
    #[serde(deserialize_with = "bounded")]
    pub warm_restart_hysteresis_k: Decimal,
    pub curve_points: Vec<ProfilePoint>,
}

impl SensorFailureProfile {
    pub(crate) fn cycle(&self) -> CycleProfile {
        CycleProfile {
            fixed_on_seconds: self.fixed_on_seconds.into(),
            fixed_off_seconds: self.fixed_off_seconds.into(),
            warm_restart_hysteresis_k: self.warm_restart_hysteresis_k,
            curve_points: self
                .curve_points
                .iter()
                .map(|point| CurvePoint {
                    outdoor_c: point.outdoor_c,
                    on_seconds: point.on_seconds.into(),
                    off_seconds: point.off_seconds.into(),
                })
                .collect(),
        }
    }
}

#[derive(Debug, Clone, Deserialize)]
pub struct ZoneSetpoint {
    pub setpoint_mode_id: i64,
    #[serde(deserialize_with = "bounded")]
    pub temperature_c: Decimal,
}

/// Local wall-clock time from which a mode applies.
#[derive(Debug, Clone, Copy, Deserialize)]
pub struct SchedulePoint {
    /// 1 is Monday.
    pub weekday: u8,
    pub minute_of_day: u16,
    pub setpoint_mode_id: i64,
}

#[derive(Debug, Clone, Deserialize)]
pub struct ZoneDevice {
    pub id: i64,
    pub device_id: i64,
    pub role: DeviceRole,
    pub thermostat_mode: ThermostatMode,
    #[serde(default, deserialize_with = "bounded_option")]
    pub temperature_backup_offset_k: Option<Decimal>,
}

/// An empty field inherits the default of the installation.
#[derive(Debug, Clone, Deserialize)]
pub struct Zone {
    pub id: i64,
    pub display_name: String,
    pub operating_mode: OperatingMode,
    pub created_at: Timestamp,
    #[serde(deserialize_with = "bounded_option")]
    pub hysteresis_k: Option<Decimal>,
    pub min_on_seconds: Option<i32>,
    pub min_off_seconds: Option<i32>,
    pub sensor_timeout_seconds: Option<i32>,
    #[serde(deserialize_with = "bounded_option")]
    pub temperature_offset_k: Option<Decimal>,
    pub window_resume_delay_seconds: Option<i32>,
    #[serde(deserialize_with = "bounded_option")]
    pub solar_setback_max_k: Option<Decimal>,
    #[serde(deserialize_with = "bounded")]
    pub solar_gain_factor: Decimal,
    pub window_temp_drop_detection_enabled: bool,
    pub valve_protection_enabled: bool,
    pub valve_protection_interval_days: i32,
    pub valve_protection_duration_minutes: i32,
    pub pi_enabled: bool,
    #[serde(deserialize_with = "bounded")]
    pub pi_gain_per_k: Decimal,
    pub pi_integral_time_minutes: i32,
    pub pi_min_on_seconds: i32,
    pub pi_min_off_seconds: i32,
    #[serde(deserialize_with = "bounded")]
    pub pi_surplus_decay_factor: Decimal,
    #[serde(deserialize_with = "bounded")]
    pub pi_integral_separation_k: Decimal,
    pub pi_feedforward_enabled: bool,
    #[serde(deserialize_with = "bounded")]
    pub pi_feedforward_gain: Decimal,
    pub pi_feedforward_smoothing_hours: i32,
    pub pi_pulse_guard_enabled: bool,
    pub sensor_failure_enabled: bool,
    pub sensor_failure_profile_id: Option<i64>,
    #[serde(deserialize_with = "bounded_option")]
    pub sensor_failure_emergency_setpoint_c: Option<Decimal>,
    pub setpoints: Vec<ZoneSetpoint>,
    pub schedule: Vec<SchedulePoint>,
    /// Ids of the input temperature sensors in display order.
    pub temperature_sources: Vec<i64>,
    /// In display order.
    pub devices: Vec<ZoneDevice>,
}

impl Zone {
    pub(crate) fn temperature_for(&self, mode_id: i64) -> Option<Decimal> {
        self.setpoints
            .iter()
            .find(|setpoint| setpoint.setpoint_mode_id == mode_id)
            .map(|setpoint| setpoint.temperature_c)
    }

    pub(crate) fn devices_as(&self, role: DeviceRole) -> impl Iterator<Item = &ZoneDevice> {
        self.devices
            .iter()
            .filter(move |device| device.role == role)
    }
}

/// How emergency operation drives an actuator.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum ActuatorKind {
    Switch,
    Thermostat,
}

#[derive(Debug, Deserialize)]
struct Raw {
    base_topic: String,
    settings: Settings,
    modes: Vec<SetpointMode>,
    devices: Vec<Device>,
    #[serde(default)]
    profiles: Vec<SensorFailureProfile>,
    zones: Vec<Zone>,
}

/// Why a configuration was refused.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct InvalidConfiguration(String);

impl fmt::Display for InvalidConfiguration {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for InvalidConfiguration {}

/// A checked configuration: every id it mentions exists, and the time zone is known.
#[derive(Debug, Clone, Deserialize)]
#[serde(try_from = "Raw")]
pub struct Configuration {
    pub(crate) base_topic: String,
    pub(crate) settings: Settings,
    pub(crate) time_zone: TimeZone,
    pub(crate) modes: BTreeMap<i64, SetpointMode>,
    pub(crate) devices: BTreeMap<i64, Device>,
    pub(crate) profiles: BTreeMap<i64, SensorFailureProfile>,
    pub(crate) zones: BTreeMap<i64, Zone>,
}

fn by_id<T>(
    kind: &str,
    items: Vec<T>,
    id: impl Fn(&T) -> i64,
) -> Result<BTreeMap<i64, T>, InvalidConfiguration> {
    let mut result = BTreeMap::new();
    for item in items {
        let id = id(&item);
        if result.insert(id, item).is_some() {
            return Err(InvalidConfiguration(format!("{kind} {id} appears twice")));
        }
    }
    Ok(result)
}

fn known<T>(
    kind: &str,
    items: &BTreeMap<i64, T>,
    ids: impl IntoIterator<Item = i64>,
) -> Result<(), InvalidConfiguration> {
    match ids.into_iter().find(|id| !items.contains_key(id)) {
        Some(id) => Err(InvalidConfiguration(format!("{kind} {id} does not exist"))),
        None => Ok(()),
    }
}

impl TryFrom<Raw> for Configuration {
    type Error = InvalidConfiguration;

    fn try_from(raw: Raw) -> Result<Self, InvalidConfiguration> {
        let settings = raw.settings;
        let time_zone = TimeZoneDatabase::bundled()
            .get(&settings.timezone)
            .map_err(|_| InvalidConfiguration("unknown time zone".to_owned()))?;
        let modes = by_id("mode", raw.modes, |mode| mode.id)?;
        let devices = by_id("device", raw.devices, |device| device.id)?;
        let profiles = by_id("profile", raw.profiles, |profile| profile.id)?;
        let zones = by_id("zone", raw.zones, |zone| zone.id)?;

        known("mode", &modes, [settings.frost_protection_mode_id])?;
        known(
            "device",
            &devices,
            settings.outdoor_temperature_source_device_id,
        )?;
        known(
            "profile",
            &profiles,
            settings.sensor_failure_default_profile_id,
        )?;
        let mut assignments = BTreeSet::new();
        for zone in zones.values() {
            known(
                "mode",
                &modes,
                zone.setpoints.iter().map(|s| s.setpoint_mode_id),
            )?;
            known(
                "mode",
                &modes,
                zone.schedule.iter().map(|p| p.setpoint_mode_id),
            )?;
            known("device", &devices, zone.temperature_sources.iter().copied())?;
            known("device", &devices, zone.devices.iter().map(|d| d.device_id))?;
            known("profile", &profiles, zone.sensor_failure_profile_id)?;
            if let Some(point) = zone
                .schedule
                .iter()
                .find(|point| !(1..=7).contains(&point.weekday) || point.minute_of_day >= 1440)
            {
                return Err(InvalidConfiguration(format!(
                    "zone {}: no such moment in the week: {point:?}",
                    zone.id
                )));
            }
            if let Some(device) = zone.devices.iter().find(|d| !assignments.insert(d.id)) {
                return Err(InvalidConfiguration(format!(
                    "device assignment {} appears twice",
                    device.id
                )));
            }
        }
        Ok(Self {
            base_topic: raw.base_topic,
            settings,
            time_zone,
            modes,
            devices,
            profiles,
            zones,
        })
    }
}

impl Configuration {
    /// The parameters of a zone with the defaults of the installation filled in.
    pub(crate) fn parameters(&self, zone: &Zone) -> ControlParameters {
        let settings = &self.settings;
        let or = |own: Option<i32>, default: i32| i64::from(own.unwrap_or(default));
        ControlParameters {
            hysteresis_k: zone.hysteresis_k.unwrap_or(settings.default_hysteresis_k),
            min_on_seconds: or(zone.min_on_seconds, settings.default_min_on_seconds),
            min_off_seconds: or(zone.min_off_seconds, settings.default_min_off_seconds),
            sensor_timeout_seconds: or(
                zone.sensor_timeout_seconds,
                settings.default_sensor_timeout_seconds,
            ),
            temperature_offset_k: zone.temperature_offset_k.unwrap_or(Decimal::new(0, -2)),
            window_resume_delay_seconds: or(
                zone.window_resume_delay_seconds,
                settings.default_window_resume_delay_seconds,
            ),
            solar_setback_max_k: zone
                .solar_setback_max_k
                .unwrap_or(settings.default_solar_setback_max_k),
            valve_protection_enabled: zone.valve_protection_enabled,
            valve_protection_duration_minutes: zone.valve_protection_duration_minutes.into(),
            pi_enabled: zone.pi_enabled,
            pi_gain_per_k: zone.pi_gain_per_k,
            pi_integral_time_minutes: zone.pi_integral_time_minutes.into(),
            pi_min_on_seconds: zone.pi_min_on_seconds.into(),
            pi_min_off_seconds: zone.pi_min_off_seconds.into(),
            pi_surplus_decay_factor: zone.pi_surplus_decay_factor,
            pi_integral_separation_k: zone.pi_integral_separation_k,
            pi_feedforward_enabled: zone.pi_feedforward_enabled,
            pi_feedforward_gain: zone.pi_feedforward_gain,
            pi_feedforward_smoothing_hours: zone.pi_feedforward_smoothing_hours.into(),
            pi_pulse_guard_enabled: zone.pi_pulse_guard_enabled,
        }
    }

    pub(crate) fn has_capability(&self, device_id: i64, capability: &str) -> bool {
        self.devices
            .get(&device_id)
            .is_some_and(|device| device.capabilities.contains(capability))
    }

    /// The emergency profile and setpoint of a zone.
    pub(crate) fn emergency_policy(
        &self,
        zone: &Zone,
    ) -> Result<(&SensorFailureProfile, Decimal), RuleError> {
        let settings = &self.settings;
        let chosen = zone
            .sensor_failure_profile_id
            .or(settings.sensor_failure_default_profile_id);
        let profile = match chosen {
            Some(id) => self.profiles.get(&id),
            None => self
                .profiles
                .values()
                .find(|profile| profile.name == DEFAULT_PROFILE_NAME),
        };
        Ok((
            profile.ok_or(RuleError("there is no profile for emergency operation"))?,
            zone.sensor_failure_emergency_setpoint_c
                .unwrap_or(settings.sensor_failure_default_emergency_setpoint_c),
        ))
    }

    /// The actuators emergency operation acts on. A valve that is only read is left alone; a
    /// device that is both a switch and a thermostat counts as a switch.
    pub(crate) fn emergency_actuators<'a>(
        &'a self,
        zone: &'a Zone,
    ) -> impl Iterator<Item = (&'a ZoneDevice, &'a Device, ActuatorKind)> {
        zone.devices_as(DeviceRole::Actuator)
            .filter(|assignment| assignment.thermostat_mode != ThermostatMode::ReadingOnly)
            .filter_map(|assignment| {
                let device = self.devices.get(&assignment.device_id)?;
                let kind = if device.capabilities.contains("switch") {
                    ActuatorKind::Switch
                } else if device.capabilities.contains("thermostat") {
                    ActuatorKind::Thermostat
                } else {
                    return None;
                };
                Some((assignment, device, kind))
            })
    }

    pub(crate) fn actuator_profiles(&self, zone: &Zone) -> Vec<ActuatorProfile> {
        zone.devices_as(DeviceRole::Actuator)
            .map(|assignment| ActuatorProfile {
                switched_by_us: assignment.thermostat_mode == ThermostatMode::Controlled,
                has_switch: self.has_capability(assignment.device_id, "switch"),
                has_thermostat: self.has_capability(assignment.device_id, "thermostat"),
            })
            .collect()
    }
}
