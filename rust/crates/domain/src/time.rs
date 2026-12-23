//! `thermoctl/domain/time.py`, as far as the control crate does not have it.

use jiff::civil::DateTime;
use jiff::tz::{AmbiguousOffset, TimeZone};
use jiff::{SignedDuration, Timestamp, ToSpan};
use thermoctl_db::naive_utc;

use crate::{Error, Result};

const OUT_OF_RANGE: Error = Error::Internal("moment out of range");

/// A stored (naive UTC) moment as an instant.
pub fn instant(moment: DateTime) -> Result<Timestamp> {
    moment
        .to_zoned(TimeZone::UTC)
        .map(|zoned| zoned.timestamp())
        .map_err(|_| OUT_OF_RANGE)
}

/// The moment at which the local wall clock first reaches `wall`: the first of two readings in a
/// repeated hour, the jump itself if the clocks skip it.
pub fn wall_clock_reached_at(wall: DateTime, zone: &TimeZone) -> Result<Timestamp> {
    let ambiguous = zone.to_ambiguous_timestamp(wall);
    match ambiguous.offset() {
        AmbiguousOffset::Unambiguous { offset } | AmbiguousOffset::Fold { before: offset, .. } => {
            offset.to_timestamp(wall).map_err(|_| OUT_OF_RANGE)
        }
        AmbiguousOffset::Gap { after, .. } => {
            let early = after.to_timestamp(wall).map_err(|_| OUT_OF_RANGE)?;
            zone.following(early)
                .next()
                .map(|change| change.timestamp())
                .ok_or(OUT_OF_RANGE)
        }
    }
}

/// Weekday (1 is Monday) and minute of the day of every point of a week's schedule, as minutes
/// from Monday 00:00.
pub fn week_minute(weekday: i64, minute_of_day: i64) -> i64 {
    (weekday - 1)
        .saturating_mul(1440)
        .saturating_add(minute_of_day)
}

/// `schedule.next_switch_utc`: the earliest moment strictly after `now` at which the wall clock
/// reaches one of the points.
pub fn next_switch(points: &[i64], now: DateTime, zone: &TimeZone) -> Result<Option<DateTime>> {
    let now = instant(now)?;
    let local = zone.to_datetime(now);
    let weekday = i64::from(local.weekday().to_monday_zero_offset());
    let week_start = local
        .date()
        .checked_sub(weekday.days())
        .map_err(|_| OUT_OF_RANGE)?
        .at(0, 0, 0, 0);
    let mut earliest: Option<Timestamp> = None;
    for week in [0_i64, 1] {
        for minute in points {
            let offset = week.saturating_mul(10_080).saturating_add(*minute);
            let wall = week_start
                .checked_add(SignedDuration::from_secs(offset.saturating_mul(60)))
                .map_err(|_| OUT_OF_RANGE)?;
            let moment = wall_clock_reached_at(wall, zone)?;
            if moment > now && earliest.is_none_or(|best| moment < best) {
                earliest = Some(moment);
            }
        }
    }
    Ok(earliest.map(naive_utc))
}

#[cfg(test)]
mod tests {
    use super::*;
    use jiff::civil::date;

    fn berlin() -> TimeZone {
        TimeZone::get("Europe/Berlin").expect("bundled")
    }

    #[test]
    fn a_skipped_time_is_reached_at_the_jump_and_a_repeated_one_in_the_first_pass() {
        let skipped = wall_clock_reached_at(date(2026, 3, 29).at(2, 30, 0, 0), &berlin()).unwrap();
        assert_eq!(skipped.to_string(), "2026-03-29T01:00:00Z");
        let repeated =
            wall_clock_reached_at(date(2026, 10, 25).at(2, 30, 0, 0), &berlin()).unwrap();
        assert_eq!(repeated.to_string(), "2026-10-25T00:30:00Z");
    }

    #[test]
    fn the_next_switch_is_strictly_later_and_wraps_into_the_next_week() {
        // Monday 06:00 local is 05:00 UTC in winter.
        let monday_six = week_minute(1, 360);
        let at = date(2026, 1, 5).at(5, 0, 0, 0);
        let next = next_switch(&[monday_six], at, &berlin()).unwrap();
        assert_eq!(next, Some(date(2026, 1, 12).at(5, 0, 0, 0)));
        assert_eq!(next_switch(&[], at, &berlin()).unwrap(), None);
    }
}
