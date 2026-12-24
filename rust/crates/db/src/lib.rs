//! The database of a running thermoctl, read and written exactly as Python does it.
//!
//! [`Db::open`] takes `THERMOCTL_DATABASE_URL` and checks the schema, [`Db::begin`] gives a
//! [`Tx`], and on it: `insert`, `get`, `first`, `select`, `count`, `update`, `update_where`,
//! `delete`, `delete_where` with the row structs of [`models`] and [`Query`].
//!
//! Rust runs no migration; Alembic owns the schema.
//!
//! # Rules the database enforces
//!
//! | Rule | Python | Here |
//! | --- | --- | --- |
//! | One leader of two instances; fences actuator commands | `services/cluster.py` | [`rules::try_become_leader`], [`rules::is_leader`], [`rules::release_leadership`] |
//! | One-time use of a code, request, refresh token or revert | `oauth._claim`, `change_log.revert` | [`rules::claim`] |
//! | Dashboard and map save only on the version read | `ui_api_dashboard`, `ui_api_map_layout` | [`rules::advance_dashboard_version`], [`rules::advance_map_version`] |
//! | Setpoint step computed in the database, within limits | `modes.step_setpoint` | [`rules::step_setpoint`] |
//! | Setpoint insert or update under a race | `modes._write_setpoint` | [`rules::write_setpoint`] |
//! | Manual PI request: delete exactly the rows seen | `shadow_run._claim_manual_request` | [`rules::take_manual_request`] |
//! | Settings row lock | `setting_row.lock_setting` | [`rules::lock_setting`] |
//! | Other row locks (device, session, token, user, group) | `with_for_update` | [`Query::for_update`] |
//! | An update writes changed columns only, and fails if the row is gone | ORM unit of work | [`Tx::update`] |
//! | Conditional update, matched rows counted | `update().where()` | [`Tx::update_where`] |
//! | Which spellings of a user name are one account | `login.throttle_key` | [`rules::username_weight`] |
//! | Uniqueness, foreign keys, cascades, `SET NULL`, checks | schema | [`Error`] variants |
//! | A transaction the server gave up (deadlock, lock wait) takes nothing more | none: SQLAlchemy goes on and commits the rest | [`Tx`] |
//! | Retry holding the write lock after a refusal | `restart_for_writing` | [`Db::begin_for_writing`] on [`Error::Busy`] |
//!
//! Operations whose outcome the database has to decide are in [`rules`].

#![cfg(unix)]

mod conn;
mod error;
mod lock;
pub mod models;
pub mod rules;
mod schema;
#[cfg(test)]
#[path = "../tests/common/skip.rs"]
mod skip;
mod table;
mod url;
mod value;

pub use conn::{Db, Tx};
pub use error::{Error, Result};
pub use jiff::civil::DateTime;
pub use schema::{HEAD, SchemaState};
pub use table::{Cond, Op, Query, Table};
pub use thermoctl_types::Decimal;
pub use url::{DatabaseUrl, MariaDb};
pub use value::{Column, Field, Sql, Value, naive_utc, utcnow};
