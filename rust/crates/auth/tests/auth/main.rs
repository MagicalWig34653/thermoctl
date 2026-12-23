//! One program, so that the databases are migrated once. Needs `THERMOCTL_TEST_PYTHON` and, for
//! the second database, `THERMOCTL_TEST_DATABASE_URL` (see `rust/README.md`).

mod access;
mod audit;
mod authz;
mod bearer;
mod common;
mod consent;
mod credentials;
mod login;
mod oauth;
mod oauth_http;
mod passkeys;
mod proxy;
mod setup;
mod web;
