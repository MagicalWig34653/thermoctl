//! A probably open window, inferred from the temperature alone
//! (`thermoctl/domain/window_temperature_drop.py`). A report counts until the next one, for at
//! most an hour; levels are read from it on a one-minute grid.

use jiff::SignedDuration;
use thermoctl_types::{Decimal, Timestamp};

use crate::clock::{MINUTE, elapsed, seconds, shift};

const BASELINE_MINUTES: i64 = 5;
const CONFIRM_MINUTES: i64 = 2;
const MAX_HOLD_MINUTES: i64 = 60;
/// A larger fall says more about the sensor than about a window.
pub const MAX_PLAUSIBLE_DROP_K: Decimal = Decimal::new(60, -1);
const RECOVERY_K: Decimal = Decimal::new(3, -1);

const MAX_GAP: SignedDuration = SignedDuration::from_secs(MAX_HOLD_MINUTES * MINUTE);

/// Reports of one sensor, oldest first.
pub type Samples = [(Timestamp, Decimal)];

fn reports_until(samples: &Samples, moment: Timestamp) -> usize {
    samples.partition_point(|(at, _)| *at <= moment)
}

fn value_at(samples: &Samples, moment: Timestamp) -> Option<Decimal> {
    let (at, value) = *samples[..reports_until(samples, moment)].last()?;
    (elapsed(at, moment) <= MAX_GAP).then_some(value)
}

/// The level at `end` and at each of the minutes before it, as far as known.
fn levels(samples: &Samples, end: Timestamp, count: i64) -> Vec<Decimal> {
    (0..count)
        .filter_map(|minute| value_at(samples, shift(end, -minute * MINUTE)))
        .collect()
}

/// The levels only if all of them are known.
fn all_levels(samples: &Samples, end: Timestamp, count: i64) -> Option<Vec<Decimal>> {
    let found = levels(samples, end, count);
    (found.len() as i64 == count).then_some(found)
}

fn highest(values: &[Decimal]) -> Option<Decimal> {
    values.iter().copied().reduce(Decimal::max)
}

fn median_low(mut values: Vec<Decimal>) -> Option<Decimal> {
    values.sort();
    values.get(values.len().checked_sub(1)? / 2).copied()
}

/// The last report of each moment wins.
fn one_per_moment(samples: &Samples) -> Vec<(Timestamp, Decimal)> {
    let mut result: Vec<(Timestamp, Decimal)> = Vec::with_capacity(samples.len());
    for &(at, value) in samples {
        match result.last_mut() {
            Some(last) if last.0 == at => last.1 = value,
            _ => result.push((at, value)),
        }
    }
    result
}

/// How much colder the sensor is than one window ago, limited by the comparison with two windows
/// ago. `None`: the history cannot answer.
pub fn temperature_drop_k(
    samples: &Samples,
    now: Timestamp,
    window_minutes: i64,
    max_plausible_drop_k: Decimal,
) -> Option<Decimal> {
    let window = window_minutes * MINUTE;
    let before = all_levels(samples, shift(now, -window), BASELINE_MINUTES)?;
    let earlier = all_levels(samples, shift(now, -2 * window), BASELINE_MINUTES)?;
    let current = highest(&all_levels(samples, now, CONFIRM_MINUTES + 1)?)?;
    let fall = median_low(before)? - current;
    if fall >= max_plausible_drop_k {
        return None;
    }
    Some(fall.min(Decimal::from(2) * (median_low(earlier)? - current)))
}

pub fn window_open_suspected(
    samples: &Samples,
    now: Timestamp,
    window_minutes: i64,
    drop_threshold_k: Decimal,
    max_plausible_drop_k: Decimal,
) -> bool {
    temperature_drop_k(samples, now, window_minutes, max_plausible_drop_k)
        .is_some_and(|drop| drop >= drop_threshold_k)
}

/// Whether every minute of the baselines lies after the recovery.
pub fn recovery_comparison_expired(
    closed_at: Timestamp,
    now: Timestamp,
    window_minutes: i64,
) -> bool {
    elapsed(closed_at, now) >= seconds((2 * window_minutes + BASELINE_MINUTES - 1) * MINUTE)
}

/// A fresh fall from the highest confirmed level since the recovery.
pub fn temperature_dropped_since(
    samples: &Samples,
    closed_at: Timestamp,
    now: Timestamp,
    drop_threshold_k: Decimal,
) -> bool {
    let age_minutes = elapsed(closed_at, now).as_micros().div_euclid(60_000_000) as i64;
    if age_minutes <= CONFIRM_MINUTES {
        return false;
    }
    let samples = one_per_moment(samples);
    let Some(current) =
        all_levels(&samples, now, CONFIRM_MINUTES + 1).and_then(|found| highest(&found))
    else {
        return false;
    };
    let threshold = current + drop_threshold_k;
    for minute in CONFIRM_MINUTES..=age_minutes {
        let end = shift(now, -minute * MINUTE);
        let [.., previous, last] = samples[..reports_until(&samples, end)] else {
            break;
        };
        if last.1.min(previous.1) < threshold || elapsed(previous.0, last.0) > MAX_GAP {
            continue;
        }
        let count = BASELINE_MINUTES.min(age_minutes - minute + 1);
        if median_low(levels(&samples, end, count)).is_some_and(|level| level >= threshold) {
            return true;
        }
    }
    false
}

/// Whether the sensor took part in the drop and has risen again for the confirmation time.
pub fn temperature_recovered(
    samples: &Samples,
    opened_at: Timestamp,
    now: Timestamp,
    window_minutes: i64,
    drop_threshold_k: Decimal,
) -> bool {
    let samples = one_per_moment(samples);
    let baseline = all_levels(
        &samples,
        shift(opened_at, -window_minutes * MINUTE),
        BASELINE_MINUTES,
    );
    let (at_opening, since_opening) = samples.split_at(reports_until(&samples, opened_at));
    let (Some(before), Some(_), Some(&(mut last_report, mut last_value)), Some(newest)) = (
        baseline.and_then(median_low),
        value_at(&samples, opened_at),
        at_opening.last(),
        samples.last(),
    ) else {
        return false;
    };
    if elapsed(newest.0, now) > MAX_GAP {
        return false;
    }

    let half = Decimal::new(5, -1);
    let participation_limit = before - drop_threshold_k * half;
    // A single low spike must not fake a rebound: the low needs two reports, or the confirmed
    // drop that opened the contact.
    let mut low = before;
    if window_open_suspected(
        at_opening,
        opened_at,
        window_minutes,
        drop_threshold_k,
        MAX_PLAUSIBLE_DROP_K,
    ) && let Some(level) = highest(&levels(at_opening, opened_at, CONFIRM_MINUTES + 1))
    {
        low = level;
    }
    if let [.., previous, last] = at_opening
        && elapsed(previous.0, last.0) <= MAX_GAP
    {
        low = low.min(last.1.max(previous.1));
    }

    let mut rise_since: Option<Timestamp> = None;
    for &(at, value) in since_opening {
        if elapsed(last_report, at) > MAX_GAP {
            rise_since = None;
        } else {
            low = low.min(last_value.max(value));
        }
        if value < low + RECOVERY_K {
            rise_since = None;
        } else {
            rise_since = rise_since.or(Some(at));
        }
        (last_report, last_value) = (at, value);
    }
    low <= participation_limit
        && rise_since
            .is_some_and(|since| elapsed(since, last_report) >= seconds(CONFIRM_MINUTES * MINUTE))
}

/// The oldest report that can still matter to `temperature_drop_k`.
pub fn history_cutoff(now: Timestamp, window_minutes: i64) -> Timestamp {
    let minutes = 2 * window_minutes + BASELINE_MINUTES + MAX_HOLD_MINUTES;
    shift(now, -minutes * MINUTE)
}
