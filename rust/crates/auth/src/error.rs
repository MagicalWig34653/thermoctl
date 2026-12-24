//! Texts are the ones Python shows to people; none contains a secret.

use std::fmt;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Error {
    Db(thermoctl_db::Error),
    /// No live session, or a user who may not sign in. Never says which.
    NotSignedIn,
    /// 401 for a bearer token that is not valid here.
    InvalidToken(&'static str),
    /// The principal lacks a permission.
    Forbidden(String),
    /// The request cannot be done as asked for; the text is for the person who asked.
    Refused(String),
    /// The same with the status, code and field the interface expects.
    Denied(Refusal),
    /// Somebody else changed the same rows at the same time: nothing was stored.
    ConcurrentChange,
    /// Codes of RFC 6749, 7591 and 8707. **Commit the transaction, do not roll it back**: what
    /// was written before the refusal (a revoked family, a used code) has to stay.
    OAuth {
        error: &'static str,
        description: String,
    },
    /// A fault of the service, not of the caller.
    Internal(&'static str),
}

/// `{"detail": …, "code": …, "field": …}` with an HTTP status.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Refusal {
    pub status: u16,
    pub code: &'static str,
    pub field: Option<&'static str>,
    pub detail: String,
}

impl Refusal {
    pub(crate) fn new(status: u16, code: &'static str, detail: impl Into<String>) -> Self {
        Self {
            status,
            code,
            field: None,
            detail: detail.into(),
        }
    }

    pub(crate) fn field(mut self, field: &'static str) -> Self {
        self.field = Some(field);
        self
    }
}

impl From<Refusal> for Error {
    fn from(refusal: Refusal) -> Self {
        Self::Denied(refusal)
    }
}

pub type Result<T> = std::result::Result<T, Error>;

pub const CONCURRENT_CHANGE: &str = "Gleichzeitig wurde etwas geändert. Es wurde nichts gespeichert -- bitte neu laden und erneut \
     versuchen.";

impl Error {
    pub(crate) fn oauth(error: &'static str, description: &str) -> Self {
        Self::OAuth {
            error,
            description: description.to_owned(),
        }
    }
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Db(error) => error.fmt(f),
            Self::NotSignedIn => f.write_str("Nicht angemeldet"),
            Self::Forbidden(text) | Self::Refused(text) => f.write_str(text),
            Self::Denied(refusal) => f.write_str(&refusal.detail),
            Self::ConcurrentChange => f.write_str(CONCURRENT_CHANGE),
            Self::OAuth { error, description } => write!(f, "{error}: {description}"),
            Self::InvalidToken(text) => f.write_str(text),
            Self::Internal(what) => f.write_str(what),
        }
    }
}

impl std::error::Error for Error {}

impl From<thermoctl_db::Error> for Error {
    fn from(error: thermoctl_db::Error) -> Self {
        Self::Db(error)
    }
}

/// Whether another transaction got in the way and trying again is right. Python's rule
/// (`administration.is_collision`): a broken foreign key counts on MariaDB only.
pub fn is_collision(error: &thermoctl_db::Error, sqlite: bool) -> bool {
    use thermoctl_db::Error as Db;
    match error {
        Db::Busy | Db::Conflict | Db::UniqueViolation(_) => true,
        Db::ForeignKeyViolation(_) => !sqlite,
        _ => false,
    }
}
