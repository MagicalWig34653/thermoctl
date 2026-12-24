//! Who may switch the heating: sign-in, sessions, tokens, OAuth, passkeys and permissions, as in
//! Python (`thermoctl/auth`, `domain/authz.py`, `domain/oauth.py` and their neighbours).
//!
//! No HTTP here. The web and API crates hand over what a request carries and translate the
//! answer. [`authz`] is the only place that decides about a permission.
//!
//! Functions on [`thermoctl_db::Tx`] belong to the caller's transaction. Functions on
//! [`thermoctl_db::Db`] open and end their own, because they retry, wait, or have to store
//! something although they refuse.

pub mod access;
pub mod administration;
pub mod audit;
pub mod authz;
pub mod bearer;
pub mod consent;
pub mod cookies;
pub mod csrf;
pub mod error;
pub mod kiosk;
pub mod login;
pub mod oauth;
pub mod oauth_http;
pub mod passkeys;
pub mod passwords;
pub mod presets;
pub mod principal;
pub mod proxy;
pub mod reply;
pub mod secret;
pub mod sessions;
pub mod setup;
mod text;
pub mod throttle;
pub mod tokens;
mod transactions;
pub mod urls;

pub use error::{Error, Result};
pub use principal::{Grant, Principal, UiProfile};
