//! Arithmetic on moments. Python counts microseconds, so nothing finer may enter the rules.

use jiff::SignedDuration;
use thermoctl_types::{Decimal, Rounding, Timestamp};

pub const MINUTE: i64 = 60;
pub const HOUR: i64 = 3600;
pub const DAY: i64 = 86_400;

/// Moves a moment by seconds and stops at the edge of the representable range.
pub fn shift(moment: Timestamp, seconds: i64) -> Timestamp {
    moment
        .saturating_add(SignedDuration::from_secs(seconds))
        .unwrap_or(moment)
}

pub fn elapsed(from: Timestamp, to: Timestamp) -> SignedDuration {
    to.duration_since(from)
}

/// `int((to - from).total_seconds())`
pub fn whole_seconds(from: Timestamp, to: Timestamp) -> i64 {
    elapsed(from, to).as_secs()
}

pub fn seconds(count: i64) -> SignedDuration {
    SignedDuration::from_secs(count)
}

pub fn to_microseconds(moment: Timestamp) -> Timestamp {
    Timestamp::from_microsecond(moment.as_microsecond()).unwrap_or(moment)
}

/// `Decimal(str((to - from).total_seconds()))`: a whole number of seconds reads `60.0`, and that
/// zero lives on in every product.
pub fn decimal_seconds(from: Timestamp, to: Timestamp) -> Decimal {
    let seconds = elapsed(from, to).as_micros() as f64 / 1e6;
    format!("{seconds:?}")
        .parse()
        .expect("a finite float is a decimal number")
}

/// `int(value)`, or 0 beyond the range of a duration.
pub fn truncate(value: Decimal) -> i64 {
    value
        .quantize(0, Rounding::Down)
        .and_then(|whole| whole.to_string().parse().ok())
        .unwrap_or(0)
}
