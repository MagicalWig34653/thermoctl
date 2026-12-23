//! Lowers the setpoint when the sun is about to help (`thermoctl/domain/solar_setback.py`).

use serde::{Deserialize, Serialize};
use thermoctl_types::{Decimal, Rounding, Timestamp};

use crate::clock::{HOUR, shift};
use crate::storage::bounded_option;

/// Direct radiation only: fog scatters plenty of light without warming a room.
const SUNSHINE_THRESHOLD_W_M2: Decimal = Decimal::new(120, 0);

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HourlyForecast {
    pub time: Timestamp,
    #[serde(deserialize_with = "bounded_option")]
    pub direct_radiation_w_m2: Option<Decimal>,
}

pub fn sun_expected(forecast: &[HourlyForecast], now: Timestamp, lookahead_hours: i64) -> bool {
    let horizon = shift(now, lookahead_hours * HOUR);
    forecast.iter().any(|point| {
        point
            .direct_radiation_w_m2
            .is_some_and(|radiation| radiation >= SUNSHINE_THRESHOLD_W_M2)
            && now <= point.time
            && point.time < horizon
    })
}

/// The reduction in K, never below the frost setpoint. `None`: no correction.
pub fn reduction(
    setpoint_c: Decimal,
    frost_c: Decimal,
    factor: Decimal,
    max_reduction_k: Decimal,
) -> Option<Decimal> {
    let above_frost = setpoint_c - frost_c;
    if factor <= Decimal::ZERO || max_reduction_k <= Decimal::ZERO || above_frost <= Decimal::ZERO {
        return None;
    }
    (factor * max_reduction_k)
        .min(above_frost)
        .quantize(1, Rounding::Down)
        .filter(|reduction| *reduction > Decimal::ZERO)
}
