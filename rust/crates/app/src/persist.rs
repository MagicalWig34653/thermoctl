//! Writes what the core decided, in the transaction of the cycle (`services/shadow_run.py`).

use std::collections::BTreeMap;

use jiff::Timestamp;
use thermoctl_control::outcome::Outcome;
use thermoctl_control::state::{ActuatorState, SensorFailureState, State, ZoneState as CoreState};
use thermoctl_db::Tx;
use thermoctl_db::models::{
    ActuatorDecision, ActuatorEmergencyState, SensorFailureEpisode, SensorFailureSourceComparison,
    ShadowDecision, ZoneSensorFailureState, ZoneState,
};

use crate::audit;
use crate::convert::{civil, civil_option, code};
use crate::error::{AppError, Result};
use crate::load::{LoadedConfiguration, LoadedState, Lookups};
use crate::log;

const SHADOW_LOGGER: &str = "thermoctl.services.shadow_run";

fn zone_state_row(
    zone_id: i64,
    status_id: i64,
    core: &CoreState,
    updated_at: Timestamp,
) -> ZoneState {
    let mut row = ZoneState::new(zone_id, status_id, civil(updated_at));
    row.temperature_c = core.temperature_c;
    row.measured_at = civil_option(core.measured_at);
    row.sensor_stuck = core.sensor_stuck;
    row.window_open = core.window_open;
    row.window_open_since = civil_option(core.window_open_since);
    row.window_alarm = core.window_alarm;
    row.window_alarm_previous_known = core.window_alarm_previous_known;
    row.window_open_by_temperature = core.window_open_by_temperature;
    row.window_virtual_since = civil_option(core.window_virtual_since);
    row.window_temp_drop_recovered_at = civil_option(core.window_temp_drop_recovered_at);
    row.window_temp_drop_silence_until = civil_option(core.window_temp_drop_silence_until);
    row.last_regular_heat_at = civil_option(core.last_regular_heat_at);
    row.regular_heat_history_compacted = core.regular_heat_history_compacted;
    row.valve_protection_started_at = civil_option(core.valve_protection_started_at);
    row.last_valve_protection_at = civil_option(core.last_valve_protection_at);
    row.pi_integral = core.pi_integral;
    row.pi_last_evaluated_at = civil_option(core.pi_last_evaluated_at);
    row.pi_setpoint_context_key = core.pi_setpoint_context_key.clone();
    row.pi_last_control_armed = core.pi_last_control_armed;
    row.pi_window_started_at = civil_option(core.pi_window_started_at);
    row.pi_window_duty = core.pi_window_duty;
    row.pi_time_balance_seconds = core.pi_time_balance_seconds;
    row.pi_last_switch_at = civil_option(core.pi_last_switch_at);
    row.pi_last_switch_heating = core.pi_last_switch_heating;
    row.pi_awaiting_boundary_until = civil_option(core.pi_awaiting_boundary_until);
    row.pi_last_reset_reason = core.pi_last_reset_reason.map(code);
    row
}

/// `ingest.advance_zone_state` and the columns the decisions change.
pub async fn zone_states(
    tx: &mut Tx<'_>,
    loaded: &LoadedState,
    next: &State,
    lookups: &Lookups,
    now: Timestamp,
) -> Result<()> {
    for &zone_id in loaded.memory.keys() {
        let Some(core) = next.zone(zone_id).and_then(|zone| zone.zone_state.as_ref()) else {
            continue;
        };
        let status = code(core.sensor_status);
        let status_id = Lookups::id(&lookups.sensor_status, &status)
            .ok_or_else(|| AppError::data(format!("sensor status {status:?} is missing")))?;
        let row = zone_state_row(zone_id, status_id, core, now);
        match loaded.zone_states.get(&zone_id) {
            Some(before) => {
                tx.update(before, &row).await?;
            }
            None => {
                tx.insert(&row).await?;
            }
        }
    }
    Ok(())
}

fn failure_row(zone_id: i64, core: &SensorFailureState) -> ZoneSensorFailureState {
    let mut row = ZoneSensorFailureState::new(zone_id);
    row.episode_id = core.episode_id;
    row.stage = code(core.stage);
    row.failure_started_at = civil_option(core.failure_started_at);
    row.active_source_device_id = core.active_source_device_id;
    row.source_measured_at = civil_option(core.source_measured_at);
    row.recovery_started_at = civil_option(core.recovery_started_at);
    row.last_counted_measurement_at = civil_option(core.last_counted_measurement_at);
    row.recovery_sample_count = core.recovery_sample_count;
    row.handover_due_signalled = core.handover_due_signalled;
    row
}

/// The columns of the dry run only; those of the publisher stay as they are.
fn simulate(row: &mut ActuatorEmergencyState, core: &ActuatorState, episode_id: i64) {
    row.episode_id = episode_id;
    row.simulated_phase = core.simulated_phase.map(code);
    row.simulated_phase_deadline_at = civil_option(core.simulated_phase_deadline_at);
    row.simulated_on_seconds = core.simulated_on_seconds;
    row.simulated_off_seconds = core.simulated_off_seconds;
    row.simulated_cycle_source = core.simulated_cycle_source.map(code);
    row.simulated_warm_locked = core.simulated_warm_locked;
    row.simulated_handover_attempted_at = civil_option(core.simulated_handover_attempted_at);
    row.simulated_last_command_state = core.simulated_last_command_state;
    row.simulated_last_command_at = civil_option(core.simulated_last_command_at);
    row.last_evaluated_at = Some(civil(core.last_evaluated_at));
    row.profile_version = core.profile_version;
}

/// Everything of one zone. The caller holds a savepoint: a zone that cannot be written leaves
/// nothing behind and does not stop the others.
async fn zone(
    tx: &mut Tx<'_>,
    zone_id: i64,
    loaded: &LoadedState,
    next: &State,
    outcome: &Outcome,
) -> Result<()> {
    // Ids the core counted up, and the ones the database gave.
    let mut episodes: BTreeMap<i64, i64> = BTreeMap::new();
    for start in outcome
        .episodes_started
        .iter()
        .filter(|e| e.zone_id == zone_id)
    {
        let mut row = SensorFailureEpisode::new(
            start.zone_name.clone(),
            civil(start.started_at),
            code(start.trigger_kind),
            start.profile_version,
            start.fixed_on_seconds,
            start.fixed_off_seconds,
            start.recovery_seconds,
            start.recovery_samples,
            start.warm_restart_hysteresis_k,
            start.emergency_setpoint_c,
            start.sensor_timeout_seconds,
        );
        row.zone_id = Some(zone_id);
        row.source_device_id = start.source_device_id;
        row.source_device_name = start.source_device_name.clone();
        episodes.insert(start.id, tx.insert(&row).await?);
    }
    let real = |id: i64| episodes.get(&id).copied().unwrap_or(id);
    for end in outcome
        .episodes_ended
        .iter()
        .filter(|e| e.zone_id == zone_id)
    {
        if let Some(before) = tx.get::<SensorFailureEpisode>(end.id).await? {
            let mut after = before.clone();
            after.ended_at = Some(civil(end.ended_at));
            after.ended_reason_code = Some(code(end.ended_reason_code));
            tx.update(&before, &after).await?;
        }
    }

    let memory = next.zone(zone_id);
    if let Some(core) = memory.and_then(|m| m.sensor_failure.as_ref()) {
        let mut row = failure_row(zone_id, core);
        row.episode_id = row.episode_id.map(real);
        match loaded.failure_states.get(&zone_id) {
            Some(before) => {
                tx.update(before, &row).await?;
            }
            None => {
                tx.insert(&row).await?;
            }
        }
    }

    for comparison in outcome
        .source_comparisons
        .iter()
        .filter(|c| c.zone_id == zone_id)
    {
        let mut row = SensorFailureSourceComparison::new(
            comparison.zone_name.clone(),
            comparison.device_name.clone(),
            civil(comparison.measured_at),
            comparison.echo,
            comparison.usable,
        );
        row.zone_id = Some(zone_id);
        row.device_id = Some(comparison.device_id);
        row.wall_probe_c = comparison.wall_probe_c;
        row.raw_c = comparison.raw_c;
        row.corrected_c = comparison.corrected_c;
        tx.insert(&row).await?;
    }

    for request in loaded.pi_requests.get(&zone_id).into_iter().flatten() {
        tx.delete(request).await?;
    }
    for dropped in outcome
        .dropped_requests
        .iter()
        .filter(|d| d.zone_id == zone_id)
    {
        // The core keeps reason, value and cause in one sentence; operators search the fields.
        let (reason, rest) = dropped.detail.split_once(", Wert ").unwrap_or_default();
        let why = rest.split_once(": ").map_or(rest, |(_, why)| why);
        log!(Warning, SHADOW_LOGGER, "pi.manual_request_dropped",
            "event" => "pi.manual_request_dropped", "zone_id" => zone_id,
            "reason" => reason, "why" => why);
        audit::record(
            tx,
            audit::Entry {
                source: "system",
                action: "pi.integral_dropped",
                object_type: "zone",
                object_id: Some(zone_id.to_string()),
                summary: dropped.summary.clone(),
                detail: Some(dropped.detail.clone()),
            },
        )
        .await?;
    }

    if let Some(memory) = memory {
        let known = loaded.memory.get(&zone_id);
        for (&assignment, core) in &memory.actuators {
            if known.and_then(|m| m.actuators.get(&assignment)) == Some(core) {
                continue;
            }
            let episode = real(core.episode_id);
            match loaded.actuator_rows.get(&assignment) {
                Some(before) => {
                    let mut after = before.clone();
                    simulate(&mut after, core, episode);
                    tx.update(before, &after).await?;
                }
                None => {
                    let mut row =
                        ActuatorEmergencyState::new(assignment, episode, core.profile_version);
                    simulate(&mut row, core, episode);
                    tx.insert(&row).await?;
                }
            }
        }
    }
    for intent in outcome
        .actuator_intents
        .iter()
        .filter(|i| i.zone_id == zone_id)
    {
        let mut row = ActuatorDecision::new(
            intent.zone_name.clone(),
            intent.device_name.clone(),
            civil(intent.decided_at),
            code(intent.action),
            code(intent.reason_code),
            intent.reason.clone(),
            true,
            intent.profile_version,
        );
        row.episode_id = Some(real(intent.episode_id));
        row.zone_device_id = Some(intent.zone_device_id);
        row.phase = intent.phase.map(code);
        row.phase_deadline_at = civil_option(intent.phase_deadline_at);
        row.cycle_source = intent.cycle_source.map(code);
        row.on_seconds = intent.on_seconds;
        row.off_seconds = intent.off_seconds;
        row.outdoor_c = intent.outdoor_c;
        tx.insert(&row).await?;
    }

    for decision in outcome.decisions.iter().filter(|d| d.zone_id == zone_id) {
        let report = &decision.controller;
        let mut row = ShadowDecision::new(
            civil(decision.decided_at),
            zone_id,
            decision.setpoint_reason.clone(),
            decision.would_heat,
            decision.outcome_code.to_string(),
            decision.reason.clone(),
        );
        row.temperature_c = decision.temperature_c;
        row.setpoint_c = decision.setpoint_c;
        row.scheduled_setpoint_c = decision.scheduled_setpoint_c;
        row.solar_setback_k = decision.solar_setback_k;
        row.previous_would_heat = decision.previous_would_heat;
        row.requested_controller = code(report.requested_controller);
        row.effective_controller = code(report.effective_controller);
        row.controller_fallback_reason = report.controller_fallback_reason.map(code);
        row.pi_error_k = report.pi_error_k;
        row.pi_proportional_term = report.pi_proportional_term;
        row.pi_integral_before = report.pi_integral_before;
        row.pi_integral_after = report.pi_integral_after;
        row.pi_raw_duty = report.pi_raw_duty;
        row.pi_frozen_duty = report.pi_frozen_duty;
        row.pi_window_started_at = civil_option(report.pi_window_started_at);
        row.pi_time_balance_before_seconds = report.pi_time_balance_before_seconds;
        row.pi_time_balance_after_seconds = report.pi_time_balance_after_seconds;
        row.pi_state_runtime_seconds = report.pi_state_runtime_seconds;
        row.pi_integrator_action = report.pi_integrator_action.map(code);
        row.pi_min_duration_decision = report.pi_min_duration_decision.map(code);
        row.pi_reset_reason = report.pi_reset_reason.map(code);
        row.pi_candidate_would_heat = report.pi_candidate_would_heat;
        row.pi_feedforward_duty = report.pi_feedforward_duty;
        tx.insert(&row).await?;
    }
    Ok(())
}

fn scenario_failed(zone_id: i64, error: &str) {
    log!(Error, SHADOW_LOGGER,
        "Schattenzyklus für eine Zone gescheitert — übrige Zonen laufen weiter",
        "zone_id" => zone_id, "exception" => error);
}

/// Returns the zones that got no decision.
pub async fn decisions(
    tx: &mut Tx<'_>,
    configuration: &LoadedConfiguration,
    loaded: &LoadedState,
    next: &State,
    outcome: &Outcome,
) -> Result<Vec<i64>> {
    let mut failed = Vec::new();
    for row in &configuration.zones {
        if let Some(failure) = outcome.failed_zones.iter().find(|f| f.zone_id == row.id) {
            scenario_failed(row.id, &failure.error);
            failed.push(row.id);
            continue;
        }
        let mut savepoint = tx.savepoint().await?;
        match zone(&mut savepoint, row.id, loaded, next, outcome).await {
            Ok(()) => savepoint.commit().await?,
            // A lost transaction cannot be continued with the next zone.
            Err(error @ AppError::Database(thermoctl_db::Error::Conflict)) => return Err(error),
            Err(error) => {
                savepoint.rollback().await?;
                scenario_failed(row.id, &error.to_string());
                failed.push(row.id);
            }
        }
    }
    Ok(failed)
}
