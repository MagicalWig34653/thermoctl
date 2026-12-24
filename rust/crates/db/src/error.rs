//! Errors carry names of tables, columns and constraints, never a stored value or a password:
//! MariaDB's messages quote values (`Duplicate entry '…'`), so they are dropped.

use std::fmt;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Error {
    /// The connection string cannot be used.
    Url(&'static str),
    /// Opening a connection failed.
    Connect(String),
    /// The schema is missing, outdated or unknown. The text is meant for people.
    Schema(String),
    /// The SQLite file is being restored or its lock file cannot be trusted.
    InUse(String),
    UniqueViolation(String),
    ForeignKeyViolation(String),
    CheckViolation(String),
    NotNullViolation(String),
    /// Another connection holds the lock longer than the database waits.
    Busy,
    /// The transaction lost against a concurrent one and has to be repeated as a whole.
    Conflict,
    /// An update of one row found none.
    Stale(&'static str),
    /// A stored value does not fit the column type.
    Value {
        table: &'static str,
        column: &'static str,
    },
    UnknownColumn {
        table: &'static str,
        column: String,
    },
    Database(String),
}

impl Error {
    /// Whether another transaction got in the way and trying again is right: Python's
    /// `administration.is_collision`, the only copy of that rule. A broken foreign key counts
    /// on MariaDB only.
    pub fn is_collision(&self, sqlite: bool) -> bool {
        match self {
            Self::Busy | Self::Conflict | Self::UniqueViolation(_) => true,
            Self::ForeignKeyViolation(_) => !sqlite,
            _ => false,
        }
    }
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Url(reason) => write!(f, "unusable database URL: {reason}"),
            Self::Connect(reason) => write!(f, "cannot connect to the database: {reason}"),
            Self::Schema(text) | Self::InUse(text) => f.write_str(text),
            Self::UniqueViolation(what) => write!(f, "unique constraint violated{what}"),
            Self::ForeignKeyViolation(what) => write!(f, "foreign key constraint violated{what}"),
            Self::CheckViolation(what) => write!(f, "check constraint violated{what}"),
            Self::NotNullViolation(what) => write!(f, "not-null constraint violated{what}"),
            Self::Busy => f.write_str("database is locked"),
            Self::Conflict => f.write_str("concurrent change, repeat the transaction"),
            Self::Stale(table) => write!(f, "row of {table} to update is gone"),
            Self::Value { table, column } => {
                write!(f, "unexpected value in {table}.{column}")
            }
            Self::UnknownColumn { table, column } => {
                write!(f, "table {table} has no column {column:?}")
            }
            Self::Database(what) => write!(f, "database error: {what}"),
        }
    }
}

impl std::error::Error for Error {}

pub type Result<T> = std::result::Result<T, Error>;

impl From<sqlx::Error> for Error {
    fn from(error: sqlx::Error) -> Self {
        match error {
            sqlx::Error::Database(error) => classify(error.as_ref()),
            sqlx::Error::Io(error) => Self::Database(format!("I/O error: {}", error.kind())),
            sqlx::Error::PoolTimedOut => Self::Database("no free connection in time".to_owned()),
            sqlx::Error::PoolClosed => Self::Database("connection pool is closed".to_owned()),
            sqlx::Error::Tls(_) => Self::Database("TLS error".to_owned()),
            sqlx::Error::Protocol(_) => Self::Database("protocol error".to_owned()),
            sqlx::Error::BeginFailed => Self::Database("transaction did not begin".to_owned()),
            _ => Self::Database("driver error".to_owned()),
        }
    }
}

fn classify(error: &dyn sqlx::error::DatabaseError) -> Error {
    use sqlx::error::ErrorKind;

    let maria = error.try_downcast_ref::<sqlx::mysql::MySqlDatabaseError>();
    // SQLite's messages name columns and constraints, not values.
    let detail = if maria.is_some() {
        error
            .constraint()
            .map(|name| format!(": {name}"))
            .unwrap_or_default()
    } else {
        format!(": {}", error.message())
    };
    match error.kind() {
        ErrorKind::UniqueViolation => return Error::UniqueViolation(detail),
        ErrorKind::ForeignKeyViolation => return Error::ForeignKeyViolation(detail),
        ErrorKind::CheckViolation => return Error::CheckViolation(detail),
        ErrorKind::NotNullViolation => return Error::NotNullViolation(detail),
        _ => {}
    }
    if let Some(maria) = maria {
        return match maria.number() {
            // Lock wait timeout.
            1205 => Error::Busy,
            // Record changed since last read (snapshot isolation), deadlock.
            1020 | 1213 => Error::Conflict,
            // "SAVEPOINT … does not exist": the server has already rolled the transaction back
            // after a collision. The same number is used for a missing function.
            1305 if maria.message().to_uppercase().contains("SAVEPOINT") => Error::Conflict,
            // MariaDB reports CHECK violations as their own number.
            4025 => Error::CheckViolation(String::new()),
            1451 | 1452 => Error::ForeignKeyViolation(String::new()),
            number => Error::Database(format!("MariaDB error {number}")),
        };
    }
    // Extended result code; the low byte is the primary one (5 busy, 6 locked).
    let code = error.code().and_then(|code| code.parse::<u32>().ok());
    match code {
        Some(code) if matches!(code & 0xff, 5 | 6) => Error::Busy,
        _ => Error::Database(format!("SQLite{detail}")),
    }
}

#[cfg(test)]
mod tests {
    use super::Error;

    #[test]
    fn a_broken_foreign_key_is_a_collision_on_mariadb_only() {
        let broken = Error::ForeignKeyViolation(String::new());
        assert!(broken.is_collision(false));
        assert!(!broken.is_collision(true));
        for sqlite in [false, true] {
            assert!(Error::Busy.is_collision(sqlite));
            assert!(Error::Conflict.is_collision(sqlite));
            assert!(Error::UniqueViolation(String::new()).is_collision(sqlite));
            assert!(!Error::Database(String::new()).is_collision(sqlite));
            assert!(!Error::CheckViolation(String::new()).is_collision(sqlite));
        }
    }
}
