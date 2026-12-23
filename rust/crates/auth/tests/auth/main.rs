//! One program, so that the databases are migrated once. Needs `THERMOCTL_TEST_PYTHON` and, for
//! the second database, `THERMOCTL_TEST_DATABASE_URL` (see `rust/README.md`).

mod audit;
mod authz;
mod common;
mod credentials;
mod login;
mod oauth;
mod web;
