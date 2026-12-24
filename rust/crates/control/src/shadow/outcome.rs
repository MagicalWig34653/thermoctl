//! What a step decided. These are records for comparison; nothing in this crate can act on them.

use serde::Serialize;
use thermoctl_types::{Decimal, ReasonCode, Timestamp};

use crate::emergency::actuator_plan::{Action, PlanCode};
use crate::emergency::cycle::{CycleCode, CycleSource, Phase};
use crate::emergency::stage::{StageCode, Trigger};
use crate::pi::{IntegratorAction, PiCode, PiCycleOutput, PiState};
use crate::state::Controller;
use crate::storage::stored;

/// The columns of a decision that explain which controller decided and how.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct ControllerReport {
    pub requested_controller: Controller,
    pub effective_controller: Controller,
    pub controller_fallback_reason: Option<PiCode>,
    pub pi_error_k: Option<Decimal>,
    pub pi_proportional_term: Option<Decimal>,
    pub pi_integral_before: Option<Decimal>,
    pub pi_integral_after: Option<Decimal>,
    pub pi_raw_duty: Option<Decimal>,
    pub pi_frozen_duty: Option<Decimal>,
    pub pi_window_started_at: Option<Timestamp>,
    pub pi_time_balance_before_seconds: Option<Decimal>,
    pub pi_time_balance_after_seconds: Option<Decimal>,
    pub pi_state_runtime_seconds: Option<Decimal>,
    pub pi_integrator_action: Option<IntegratorAction>,
    pub pi_min_duration_decision: Option<PiCode>,
    pub pi_reset_reason: Option<PiCode>,
    pub pi_candidate_would_heat: Option<bool>,
    pub pi_feedforward_duty: Option<Decimal>,
}

impl ControllerReport {
    /// Hysteresis decided and PI has nothing to report.
    pub(crate) fn new(requested_controller: Controller) -> Self {
        Self {
            requested_controller,
            effective_controller: Controller::Hysteresis,
            controller_fallback_reason: None,
            pi_error_k: None,
            pi_proportional_term: None,
            pi_integral_before: None,
            pi_integral_after: None,
            pi_raw_duty: None,
            pi_frozen_duty: None,
            pi_window_started_at: None,
            pi_time_balance_before_seconds: None,
            pi_time_balance_after_seconds: None,
            pi_state_runtime_seconds: None,
            pi_integrator_action: None,
            pi_min_duration_decision: None,
            pi_reset_reason: None,
            pi_candidate_would_heat: None,
            pi_feedforward_duty: None,
        }
    }

    pub(crate) fn describe(&mut self, before: &PiState, output: &PiCycleOutput) {
        let after = &output.state;
        self.pi_integral_before = Some(before.integral);
        self.pi_integral_after = Some(after.integral);
        self.pi_raw_duty = output.duty_raw;
        self.pi_frozen_duty = after.modulator.frozen_duty;
        self.pi_window_started_at = after.modulator.window_start;
        self.pi_time_balance_before_seconds = Some(before.modulator.remainder_s);
        self.pi_time_balance_after_seconds = Some(after.modulator.remainder_s);
        self.pi_state_runtime_seconds = after.modulator.held_for_s.map(Decimal::from);
        self.pi_integrator_action = Some(output.integrator_action);
        self.pi_reset_reason = after.last_reset_reason;
        self.pi_candidate_would_heat = output.heating;
        self.pi_feedforward_duty = Some(output.feedforward_duty);
    }

    fn store(&mut self) {
        for value in [
            &mut self.pi_error_k,
            &mut self.pi_proportional_term,
            &mut self.pi_integral_before,
            &mut self.pi_integral_after,
            &mut self.pi_raw_duty,
            &mut self.pi_frozen_duty,
            &mut self.pi_time_balance_before_seconds,
            &mut self.pi_time_balance_after_seconds,
            &mut self.pi_state_runtime_seconds,
            &mut self.pi_feedforward_duty,
        ] {
            *value = value.map(|number| stored(number, 6));
        }
    }
}

/// `shadow_decision`
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct DecisionRecord {
    pub id: i64,
    pub zone_id: i64,
    pub decided_at: Timestamp,
    pub temperature_c: Option<Decimal>,
    pub setpoint_c: Option<Decimal>,
    pub setpoint_reason: String,
    pub scheduled_setpoint_c: Option<Decimal>,
    pub solar_setback_k: Option<Decimal>,
    pub would_heat: bool,
    pub previous_would_heat: Option<bool>,
    pub outcome_code: ReasonCode,
    pub reason: String,
    #[serde(flatten)]
    pub controller: ControllerReport,
}

impl DecisionRecord {
    /// Rounds to the columns.
    pub(crate) fn store(&mut self) {
        for value in [
            &mut self.temperature_c,
            &mut self.setpoint_c,
            &mut self.scheduled_setpoint_c,
        ] {
            *value = value.map(|number| stored(number, 2));
        }
        self.solar_setback_k = self.solar_setback_k.map(|number| stored(number, 1));
        self.controller.store();
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(untagged)]
pub enum IntentCode {
    Plan(PlanCode),
    Cycle(CycleCode),
}

/// `actuator_decision`: what emergency operation would tell an actuator.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct ActuatorIntent {
    pub episode_id: i64,
    pub zone_id: i64,
    pub zone_device_id: i64,
    pub zone_name: String,
    pub device_name: String,
    pub decided_at: Timestamp,
    pub action: Action,
    pub reason_code: IntentCode,
    pub reason: String,
    pub phase: Option<Phase>,
    pub phase_deadline_at: Option<Timestamp>,
    pub cycle_source: Option<CycleSource>,
    pub on_seconds: Option<i64>,
    pub off_seconds: Option<i64>,
    pub outdoor_c: Option<Decimal>,
    pub profile_version: i64,
}

/// `sensor_failure_episode` when it begins: the settings in force are kept with it.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct EpisodeStart {
    pub id: i64,
    pub zone_id: i64,
    pub zone_name: String,
    pub started_at: Timestamp,
    pub trigger_kind: Trigger,
    pub profile_version: i64,
    pub fixed_on_seconds: i64,
    pub fixed_off_seconds: i64,
    pub recovery_seconds: i64,
    pub recovery_samples: i64,
    pub warm_restart_hysteresis_k: Decimal,
    pub emergency_setpoint_c: Decimal,
    pub sensor_timeout_seconds: i64,
    /// Only with exactly one input sensor.
    pub source_device_id: Option<i64>,
    pub source_device_name: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct EpisodeEnd {
    pub id: i64,
    pub zone_id: i64,
    pub ended_at: Timestamp,
    pub ended_reason_code: StageCode,
}

/// `sensor_failure_source_comparison`: a replacement next to the wall sensor.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct SourceComparison {
    pub zone_id: i64,
    pub zone_name: String,
    pub device_id: i64,
    pub device_name: String,
    pub measured_at: Timestamp,
    pub wall_probe_c: Option<Decimal>,
    pub raw_c: Option<Decimal>,
    pub corrected_c: Option<Decimal>,
    pub echo: bool,
    pub usable: bool,
}

/// A requested change of the integral that was not taken over.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct DroppedRequest {
    pub zone_id: i64,
    pub summary: String,
    pub detail: String,
}

/// A zone without a decision in this cycle.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct ZoneFailure {
    pub zone_id: i64,
    pub error: String,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize)]
pub struct Outcome {
    pub decisions: Vec<DecisionRecord>,
    pub actuator_intents: Vec<ActuatorIntent>,
    pub episodes_started: Vec<EpisodeStart>,
    pub episodes_ended: Vec<EpisodeEnd>,
    pub source_comparisons: Vec<SourceComparison>,
    pub dropped_requests: Vec<DroppedRequest>,
    pub failed_zones: Vec<ZoneFailure>,
}

impl Outcome {
    pub fn is_empty(&self) -> bool {
        *self == Self::default()
    }

    pub(crate) fn append(&mut self, other: Self) {
        self.decisions.extend(other.decisions);
        self.actuator_intents.extend(other.actuator_intents);
        self.episodes_started.extend(other.episodes_started);
        self.episodes_ended.extend(other.episodes_ended);
        self.source_comparisons.extend(other.source_comparisons);
        self.dropped_requests.extend(other.dropped_requests);
        self.failed_zones.extend(other.failed_zones);
    }
}
