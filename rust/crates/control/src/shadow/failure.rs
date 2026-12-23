//! Sensor failure of one zone: replacement, episode and the plan for the actuators.

use thermoctl_types::{Decimal, SensorStatus};

use super::ZoneCycle;
use super::outcome::{ActuatorIntent, EpisodeEnd, EpisodeStart, IntentCode, SourceComparison};
use crate::RuleError;
use crate::clock::whole_seconds;
use crate::config::{ActuatorKind, Configuration, DeviceRole, Zone};
use crate::emergency::actuator_plan::{plan_switch, plan_thermostat};
use crate::emergency::cycle::{CycleInput, OutdoorSample, PriorPhaseHint};
use crate::emergency::source_health::{Assessment, Candidate, assess, choose};
use crate::emergency::stage::{
    SourceKind, SourceReading, Stage, StageInput, StageState, Trigger, advance,
};
use crate::ingest;
use crate::sensor::SensorInput;
use crate::state::{ActuatorState, SensorFailureState};
use crate::storage::stored;

const MAX_NAME_CHARACTERS: usize = 128;

/// The replacement a zone is controlled by.
///
/// Both are `None` if it went silent while the wall sensor is still being checked for the way
/// back. The zone then has no reading although the wall sensor delivers one, as in Python.
pub(super) struct Replacement {
    pub temperature_c: Option<Decimal>,
    pub device_name: Option<String>,
}

pub(super) struct Failure {
    pub stage: Stage,
    pub ended: bool,
    pub replacement: Option<Replacement>,
    episode_id: Option<i64>,
}

/// The assignments emergency operation switches on and off.
pub(super) fn relays(configuration: &Configuration, zone: &Zone) -> Vec<i64> {
    configuration
        .emergency_actuators(zone)
        .filter(|(_, _, kind)| *kind == ActuatorKind::Switch)
        .map(|(assignment, _, _)| assignment.id)
        .collect()
}

fn stage_state(row: &SensorFailureState) -> StageState {
    StageState {
        stage: row.stage,
        // The column of the kind does not exist: only a replacement has a device.
        tracked_kind: Some(match row.active_source_device_id {
            None => SourceKind::WallProbe,
            Some(_) => SourceKind::Replacement,
        }),
        tracked_device_id: row.active_source_device_id,
        source_measured_at: row.source_measured_at,
        recovery_started_at: row.recovery_started_at,
        last_counted_measurement_at: row.last_counted_measurement_at,
        recovery_sample_count: row.recovery_sample_count,
        episode_open: row.episode_id.is_some(),
        handover_due_signalled: row.handover_due_signalled,
    }
}

impl ZoneCycle<'_> {
    /// Every thermostat of the zone that is not also a switch.
    fn candidates(&self) -> Vec<(Candidate, Assessment)> {
        let configuration = self.cycle.configuration;
        let now = self.cycle.now;
        self.zone
            .devices_as(DeviceRole::Actuator)
            .filter_map(|assignment| {
                let device = configuration.devices.get(&assignment.device_id)?;
                let has = |capability: &str| device.capabilities.contains(capability);
                if !has("thermostat") || has("switch") {
                    return None;
                }
                let reading = ingest::latest_temperature(self.state, device.id, now);
                let candidate = Candidate {
                    device_id: device.id,
                    device_name: device.display_name.clone(),
                    local_temperature_c: reading.and_then(|reading| reading.value),
                    measured_at: reading.map(|reading| reading.measured_at),
                    offset_k: assignment
                        .temperature_backup_offset_k
                        .unwrap_or(Decimal::ZERO),
                    last_external_write_at: self
                        .state
                        .devices
                        .get(&device.id)
                        .and_then(|memory| memory.last_external_write_at),
                };
                let assessment = assess(&candidate, now, self.parameter.sensor_timeout_seconds);
                Some((candidate, assessment))
            })
            .collect()
    }

    /// `None`: the operator switched it off and no episode is open.
    pub(super) fn advance_sensor_failure(&mut self) -> Result<Option<Failure>, RuleError> {
        let now = self.cycle.now;
        let row = self.memory.sensor_failure.clone();
        if !self.zone.sensor_failure_enabled
            && row.as_ref().is_none_or(|row| row.episode_id.is_none())
        {
            return Ok(None);
        }
        let (profile, _) = self.cycle.configuration.emergency_policy(self.zone)?;
        let candidates = self.candidates();
        let wall_probe = SensorInput {
            value: self.zone_state.temperature_c,
            measured_at: self.zone_state.measured_at,
        };
        let chosen = choose(&candidates);

        // The newest reading of several sensors can step back when one drops out. The older one
        // was already counted and must not count again.
        let counted = row
            .as_ref()
            .filter(|row| row.active_source_device_id.is_none())
            .and_then(|row| row.last_counted_measurement_at);
        let output = advance(
            row.as_ref().map(stage_state).as_ref(),
            &StageInput {
                now,
                enabled: self.zone.sensor_failure_enabled,
                wall_probe: SourceReading {
                    usable: wall_probe.status(now, self.parameter.sensor_timeout_seconds)
                        == SensorStatus::Ok,
                    measured_at: wall_probe
                        .measured_at
                        .map(|at| at.max(counted.unwrap_or(at))),
                    device_id: None,
                },
                replacement: SourceReading {
                    usable: chosen.is_some(),
                    measured_at: chosen.and_then(|(candidate, _)| candidate.measured_at),
                    device_id: chosen.map(|(candidate, _)| candidate.device_id),
                },
                recovery_seconds: profile.recovery_seconds.into(),
                recovery_samples: profile.recovery_samples.into(),
            },
        );

        let previous_episode = row.as_ref().and_then(|row| row.episode_id);
        let events = &output.events;
        let episode_id = if let Some(trigger) = events.started_by {
            Some(self.start_episode(trigger)?)
        } else if output.state.episode_open {
            previous_episode
        } else {
            if let (true, Some(id)) = (events.episode_ended, previous_episode) {
                self.outcome.episodes_ended.push(EpisodeEnd {
                    id,
                    zone_id: self.zone.id,
                    ended_at: now,
                    ended_reason_code: events.reason_code,
                });
            }
            None
        };
        let failure_started_at = if events.started_by.is_some() {
            Some(now)
        } else if output.state.episode_open {
            row.as_ref().and_then(|row| row.failure_started_at)
        } else {
            None
        };
        let next = output.state;
        self.memory.sensor_failure = Some(SensorFailureState {
            episode_id,
            stage: next.stage,
            failure_started_at,
            active_source_device_id: next.tracked_device_id,
            source_measured_at: next.source_measured_at,
            recovery_started_at: next.recovery_started_at,
            last_counted_measurement_at: next.last_counted_measurement_at,
            recovery_sample_count: next.recovery_sample_count,
            handover_due_signalled: next.handover_due_signalled,
        });

        let replacement = (next.stage == Stage::Replacement).then(|| Replacement {
            temperature_c: chosen.and_then(|(_, assessment)| assessment.corrected_c),
            device_name: chosen.map(|(candidate, _)| candidate.device_name.clone()),
        });
        self.compare_sources(wall_probe.value, &candidates, next.stage);
        Ok(Some(Failure {
            stage: next.stage,
            ended: output.events.episode_ended,
            replacement,
            episode_id,
        }))
    }

    fn start_episode(&mut self, trigger_kind: Trigger) -> Result<i64, RuleError> {
        let configuration = self.cycle.configuration;
        let zone = self.zone;
        let (profile, emergency_setpoint_c) = configuration.emergency_policy(zone)?;
        let sources = &zone.temperature_sources;
        let names: Vec<&str> = sources
            .iter()
            .filter_map(|id| configuration.devices.get(id))
            .map(|device| device.display_name.as_str())
            .collect();
        let names: String = names.join(", ").chars().take(MAX_NAME_CHARACTERS).collect();
        self.last_episode_id += 1;
        self.outcome.episodes_started.push(EpisodeStart {
            id: self.last_episode_id,
            zone_id: zone.id,
            zone_name: zone.display_name.clone(),
            started_at: self.cycle.now,
            trigger_kind,
            profile_version: profile.version,
            fixed_on_seconds: profile.fixed_on_seconds.into(),
            fixed_off_seconds: profile.fixed_off_seconds.into(),
            recovery_seconds: profile.recovery_seconds.into(),
            recovery_samples: profile.recovery_samples.into(),
            warm_restart_hysteresis_k: stored(profile.warm_restart_hysteresis_k, 4),
            emergency_setpoint_c: stored(emergency_setpoint_c, 2),
            sensor_timeout_seconds: self.parameter.sensor_timeout_seconds,
            source_device_id: match sources[..] {
                [only] => Some(only),
                _ => None,
            },
            source_device_name: (!sources.is_empty()).then_some(names),
        });
        Ok(self.last_episode_id)
    }

    /// One comparison per new reading of a candidate, not per cycle.
    fn compare_sources(
        &mut self,
        wall_probe_c: Option<Decimal>,
        candidates: &[(Candidate, Assessment)],
        stage: Stage,
    ) {
        for (candidate, assessment) in candidates {
            let Some(measured_at) = candidate.measured_at else {
                continue;
            };
            let comparable = wall_probe_c.is_some() && candidate.local_temperature_c.is_some();
            let known = self
                .state
                .devices
                .get(&candidate.device_id)
                .is_some_and(|device| device.compared.contains(&measured_at));
            if known || !(comparable || stage == Stage::Replacement) {
                continue;
            }
            let round = |value: Option<Decimal>| value.map(|value| stored(value, 2));
            self.outcome.source_comparisons.push(SourceComparison {
                zone_id: self.zone.id,
                zone_name: self.zone.display_name.clone(),
                device_id: candidate.device_id,
                device_name: candidate.device_name.clone(),
                measured_at,
                wall_probe_c: round(wall_probe_c),
                raw_c: round(candidate.local_temperature_c),
                corrected_c: round(assessment.corrected_c),
                echo: assessment.echo,
                usable: assessment.usable,
            });
        }
    }

    /// What is really known about a relay when the emergency begins. A relay that has been on
    /// for its minimum has nothing left to complete.
    fn prior_phase(&self, device_id: i64) -> Option<PriorPhaseHint> {
        let (sent_at, on) = self.state.devices.get(&device_id)?.last_switch?;
        let on = on?;
        let elapsed_seconds = whole_seconds(sent_at, self.cycle.now);
        let known =
            elapsed_seconds >= 0 && !(on && elapsed_seconds >= self.parameter.min_on_seconds);
        known.then_some(PriorPhaseHint {
            on,
            elapsed_seconds,
        })
    }

    /// Plans every actuator of the zone. The decision of the zone itself stays what it is.
    pub(super) fn plan_emergency_actuators(&mut self, failure: &Failure) -> Result<(), RuleError> {
        let configuration = self.cycle.configuration;
        let now = self.cycle.now;
        let zone = self.zone;
        let episode_id = failure
            .episode_id
            .ok_or(RuleError("emergency operation without an episode"))?;
        let (profile, emergency_setpoint_c) = configuration.emergency_policy(zone)?;
        let (outdoor_status, outdoor_c) = ingest::outdoor(configuration, self.state, now);
        let interval = i64::from(configuration.settings.shadow_interval_seconds);

        for (assignment, device, kind) in configuration.emergency_actuators(zone) {
            let known = self.memory.actuators.get(&assignment.id);
            let same_episode = known.filter(|row| row.episode_id == episode_id);
            let mut next = known.cloned().unwrap_or(ActuatorState {
                episode_id,
                simulated_phase: None,
                simulated_phase_deadline_at: None,
                simulated_on_seconds: None,
                simulated_off_seconds: None,
                simulated_cycle_source: None,
                simulated_warm_locked: None,
                simulated_handover_attempted_at: None,
                simulated_last_command_state: None,
                simulated_last_command_at: None,
                last_successful_command_state: None,
                last_evaluated_at: now,
                profile_version: profile.version,
            });
            next.episode_id = episode_id;
            next.last_evaluated_at = now;
            next.profile_version = profile.version;

            let (action, reason_code, reason) = match kind {
                ActuatorKind::Thermostat => {
                    let attempted = same_episode
                        .is_some_and(|row| row.simulated_handover_attempted_at.is_some());
                    if same_episode.is_none() {
                        next.simulated_handover_attempted_at = None;
                        next.simulated_last_command_state = None;
                        next.simulated_last_command_at = None;
                        next.set_cycle(None);
                    }
                    let plan = plan_thermostat(
                        attempted,
                        now,
                        &device.display_name,
                        emergency_setpoint_c,
                        true,
                    );
                    if plan.handover_attempted_at.is_some() {
                        next.simulated_handover_attempted_at = plan.handover_attempted_at;
                        next.simulated_last_command_state = Some(true);
                        next.simulated_last_command_at = Some(now);
                    }
                    (plan.action, IntentCode::Plan(plan.reason_code), plan.reason)
                }
                ActuatorKind::Switch => {
                    let prior = same_episode.and_then(ActuatorState::cycle);
                    let input = CycleInput {
                        now,
                        profile: profile.cycle(),
                        outdoor: OutdoorSample {
                            value_c: outdoor_c,
                            usable: outdoor_status == SensorStatus::Ok,
                        },
                        min_on_seconds: self.parameter.min_on_seconds,
                        min_off_seconds: self.parameter.min_off_seconds,
                        stale_state_seconds: (interval * 5).max(300),
                        prior: match prior {
                            None => self.prior_phase(device.id),
                            Some(_) => None,
                        },
                    };
                    let plan = plan_switch(prior.as_ref(), &input);
                    next.set_cycle(Some(&plan.cycle.state));
                    (
                        plan.action,
                        IntentCode::Cycle(plan.reason_code),
                        plan.reason,
                    )
                }
            };
            let cycle = match kind {
                ActuatorKind::Switch => next.cycle(),
                ActuatorKind::Thermostat => None,
            };
            self.outcome.actuator_intents.push(ActuatorIntent {
                episode_id,
                zone_id: zone.id,
                zone_device_id: assignment.id,
                zone_name: zone.display_name.clone(),
                device_name: device.display_name.clone(),
                decided_at: now,
                action,
                reason_code,
                reason,
                phase: cycle.as_ref().map(|cycle| cycle.phase),
                phase_deadline_at: cycle.as_ref().map(|cycle| cycle.phase_deadline),
                cycle_source: cycle.as_ref().map(|cycle| cycle.source),
                on_seconds: cycle.as_ref().map(|cycle| cycle.on_seconds),
                off_seconds: cycle.as_ref().map(|cycle| cycle.off_seconds),
                outdoor_c: outdoor_c
                    .filter(|_| cycle.is_some())
                    .map(|value| stored(value, 2)),
                profile_version: profile.version,
            });
            self.memory.actuators.insert(assignment.id, next);
        }
        Ok(())
    }
}
