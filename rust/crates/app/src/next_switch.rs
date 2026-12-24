//! The next schedule switch as a real moment (`domain/schedule.next_switch_utc`).

use jiff::civil::DateTime;
use jiff::tz::{AmbiguousOffset, TimeZone};
use jiff::{Timestamp, ToSpan};
use thermoctl_control::config::SchedulePoint;

/// When the local wall clock first reaches `wall`. In a repeated hour the first pass; in a
/// skipped hour the moment the clock jumps past it.
fn reached_at(wall: DateTime, zone: &TimeZone) -> Option<Timestamp> {
    let ambiguous = zone.to_ambiguous_timestamp(wall);
    match ambiguous.offset() {
        AmbiguousOffset::Gap { .. } => {
            let before = ambiguous.earlier().ok()?;
            Some(zone.following(before).next()?.timestamp())
        }
        _ => ambiguous.earlier().ok(),
    }
}

/// Strictly after `now`; `None` without a point. An unknown time zone reads as none, too.
pub fn next_switch(points: &[SchedulePoint], now: Timestamp, zone: &TimeZone) -> Option<Timestamp> {
    let today = zone.to_datetime(now).date();
    let monday = today
        .checked_sub(i64::from(today.weekday().to_monday_zero_offset()).days())
        .ok()?
        .to_datetime(jiff::civil::Time::midnight());
    let mut next: Option<Timestamp> = None;
    for week in [0, 1] {
        for point in points {
            let minute = (i64::from(point.weekday) - 1) * 1440 + i64::from(point.minute_of_day);
            let wall = monday
                .checked_add((week * 7 * 1440 + minute).minutes())
                .ok()?;
            let Some(moment) = reached_at(wall, zone) else {
                continue;
            };
            if moment > now && next.is_none_or(|found| moment < found) {
                next = Some(moment);
            }
        }
    }
    next
}
