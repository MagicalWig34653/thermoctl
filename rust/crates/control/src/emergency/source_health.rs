//! Thermostats as replacement for a failed sensor (`thermoctl/domain/temperature_source_health.py`).

use thermoctl_types::{Decimal, SensorStatus, Timestamp};

use crate::clock::{MINUTE, shift};
use crate::sensor::sensor_state;

/// A valve that is fed the room temperature reports it back as its own. Only a reading taken this
/// long after the last write is a measurement of its own.
const ECHO_SECONDS: i64 = 30 * MINUTE;

#[derive(Debug, Clone)]
pub struct Candidate {
    pub device_id: i64,
    pub device_name: String,
    pub local_temperature_c: Option<Decimal>,
    pub measured_at: Option<Timestamp>,
    /// How much too warm the device reads.
    pub offset_k: Decimal,
    /// The last attempt, successful or not.
    pub last_external_write_at: Option<Timestamp>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Assessment {
    pub corrected_c: Option<Decimal>,
    pub usable: bool,
    pub echo: bool,
}

pub fn assess(candidate: &Candidate, now: Timestamp, timeout_seconds: i64) -> Assessment {
    let independent = match (candidate.last_external_write_at, candidate.measured_at) {
        (None, _) => true,
        (Some(_), None) => false,
        (Some(written_at), Some(measured_at)) => measured_at >= shift(written_at, ECHO_SECONDS),
    };
    let has_reading = candidate.local_temperature_c.is_some();
    let fresh = has_reading
        && sensor_state(candidate.measured_at, now, timeout_seconds) == SensorStatus::Ok;
    Assessment {
        corrected_c: candidate
            .local_temperature_c
            .map(|value| value - candidate.offset_k),
        usable: fresh && independent,
        echo: has_reading && !independent,
    }
}

/// The coldest usable candidate: a valve sits at the radiator and reads too warm.
pub fn choose(assessed: &[(Candidate, Assessment)]) -> Option<(&Candidate, &Assessment)> {
    assessed
        .iter()
        .filter(|(_, assessment)| assessment.usable)
        .min_by_key(|(candidate, assessment)| (assessment.corrected_c, candidate.device_id))
        .map(|(candidate, assessment)| (candidate, assessment))
}
