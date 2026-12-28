//! On and off phases of one relay in emergency operation (`thermoctl/domain/emergency_cycle.py`).
//!
//! A pair is one off phase and the on phase after it. Its durations are fixed at the start of the
//! pair, so a moving outdoor value never cuts a running phase short.

use serde::{Deserialize, Serialize};
use thermoctl_types::{Decimal, Rounding, Timestamp};

use crate::clock::{elapsed, seconds, shift};
use crate::codes::codes;
use crate::text::{duration, temperature};

codes!(Phase {
    On = "ein",
    Off = "aus",
});

codes!(CycleSource {
    Fixed = "festtakt",
    Curve = "kennlinie",
});

codes!(CycleCode {
    Entry = "sensorausfall_takt_eintritt",
    Continue = "sensorausfall_takt_laeuft",
    Transition = "sensorausfall_takt_wechsel",
    WarmLock = "sensorausfall_takt_warmsperre",
    Disturbed = "sensorausfall_takt_gestoert",
});

/// `on_seconds == 0` is a genuine off point and never raised to a minimum duration.
#[derive(Debug, Clone, Deserialize)]
pub struct CurvePoint {
    pub outdoor_c: Decimal,
    pub on_seconds: i64,
    pub off_seconds: i64,
}

#[derive(Debug, Clone, Deserialize)]
pub struct CycleProfile {
    pub fixed_on_seconds: i64,
    pub fixed_off_seconds: i64,
    pub warm_restart_hysteresis_k: Decimal,
    /// Empty: the fixed durations apply.
    pub curve_points: Vec<CurvePoint>,
}

#[derive(Debug, Clone, Copy, Deserialize)]
pub struct OutdoorSample {
    pub value_c: Option<Decimal>,
    pub usable: bool,
}

/// What is known about the relay when the emergency begins.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub struct PriorPhaseHint {
    pub on: bool,
    pub elapsed_seconds: i64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct CycleState {
    pub phase: Phase,
    pub phase_started_at: Timestamp,
    pub phase_deadline: Timestamp,
    pub source: CycleSource,
    pub on_seconds: i64,
    pub off_seconds: i64,
    pub warm_locked: bool,
}

#[derive(Debug, Clone, Deserialize)]
pub struct CycleInput {
    pub now: Timestamp,
    pub profile: CycleProfile,
    pub outdoor: OutdoorSample,
    pub min_on_seconds: i64,
    pub min_off_seconds: i64,
    /// A state overdue by more than this is not trusted any more.
    pub stale_state_seconds: i64,
    /// Only used on the first entry; `None` is unknown.
    pub prior: Option<PriorPhaseHint>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct CycleDecision {
    pub heating_requested: bool,
    pub reason_code: CycleCode,
    pub reason: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct CycleOutput {
    pub state: CycleState,
    pub decision: CycleDecision,
}

struct Pair {
    on_seconds: i64,
    off_seconds: i64,
    source: CycleSource,
    warm_locked: bool,
}

/// Linear between the points, constant beyond them, rounded to whole seconds.
fn interpolate(points: &[CurvePoint], outdoor_c: Decimal) -> Option<(i64, i64)> {
    let mut ordered: Vec<&CurvePoint> = points.iter().collect();
    ordered.sort_by_key(|point| point.outdoor_c);
    let ends = |point: &CurvePoint| Some((point.on_seconds, point.off_seconds));
    let (first, last) = (ordered.first()?, ordered.last()?);
    if outdoor_c <= first.outdoor_c {
        return ends(first);
    }
    if outdoor_c >= last.outdoor_c {
        return ends(last);
    }
    let bracket = ordered
        .windows(2)
        .find(|pair| pair[0].outdoor_c <= outdoor_c && outdoor_c <= pair[1].outdoor_c)?;
    let (lower, upper) = (bracket[0], bracket[1]);
    let fraction = (outdoor_c - lower.outdoor_c).checked_div(upper.outdoor_c - lower.outdoor_c)?;
    let between = |low: i64, high: i64| {
        (Decimal::from(low) + fraction * Decimal::from(high - low))
            .quantize(0, Rounding::HalfUp)
            .and_then(|whole| whole.to_string().parse().ok())
    };
    Some((
        between(lower.on_seconds, upper.on_seconds)?,
        between(lower.off_seconds, upper.off_seconds)?,
    ))
}

/// The durations of the pair that starts now.
fn resolve_pair(cycle: &CycleInput, was_warm_locked: bool) -> Pair {
    let profile = &cycle.profile;
    let curve = match cycle.outdoor.value_c {
        Some(value) if cycle.outdoor.usable => {
            interpolate(&profile.curve_points, value).map(|durations| (value, durations))
        }
        _ => None,
    };
    let Some((outdoor_c, (on, off))) = curve else {
        return Pair {
            on_seconds: profile.fixed_on_seconds.max(cycle.min_on_seconds),
            off_seconds: profile.fixed_off_seconds.max(cycle.min_off_seconds),
            source: CycleSource::Fixed,
            warm_locked: false,
        };
    };
    let threshold = profile
        .curve_points
        .iter()
        .filter(|point| point.on_seconds == 0)
        .map(|point| point.outdoor_c)
        .min();
    let warm_locked = if was_warm_locked {
        !threshold
            .is_some_and(|threshold| outdoor_c < threshold - profile.warm_restart_hysteresis_k)
    } else {
        threshold.is_some_and(|threshold| outdoor_c >= threshold)
    };
    Pair {
        on_seconds: if warm_locked || on <= 0 {
            0
        } else {
            on.max(cycle.min_on_seconds)
        },
        off_seconds: off.max(cycle.min_off_seconds),
        source: CycleSource::Curve,
        warm_locked,
    }
}

fn source_text(source: CycleSource) -> &'static str {
    match source {
        CycleSource::Curve => "Außenkennlinie",
        CycleSource::Fixed => "fester Rhythmus",
    }
}

fn explain(state: &CycleState, outdoor: OutdoorSample, lead_in: &str) -> String {
    let source = source_text(state.source);
    let outdoor = match outdoor.value_c {
        Some(value) => format!(
            "Außentemperatur {} ({})",
            temperature(value),
            if outdoor.usable {
                "brauchbar"
            } else {
                "unbrauchbar"
            }
        ),
        None => "keine Außentemperaturmessung".to_owned(),
    };
    let (on, off) = (state.on_seconds, state.off_seconds);
    let (phase, length) = match state.phase {
        Phase::On => ("Ein", on),
        Phase::Off => ("Aus", off),
    };
    let (length, on, off) = (duration(length), duration(on), duration(off));
    format!(
        "{lead_in} {phase}-Phase für {length}, Taktquelle {source}, {outdoor}. \
         Takt: {on} Ein / {off} Aus."
    )
}

fn output(
    state: CycleState,
    reason_code: CycleCode,
    outdoor: OutdoorSample,
    lead_in: &str,
) -> CycleOutput {
    CycleOutput {
        decision: CycleDecision {
            heating_requested: state.phase == Phase::On,
            reason_code,
            reason: explain(&state, outdoor, lead_in),
        },
        state,
    }
}

fn begin(pair: Pair, phase: Phase, started_at: Timestamp, duration: i64) -> CycleState {
    CycleState {
        phase,
        phase_started_at: started_at,
        phase_deadline: shift(started_at, duration),
        source: pair.source,
        on_seconds: pair.on_seconds,
        off_seconds: pair.off_seconds,
        warm_locked: pair.warm_locked,
    }
}

fn enter(cycle: &CycleInput, disturbed: bool) -> CycleOutput {
    let pair = resolve_pair(cycle, false);
    let prior = if disturbed { None } else { cycle.prior };
    let (reason_code, lead_in) = if disturbed {
        (
            CycleCode::Disturbed,
            "Störung erkannt, Notbetriebstakt neu gestartet:",
        )
    } else {
        (CycleCode::Entry, "Notbetriebstakt startet:")
    };

    if let Some(PriorPhaseHint {
        on: true,
        elapsed_seconds,
    }) = prior
    {
        // A running relay first completes its minimum on time.
        let remaining = cycle.min_on_seconds.saturating_sub(elapsed_seconds).max(0);
        let source = source_text(pair.source);
        let started_at = shift(cycle.now, elapsed_seconds.saturating_neg());
        let remaining = duration(remaining);
        return CycleOutput {
            state: begin(pair, Phase::On, started_at, cycle.min_on_seconds),
            decision: CycleDecision {
                heating_requested: true,
                reason_code,
                reason: format!(
                    "Notbetriebstakt übernimmt eine bereits laufende Ein-Phase: verbleibende \
                     Mindest-Ein-Dauer {remaining} werden gehalten, danach Aus nach Takt \
                     ({source})."
                ),
            },
        };
    }

    // Never credit more than the phase itself, or the next cycle would find it overdue.
    let off = pair.off_seconds;
    let credited = prior.map_or(0, |prior| prior.elapsed_seconds.min(off));
    let state = begin(pair, Phase::Off, shift(cycle.now, -credited), off);
    output(state, reason_code, cycle.outdoor, lead_in)
}

/// One cycle. `None` is the first entry into emergency operation for this relay.
pub fn advance(state: Option<&CycleState>, cycle: &CycleInput) -> CycleOutput {
    let Some(state) = state else {
        return enter(cycle, false);
    };
    let overdue = elapsed(state.phase_deadline, cycle.now);
    if cycle.now < state.phase_started_at || overdue > seconds(cycle.stale_state_seconds) {
        return enter(cycle, true);
    }
    if cycle.now < state.phase_deadline {
        return output(
            state.clone(),
            CycleCode::Continue,
            cycle.outdoor,
            "Notbetriebstakt läuft weiter, aktuelle",
        );
    }

    const CHANGES: &str = "Notbetriebstakt wechselt auf";
    if state.phase == Phase::On {
        let off = state.off_seconds;
        let pair = Pair {
            on_seconds: state.on_seconds,
            off_seconds: off,
            source: state.source,
            warm_locked: state.warm_locked,
        };
        let next = begin(pair, Phase::Off, cycle.now, off);
        return output(next, CycleCode::Transition, cycle.outdoor, CHANGES);
    }
    let pair = resolve_pair(cycle, state.warm_locked);
    let (on, off) = (pair.on_seconds, pair.off_seconds);
    if on == 0 {
        let next = begin(pair, Phase::Off, cycle.now, off);
        let lead_in = "Wiederanlaufsperre hält";
        return output(next, CycleCode::WarmLock, cycle.outdoor, lead_in);
    }
    let next = begin(pair, Phase::On, cycle.now, on);
    output(next, CycleCode::Transition, cycle.outdoor, CHANGES)
}
