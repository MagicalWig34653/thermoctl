//! How far a reading can be trusted (`fault.py`, `room_temperature.py`, `window_alarm.py` in
//! `thermoctl/domain`).

use thermoctl_types::{Decimal, Rounding, SensorStatus, Timestamp};

use crate::clock::{MINUTE, elapsed, seconds};
use crate::reading::plausible_number;

/// How far the clock of a sensor may run ahead.
pub const FUTURE_TOLERANCE_SECONDS: i64 = 5 * MINUTE;
/// Below one step of a sensor's resolution.
const STUCK_SPAN_C: Decimal = Decimal::new(5, -2);

pub fn sensor_state(
    latest: Option<Timestamp>,
    now: Timestamp,
    timeout_seconds: i64,
) -> SensorStatus {
    let Some(latest) = latest else {
        return SensorStatus::NoSource;
    };
    let age = elapsed(latest, now);
    if seconds(-FUTURE_TOLERANCE_SECONDS) <= age && age <= seconds(timeout_seconds) {
        SensorStatus::Ok
    } else {
        SensorStatus::Stale
    }
}

/// A value that never moved over the whole configured time.
pub fn stuck_reading(values: &[Decimal], history_covers_duration: bool) -> bool {
    let highest = values.iter().copied().reduce(Decimal::max);
    let lowest = values.iter().copied().reduce(Decimal::min);
    match (highest, lowest) {
        (Some(highest), Some(lowest)) if history_covers_duration && values.len() > 1 => {
            highest - lowest <= STUCK_SPAN_C
        }
        _ => false,
    }
}

/// The latest reading of one input sensor of a zone.
#[derive(Debug, Clone, Copy)]
pub struct SensorInput {
    pub value: Option<Decimal>,
    pub measured_at: Option<Timestamp>,
}

impl SensorInput {
    pub fn status(&self, now: Timestamp, timeout_seconds: i64) -> SensorStatus {
        match self.value {
            Some(value) if plausible_number(Some("temperature"), value) => {
                sensor_state(self.measured_at, now, timeout_seconds)
            }
            _ => SensorStatus::NoSource,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RoomTemperature {
    /// Mean of the usable sensors.
    pub mean: Option<Decimal>,
    pub measured_at: Option<Timestamp>,
    pub status: SensorStatus,
    pub usable_count: usize,
    pub total_count: usize,
}

pub fn room_temperature(
    sensors: &[SensorInput],
    now: Timestamp,
    timeout_seconds: i64,
) -> RoomTemperature {
    let mut status = SensorStatus::NoSource;
    let mut values = Vec::new();
    let mut measured_at = None;
    for sensor in sensors {
        match sensor.status(now, timeout_seconds) {
            SensorStatus::Ok => {
                values.extend(sensor.value);
                measured_at = measured_at.max(sensor.measured_at);
                status = SensorStatus::Ok;
            }
            SensorStatus::Stale if status == SensorStatus::NoSource => {
                status = SensorStatus::Stale;
            }
            _ => {}
        }
    }
    let mean = match values[..] {
        [] => None,
        [only] => Some(only),
        _ => values
            .iter()
            .fold(Decimal::ZERO, |sum, value| sum + *value)
            .checked_div(Decimal::from(values.len() as i64))
            .and_then(|mean| mean.quantize(2, Rounding::HalfUp)),
    };
    RoomTemperature {
        mean,
        measured_at,
        status,
        usable_count: values.len(),
        total_count: sensors.len(),
    }
}

/// A window left open for too long while it is cold outside. `None`: cannot be said right now,
/// which is no all-clear.
pub fn window_alarm(
    window_open: Option<bool>,
    window_open_since: Option<Timestamp>,
    now: Timestamp,
    open_after_minutes: i64,
    outdoor_c: Option<Decimal>,
    threshold_c: Decimal,
) -> Option<bool> {
    let outdoor_c = outdoor_c?;
    let since = match (window_open?, window_open_since) {
        (true, Some(since)) => since,
        _ => return Some(false),
    };
    Some(elapsed(since, now) > seconds(open_after_minutes * MINUTE) && outdoor_c < threshold_c)
}
