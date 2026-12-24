//! Outdoor temperature feed-forward for PI (`thermoctl/domain/pi_feedforward.py`).

use thermoctl_types::{Decimal, Timestamp};

use crate::RuleError;
use crate::clock::{HOUR, elapsed, seconds, shift};

/// The newest outdoor value counts at most this long.
pub const OUTDOOR_TIMEOUT_SECONDS: i64 = 3 * HOUR;

/// Time-weighted mean of the last hours: a value counts for as long as it held. `samples` are
/// ordered by time; an unusable reading is `None` and does not end the value before it.
pub fn smoothed_outdoor(
    samples: &[(Timestamp, Option<Decimal>)],
    now: Timestamp,
    smoothing_hours: i64,
) -> Result<Option<Decimal>, RuleError> {
    if smoothing_hours <= 0 {
        return Err(RuleError("the smoothing time must be positive"));
    }
    let window_start = shift(now, -smoothing_hours.saturating_mul(HOUR));
    let valid: Vec<(Timestamp, Decimal)> = samples
        .iter()
        .filter(|(at, _)| *at <= now)
        .filter_map(|(at, value)| Some((*at, (*value)?)))
        .collect();
    let Some(&(newest_at, newest)) = valid.last() else {
        return Ok(None);
    };
    if elapsed(newest_at, now) > seconds(OUTDOOR_TIMEOUT_SECONDS) {
        return Ok(None);
    }

    let first_inside = valid.partition_point(|(at, _)| *at < window_start);
    let first_counted = first_inside.saturating_sub(1);
    let mut weighted = Decimal::ZERO;
    let mut total: i64 = 0;
    if first_inside < valid.len() {
        for (index, &(at, value)) in valid.iter().enumerate().skip(first_counted) {
            let end = valid.get(index + 1).map_or(now, |next| next.0);
            let weight = end.as_microsecond() - at.max(window_start).as_microsecond();
            weighted = weighted + value * Decimal::from(weight);
            total = total.saturating_add(weight);
        }
    }
    Ok(weighted.checked_div(Decimal::from(total)).or(Some(newest)))
}

/// `gain * (setpoint - outdoor)` between 0 and 1. The setpoint is the one before the solar setback.
pub fn feedforward_duty(gain: Decimal, setpoint_c: Decimal, outdoor_c: Option<Decimal>) -> Decimal {
    let Some(outdoor_c) = outdoor_c else {
        return Decimal::ZERO;
    };
    Decimal::ZERO.max(Decimal::ONE.min(gain * (setpoint_c - outdoor_c)))
}
