use std::fmt;

/// What an operation refuses. The texts are the ones Python shows to people.
#[derive(Debug)]
pub enum Error {
    /// Unknown, or not visible to the caller: an answer never tells which.
    NotFound(String),
    Forbidden(String),
    /// An input the domain does not accept.
    Invalid {
        field: String,
        notice: String,
    },
    /// The request is understood but cannot be carried out in this state.
    Conflict(String),
    Db(thermoctl_db::Error),
    /// A fault of the service, not of the caller.
    Internal(&'static str),
}

pub type Result<T> = std::result::Result<T, Error>;

impl Error {
    /// Python's `except IntegrityError`: any broken rule of the schema.
    pub(crate) fn on_integrity(error: thermoctl_db::Error, field: &str, notice: &str) -> Self {
        use thermoctl_db::Error as Db;
        match error {
            Db::UniqueViolation(_)
            | Db::ForeignKeyViolation(_)
            | Db::CheckViolation(_)
            | Db::NotNullViolation(_) => Self::invalid(field, notice),
            other => Self::Db(other),
        }
    }

    pub fn invalid(field: impl Into<String>, notice: impl Into<String>) -> Self {
        Self::Invalid {
            field: field.into(),
            notice: notice.into(),
        }
    }
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::NotFound(text) | Self::Forbidden(text) | Self::Conflict(text) => {
                f.write_str(text)
            }
            Self::Invalid { notice, .. } => f.write_str(notice),
            Self::Db(error) => error.fmt(f),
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

impl From<thermoctl_auth::error::Error> for Error {
    fn from(error: thermoctl_auth::error::Error) -> Self {
        match error {
            thermoctl_auth::error::Error::Db(error) => Self::Db(error),
            thermoctl_auth::error::Error::Forbidden(text) => Self::Forbidden(text),
            _ => Self::Internal("unexpected authorization result"),
        }
    }
}
