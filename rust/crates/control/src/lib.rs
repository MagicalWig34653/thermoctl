//! The control rules of thermoctl as a pure library: no database, no network, no clock and no way to
//! reach an actuator. Python stays the reference and the only writer.

use std::fmt;

mod clock;
mod codes;
pub mod decision;
pub mod emergency;
pub mod feedforward;
pub mod pi;
pub mod sensor;
pub mod text;
pub mod window_drop;

/// A rule was given values it is not defined for. The zone gets no decision in this cycle.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct RuleError(pub &'static str);

impl fmt::Display for RuleError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.0)
    }
}

impl std::error::Error for RuleError {}
