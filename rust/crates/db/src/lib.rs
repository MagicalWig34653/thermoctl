//! The database of a running thermoctl, read and written exactly as Python does it.
//!
//! [`Db::open`] takes `THERMOCTL_DATABASE_URL` and checks the schema, [`Db::begin`] gives a
//! [`Tx`], and on it: `insert`, `get`, `first`, `select`, `count`, `update`, `update_where`,
//! `delete`, `delete_where` with the row structs of [`models`] and [`Query`].
//!
//! Operations whose outcome the database has to decide are in [`rules`].

#![cfg(unix)]

mod conn;
mod error;
mod lock;
pub mod models;
pub mod rules;
mod schema;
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
