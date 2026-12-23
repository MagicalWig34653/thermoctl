//! The signed-in session across control cycles, its backoff and the device reconciliation
//! (`services/meross_session.py`, `meross_discovery.py`, `domain/meross_account.py`).
//! Everything here reaches the cloud: call it before any database transaction opens.

use jiff::{SignedDuration, Timestamp};

use super::switch::Connection;
use super::{CloudDevice, CloudSession, Failure, JsonTransport, MerossError, device_list, sign_in};
use crate::secret::Secret;

/// A guess, Meross documents no token lifetime: a few sign-ins a day, and a changed password
/// is picked up the same day.
pub const SESSION_TTL: SignedDuration = SignedDuration::from_hours(6);
pub const BACKOFF_INITIAL: SignedDuration = SignedDuration::from_mins(1);
pub const BACKOFF_MAX: SignedDuration = SignedDuration::from_mins(30);
/// How often the device list is reconciled.
pub const RECONCILE_INTERVAL: SignedDuration = SignedDuration::from_hours(1);

/// The account that applies.
#[derive(Debug, Clone, PartialEq)]
pub struct Account {
    pub api_base: String,
    pub email: Option<String>,
    pub password: Option<Secret>,
}

/// What the interface saved; `None` was never set, an empty text was deleted.
#[derive(Debug, Clone, Default)]
pub struct StoredAccount {
    pub api_base: Option<String>,
    pub email: Option<String>,
    pub password: Option<Secret>,
}

impl Account {
    /// Saved values win over the environment.
    pub fn with_stored(&self, stored: &StoredAccount) -> Account {
        let mut account = self.clone();
        if let Some(base) = &stored.api_base {
            account.api_base = base.clone();
        }
        if let Some(email) = &stored.email {
            account.email = Some(email.clone()).filter(|e| !e.is_empty());
        }
        if let Some(password) = &stored.password {
            account.password = Some(password.clone()).filter(|p| !p.is_empty());
        }
        account
    }

    fn credentials(&self) -> Option<(&str, &Secret)> {
        Some((self.email.as_deref()?, self.password.as_ref()?))
    }
}

/// The only outcomes the interface may show.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Outcome {
    Rejected,
    Unavailable,
    Network,
    SignedIn,
    ListFailed,
    Empty,
    Devices,
}

impl Outcome {
    pub fn code(self) -> &'static str {
        match self {
            Outcome::Rejected => "rejected",
            Outcome::Unavailable => "unavailable",
            Outcome::Network => "network",
            Outcome::SignedIn => "signed_in",
            Outcome::ListFailed => "list_failed",
            Outcome::Empty => "empty",
            Outcome::Devices => "devices",
        }
    }
}

#[derive(Debug, Clone)]
pub struct SessionCache {
    pub connection: Option<Connection>,
    pub http_session: Option<CloudSession>,
    pub expires_at: Option<Timestamp>,
    /// A command found the connection refused.
    pub invalid: bool,
    /// Nobody signs in before this moment.
    pub retry_after: Option<Timestamp>,
    pub next_backoff: SignedDuration,
    /// The cloud's reason; never the address or password.
    pub last_rejection: Option<String>,
    pub account: Option<Account>,
    pub last_attempt: Option<(Timestamp, Outcome)>,
}

impl Default for SessionCache {
    fn default() -> Self {
        Self {
            connection: None,
            http_session: None,
            expires_at: None,
            invalid: false,
            retry_after: None,
            next_backoff: BACKOFF_INITIAL,
            last_rejection: None,
            account: None,
            last_attempt: None,
        }
    }
}

fn later(moment: Timestamp, span: SignedDuration) -> Timestamp {
    moment.checked_add(span).unwrap_or(Timestamp::MAX)
}

impl SessionCache {
    /// A save can precede the next cycle: never show the previous account's result.
    pub fn attempt_for(&self, account: &Account) -> Option<(Timestamp, Outcome)> {
        (!self.superseded(account))
            .then_some(self.last_attempt)
            .flatten()
    }

    /// Another account applies: its predecessor's session and backoff are dropped.
    pub fn adopt(&mut self, account: &Account) {
        if self.account.as_ref().is_some_and(|a| a != account) {
            self.forget_session();
            self.succeeded();
            self.last_attempt = None;
        }
        self.account = Some(account.clone());
    }

    /// Another account was adopted while the cloud was being waited for.
    pub fn superseded(&self, account: &Account) -> bool {
        self.account.as_ref() != Some(account)
    }

    pub fn invalidate(&mut self) {
        self.invalid = true;
    }

    pub fn backoff_active(&self, now: Timestamp) -> bool {
        self.retry_after.is_some_and(|until| now < until)
    }

    fn forget_session(&mut self) {
        self.connection = None;
        self.http_session = None;
        self.expires_at = None;
        self.invalid = false;
    }

    pub fn rejected(&mut self, now: Timestamp, error: &MerossError) {
        self.last_rejection = Some(error.to_string());
        let permanent = error.permanent();
        let outcome = if permanent {
            Outcome::Rejected
        } else {
            Outcome::Unavailable
        };
        self.last_attempt = Some((now, outcome));
        if permanent {
            self.next_backoff = BACKOFF_MAX;
        }
        self.retry_after = Some(later(now, self.next_backoff));
        self.next_backoff = (self.next_backoff * 2).min(BACKOFF_MAX);
    }

    /// Always the short wait: an outage is not the account's fault.
    pub fn network_failed(&mut self, now: Timestamp, reason: &str) {
        self.last_attempt = Some((now, Outcome::Network));
        self.last_rejection = Some(reason.to_owned());
        self.retry_after = Some(later(now, BACKOFF_INITIAL));
    }

    fn succeeded(&mut self) {
        self.retry_after = None;
        self.next_backoff = BACKOFF_INITIAL;
        self.last_rejection = None;
    }

    pub fn signed_in(&mut self, now: Timestamp, session: CloudSession) {
        self.last_attempt = Some((now, Outcome::SignedIn));
        self.http_session = Some(session);
        self.expires_at = Some(later(now, SESSION_TTL));
        self.succeeded();
    }

    fn fresh(&self, now: Timestamp) -> bool {
        !self.invalid && self.expires_at.is_some_and(|until| now < until)
    }

    pub fn valid_http_session(&self, now: Timestamp) -> Option<&CloudSession> {
        self.http_session.as_ref().filter(|_| self.fresh(now))
    }

    /// The connection to switch through, signing in first if needed. `None`: no attempt this
    /// cycle (no account, rejected, in backoff). An answer that is no JSON is an error, as
    /// in Python, where it leaves the function as an exception.
    pub async fn ensure(
        &mut self,
        account: &Account,
        http: &impl JsonTransport,
        now: Timestamp,
    ) -> Result<Option<&Connection>, Failure> {
        self.adopt(account);
        let Some((email, password)) = account.credentials() else {
            self.forget_session();
            return Ok(None);
        };
        if self.connection.is_some() && self.fresh(now) {
            return Ok(self.connection.as_ref());
        }
        if self.backoff_active(now) {
            return Ok(None);
        }
        let attempt = match sign_in(http, &account.api_base, email, password).await {
            Ok(session) => Connection::build(&session)
                .map(|connection| (session, connection))
                .map_err(Failure::Cloud),
            Err(failure) => Err(failure),
        };
        match attempt {
            Ok((session, connection)) => {
                self.connection = Some(connection);
                self.invalid = false;
                self.signed_in(now, session);
                Ok(self.connection.as_ref())
            }
            Err(Failure::Cloud(error)) => {
                self.forget_session();
                self.rejected(now, &error);
                Ok(None)
            }
            Err(Failure::Network(error)) => {
                self.forget_session();
                self.network_failed(now, &error.to_string());
                Ok(None)
            }
            Err(Failure::Unreadable) => Err(Failure::Unreadable),
        }
    }

    /// The device list, or `None` if nothing may be written: not configured, in backoff, or
    /// the cloud failed. An empty list is an answer and stays distinct.
    pub async fn fetch_devices(
        &mut self,
        account: &Account,
        http: &impl JsonTransport,
        now: Timestamp,
    ) -> Option<Vec<CloudDevice>> {
        self.adopt(account);
        let (email, password) = account.credentials()?;
        let session = match self.valid_http_session(now) {
            Some(session) => session.clone(),
            None => {
                if self.backoff_active(now) {
                    return None;
                }
                match sign_in(http, &account.api_base, email, password).await {
                    Ok(session) => {
                        self.signed_in(now, session.clone());
                        session
                    }
                    Err(Failure::Cloud(error)) => {
                        self.rejected(now, &error);
                        return None;
                    }
                    Err(_) => {
                        self.last_attempt = Some((now, Outcome::Network));
                        return None;
                    }
                }
            }
        };
        match device_list(http, &account.api_base, &session).await {
            Ok(devices) => {
                let outcome = if devices.is_empty() {
                    Outcome::Empty
                } else {
                    Outcome::Devices
                };
                self.last_attempt = Some((now, outcome));
                Some(devices)
            }
            Err(failure) => {
                self.last_attempt = Some((now, Outcome::ListFailed));
                // A token the cloud no longer honours: the next call signs in again.
                if matches!(failure, Failure::Cloud(_)) {
                    self.invalidate();
                }
                None
            }
        }
    }
}
