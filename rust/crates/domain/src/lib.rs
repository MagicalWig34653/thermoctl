//! The operations behind the REST interface and the MCP server (`thermoctl/domain`).
//!
//! Each takes a [`Tx`](thermoctl_db::Tx) and the caller, checks the permission, and writes the
//! rows and audit entries Python writes, in the caller's transaction. Nothing here knows HTTP:
//! the caller commits on `Ok` and drops the transaction on `Err`.

#![cfg(unix)]

pub mod command_log;
pub mod decisions;
pub mod devices;
pub mod emergency;
mod error;
pub mod health;
pub mod modes;
pub mod overrides;
pub mod parameters;
pub mod pi;
pub mod plant;
pub mod probe;
pub mod schedule;
pub mod sensor_failure;
pub mod setup;
pub mod time;
pub mod zones;

pub use error::{Error, Result};
pub use thermoctl_auth::principal::Principal;

/// Who changes something, for the audit log and the `source_id` columns.
#[derive(Debug, Clone, Copy)]
pub struct Actor<'a> {
    pub principal: &'a Principal,
    /// A code of `actor_source`: `api`, `mcp`, …
    pub source: &'a str,
}
