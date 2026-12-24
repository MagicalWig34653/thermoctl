//! Stages of a sensor failure and the way back (`thermoctl/domain/emergency_operation.py`).
//!
//! An episode lasts from leaving `Normal` until `Normal` is reached again. The way back needs a
//! number of different readings of one and the same source over a minimum time.

use serde::{Deserialize, Serialize};
use thermoctl_types::Timestamp;

use crate::clock::whole_seconds;
use crate::codes::codes;

codes!(Stage {
    Normal = "normal",
    Replacement = "ersatzquelle",
    Emergency = "notbetrieb",
    ReturnCheck = "rueckkehrpruefung",
});

impl Stage {
    /// The actuators follow the emergency plan.
    pub fn is_emergency(self) -> bool {
        matches!(self, Self::Emergency | Self::ReturnCheck)
    }
}

codes!(SourceKind {
    WallProbe = "wandfuehler",
    Replacement = "ersatzquelle",
});

codes!(Trigger {
    WallProbe = "wandfuehler",
    AllSources = "alle_quellen",
});

codes!(StageCode {
    Normal = "sensorausfall_normal",
    ReplacementEntry = "sensorausfall_ersatzquelle_eintritt",
    ReplacementHolds = "sensorausfall_ersatzquelle_haelt",
    EmergencyEntry = "sensorausfall_notbetrieb_eintritt",
    EmergencyHolds = "sensorausfall_notbetrieb_haelt",
    ReturnStarts = "sensorausfall_rueckkehr_startet",
    ReturnRuns = "sensorausfall_rueckkehr_laeuft",
    ReturnRestart = "sensorausfall_rueckkehr_quellenwechsel",
    Relapse = "sensorausfall_rueckkehr_rueckfall",
    ReturnDone = "sensorausfall_rueckkehr_abgeschlossen",
    Disabled = "sensorausfall_deaktiviert",
});

#[derive(Debug, Clone, Copy, Deserialize)]
pub struct SourceReading {
    pub usable: bool,
    pub measured_at: Option<Timestamp>,
    /// Only for a usable replacement.
    pub device_id: Option<i64>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct StageInput {
    pub now: Timestamp,
    pub enabled: bool,
    pub wall_probe: SourceReading,
    pub replacement: SourceReading,
    pub recovery_seconds: i64,
    pub recovery_samples: i64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct StageState {
    pub stage: Stage,
    pub tracked_kind: Option<SourceKind>,
    pub tracked_device_id: Option<i64>,
    pub source_measured_at: Option<Timestamp>,
    pub recovery_started_at: Option<Timestamp>,
    pub last_counted_measurement_at: Option<Timestamp>,
    pub recovery_sample_count: i64,
    pub episode_open: bool,
    pub handover_due_signalled: bool,
}

impl StageState {
    const fn plain(stage: Stage, episode_open: bool, handover_due_signalled: bool) -> Self {
        Self {
            stage,
            tracked_kind: None,
            tracked_device_id: None,
            source_measured_at: None,
            recovery_started_at: None,
            last_counted_measurement_at: None,
            recovery_sample_count: 0,
            episode_open,
            handover_due_signalled,
        }
    }

    pub const NORMAL: Self = Self::plain(Stage::Normal, false, false);
    const EMERGENCY: Self = Self::plain(Stage::Emergency, true, true);
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct StageEvents {
    /// Set in the cycle an episode begins.
    pub started_by: Option<Trigger>,
    pub episode_ended: bool,
    /// Once per episode, when it first reaches an emergency stage.
    pub handover_due: bool,
    pub reason_code: StageCode,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct StageOutput {
    pub state: StageState,
    pub events: StageEvents,
}

fn output(state: StageState, reason_code: StageCode) -> StageOutput {
    StageOutput {
        state,
        events: StageEvents {
            started_by: None,
            episode_ended: false,
            handover_due: false,
            reason_code,
        },
    }
}

fn started(mut output: StageOutput, trigger: Trigger, handover_due: bool) -> StageOutput {
    output.events.started_by = Some(trigger);
    output.events.handover_due = handover_due;
    output
}

fn from_normal(input: &StageInput) -> StageOutput {
    if input.wall_probe.usable {
        return output(StageState::NORMAL, StageCode::Normal);
    }
    if input.replacement.usable {
        let state = StageState::plain(Stage::Replacement, true, false);
        return started(
            output(state, StageCode::ReplacementEntry),
            Trigger::WallProbe,
            false,
        );
    }
    started(
        output(StageState::EMERGENCY, StageCode::EmergencyEntry),
        Trigger::AllSources,
        true,
    )
}

fn from_replacement(current: &StageState, input: &StageInput) -> StageOutput {
    if input.wall_probe.usable {
        let mut result = progress(current, input, SourceKind::WallProbe);
        if !input.replacement.usable && result.state.stage == Stage::Replacement {
            // Nothing confirmed is left to regulate against: the check goes on with its count,
            // but on the emergency cycle.
            result.state.stage = Stage::ReturnCheck;
            result.state.handover_due_signalled = true;
            result.events.handover_due = !current.handover_due_signalled;
            result.events.reason_code = StageCode::EmergencyEntry;
        }
        return result;
    }
    if input.replacement.usable {
        let state = StageState::plain(Stage::Replacement, true, current.handover_due_signalled);
        return output(state, StageCode::ReplacementHolds);
    }
    let mut result = output(StageState::EMERGENCY, StageCode::EmergencyEntry);
    result.events.handover_due = !current.handover_due_signalled;
    result
}

fn reading(input: &StageInput, kind: SourceKind) -> SourceReading {
    match kind {
        SourceKind::WallProbe => SourceReading {
            device_id: None,
            ..input.wall_probe
        },
        SourceKind::Replacement => input.replacement,
    }
}

fn begin_return(input: &StageInput, kind: SourceKind, reason_code: StageCode) -> StageOutput {
    let source = reading(input, kind);
    let state = StageState {
        stage: Stage::ReturnCheck,
        tracked_kind: Some(kind),
        tracked_device_id: source.device_id,
        source_measured_at: source.measured_at,
        recovery_started_at: Some(input.now),
        last_counted_measurement_at: source.measured_at,
        recovery_sample_count: source.measured_at.is_some().into(),
        episode_open: true,
        handover_due_signalled: true,
    };
    output(state, reason_code)
}

fn from_emergency(current: &StageState, input: &StageInput) -> StageOutput {
    if input.wall_probe.usable {
        begin_return(input, SourceKind::WallProbe, StageCode::ReturnStarts)
    } else if input.replacement.usable {
        begin_return(input, SourceKind::Replacement, StageCode::ReturnStarts)
    } else {
        output(current.clone(), StageCode::EmergencyHolds)
    }
}

fn from_return_check(current: &StageState, input: &StageInput) -> StageOutput {
    let kind = current.tracked_kind.unwrap_or(SourceKind::WallProbe);
    let source = reading(input, kind);
    if !source.usable {
        return output(StageState::EMERGENCY, StageCode::Relapse);
    }
    if kind == SourceKind::Replacement && source.device_id != current.tracked_device_id {
        return begin_return(input, kind, StageCode::ReturnRestart);
    }
    progress(current, input, kind)
}

/// Counts readings of the usable source `kind` and completes the way back.
fn progress(current: &StageState, input: &StageInput, kind: SourceKind) -> StageOutput {
    let source = reading(input, kind);
    let started_at = current.recovery_started_at.unwrap_or(input.now);
    let mut count = match current.recovery_started_at {
        Some(_) => current.recovery_sample_count,
        None => 0,
    };
    let mut last_counted = current.last_counted_measurement_at;
    if source.measured_at.is_some() && source.measured_at != last_counted {
        count = count.saturating_add(1);
        last_counted = source.measured_at;
    }

    let lasted = whole_seconds(started_at, input.now);
    if count >= input.recovery_samples && lasted >= input.recovery_seconds {
        let to_normal = kind == SourceKind::WallProbe;
        let state = if to_normal {
            StageState::NORMAL
        } else {
            StageState::plain(Stage::Replacement, true, current.handover_due_signalled)
        };
        let mut result = output(state, StageCode::ReturnDone);
        result.events.episode_ended = to_normal;
        return result;
    }
    let state = StageState {
        stage: current.stage,
        tracked_kind: Some(kind),
        tracked_device_id: source.device_id,
        source_measured_at: source.measured_at,
        recovery_started_at: Some(started_at),
        last_counted_measurement_at: last_counted,
        recovery_sample_count: count,
        episode_open: current.episode_open,
        handover_due_signalled: current.handover_due_signalled,
    };
    output(state, StageCode::ReturnRuns)
}

/// One cycle. `None` is a zone without any stored state.
pub fn advance(state: Option<&StageState>, input: &StageInput) -> StageOutput {
    let current = state.unwrap_or(&StageState::NORMAL);
    if !input.enabled {
        // Not an all-clear: the operator stopped the tracking.
        let mut result = output(StageState::NORMAL, StageCode::Disabled);
        result.events.episode_ended = current.episode_open;
        return result;
    }
    match current.stage {
        Stage::Normal => from_normal(input),
        Stage::Replacement => from_replacement(current, input),
        Stage::Emergency => from_emergency(current, input),
        Stage::ReturnCheck => from_return_check(current, input),
    }
}
