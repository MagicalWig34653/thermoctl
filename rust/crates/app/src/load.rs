//! Turns database rows into the configuration and the state of the core. Nothing is kept between
//! two cycles: the database stays the only memory, so either language can take over at any time.
//!
//! Only the rows the rules look at are read. Where Python asks for "the newest row that ..." the
//! same question is asked here, so the core sees the row Python would.

use std::collections::{BTreeMap, BTreeSet};

use jiff::{SignedDuration, Timestamp};
use serde_json::{Value, json};
use thermoctl_control::config::Configuration;
use thermoctl_control::schedule::{Override, Vacation};
use thermoctl_control::state::{
    ActuatorState, PastDecision, PiRequest, SensorFailureState, State, ZoneMemory,
    ZoneState as CoreZoneState,
};
use thermoctl_control::{Event, feedforward, sensor, step, window_drop};
use thermoctl_db::models::{
    ActuatorEmergencyState, Device, DeviceCapability, DeviceCapabilityLink, DeviceCommand,
    DeviceRole, Measurement, OperatingMode, PiManualRequest, SchedulePoint,
    SensorFailureCurvePoint, SensorFailureEpisode, SensorFailureProfile,
    SensorFailureSourceComparison, SensorStatus, SetpointMode, Setting, ShadowDecision,
    Vacation as VacationRow, Zone, ZoneDevice, ZoneOverride, ZoneSensorFailureState, ZoneSetpoint,
    ZoneState, ZoneTemperatureSource,
};
use thermoctl_db::{Cond, Op, Query, Tx, Value as Column};
use thermoctl_types::ReasonCode;

use crate::convert::{civil, instant, instant_option, parse, parse_option};
use crate::error::{AppError, Result};

/// The code tables, by id.
#[derive(Debug, Default, Clone)]
pub struct Lookups {
    pub capability: BTreeMap<i64, String>,
    pub role: BTreeMap<i64, String>,
    pub operating_mode: BTreeMap<i64, String>,
    pub sensor_status: BTreeMap<i64, String>,
    pub command_outcome: BTreeMap<i64, String>,
}

impl Lookups {
    pub fn id(map: &BTreeMap<i64, String>, code: &str) -> Option<i64> {
        map.iter().find(|(_, c)| *c == code).map(|(id, _)| *id)
    }
}

pub async fn lookups(tx: &mut Tx<'_>) -> Result<Lookups> {
    macro_rules! table {
        ($table:ty) => {
            tx.select(Query::<$table>::new())
                .await?
                .into_iter()
                .map(|row| (row.id, row.code))
                .collect()
        };
    }
    Ok(Lookups {
        capability: table!(DeviceCapability),
        role: table!(DeviceRole),
        operating_mode: table!(OperatingMode),
        sensor_status: table!(SensorStatus),
        command_outcome: table!(thermoctl_db::models::CommandOutcome),
    })
}

pub struct LoadedConfiguration {
    pub configuration: Configuration,
    pub setting: Setting,
    pub zones: Vec<Zone>,
    /// The same zones as the rules see them.
    pub core_zones: BTreeMap<i64, thermoctl_control::config::Zone>,
    pub devices: BTreeMap<i64, Device>,
    pub capabilities: BTreeMap<i64, BTreeSet<String>>,
    pub zone_devices: Vec<ZoneDevice>,
    pub temperature_sources: BTreeMap<i64, Vec<i64>>,
    pub lookups: Lookups,
}

/// `None` before the setup is finished: there is no settings row.
pub async fn configuration(
    tx: &mut Tx<'_>,
    base_topic: &str,
) -> Result<Option<LoadedConfiguration>> {
    let Some(setting) = tx.get::<Setting>(1).await? else {
        return Ok(None);
    };
    let lookups = lookups(tx).await?;
    let modes = tx
        .select(Query::<SetpointMode>::new().ascending("id"))
        .await?;
    let devices: BTreeMap<i64, Device> = tx
        .select(Query::<Device>::new())
        .await?
        .into_iter()
        .map(|d| (d.id, d))
        .collect();
    let mut capabilities: BTreeMap<i64, BTreeSet<String>> = BTreeMap::new();
    for link in tx.select(Query::<DeviceCapabilityLink>::new()).await? {
        if let Some(code) = lookups.capability.get(&link.capability_id) {
            capabilities
                .entry(link.device_id)
                .or_default()
                .insert(code.clone());
        }
    }
    let profiles = tx.select(Query::<SensorFailureProfile>::new()).await?;
    let points = tx
        .select(
            Query::<SensorFailureCurvePoint>::new()
                .ascending("outdoor_c")
                .ascending("id"),
        )
        .await?;
    let zones = tx.select(Query::<Zone>::new().ascending("id")).await?;
    let setpoints = tx.select(Query::<ZoneSetpoint>::new()).await?;
    let schedule = tx
        .select(Query::<SchedulePoint>::new().ascending("id"))
        .await?;
    let sources = tx
        .select(
            Query::<ZoneTemperatureSource>::new()
                .ascending("sort_order")
                .ascending("id"),
        )
        .await?;
    let zone_devices = tx
        .select(
            Query::<ZoneDevice>::new()
                .ascending("sort_order")
                .ascending("id"),
        )
        .await?;
    let mut temperature_sources: BTreeMap<i64, Vec<i64>> = BTreeMap::new();
    for source in sources {
        temperature_sources
            .entry(source.zone_id)
            .or_default()
            .push(source.device_id);
    }

    let mut zone_values = Vec::new();
    for zone in &zones {
        let operating_mode = lookups
            .operating_mode
            .get(&zone.operating_mode_id)
            .ok_or_else(|| AppError::data("zone without a known operating mode"))?;
        let devices: Vec<Value> = zone_devices
            .iter()
            .filter(|d| d.zone_id == zone.id)
            .filter_map(|d| {
                let role = lookups.role.get(&d.device_role_id)?;
                matches!(role.as_str(), "actuator" | "window_contact" | "controller").then(|| {
                    json!({
                        "id": d.id, "device_id": d.device_id, "role": role,
                        "thermostat_mode": d.thermostat_mode,
                        "temperature_backup_offset_k": d.temperature_backup_offset_k,
                    })
                })
            })
            .collect();
        zone_values.push(json!({
            "id": zone.id,
            "display_name": zone.display_name,
            "operating_mode": operating_mode,
            "created_at": instant(zone.created_at)?,
            "hysteresis_k": zone.hysteresis_k,
            "min_on_seconds": zone.min_on_seconds,
            "min_off_seconds": zone.min_off_seconds,
            "sensor_timeout_seconds": zone.sensor_timeout_seconds,
            "temperature_offset_k": zone.temperature_offset_k,
            "window_resume_delay_seconds": zone.window_resume_delay_seconds,
            "solar_setback_max_k": zone.solar_setback_max_k,
            "solar_gain_factor": zone.solar_gain_factor,
            "window_temp_drop_detection_enabled": zone.window_temp_drop_detection_enabled,
            "valve_protection_enabled": zone.valve_protection_enabled,
            "valve_protection_interval_days": zone.valve_protection_interval_days,
            "valve_protection_duration_minutes": zone.valve_protection_duration_minutes,
            "pi_enabled": zone.pi_enabled,
            "pi_gain_per_k": zone.pi_gain_per_k,
            "pi_integral_time_minutes": zone.pi_integral_time_minutes,
            "pi_min_on_seconds": zone.pi_min_on_seconds,
            "pi_min_off_seconds": zone.pi_min_off_seconds,
            "pi_surplus_decay_factor": zone.pi_surplus_decay_factor,
            "pi_integral_separation_k": zone.pi_integral_separation_k,
            "pi_feedforward_enabled": zone.pi_feedforward_enabled,
            "pi_feedforward_gain": zone.pi_feedforward_gain,
            "pi_feedforward_smoothing_hours": zone.pi_feedforward_smoothing_hours,
            "pi_pulse_guard_enabled": zone.pi_pulse_guard_enabled,
            "sensor_failure_enabled": zone.sensor_failure_enabled,
            "sensor_failure_profile_id": zone.sensor_failure_profile_id,
            "sensor_failure_emergency_setpoint_c": zone.sensor_failure_emergency_setpoint_c,
            "setpoints": setpoints.iter().filter(|s| s.zone_id == zone.id).map(|s| json!({
                "setpoint_mode_id": s.setpoint_mode_id, "temperature_c": s.temperature_c,
            })).collect::<Vec<_>>(),
            "schedule": schedule.iter().filter(|p| p.zone_id == zone.id).map(|p| json!({
                "weekday": p.weekday, "minute_of_day": p.minute_of_day,
                "setpoint_mode_id": p.setpoint_mode_id,
            })).collect::<Vec<_>>(),
            "temperature_sources": temperature_sources.get(&zone.id).cloned().unwrap_or_default(),
            "devices": devices,
        }));
    }

    let raw = json!({
        "base_topic": base_topic,
        "settings": {
            "timezone": setting.timezone,
            "control_armed": setting.control_armed,
            "shadow_interval_seconds": setting.shadow_interval_seconds,
            "frost_protection_mode_id": setting.frost_protection_mode_id,
            "outdoor_temperature_source_device_id": setting.outdoor_temperature_source_device_id,
            "default_hysteresis_k": setting.default_hysteresis_k,
            "default_min_on_seconds": setting.default_min_on_seconds,
            "default_min_off_seconds": setting.default_min_off_seconds,
            "default_sensor_timeout_seconds": setting.default_sensor_timeout_seconds,
            "default_window_resume_delay_seconds": setting.default_window_resume_delay_seconds,
            "default_solar_setback_max_k": setting.default_solar_setback_max_k,
            "solar_setback_lookahead_hours": setting.solar_setback_lookahead_hours,
            "sensor_failure_default_profile_id": setting.sensor_failure_default_profile_id,
            "sensor_failure_default_emergency_setpoint_c":
                setting.sensor_failure_default_emergency_setpoint_c,
            "stuck_reading_hours": setting.stuck_reading_hours,
            "window_alarm_open_minutes": setting.window_alarm_open_minutes,
            "window_alarm_outdoor_threshold_c": setting.window_alarm_outdoor_threshold_c,
            "window_temp_drop_window_minutes": setting.window_temp_drop_window_minutes,
            "window_temp_drop_threshold_k": setting.window_temp_drop_threshold_k,
            "window_temp_drop_heating_off_minutes": setting.window_temp_drop_heating_off_minutes,
            "window_temp_drop_max_suspected_minutes":
                setting.window_temp_drop_max_suspected_minutes,
            "window_temp_drop_silence_minutes": setting.window_temp_drop_silence_minutes,
            "measurement_retention_days": setting.measurement_retention_days,
            "shadow_decision_retention_days": setting.shadow_decision_retention_days,
            "command_log_retention_days": setting.command_log_retention_days,
        },
        "modes": modes.iter().map(|m| json!({"id": m.id, "code": m.code, "name": m.name}))
            .collect::<Vec<_>>(),
        "devices": devices.values().map(|d| json!({
            "id": d.id, "external_id": d.external_id, "display_name": d.display_name,
            "capabilities": capabilities.get(&d.id).cloned().unwrap_or_default(),
        })).collect::<Vec<_>>(),
        "profiles": profiles.iter().map(|p| json!({
            "id": p.id, "name": p.name, "version": p.version,
            "fixed_on_seconds": p.fixed_on_seconds, "fixed_off_seconds": p.fixed_off_seconds,
            "recovery_seconds": p.recovery_seconds, "recovery_samples": p.recovery_samples,
            "warm_restart_hysteresis_k": p.warm_restart_hysteresis_k,
            "curve_points": points.iter().filter(|c| c.profile_id == p.id).map(|c| json!({
                "outdoor_c": c.outdoor_c, "on_seconds": c.on_seconds,
                "off_seconds": c.off_seconds,
            })).collect::<Vec<_>>(),
        })).collect::<Vec<_>>(),
        "zones": &zone_values,
    });
    let refused =
        |error: serde_json::Error| AppError::data(format!("configuration refused: {error}"));
    let core_zones = zone_values
        .iter()
        .map(|zone| {
            let zone: thermoctl_control::config::Zone =
                serde_json::from_value(zone.clone()).map_err(refused)?;
            Ok::<_, AppError>((zone.id, zone))
        })
        .collect::<Result<_>>()?;
    let configuration = serde_json::from_value(raw).map_err(refused)?;
    Ok(Some(LoadedConfiguration {
        configuration,
        setting,
        zones,
        core_zones,
        devices,
        capabilities,
        zone_devices,
        temperature_sources,
        lookups,
    }))
}

pub struct LoadedState {
    pub state: State,
    /// The rows as they were, to write only what changed and to judge notices.
    pub zone_states: BTreeMap<i64, ZoneState>,
    pub failure_states: BTreeMap<i64, ZoneSensorFailureState>,
    pub actuator_rows: BTreeMap<i64, ActuatorEmergencyState>,
    /// Ids of the waiting PI requests per zone; all of them are taken by the cycle.
    pub pi_requests: BTreeMap<i64, Vec<PiManualRequest>>,
    pub memory: BTreeMap<i64, ZoneMemory>,
}

pub fn core_zone_state(row: &ZoneState, status: &str) -> Result<CoreZoneState> {
    Ok(CoreZoneState {
        temperature_c: row.temperature_c,
        measured_at: instant_option(row.measured_at)?,
        sensor_status: parse(status)?,
        sensor_stuck: row.sensor_stuck,
        window_open: row.window_open,
        window_open_since: instant_option(row.window_open_since)?,
        window_alarm: row.window_alarm,
        window_alarm_previous_known: row.window_alarm_previous_known,
        window_open_by_temperature: row.window_open_by_temperature,
        window_virtual_since: instant_option(row.window_virtual_since)?,
        window_temp_drop_recovered_at: instant_option(row.window_temp_drop_recovered_at)?,
        window_temp_drop_silence_until: instant_option(row.window_temp_drop_silence_until)?,
        last_regular_heat_at: instant_option(row.last_regular_heat_at)?,
        regular_heat_history_compacted: row.regular_heat_history_compacted,
        valve_protection_started_at: instant_option(row.valve_protection_started_at)?,
        last_valve_protection_at: instant_option(row.last_valve_protection_at)?,
        pi_integral: row.pi_integral,
        pi_last_evaluated_at: instant_option(row.pi_last_evaluated_at)?,
        pi_setpoint_context_key: row.pi_setpoint_context_key.clone(),
        pi_last_control_armed: row.pi_last_control_armed,
        pi_window_started_at: instant_option(row.pi_window_started_at)?,
        pi_window_duty: row.pi_window_duty,
        pi_time_balance_seconds: row.pi_time_balance_seconds,
        pi_last_switch_at: instant_option(row.pi_last_switch_at)?,
        pi_last_switch_heating: row.pi_last_switch_heating,
        pi_awaiting_boundary_until: instant_option(row.pi_awaiting_boundary_until)?,
        pi_last_reset_reason: parse_option(row.pi_last_reset_reason.as_deref())?,
    })
}

fn core_failure_state(row: &ZoneSensorFailureState) -> Result<SensorFailureState> {
    Ok(SensorFailureState {
        episode_id: row.episode_id,
        stage: parse(&row.stage)?,
        failure_started_at: instant_option(row.failure_started_at)?,
        active_source_device_id: row.active_source_device_id,
        source_measured_at: instant_option(row.source_measured_at)?,
        recovery_started_at: instant_option(row.recovery_started_at)?,
        last_counted_measurement_at: instant_option(row.last_counted_measurement_at)?,
        recovery_sample_count: row.recovery_sample_count,
        handover_due_signalled: row.handover_due_signalled,
    })
}

fn core_actuator_state(row: &ActuatorEmergencyState) -> Result<ActuatorState> {
    Ok(ActuatorState {
        episode_id: row.episode_id,
        simulated_phase: parse_option(row.simulated_phase.as_deref())?,
        simulated_phase_deadline_at: instant_option(row.simulated_phase_deadline_at)?,
        simulated_on_seconds: row.simulated_on_seconds,
        simulated_off_seconds: row.simulated_off_seconds,
        simulated_cycle_source: parse_option(row.simulated_cycle_source.as_deref())?,
        simulated_warm_locked: row.simulated_warm_locked,
        simulated_handover_attempted_at: instant_option(row.simulated_handover_attempted_at)?,
        simulated_last_command_state: row.simulated_last_command_state,
        simulated_last_command_at: instant_option(row.simulated_last_command_at)?,
        last_successful_command_state: row.last_successful_command_state,
        last_evaluated_at: instant_option(row.last_evaluated_at)?.unwrap_or(Timestamp::UNIX_EPOCH),
        profile_version: row.profile_version,
    })
}

fn past(row: &ShadowDecision) -> Result<PastDecision> {
    Ok(PastDecision {
        decided_at: instant(row.decided_at)?,
        id: row.id,
        would_heat: row.would_heat,
        effective_controller: parse(&row.effective_controller)?,
        // Only the two codes the rules look for matter; an unknown one is neither.
        outcome_code: row.outcome_code.parse().unwrap_or(ReasonCode::Off),
    })
}

/// The rows of one zone that `previous_state` and its relatives would read: the newest decision,
/// the newest one with the other verdict, the first of the run (or the marker that begins it), the
/// last heating one (also without valve protection) and the oldest.
async fn history(tx: &mut Tx<'_>, zone_id: i64, now: Timestamp) -> Result<Vec<PastDecision>> {
    let base = || Query::<ShadowDecision>::new().eq("zone_id", zone_id);
    let newest_first =
        |q: Query<ShadowDecision>| q.descending("decided_at").descending("id").limit(1);
    let oldest_first =
        |q: Query<ShadowDecision>| q.ascending("decided_at").ascending("id").limit(1);
    let Some(newest) = tx.first(newest_first(base())).await? else {
        return Ok(Vec::new());
    };
    let mut rows = BTreeMap::new();
    let boundary = tx
        .first(newest_first(base().eq("would_heat", !newest.would_heat)))
        .await?;
    let marker = tx
        .first(newest_first(base().eq(
            "outcome_code",
            ReasonCode::EmergencyReturn.to_string().as_str(),
        )))
        .await?;
    let marker_begins_the_run = marker.as_ref().is_some_and(|marker| {
        boundary
            .as_ref()
            .is_none_or(|b| (marker.decided_at, marker.id) > (b.decided_at, b.id))
    });
    let first = if marker_begins_the_run {
        marker
    } else {
        let mut query = base();
        if let Some(boundary) = &boundary {
            query = query
                .ge("decided_at", boundary.decided_at)
                .filter(Cond::Any(vec![
                    Cond::Compare("decided_at", Op::Gt, boundary.decided_at.into()),
                    Cond::Compare("id", Op::Gt, boundary.id.into()),
                ]));
        }
        tx.first(oldest_first(query)).await?
    };
    let heated = tx
        .first(newest_first(base().eq("would_heat", true)))
        .await?;
    let heated_regularly = tx
        .first(newest_first(base().eq("would_heat", true).ne(
            "outcome_code",
            ReasonCode::ValveProtection.to_string().as_str(),
        )))
        .await?;
    let oldest = tx.first(oldest_first(base())).await?;
    // Only after a clock step backwards: a return marker written now splits the run here.
    let later = tx
        .first(oldest_first(base().gt("decided_at", civil(now))))
        .await?;
    for row in [
        Some(newest),
        boundary,
        first,
        heated,
        heated_regularly,
        oldest,
        later,
    ]
    .into_iter()
    .flatten()
    {
        rows.insert(row.id, past(&row)?);
    }
    // By time, then id: after a clock step backwards the two orders differ.
    let mut rows: Vec<PastDecision> = rows.into_values().collect();
    rows.sort_by_key(|row| (row.decided_at, row.id));
    Ok(rows)
}

fn minutes(count: i64) -> SignedDuration {
    SignedDuration::from_secs(count.saturating_mul(60))
}

fn earlier(now: Timestamp, span: SignedDuration) -> Timestamp {
    now.checked_sub(span).unwrap_or(Timestamp::MIN)
}

/// The oldest moment any rule reads temperatures from.
fn temperature_horizon(
    loaded: &LoadedConfiguration,
    zone_states: &BTreeMap<i64, ZoneState>,
    now: Timestamp,
) -> Result<Timestamp> {
    let setting = &loaded.setting;
    let mut horizon = earlier(now, minutes(setting.stuck_reading_hours.saturating_mul(60)));
    let window = setting.window_temp_drop_window_minutes;
    horizon = horizon.min(window_drop::history_cutoff(now, window));
    for row in zone_states.values() {
        if let Some(opened) = instant_option(row.window_virtual_since)? {
            horizon = horizon.min(window_drop::history_cutoff(opened, window));
        }
    }
    let smoothing = loaded
        .zones
        .iter()
        .map(|z| z.pi_feedforward_smoothing_hours)
        .max()
        .unwrap_or(0);
    Ok(horizon.min(earlier(
        now,
        minutes(smoothing.saturating_mul(60))
            + SignedDuration::from_secs(feedforward::OUTDOOR_TIMEOUT_SECONDS),
    )))
}

fn reading<T: serde::Serialize>(measured_at: Timestamp, value: Option<T>) -> Value {
    json!({"measured_at": measured_at, "value": value})
}

async fn temperatures(
    tx: &mut Tx<'_>,
    device_id: i64,
    capability_id: i64,
    horizon: Timestamp,
    until: Timestamp,
) -> Result<Vec<Value>> {
    let base = || {
        Query::<Measurement>::new()
            .eq("device_id", device_id)
            .eq("capability_id", capability_id)
    };
    let mut rows = tx
        .select(
            base()
                .lt("measured_at", civil(horizon))
                .descending("measured_at")
                .descending("id")
                .limit(1),
        )
        .await?;
    rows.extend(
        tx.select(
            base()
                .ge("measured_at", civil(horizon))
                .le("measured_at", civil(until))
                .ascending("measured_at")
                .ascending("id"),
        )
        .await?,
    );
    rows.iter()
        .map(|row| Ok(reading(instant(row.measured_at)?, row.value_numeric)))
        .collect()
}

async fn contacts(
    tx: &mut Tx<'_>,
    device_id: i64,
    capability_id: i64,
    until: Timestamp,
) -> Result<Vec<Value>> {
    let rows = tx
        .select(
            Query::<Measurement>::new()
                .eq("device_id", device_id)
                .eq("capability_id", capability_id)
                .le("measured_at", civil(until))
                .ascending("measured_at")
                .ascending("id"),
        )
        .await?;
    rows.iter()
        .map(|row| {
            let closed = match row.value_text.as_deref() {
                Some("true") => Some(true),
                Some("false") => Some(false),
                _ => None,
            };
            Ok(reading(instant(row.measured_at)?, closed))
        })
        .collect()
}

/// The command log as the core remembers it: the last attempt to write a room temperature and
/// the last executed switch command of a device, told to the core the way they happened.
async fn remember_commands(
    tx: &mut Tx<'_>,
    loaded: &LoadedConfiguration,
    mut state: State,
    device_id: i64,
) -> Result<State> {
    let outcomes = &loaded.lookups.command_outcome;
    let newest = |command: &str| {
        Query::<DeviceCommand>::new()
            .eq("device_id", device_id)
            .eq("command", command)
            .descending("sent_at")
            .descending("id")
    };
    let mut events = Vec::new();
    let mut writes = newest("setpoint");
    if let Some(suppressed) = crate::load::Lookups::id(outcomes, "suppressed") {
        writes = writes.ne("outcome_id", suppressed);
    }
    // Commands without a room temperature are rare between two that have one.
    for row in tx.select(writes.limit(200)).await? {
        let outcome = outcomes.get(&row.outcome_id).cloned().unwrap_or_default();
        events.push((row, outcome));
    }
    if let Some(executed) = Lookups::id(outcomes, "executed") {
        for row in tx
            .select(newest("switch").eq("outcome_id", executed).limit(1))
            .await?
        {
            events.push((row, "executed".to_owned()));
        }
    }
    // Oldest first: the core keeps the newest.
    events.sort_by_key(|(row, _)| (row.sent_at, row.id));
    for (row, outcome) in events {
        let event = Event::DeviceCommand {
            device_id,
            command: row.command,
            payload: row.payload,
            outcome,
        };
        state = step(&loaded.configuration, state, &event, instant(row.sent_at)?).0;
    }
    Ok(state)
}

/// Everything the control cycle at `now` needs to know.
pub async fn state(
    tx: &mut Tx<'_>,
    loaded: &LoadedConfiguration,
    now: Timestamp,
) -> Result<LoadedState> {
    let status = &loaded.lookups.sensor_status;
    let zone_ids: BTreeSet<i64> = loaded.zones.iter().map(|z| z.id).collect();
    let zone_states: BTreeMap<i64, ZoneState> = tx
        .select(Query::<ZoneState>::new())
        .await?
        .into_iter()
        .filter(|row| zone_ids.contains(&row.zone_id))
        .map(|row| (row.zone_id, row))
        .collect();
    let failure_states: BTreeMap<i64, ZoneSensorFailureState> = tx
        .select(Query::<ZoneSensorFailureState>::new())
        .await?
        .into_iter()
        .filter(|row| zone_ids.contains(&row.zone_id))
        .map(|row| (row.zone_id, row))
        .collect();
    let actuator_rows: BTreeMap<i64, ActuatorEmergencyState> = tx
        .select(Query::<ActuatorEmergencyState>::new())
        .await?
        .into_iter()
        .map(|row| (row.zone_device_id, row))
        .collect();
    let mut pi_requests: BTreeMap<i64, Vec<PiManualRequest>> = BTreeMap::new();
    for row in tx
        .select(Query::<PiManualRequest>::new().ascending("id"))
        .await?
    {
        pi_requests.entry(row.zone_id).or_default().push(row);
    }

    let mut memory: BTreeMap<i64, ZoneMemory> = BTreeMap::new();
    for zone in &loaded.zones {
        let zone_state = zone_states
            .get(&zone.id)
            .map(|row| {
                let code = status
                    .get(&row.sensor_status_id)
                    .ok_or_else(|| AppError::data("zone state without a known sensor status"))?;
                core_zone_state(row, code)
            })
            .transpose()?;
        let mut actuators = BTreeMap::new();
        for device in loaded.zone_devices.iter().filter(|d| d.zone_id == zone.id) {
            if let Some(row) = actuator_rows.get(&device.id) {
                actuators.insert(device.id, core_actuator_state(row)?);
            }
        }
        let pi_request = pi_requests
            .get(&zone.id)
            .and_then(|rows| rows.last())
            .map(|row| {
                Ok::<_, AppError>(PiRequest {
                    reason: parse(&row.reason)?,
                    integral: row.integral,
                })
            })
            .transpose()?;
        memory.insert(
            zone.id,
            ZoneMemory {
                zone_state,
                sensor_failure: failure_states
                    .get(&zone.id)
                    .map(core_failure_state)
                    .transpose()?,
                actuators,
                pi_request,
            },
        );
    }

    let mut histories: BTreeMap<i64, Vec<PastDecision>> = BTreeMap::new();
    for zone in &loaded.zones {
        histories.insert(zone.id, history(tx, zone.id, now).await?);
    }

    let horizon = temperature_horizon(loaded, &zone_states, now)?;
    let until = now
        .checked_add(SignedDuration::from_secs(sensor::FUTURE_TOLERANCE_SECONDS))
        .unwrap_or(Timestamp::MAX);
    let temperature = Lookups::id(&loaded.lookups.capability, "temperature");
    let contact = Lookups::id(&loaded.lookups.capability, "contact");
    let actuator_role = Lookups::id(&loaded.lookups.role, "actuator");
    let window_role = Lookups::id(&loaded.lookups.role, "window_contact");
    let assigned = |role: Option<i64>| -> BTreeSet<i64> {
        loaded
            .zone_devices
            .iter()
            .filter(|d| Some(d.device_role_id) == role)
            .map(|d| d.device_id)
            .collect()
    };
    let mut thermometers: BTreeSet<i64> = loaded
        .temperature_sources
        .values()
        .flatten()
        .copied()
        .collect();
    let actuators = assigned(actuator_role);
    thermometers.extend(&actuators);
    thermometers.extend(loaded.setting.outdoor_temperature_source_device_id);
    let windows = assigned(window_role);

    let mut devices: BTreeMap<i64, Value> = BTreeMap::new();
    for device_id in thermometers.union(&windows).copied() {
        let temperatures = match temperature.filter(|_| thermometers.contains(&device_id)) {
            Some(capability) => temperatures(tx, device_id, capability, horizon, until).await?,
            None => Vec::new(),
        };
        let contacts = match contact.filter(|_| windows.contains(&device_id)) {
            Some(capability) => contacts(tx, device_id, capability, until).await?,
            None => Vec::new(),
        };
        // A reading is compared with the wall sensor only once.
        let mut compared = Vec::new();
        if actuators.contains(&device_id)
            && let Some(newest) = temperatures.last()
            && let Some(measured_at) = newest.get("measured_at")
        {
            let at: Timestamp = serde_json::from_value(measured_at.clone())
                .map_err(|_| AppError::data("timestamp of a reading"))?;
            let query = Query::<SensorFailureSourceComparison>::new()
                .eq("device_id", device_id)
                .eq("measured_at", civil(at));
            if tx.first(query).await?.is_some() {
                compared.push(measured_at.clone());
            }
        }
        devices.insert(
            device_id,
            json!({
                "temperatures": temperatures, "contacts": contacts,
                "last_external_write_at": null, "last_switch": null, "compared": compared,
            }),
        );
    }

    let overrides = overrides(tx, now).await?;
    let vacations = vacations(tx, now).await?;

    // New ids of the core only have to be above everything it was told about.
    let decision = tx
        .first(Query::<ShadowDecision>::new().descending("id").limit(1))
        .await?
        .map_or(0, |row| row.id);
    let episode = tx
        .first(
            Query::<SensorFailureEpisode>::new()
                .descending("id")
                .limit(1),
        )
        .await?
        .map_or(0, |row| row.id);
    let raw = json!({
        "counters": {"decision": decision, "episode": episode,
                     "zone_override": 0, "vacation": 0},
        "zones": to_value(&memory)?,
        "history": to_value(&histories)?,
        "devices": to_value(&devices)?,
        "overrides": to_value(&overrides)?,
        "vacations": to_value(&vacations)?,
    });
    let mut core: State = serde_json::from_value(raw)
        .map_err(|error| AppError::data(format!("state refused: {error}")))?;
    for device_id in &actuators {
        core = remember_commands(tx, loaded, core, *device_id).await?;
    }
    Ok(LoadedState {
        state: core,
        zone_states,
        failure_states,
        actuator_rows,
        pi_requests,
        memory,
    })
}

fn to_value<T: serde::Serialize>(value: &T) -> Result<Value> {
    serde_json::to_value(value).map_err(|_| AppError::data("state cannot be written out"))
}

/// The overrides running at `now`.
pub async fn overrides(tx: &mut Tx<'_>, now: Timestamp) -> Result<Vec<Override>> {
    let now_civil = civil(now);
    tx.select(
        Query::<ZoneOverride>::new()
            .is_null("cancelled_at")
            .le("starts_at", now_civil)
            .filter(Cond::Any(vec![
                Cond::Compare("ends_at", Op::Gt, now_civil.into()),
                Cond::Compare("ends_at", Op::Eq, Column::Null),
            ])),
    )
    .await?
    .into_iter()
    .map(|row| {
        Ok::<_, AppError>(Override {
            id: row.id,
            zone_id: row.zone_id,
            setpoint_mode_id: row.setpoint_mode_id,
            temperature_c: row.temperature_c,
            starts_at: instant(row.starts_at)?,
            ends_at: instant_option(row.ends_at)?,
            cancelled_at: instant_option(row.cancelled_at)?,
            created_at: instant(row.created_at)?,
        })
    })
    .collect()
}

/// The vacations running or still to come.
pub async fn vacations(tx: &mut Tx<'_>, now: Timestamp) -> Result<Vec<Vacation>> {
    let now_civil = civil(now);
    tx.select(
        Query::<VacationRow>::new()
            .is_null("cancelled_at")
            .gt("ends_at", now_civil),
    )
    .await?
    .into_iter()
    .map(|row| {
        Ok::<_, AppError>(Vacation {
            id: row.id,
            starts_at: instant(row.starts_at)?,
            ends_at: instant(row.ends_at)?,
            setback_temperature_c: row.setback_temperature_c,
            cancelled_at: None,
        })
    })
    .collect()
}
