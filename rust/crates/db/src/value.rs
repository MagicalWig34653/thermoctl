//! What a column holds, and how it is written and read back.

use std::fmt;

use jiff::civil::{Date, DateTime};
use jiff::tz::TimeZone;
use thermoctl_types::{Decimal, Timestamp};

/// SQL type of a column, as the migrations create it.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Sql {
    Integer,
    Boolean,
    Float,
    /// Precision and scale. A read returns exactly `scale` decimal places.
    Numeric(u8, u8),
    /// Length in characters. MariaDB refuses longer text, SQLite keeps it.
    Varchar(u16),
    Text,
    /// A calendar day, `YYYY-MM-DD` on SQLite.
    Date,
    /// Naive UTC (`schedule` rows use local minutes instead). Microseconds on SQLite, whole
    /// seconds on MariaDB: the server cuts the fraction off.
    DateTime,
    /// `DATETIME(6)` on MariaDB, so microseconds on both databases.
    DateTimeMicro,
}

impl fmt::Display for Sql {
    /// The spelling in `contracts/documents/db_schema.json` (SQLite), except `DATETIME(6)`.
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Integer => f.write_str("INTEGER"),
            Self::Boolean => f.write_str("BOOLEAN"),
            Self::Float => f.write_str("FLOAT"),
            Self::Numeric(precision, scale) => write!(f, "NUMERIC({precision}, {scale})"),
            Self::Varchar(length) => write!(f, "VARCHAR({length})"),
            Self::Text => f.write_str("TEXT"),
            Self::Date => f.write_str("DATE"),
            Self::DateTime => f.write_str("DATETIME"),
            Self::DateTimeMicro => f.write_str("DATETIME(6)"),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Column {
    pub name: &'static str,
    pub sql: Sql,
    pub nullable: bool,
}

/// One value on its way to or from the database. Equality of decimals is numeric.
#[derive(Clone, PartialEq)]
pub enum Value {
    Null,
    Int(i64),
    Bool(bool),
    Float(f64),
    Decimal(Decimal),
    Text(String),
    Date(Date),
    DateTime(DateTime),
}

/// Text may be a password hash or a token, so it is not printed.
impl fmt::Debug for Value {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Null => f.write_str("Null"),
            Self::Int(value) => write!(f, "Int({value})"),
            Self::Bool(value) => write!(f, "Bool({value})"),
            Self::Float(value) => write!(f, "Float({value})"),
            Self::Decimal(value) => write!(f, "Decimal({value})"),
            Self::Text(value) => write!(f, "Text(<{} chars>)", value.chars().count()),
            Self::Date(value) => write!(f, "Date({value})"),
            Self::DateTime(value) => write!(f, "DateTime({value})"),
        }
    }
}

/// A Rust type of a row field.
pub trait Field: Sized {
    const NULLABLE: bool = false;
    fn to_value(&self) -> Value;
    /// `None` if the value does not fit the type.
    fn from_value(value: Value) -> Option<Self>;
}

macro_rules! field {
    ($type:ty, $variant:ident) => {
        impl Field for $type {
            fn to_value(&self) -> Value {
                Value::$variant(self.clone())
            }
            fn from_value(value: Value) -> Option<Self> {
                match value {
                    Value::$variant(value) => Some(value),
                    _ => None,
                }
            }
        }

        impl From<$type> for Value {
            fn from(value: $type) -> Self {
                Value::$variant(value)
            }
        }
    };
}

field!(i64, Int);
field!(bool, Bool);
field!(f64, Float);
field!(Decimal, Decimal);
field!(String, Text);
field!(Date, Date);
field!(DateTime, DateTime);

impl<T: Field> Field for Option<T> {
    const NULLABLE: bool = true;

    fn to_value(&self) -> Value {
        self.as_ref().map_or(Value::Null, Field::to_value)
    }

    fn from_value(value: Value) -> Option<Self> {
        match value {
            Value::Null => Some(None),
            value => T::from_value(value).map(Some),
        }
    }
}

impl<T: Into<Value>> From<Option<T>> for Value {
    fn from(value: Option<T>) -> Self {
        value.map_or(Value::Null, Into::into)
    }
}

impl From<&str> for Value {
    fn from(value: &str) -> Self {
        Value::Text(value.to_owned())
    }
}

/// The current instant as the database stores it: UTC without zone, whole microseconds.
pub fn utcnow() -> DateTime {
    naive_utc(Timestamp::now())
}

/// An instant as the database stores it.
pub fn naive_utc(instant: Timestamp) -> DateTime {
    let exact = instant.to_zoned(TimeZone::UTC).datetime();
    let micros = exact.subsec_nanosecond() / 1000 * 1000;
    exact
        .with()
        .subsec_nanosecond(micros)
        .build()
        .unwrap_or(exact)
}

/// The text SQLAlchemy stores in SQLite. Comparisons in SQL compare this text.
pub(crate) fn datetime_text(value: DateTime) -> String {
    format!(
        "{:04}-{:02}-{:02} {:02}:{:02}:{:02}.{:06}",
        value.year(),
        value.month(),
        value.day(),
        value.hour(),
        value.minute(),
        value.second(),
        value.subsec_nanosecond() / 1000,
    )
}
