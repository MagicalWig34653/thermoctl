//! The publisher's database side (`thermoctl_devices::publish::Store`): loads and saves rows,
//! the rules stay in `thermoctl-devices` and `thermoctl-control`.
//!
//! A transaction is opened at the first access and closed by `commit`, so none is open while the
//! publisher waits for the network.

use std::collections::{BTreeMap, BTreeSet};

use jiff::{SignedDuration, Timestamp};
use thermoctl_control::config::ThermostatMode;
use thermoctl_control::emergency::cycle::{CurvePoint, CycleProfile, OutdoorSample};
use thermoctl_control::schedule::{resolved_setpoint, running_override, running_vacation};
use thermoctl_control::sensor::{FUTURE_TOLERANCE_SECONDS, sensor_state};
use thermoctl_db::models::{
    ActorSource, ActuatorDecision, ActuatorEmergencyState, AuditEvent, ChannelKind, ControlProbe,
    ControllerChannel, Device, DeviceCapability, DeviceCapabilityLink, DeviceCommand,
    DeviceProperty, DevicePropertyValue, DeviceRole, Integration, IntegrationFunction,
    IntegrationFunctionZone, Measurement, SensorFailureCurvePoint, SensorFailureProfile,
    SetpointMode, Setting, ShadowDecision, Zone, ZoneDevice, ZoneSensorFailureState, ZoneState,
    ZoneTemperatureSource,
};
use thermoctl_db::{Db, Query, Tx, rules};
use thermoctl_devices::classes::PropertyDescription;
use thermoctl_devices::parameters::PARAMETERS;
use thermoctl_devices::publish::store::{self as port, Store};
use thermoctl_types::{Decimal, SensorStatus};

use crate::convert::{civil, civil_option, code, instant, instant_option, parse, parse_option};
use crate::error::{AppError, Result};
use crate::load::{self, LoadedConfiguration, Lookups};
use crate::log::{self, Level};
use crate::next_switch::next_switch;
use crate::notices;

const COMMAND_LOGGER: &str = "thermoctl.services.device_commands";
const PUBLISHING_LOGGER: &str = "thermoctl.services.publishing";
const DEFAULT_PROFILE_NAME: &str = "Notbetrieb Vorgabe";
const PERSON_IN_REASON: usize = 80;

pub struct DbStore<'a> {
    db: &'a Db,
    tx: Option<Tx<'static>>,
    base_topic: String,
    holder: String,
}

impl<'a> DbStore<'a> {
    pub fn new(db: &'a Db, base_topic: &str, holder: &str) -> Self {
        Self {
            db,
            tx: None,
            base_topic: base_topic.to_owned(),
            holder: holder.to_owned(),
        }
    }

    /// Goes on in a transaction that is already open.
    pub fn resume(db: &'a Db, tx: Tx<'static>, base_topic: &str, holder: &str) -> Self {
        let mut store = Self::new(db, base_topic, holder);
        store.tx = Some(tx);
        store
    }

    async fn tx(&mut self) -> Result<&mut Tx<'static>> {
        if self.tx.is_none() {
            self.tx = Some(self.db.begin_for_writing().await?);
        }
        self.tx
            .as_mut()
            .ok_or_else(|| AppError::data("no transaction"))
    }

    async fn configuration(&mut self) -> Result<LoadedConfiguration> {
        let base_topic = self.base_topic.clone();
        load::configuration(self.tx().await?, &base_topic)
            .await?
            .ok_or_else(|| AppError::data("the setup is not finished"))
    }

    async fn write_command(&mut self, command: &port::Command) -> Result<()> {
        let mut savepoint = self.tx().await?.savepoint().await?;
        let source = savepoint
            .first(Query::<ActorSource>::new().eq("code", command.source.as_str()))
            .await?
            .ok_or_else(|| AppError::data(format!("unknown source {}", command.source)))?;
        let outcomes = load::lookups(&mut savepoint).await?.command_outcome;
        let outcome_id = Lookups::id(&outcomes, command.outcome.code())
            .ok_or_else(|| AppError::data("unknown command outcome"))?;
        let mut row = DeviceCommand::new(
            civil(command.sent_at),
            source.id,
            command.zone_name.clone(),
            command.device_name.clone(),
            command.command.to_owned(),
            command.payload.clone(),
            outcome_id,
        );
        row.zone_id = Some(command.zone_id);
        row.device_id = Some(command.device_id);
        row.error = command.error.clone();
        row.reason = Some(command.reason.clone());
        savepoint.insert(&row).await?;
        savepoint.commit().await?;
        Ok(())
    }

    async fn write_decision(&mut self, decision: &port::Decision) -> Result<()> {
        let mut row = ActuatorDecision::new(
            decision.zone_name.clone(),
            decision.device_name.clone(),
            civil(decision.decided_at),
            decision.action.clone(),
            decision.reason_code.clone(),
            decision.reason.clone(),
            false,
            decision.profile_version,
        );
        row.episode_id = decision.episode_id;
        row.zone_device_id = Some(decision.zone_device_id);
        row.phase = decision.phase.map(code);
        row.phase_deadline_at = civil_option(decision.phase_deadline_at);
        row.cycle_source = decision.cycle_source.map(code);
        row.on_seconds = decision.on_seconds;
        row.off_seconds = decision.off_seconds;
        row.outdoor_c = decision.outdoor_c;
        let mut savepoint = self.tx().await?.savepoint().await?;
        savepoint.insert(&row).await?;
        savepoint.commit().await?;
        Ok(())
    }

    async fn write_notice(&mut self, notice: &port::Notice) -> Result<()> {
        let notice = notices::Notice {
            key: notice.key.clone(),
            severity: notice.severity,
            title: notice.title.clone(),
            text: notice.text.clone(),
            kind: notice.kind,
        };
        let mut savepoint = self.tx().await?.savepoint().await?;
        let setting = savepoint.get::<Setting>(1).await?;
        notices::audit(&mut savepoint, &notice, setting.as_ref()).await?;
        savepoint.commit().await?;
        Ok(())
    }
}

fn number(value: impl ToString) -> String {
    value.to_string()
}

/// The effective control parameters as text (`domain/zone_settings.control_parameters`).
fn parameters(zone: &Zone, setting: &Setting) -> BTreeMap<String, String> {
    PARAMETERS
        .iter()
        .filter_map(|description| {
            let text = match description.name {
                "hysteresis_k" => number(zone.hysteresis_k.unwrap_or(setting.default_hysteresis_k)),
                "min_on_seconds" => number(
                    zone.min_on_seconds
                        .unwrap_or(setting.default_min_on_seconds),
                ),
                "min_off_seconds" => number(
                    zone.min_off_seconds
                        .unwrap_or(setting.default_min_off_seconds),
                ),
                "sensor_timeout_seconds" => number(
                    zone.sensor_timeout_seconds
                        .unwrap_or(setting.default_sensor_timeout_seconds),
                ),
                "temperature_offset_k" => number(
                    zone.temperature_offset_k
                        .unwrap_or_else(|| Decimal::new(0, -2)),
                ),
                "window_resume_delay_seconds" => number(
                    zone.window_resume_delay_seconds
                        .unwrap_or(setting.default_window_resume_delay_seconds),
                ),
                "solar_setback_max_k" => number(
                    zone.solar_setback_max_k
                        .unwrap_or(setting.default_solar_setback_max_k),
                ),
                "valve_protection_enabled" => number(zone.valve_protection_enabled),
                "valve_protection_interval_days" => number(zone.valve_protection_interval_days),
                "valve_protection_duration_minutes" => {
                    number(zone.valve_protection_duration_minutes)
                }
                "pi_enabled" => number(zone.pi_enabled),
                "pi_gain_per_k" => number(zone.pi_gain_per_k),
                "pi_integral_time_minutes" => number(zone.pi_integral_time_minutes),
                "pi_min_on_seconds" => number(zone.pi_min_on_seconds),
                "pi_min_off_seconds" => number(zone.pi_min_off_seconds),
                "pi_surplus_decay_factor" => number(zone.pi_surplus_decay_factor),
                "pi_integral_separation_k" => number(zone.pi_integral_separation_k),
                "pi_feedforward_enabled" => number(zone.pi_feedforward_enabled),
                "pi_feedforward_gain" => number(zone.pi_feedforward_gain),
                "pi_feedforward_smoothing_hours" => number(zone.pi_feedforward_smoothing_hours),
                "pi_pulse_guard_enabled" => number(zone.pi_pulse_guard_enabled),
                _ => return None,
            };
            Some((description.name.to_owned(), text))
        })
        .collect()
}

fn not_after(now: Timestamp) -> Result<thermoctl_db::DateTime> {
    let limit = now
        .checked_add(SignedDuration::from_secs(FUTURE_TOLERANCE_SECONDS))
        .map_err(|_| AppError::data("time out of range"))?;
    Ok(civil(limit))
}

/// The newest reading of a capability that is not in the future.
async fn newest_measurement(
    tx: &mut Tx<'_>,
    device_id: i64,
    capability: &str,
    numeric_only: bool,
    now: Timestamp,
) -> Result<Option<Measurement>> {
    let Some(capability) = tx
        .first(Query::<DeviceCapability>::new().eq("code", capability))
        .await?
    else {
        return Ok(None);
    };
    let mut query = Query::<Measurement>::new()
        .eq("device_id", device_id)
        .eq("capability_id", capability.id)
        .le("measured_at", not_after(now)?);
    if numeric_only {
        query = query.not_null("value_numeric");
    }
    Ok(tx
        .first(query.descending("measured_at").descending("id").limit(1))
        .await?)
}

async fn setting(tx: &mut Tx<'_>) -> Result<Setting> {
    tx.get::<Setting>(1)
        .await?
        .ok_or_else(|| AppError::data("the setup is not finished"))
}

async fn outdoor(
    tx: &mut Tx<'_>,
    setting: &Setting,
    now: Timestamp,
) -> Result<Option<Measurement>> {
    match setting.outdoor_temperature_source_device_id {
        Some(device_id) => newest_measurement(tx, device_id, "temperature", false, now).await,
        None => Ok(None),
    }
}

async fn actuator_zone_names(tx: &mut Tx<'_>, device_id: i64) -> Result<Vec<(i64, String)>> {
    let Some(role) = tx
        .first(Query::<DeviceRole>::new().eq("code", "actuator"))
        .await?
    else {
        return Ok(Vec::new());
    };
    let rows = tx
        .select(
            Query::<ZoneDevice>::new()
                .eq("device_id", device_id)
                .eq("device_role_id", role.id),
        )
        .await?;
    let zones = tx
        .select(
            Query::<Zone>::new()
                .ascending("display_name")
                .ascending("id"),
        )
        .await?;
    Ok(zones
        .into_iter()
        .flat_map(|zone| {
            let times = rows.iter().filter(|row| row.zone_id == zone.id).count();
            std::iter::repeat_n((zone.id, zone.display_name), times)
        })
        .collect())
}

async fn load_device(tx: &mut Tx<'_>, device_id: i64) -> Result<Option<port::Device>> {
    let Some(row) = tx.get::<Device>(device_id).await? else {
        return Ok(None);
    };
    let integration = tx
        .get::<Integration>(row.integration_id)
        .await?
        .map(|i| i.code)
        .unwrap_or_default();
    let lookups = load::lookups(tx).await?;
    let capabilities = tx
        .select(Query::<DeviceCapabilityLink>::new().eq("device_id", device_id))
        .await?
        .into_iter()
        .filter_map(|link| lookups.capability.get(&link.capability_id).cloned())
        .collect();
    let mut properties = Vec::new();
    for property in tx
        .select(
            Query::<DeviceProperty>::new()
                .eq("device_id", device_id)
                .ascending("id"),
        )
        .await?
    {
        let values = tx
            .select(
                Query::<DevicePropertyValue>::new()
                    .eq("property_id", property.id)
                    .ascending("sort_order")
                    .ascending("id"),
            )
            .await?
            .into_iter()
            .map(|v| v.value)
            .collect();
        properties.push(port::Property {
            description: PropertyDescription {
                name: property.name,
                value_type: property.value_type,
                unit: property.unit,
                min_value: property.min_value,
                max_value: property.max_value,
                is_readable: property.is_readable,
                is_writable: property.is_writable,
                values,
            },
            last_value_text: property.last_value_text,
            last_value_number: property.last_value_number,
            last_value_at: instant_option(property.last_value_at)?,
        });
    }
    let mut is_controller = false;
    for assignment in tx
        .select(Query::<ZoneDevice>::new().eq("device_id", device_id))
        .await?
    {
        is_controller |= lookups
            .role
            .get(&assignment.device_role_id)
            .map(String::as_str)
            == Some("controller");
    }
    Ok(Some(port::Device {
        id: row.id,
        external_id: row.external_id,
        is_external_zigbee: row.is_external_zigbee,
        name: row.display_name,
        integration,
        capabilities,
        properties,
        actuator_zones: actuator_zone_names(tx, device_id).await?,
        is_controller,
    }))
}

async fn channel_value(
    tx: &mut Tx<'_>,
    channel: &ControllerChannel,
    kind: &str,
    now: Timestamp,
    loaded: &mut Option<LoadedConfiguration>,
    base_topic: &str,
) -> Result<Option<port::ChannelValue>> {
    use port::ChannelValue::{Number, Text};
    if kind == "fixed" {
        return Ok(channel
            .fixed_number
            .map(Number)
            .or_else(|| channel.fixed_text.clone().map(Text)));
    }
    let sensor = match kind {
        "sensor_temperature" => Some("temperature"),
        "sensor_humidity" => Some("humidity"),
        _ => None,
    };
    if let (Some(capability), Some(source)) = (sensor, channel.source_device_id) {
        let reading = newest_measurement(tx, source, capability, true, now).await?;
        return Ok(reading.and_then(|r| r.value_numeric).map(Number));
    }
    let Some(zone_id) = channel.zone_id else {
        return Ok(None);
    };
    match kind {
        "zone_temperature" => Ok(tx
            .first(Query::<ZoneState>::new().eq("zone_id", zone_id))
            .await?
            .and_then(|state| state.temperature_c)
            .map(Number)),
        "zone_setpoint" => {
            if loaded.is_none() {
                *loaded = load::configuration(tx, base_topic).await?;
            }
            let Some(loaded) = loaded else {
                return Ok(None);
            };
            Ok(setpoint(tx, loaded, zone_id, now)
                .await?
                .map(|s| Number(s.temperature_c)))
        }
        _ => Ok(None),
    }
}

async fn setpoint(
    tx: &mut Tx<'_>,
    loaded: &LoadedConfiguration,
    zone_id: i64,
    now: Timestamp,
) -> Result<Option<thermoctl_control::schedule::Setpoint>> {
    let Some(zone) = loaded.core_zones.get(&zone_id) else {
        return Ok(None);
    };
    let overrides = load::overrides(tx, now).await?;
    let vacations = load::vacations(tx, now).await?;
    Ok(Some(resolved_setpoint(
        &loaded.configuration,
        zone,
        running_override(&overrides, zone_id, now),
        running_vacation(&vacations, now),
        now,
    )))
}

/// The stored setpoint of the frost mode; a missing or zero value means 16 °C.
async fn frost_protection(tx: &mut Tx<'_>, setting: &Setting, zone_id: i64) -> Result<Decimal> {
    let stored = tx
        .first(
            Query::<thermoctl_db::models::ZoneSetpoint>::new()
                .eq("zone_id", zone_id)
                .eq("setpoint_mode_id", setting.frost_protection_mode_id),
        )
        .await?
        .map(|row| row.temperature_c)
        .filter(|value| !value.is_zero());
    Ok(stored.unwrap_or_else(|| Decimal::new(160, -1)))
}

async fn newest_decision(
    tx: &mut Tx<'_>,
    query: Query<ShadowDecision>,
) -> Result<Option<ShadowDecision>> {
    Ok(tx
        .first(query.descending("decided_at").descending("id").limit(1))
        .await?)
}

/// When the verdict last changed, not when it was last computed.
async fn last_switch(tx: &mut Tx<'_>, zone_id: i64) -> Result<Option<Timestamp>> {
    let mut latest: Option<ShadowDecision> = None;
    for heating in [true, false] {
        let flipped = Query::<ShadowDecision>::new()
            .eq("zone_id", zone_id)
            .eq("would_heat", heating)
            .eq("previous_would_heat", !heating);
        if let Some(row) = newest_decision(tx, flipped).await?
            && latest
                .as_ref()
                .is_none_or(|l| (row.decided_at, row.id) > (l.decided_at, l.id))
        {
            latest = Some(row);
        }
    }
    latest.map(|row| instant(row.decided_at)).transpose()
}

/// `domain/integration_functions.published_config(MATTER)` as compact JSON.
async fn matter(tx: &mut Tx<'_>) -> Result<String> {
    // Code, whether it is per room, and the default; sorted by code.
    const FUNCTIONS: [(&str, bool, bool); 8] = [
        ("armed", false, false),
        ("boost", true, false),
        ("outdoor_temperature", false, true),
        ("sensor_fault", true, false),
        ("temperature", true, false),
        ("thermostat", true, true),
        ("window_alarm", true, false),
        ("window_contact", true, true),
    ];
    let zones = tx.select(Query::<Zone>::new().ascending("id")).await?;
    let plant: BTreeMap<String, bool> = tx
        .select(Query::<IntegrationFunction>::new().eq("integration", "matter"))
        .await?
        .into_iter()
        .map(|row| (row.function, row.enabled))
        .collect();
    let rooms: BTreeMap<(String, i64), bool> = tx
        .select(Query::<IntegrationFunctionZone>::new().eq("integration", "matter"))
        .await?
        .into_iter()
        .map(|row| ((row.function, row.zone_id), row.enabled))
        .collect();
    let contact_role = tx
        .first(Query::<DeviceRole>::new().eq("code", "window_contact"))
        .await?;
    let with_contact: BTreeSet<i64> = match contact_role {
        Some(role) => tx
            .select(Query::<ZoneDevice>::new().eq("device_role_id", role.id))
            .await?
            .into_iter()
            .map(|row| row.zone_id)
            .collect(),
        None => BTreeSet::new(),
    };
    // Python only asks whether a temperature capability exists at all, not which device has it.
    let temperature_known = tx
        .first(Query::<DeviceCapability>::new().eq("code", "temperature"))
        .await?
        .is_some();
    let with_source: BTreeSet<i64> = tx
        .select(Query::<ZoneTemperatureSource>::new())
        .await?
        .into_iter()
        .filter(|_| temperature_known)
        .map(|row| row.zone_id)
        .collect();
    let outdoor_known = tx
        .get::<Setting>(1)
        .await?
        .is_some_and(|s| s.outdoor_temperature_source_device_id.is_some());

    let mut by_zone: BTreeMap<i64, Vec<&str>> = zones.iter().map(|z| (z.id, Vec::new())).collect();
    let mut whole = Vec::new();
    for (function, per_room, default) in FUNCTIONS {
        let enabled = plant.get(function).copied().unwrap_or(default);
        if !per_room {
            if enabled && (function != "outdoor_temperature" || outdoor_known) {
                whole.push(function);
            }
            continue;
        }
        for zone in &zones {
            let enabled = rooms
                .get(&(function.to_owned(), zone.id))
                .copied()
                .unwrap_or(enabled);
            let available = function != "window_contact"
                || (!with_contact.contains(&zone.id)
                    && zone.window_temp_drop_detection_enabled
                    && with_source.contains(&zone.id));
            if enabled && available {
                by_zone.entry(zone.id).or_default().push(function);
            }
        }
    }
    let quoted = |codes: &[&str]| {
        let inner: Vec<String> = codes.iter().map(|c| format!("\"{c}\"")).collect();
        format!("[{}]", inner.join(","))
    };
    let zone_entries: Vec<String> = zones
        .iter()
        .map(|z| format!("\"{}\":{}", z.id, quoted(&by_zone[&z.id])))
        .collect();
    Ok(format!(
        "{{\"version\":1,\"zones\":{{{}}},\"plant\":{}}}",
        zone_entries.join(","),
        quoted(&whole)
    ))
}

fn short(person: &str) -> String {
    if person.chars().count() <= PERSON_IN_REASON {
        return person.to_owned();
    }
    let head: String = person.chars().take(PERSON_IN_REASON - 1).collect();
    format!("{head}…")
}

fn outcome_of(code: Option<&str>) -> Option<port::Outcome> {
    use port::Outcome::{Executed, Failed, NoCommand, Suppressed};
    [Executed, Suppressed, Failed, NoCommand]
        .into_iter()
        .find(|outcome| Some(outcome.code()) == code)
}

fn log_command(command: &port::Command) {
    if command.outcome != port::Outcome::Executed {
        return;
    }
    match command.command {
        "setpoint" => {
            let target = serde_json::from_str::<serde_json::Value>(&command.payload)
                .ok()
                .and_then(|v| v.get("occupied_heating_setpoint").map(ToString::to_string));
            log::write(
                Level::Info,
                PUBLISHING_LOGGER,
                "Selbstregelndes Ventil gestellt",
                &[
                    ("zone_id", command.zone_id.into()),
                    ("geraet", command.device_name.clone().into()),
                    ("sollwert", target.into()),
                    ("begründung", command.reason.clone().into()),
                ],
            );
        }
        "switch" => {
            let on = command.payload.contains("\"ON\"") || command.payload.contains("\"onoff\":1");
            log::write(
                Level::Info,
                PUBLISHING_LOGGER,
                "Aktor geschaltet",
                &[
                    ("zone_id", command.zone_id.into()),
                    ("geraet", command.device_name.clone().into()),
                    ("zustand", if on { "an" } else { "aus" }.into()),
                    ("begründung", command.reason.clone().into()),
                ],
            );
        }
        _ => {}
    }
}

impl Store for DbStore<'_> {
    type Error = AppError;

    async fn settings(&mut self) -> Result<Option<port::Settings>> {
        Ok(self
            .tx()
            .await?
            .get::<Setting>(1)
            .await?
            .map(|s| port::Settings {
                control_armed: s.control_armed,
                shadow_interval_seconds: s.shadow_interval_seconds,
            }))
    }

    async fn is_leader(&mut self) -> Result<bool> {
        let holder = self.holder.clone();
        Ok(rules::is_leader(self.tx().await?, &holder).await?)
    }

    async fn commit(&mut self) -> Result<()> {
        match self.tx.take() {
            Some(tx) => Ok(tx.commit().await?),
            None => Ok(()),
        }
    }

    async fn zones(&mut self) -> Result<Vec<port::Zone>> {
        let tx = self.tx().await?;
        let lookups = load::lookups(tx).await?;
        Ok(tx
            .select(Query::<Zone>::new().ascending("id"))
            .await?
            .into_iter()
            .map(|z| port::Zone {
                id: z.id,
                name: z.display_name,
                operating_mode: lookups
                    .operating_mode
                    .get(&z.operating_mode_id)
                    .cloned()
                    .unwrap_or_default(),
            })
            .collect())
    }

    async fn modes(&mut self) -> Result<Vec<port::Mode>> {
        Ok(self
            .tx()
            .await?
            .select(
                Query::<SetpointMode>::new()
                    .ascending("sort_order")
                    .ascending("id"),
            )
            .await?
            .into_iter()
            .map(|m| port::Mode {
                id: m.id,
                name: m.name,
            })
            .collect())
    }

    async fn deleted_zones(&mut self) -> Result<BTreeSet<i64>> {
        Ok(self
            .tx()
            .await?
            .select(
                Query::<AuditEvent>::new()
                    .eq("object_type", "zone")
                    .eq("action", "delete"),
            )
            .await?
            .into_iter()
            .filter_map(|e| e.object_id?.trim().parse().ok())
            .collect())
    }

    async fn zone_view(&mut self, zone_id: i64, now: Timestamp) -> Result<port::ZoneView> {
        let loaded = self.configuration().await?;
        let tx = self.tx().await?;
        let zone = loaded
            .zones
            .iter()
            .find(|z| z.id == zone_id)
            .ok_or_else(|| AppError::data("the zone is gone"))?;
        let state = tx
            .first(Query::<ZoneState>::new().eq("zone_id", zone_id))
            .await?;
        let resolved = setpoint(tx, &loaded, zone_id, now)
            .await?
            .ok_or_else(|| AppError::data("the zone is gone"))?;
        let core = &loaded.core_zones[&zone_id];
        let schedule_zone = jiff::tz::TimeZone::get(&loaded.setting.timezone)
            .map_err(|_| AppError::data("unknown time zone"))?;
        let latest = newest_decision(tx, Query::new().eq("zone_id", zone_id)).await?;
        let mode_setpoints = tx
            .select(Query::<thermoctl_db::models::ZoneSetpoint>::new().eq("zone_id", zone_id))
            .await?
            .into_iter()
            .map(|row| (row.setpoint_mode_id, row.temperature_c))
            .collect();
        Ok(port::ZoneView {
            temperature_c: state.as_ref().and_then(|s| s.temperature_c),
            sensor_status: state
                .as_ref()
                .and_then(|s| loaded.lookups.sensor_status.get(&s.sensor_status_id))
                .cloned(),
            window_open: state.as_ref().is_some_and(|s| s.window_open == Some(true)),
            window_open_by_temperature: state
                .as_ref()
                .is_some_and(|s| s.window_open_by_temperature),
            setpoint_c: resolved.temperature_c,
            setpoint_reason: resolved.reason,
            frost_protection_c: frost_protection(tx, &loaded.setting, zone_id).await?,
            next_switch: next_switch(&core.schedule, now, &schedule_zone),
            override_active: running_override(&load::overrides(tx, now).await?, zone_id, now)
                .is_some(),
            latest_decision: latest.map(|d| (d.would_heat, d.reason)),
            last_switch: last_switch(tx, zone_id).await?,
            mode_setpoints,
            parameters: parameters(zone, &loaded.setting),
        })
    }

    async fn outdoor_temperature(&mut self, now: Timestamp) -> Result<Option<Decimal>> {
        let tx = self.tx().await?;
        let setting = setting(tx).await?;
        Ok(outdoor(tx, &setting, now)
            .await?
            .and_then(|m| m.value_numeric))
    }

    async fn actuators(&mut self, zone_id: i64) -> Result<Vec<port::Actuator>> {
        let tx = self.tx().await?;
        let Some(role) = tx
            .first(Query::<DeviceRole>::new().eq("code", "actuator"))
            .await?
        else {
            return Ok(Vec::new());
        };
        let rows = tx
            .select(
                Query::<ZoneDevice>::new()
                    .eq("zone_id", zone_id)
                    .eq("device_role_id", role.id)
                    .ascending("sort_order")
                    .ascending("id"),
            )
            .await?;
        let mut actuators = Vec::new();
        for row in rows {
            let thermostat_mode: ThermostatMode = parse(&row.thermostat_mode)?;
            if let Some(device) = load_device(tx, row.device_id).await? {
                actuators.push(port::Actuator {
                    zone_device_id: row.id,
                    thermostat_mode,
                    device,
                });
            }
        }
        Ok(actuators)
    }

    async fn device(&mut self, device_id: i64) -> Result<Option<port::Device>> {
        load_device(self.tx().await?, device_id).await
    }

    async fn external_devices(&mut self, prefix: &str) -> Result<Vec<i64>> {
        Ok(self
            .tx()
            .await?
            .select(Query::<Device>::new().eq("is_external_zigbee", true))
            .await?
            .into_iter()
            .filter(|d| d.external_id.starts_with(prefix))
            .map(|d| d.id)
            .collect())
    }

    async fn write_channels(&mut self, now: Timestamp) -> Result<Vec<port::WriteChannel>> {
        let base_topic = self.base_topic.clone();
        let tx = self.tx().await?;
        let kinds: BTreeMap<i64, String> = tx
            .select(Query::<ChannelKind>::new())
            .await?
            .into_iter()
            .map(|k| (k.id, k.code))
            .collect();
        let rows = tx
            .select(
                Query::<ControllerChannel>::new()
                    .eq("direction", "write")
                    .ascending("id"),
            )
            .await?;
        let mut loaded = None;
        let mut channels = Vec::new();
        for row in rows {
            let Some(kind) = kinds.get(&row.kind_id) else {
                continue;
            };
            let value = channel_value(tx, &row, kind, now, &mut loaded, &base_topic).await?;
            channels.push(port::WriteChannel {
                id: row.id,
                device_id: row.device_id,
                property_name: row.property_name,
                kind: kind.clone(),
                value,
            });
        }
        Ok(channels)
    }

    async fn failure_states(&mut self) -> Result<BTreeMap<i64, port::FailureState>> {
        Ok(self
            .tx()
            .await?
            .select(Query::<ZoneSensorFailureState>::new())
            .await?
            .into_iter()
            .map(|row| {
                (
                    row.zone_id,
                    port::FailureState {
                        episode_id: row.episode_id,
                        emergency: matches!(row.stage.as_str(), "notbetrieb" | "rueckkehrpruefung"),
                        on_replacement: row.stage == "ersatzquelle",
                    },
                )
            })
            .collect())
    }

    async fn emergency_inputs(
        &mut self,
        zone_id: i64,
        now: Timestamp,
    ) -> Result<port::EmergencyInputs> {
        let tx = self.tx().await?;
        let setting = setting(tx).await?;
        let zone = tx
            .get::<Zone>(zone_id)
            .await?
            .ok_or_else(|| AppError::data("the zone is gone"))?;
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
        .ok_or_else(|| AppError::data("there is no profile for emergency operation"))?;
        let curve_points = tx
            .select(
                Query::<SensorFailureCurvePoint>::new()
                    .eq("profile_id", profile.id)
                    .ascending("outdoor_c")
                    .ascending("id"),
            )
            .await?
            .into_iter()
            .map(|p| CurvePoint {
                outdoor_c: p.outdoor_c,
                on_seconds: p.on_seconds,
                off_seconds: p.off_seconds,
            })
            .collect();
        let reading = outdoor(tx, &setting, now).await?;
        let measured_at = instant_option(reading.as_ref().map(|r| r.measured_at))?;
        let status = sensor_state(measured_at, now, setting.default_sensor_timeout_seconds);
        Ok(port::EmergencyInputs {
            setpoint_c: zone
                .sensor_failure_emergency_setpoint_c
                .unwrap_or(setting.sensor_failure_default_emergency_setpoint_c),
            profile: CycleProfile {
                fixed_on_seconds: profile.fixed_on_seconds,
                fixed_off_seconds: profile.fixed_off_seconds,
                warm_restart_hysteresis_k: profile.warm_restart_hysteresis_k,
                curve_points,
            },
            profile_version: profile.version,
            outdoor: OutdoorSample {
                value_c: reading.and_then(|r| r.value_numeric),
                usable: status == SensorStatus::Ok,
            },
            min_on_seconds: zone
                .min_on_seconds
                .unwrap_or(setting.default_min_on_seconds),
            min_off_seconds: zone
                .min_off_seconds
                .unwrap_or(setting.default_min_off_seconds),
        })
    }

    async fn emergency_row(&mut self, zone_device_id: i64) -> Result<Option<port::EmergencyRow>> {
        let Some(row) = self
            .tx()
            .await?
            .first(Query::<ActuatorEmergencyState>::new().eq("zone_device_id", zone_device_id))
            .await?
        else {
            return Ok(None);
        };
        Ok(Some(port::EmergencyRow {
            zone_device_id,
            armed_episode_id: row.armed_episode_id,
            phase: parse_option(row.phase.as_deref())?,
            phase_deadline_at: instant_option(row.phase_deadline_at)?,
            on_seconds: row.on_seconds,
            off_seconds: row.off_seconds,
            cycle_source: parse_option(row.cycle_source.as_deref())?,
            warm_locked: row.warm_locked,
            handover_attempted_at: instant_option(row.handover_attempted_at)?,
            handover_result: outcome_of(row.handover_result.as_deref()),
            handover_previous_operating_mode: row.handover_previous_operating_mode,
            restore_attempted_at: instant_option(row.restore_attempted_at)?,
            restore_result: outcome_of(row.restore_result.as_deref()),
            last_successful_command_state: row.last_successful_command_state,
            last_successful_command_at: instant_option(row.last_successful_command_at)?,
            profile_version: row.profile_version,
        }))
    }

    async fn save_emergency_row(&mut self, saved: &port::EmergencyRow) -> Result<()> {
        let tx = self.tx().await?;
        let before = tx
            .first(
                Query::<ActuatorEmergencyState>::new().eq("zone_device_id", saved.zone_device_id),
            )
            .await?
            .ok_or_else(|| AppError::data("the emergency row is gone"))?;
        let mut after = before.clone();
        after.armed_episode_id = saved.armed_episode_id;
        after.phase = saved.phase.map(code);
        after.phase_deadline_at = civil_option(saved.phase_deadline_at);
        after.on_seconds = saved.on_seconds;
        after.off_seconds = saved.off_seconds;
        after.cycle_source = saved.cycle_source.map(code);
        after.warm_locked = saved.warm_locked;
        after.handover_attempted_at = civil_option(saved.handover_attempted_at);
        after.handover_result = saved.handover_result.map(|o| o.code().to_owned());
        after.handover_previous_operating_mode = saved.handover_previous_operating_mode.clone();
        after.restore_attempted_at = civil_option(saved.restore_attempted_at);
        after.restore_result = saved.restore_result.map(|o| o.code().to_owned());
        after.last_successful_command_state = saved.last_successful_command_state;
        after.last_successful_command_at = civil_option(saved.last_successful_command_at);
        tx.update(&before, &after).await?;
        Ok(())
    }

    async fn last_executed_switch(
        &mut self,
        device_id: i64,
    ) -> Result<Option<(Timestamp, String)>> {
        let tx = self.tx().await?;
        let outcomes = load::lookups(tx).await?.command_outcome;
        let Some(executed) = Lookups::id(&outcomes, "executed") else {
            return Ok(None);
        };
        let row = tx
            .first(
                Query::<DeviceCommand>::new()
                    .eq("device_id", device_id)
                    .eq("command", "switch")
                    .eq("outcome_id", executed)
                    .descending("sent_at")
                    .descending("id")
                    .limit(1),
            )
            .await?;
        row.map(|r| Ok((instant(r.sent_at)?, r.payload)))
            .transpose()
    }

    async fn probe(
        &mut self,
        zone_id: i64,
        device_id: i64,
        now: Timestamp,
    ) -> Result<Option<(port::Probe, i64)>> {
        let tx = self.tx().await?;
        let row = tx
            .first(
                Query::<ControlProbe>::new()
                    .eq("device_id", device_id)
                    .eq("zone_id", zone_id)
                    .le("started_at", civil(now))
                    .descending("started_at")
                    .descending("id")
                    .limit(1),
            )
            .await?;
        let Some(row) = row else {
            return Ok(None);
        };
        let setting = setting(tx).await?;
        let zone = tx
            .get::<Zone>(zone_id)
            .await?
            .ok_or_else(|| AppError::data("the zone is gone"))?;
        let min_off = zone
            .min_off_seconds
            .unwrap_or(setting.default_min_off_seconds)
            .max(zone.pi_min_off_seconds);
        Ok(Some((
            port::Probe {
                id: row.id,
                started_at: instant(row.started_at)?,
                ends_at: instant(row.ends_at)?,
                returned_at: instant_option(row.returned_at)?,
                returned_heating: row.returned_heating,
                person: short(&row.person),
            },
            min_off,
        )))
    }

    async fn save_probe_return(
        &mut self,
        probe_id: i64,
        at: Timestamp,
        heating: bool,
    ) -> Result<()> {
        let tx = self.tx().await?;
        if let Some(before) = tx.get::<ControlProbe>(probe_id).await? {
            let mut after = before.clone();
            after.returned_at = Some(civil(at));
            after.returned_heating = Some(heating);
            tx.update(&before, &after).await?;
        }
        Ok(())
    }

    async fn save_probe_outcome(&mut self, probe_id: i64, outcome: port::Outcome) -> Result<()> {
        let tx = self.tx().await?;
        if let Some(before) = tx.get::<ControlProbe>(probe_id).await? {
            let mut after = before.clone();
            after.switch_outcome = Some(outcome.code().to_owned());
            tx.update(&before, &after).await?;
        }
        Ok(())
    }

    async fn matter_config(&mut self) -> Result<String> {
        matter(self.tx().await?).await
    }

    async fn record_command(&mut self, command: port::Command) {
        log_command(&command);
        if let Err(error) = self.write_command(&command).await {
            log::write(
                Level::Error,
                COMMAND_LOGGER,
                "Schalt-Protokolleintrag konnte nicht geschrieben werden",
                &[
                    ("zone_id", command.zone_id.into()),
                    ("geraet", command.device_name.into()),
                    ("befehl", command.command.into()),
                    ("ergebnis", command.outcome.code().into()),
                    ("error", error.to_string().into()),
                ],
            );
        }
    }

    async fn record_decision(&mut self, decision: port::Decision) {
        if let Err(error) = self.write_decision(&decision).await {
            log::write(
                Level::Error,
                PUBLISHING_LOGGER,
                "Notbetrieb-Entscheidung konnte nicht gespeichert werden",
                &[("error", error.to_string().into())],
            );
        }
    }

    async fn record_notice(&mut self, notice: &port::Notice) {
        if let Err(error) = self.write_notice(notice).await {
            log::write(
                Level::Error,
                PUBLISHING_LOGGER,
                "Störungsmeldung konnte nicht protokolliert werden",
                &[("error", error.to_string().into())],
            );
        }
    }
}
