//! The control rules of thermoctl as a pure library: no database, no network, no clock and no way to
//! reach an actuator. Python stays the reference and the only writer.
//!
//! [`step`] takes one event and returns the next state with everything that was decided. The other
//! modules are the rules it is made of.

use std::fmt;

mod clock;
mod codes;
pub mod config;
pub mod decision;
pub mod emergency;
mod event;
pub mod feedforward;
mod ingest;
pub mod pi;
pub mod reading;
pub mod schedule;
pub mod sensor;
mod shadow;
pub mod solar;
pub mod state;
pub mod storage;
pub mod text;
pub mod window_drop;

pub use event::{Event, Rejected, step};
pub use shadow::outcome::Outcome;

/// A rule was given values it is not defined for. The zone gets no decision in this cycle.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct RuleError(pub &'static str);

impl fmt::Display for RuleError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.0)
    }
}

impl std::error::Error for RuleError {}
