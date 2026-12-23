//! Which setpoint applies, and why (`thermoctl/domain/schedule.py`, `thermoctl/domain/time.py`).

use jiff::Timestamp;
use jiff::civil::{Date, DateTime, Time};
use jiff::tz::{AmbiguousOffset, TimeZone};
use jiff::{SignedDuration, ToSpan};
use serde::{Deserialize, Serialize};
use thermoctl_types::{Decimal, OperatingMode};

use crate::config::{Configuration, SchedulePoint, Zone};

const FROST_FALLBACK_C: Decimal = Decimal::new(160, -1);

/// A manual setpoint for a while. Cancelling keeps the row.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Override {
    pub id: i64,
    pub zone_id: i64,
    pub setpoint_mode_id: Option<i64>,
    pub temperature_c: Option<Decimal>,
    pub starts_at: Timestamp,
    /// `None` runs until it is cancelled.
    pub ends_at: Option<Timestamp>,
    pub cancelled_at: Option<Timestamp>,
    pub created_at: Timestamp,
}

/// A setback for the whole installation.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Vacation {
    pub id: i64,
    pub starts_at: Timestamp,
    pub ends_at: Timestamp,
    pub setback_temperature_c: Decimal,
    pub cancelled_at: Option<Timestamp>,
}

/// The latest one created among those running now.
pub fn running_override(overrides: &[Override], zone_id: i64, now: Timestamp) -> Option<&Override> {
    overrides
        .iter()
        .filter(|entry| {
            entry.zone_id == zone_id
                && entry.cancelled_at.is_none()
                && entry.starts_at <= now
                && entry.ends_at.is_none_or(|ends_at| ends_at > now)
        })
        .max_by_key(|entry| (entry.created_at, entry.id))
}

pub fn running_vacation(vacations: &[Vacation], now: Timestamp) -> Option<&Vacation> {
    vacations
        .iter()
        .filter(|entry| {
            entry.cancelled_at.is_none() && entry.starts_at <= now && entry.ends_at > now
        })
        .min_by_key(|entry| (entry.starts_at, entry.id))
}

/// Running now or still to come.
pub fn pending_vacation(vacations: &[Vacation], now: Timestamp) -> Option<&Vacation> {
    vacations
        .iter()
        .filter(|entry| entry.cancelled_at.is_none() && entry.ends_at > now)
        .min_by_key(|entry| (entry.starts_at, entry.id))
}

/// The beginning of a local day. A midnight the clocks skip reads with the offset before it.
pub fn local_day_start(day: Date, zone: &TimeZone) -> Option<Timestamp> {
    zone.to_ambiguous_timestamp(day.to_datetime(Time::midnight()))
        .compatible()
        .ok()
}

/// The clock the schedule runs on: local wall-clock time that never runs backwards. In the
/// second pass of a repeated hour it stands still, so every point fires once.
pub fn schedule_clock(now: Timestamp, zone: &TimeZone) -> DateTime {
    let wall = zone.to_datetime(now);
    let AmbiguousOffset::Fold { before, after } = zone.to_ambiguous_timestamp(wall).offset() else {
        return wall;
    };
    if zone.to_offset(now) != after {
        return wall;
    }
    let just_after = now
        .saturating_add(SignedDuration::from_micros(1))
        .unwrap_or(now);
    let Some(change) = zone
        .preceding(just_after)
        .take_while(|change| change.offset() == after)
        .last()
    else {
        return wall;
    };
    before
        .to_datetime(change.timestamp())
        .saturating_sub(SignedDuration::from_micros(1))
}

fn week_minute(moment: DateTime) -> i64 {
    let day = i64::from(moment.weekday().to_monday_zero_offset());
    (day * 24 + i64::from(moment.hour())) * 60 + i64::from(moment.minute())
}

fn point_minute(point: &SchedulePoint) -> i64 {
    (i64::from(point.weekday) - 1) * 1440 + i64::from(point.minute_of_day)
}

/// The last point before or at the moment. The week is a ring.
pub fn current_point(points: &[SchedulePoint], moment: DateTime) -> Option<&SchedulePoint> {
    let now = week_minute(moment);
    let latest = |until: i64| {
        points
            .iter()
            .rev()
            .filter(|point| point_minute(point) <= until)
            .max_by_key(|point| point_minute(point))
    };
    latest(now).or_else(|| latest(i64::MAX))
}

/// A setpoint and where it comes from.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Setpoint {
    pub temperature_c: Decimal,
    pub reason: String,
    /// The mode whose temperature applies; `None` for a fixed temperature.
    pub mode_id: Option<i64>,
}

fn setpoint(temperature_c: Decimal, reason: impl Into<String>, mode_id: Option<i64>) -> Setpoint {
    Setpoint {
        temperature_c,
        reason: reason.into(),
        mode_id,
    }
}

/// The frost setpoint of a zone for the decision.
pub fn frost_setpoint(configuration: &Configuration, zone: &Zone) -> Decimal {
    zone.temperature_for(configuration.settings.frost_protection_mode_id)
        .unwrap_or(FROST_FALLBACK_C)
}

/// The frost setpoint while resolving. Unlike `frost_setpoint`, Python takes a stored 0 °C for a
/// missing value here.
fn frost_floor(configuration: &Configuration, zone: &Zone) -> Decimal {
    let stored = frost_setpoint(configuration, zone);
    if stored.is_zero() {
        FROST_FALLBACK_C
    } else {
        stored
    }
}

fn from_override(configuration: &Configuration, zone: &Zone, entry: &Override) -> Option<Setpoint> {
    if let Some(fixed) = entry.temperature_c {
        return Some(setpoint(fixed, "Übersteuerung (feste Temperatur)", None));
    }
    let mode = configuration.modes.get(&entry.setpoint_mode_id?)?;
    let reason = format!("Übersteuerung auf Modus {}", mode.code);
    Some(setpoint(
        zone.temperature_for(mode.id)?,
        reason,
        Some(mode.id),
    ))
}

fn from_vacation(configuration: &Configuration, zone: &Zone, vacation: &Vacation) -> Setpoint {
    let frost = frost_floor(configuration, zone);
    if vacation.setback_temperature_c < frost {
        let reason = "Urlaubsbetrieb — Absenkung durch Frostschutz angehoben";
        return setpoint(frost, reason, None);
    }
    setpoint(
        vacation.setback_temperature_c,
        "Urlaubsbetrieb — Absenkung",
        None,
    )
}

fn from_schedule(configuration: &Configuration, zone: &Zone, now: Timestamp) -> Option<Setpoint> {
    let clock = schedule_clock(now, &configuration.time_zone);
    let point = current_point(&zone.schedule, clock)?;
    let mode = configuration.modes.get(&point.setpoint_mode_id)?;
    let (hour, minute) = (point.minute_of_day / 60, point.minute_of_day % 60);
    let reason = format!("Zeitplan: Modus {} ab {hour:02}:{minute:02}", mode.name);
    Some(setpoint(
        zone.temperature_for(mode.id)?,
        reason,
        Some(mode.id),
    ))
}

/// Operating mode "off" beats everything, then the override, the vacation, the schedule and
/// last frost protection.
pub fn resolved_setpoint(
    configuration: &Configuration,
    zone: &Zone,
    running_override: Option<&Override>,
    running_vacation: Option<&Vacation>,
    now: Timestamp,
) -> Setpoint {
    let frost = |reason: &str| {
        let mode_id = configuration.settings.frost_protection_mode_id;
        setpoint(frost_floor(configuration, zone), reason, Some(mode_id))
    };
    if zone.operating_mode == OperatingMode::Off {
        return frost("Betriebsart Aus — Frostschutz");
    }
    running_override
        .and_then(|entry| from_override(configuration, zone, entry))
        .or_else(|| running_vacation.map(|entry| from_vacation(configuration, zone, entry)))
        .or_else(|| from_schedule(configuration, zone, now))
        .unwrap_or_else(|| frost("Kein Zeitplan hinterlegt — Frostschutz"))
}

/// Both days belong to the vacation.
pub fn vacation_span(
    first_day: Date,
    last_day: Date,
    zone: &TimeZone,
) -> Option<(Timestamp, Timestamp)> {
    Some((
        local_day_start(first_day, zone)?,
        local_day_start(last_day.checked_add(1.day()).ok()?, zone)?,
    ))
}
