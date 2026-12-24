//! The REST interface of thermoctl (`thermoctl/api`), a thin adapter over `thermoctl-domain`.
//!
//! [`rest_router`] is the service the process mounts.

#![cfg(unix)]

pub mod json;
pub mod mcp;
mod output;
mod rest;
pub mod validate;

pub use rest::{Api, rest_router};
