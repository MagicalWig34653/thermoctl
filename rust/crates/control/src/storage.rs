//! What a value becomes in its database column. The columns round between two cycles, so their
//! number of decimal places is part of the rules.

use serde::{Deserialize, Deserializer};
use thermoctl_types::Decimal;

/// Decimals from outside must stay below this. No column holds more, and the arithmetic of the
/// rules cannot overflow.
pub const LIMIT: Decimal = Decimal::new(1, 9);

/// Python hands the database a float and reads it back with the decimal places of the column.
pub fn stored(value: Decimal, places: usize) -> Decimal {
    stored_float(value.to_string().parse().unwrap_or(0.0), places).unwrap_or(value)
}

/// `None` for a number beyond the limit.
pub fn stored_float(value: f64, places: usize) -> Option<Decimal> {
    let value = if value == 0.0 { 0.0 } else { value }; // never "-0.0"
    let stored: Decimal = format!("{value:.places$}").parse().ok()?;
    (stored.abs() < LIMIT).then_some(stored)
}

/// For `deserialize_with`: a decimal within the limit.
pub fn bounded<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Decimal, D::Error> {
    let value = Decimal::deserialize(deserializer)?;
    if value.abs() < LIMIT {
        Ok(value)
    } else {
        Err(serde::de::Error::custom("number out of range"))
    }
}

pub fn bounded_option<'de, D: Deserializer<'de>>(
    deserializer: D,
) -> Result<Option<Decimal>, D::Error> {
    #[derive(Deserialize)]
    struct Bounded(#[serde(deserialize_with = "bounded")] Decimal);
    Ok(Option::<Bounded>::deserialize(deserializer)?.map(|value| value.0))
}
