//! `THERMOCTL_DATABASE_URL` in SQLAlchemy's notation, split the way `sqlalchemy.make_url` splits it.

use std::fmt;
use std::path::PathBuf;

use percent_encoding::percent_decode_str;

use crate::error::{Error, Result};

#[derive(Clone, PartialEq, Eq)]
pub struct MariaDb {
    pub host: String,
    pub port: u16,
    pub username: String,
    pub password: Option<String>,
    pub database: String,
    pub unix_socket: Option<PathBuf>,
    pub charset: Option<String>,
    pub ssl_ca: Option<PathBuf>,
    pub ssl_cert: Option<PathBuf>,
    pub ssl_key: Option<PathBuf>,
    /// Seconds.
    pub connect_timeout: Option<u32>,
    pub ssl_verify_cert: Option<bool>,
    pub ssl_verify_identity: Option<bool>,
}

#[derive(Clone, PartialEq, Eq)]
pub enum DatabaseUrl {
    /// `None` is a database in memory.
    Sqlite(Option<PathBuf>),
    MariaDb(Box<MariaDb>),
}

/// The form for logs, like SQLAlchemy's `render_as_string(hide_password=True)`.
impl fmt::Display for DatabaseUrl {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Sqlite(None) => f.write_str("sqlite://"),
            Self::Sqlite(Some(path)) => write!(f, "sqlite:///{}", path.display()),
            Self::MariaDb(server) => {
                let password = if server.password.is_some() {
                    ":***"
                } else {
                    ""
                };
                write!(
                    f,
                    "mysql+pymysql://{}{password}@{}:{}/{}",
                    server.username, server.host, server.port, server.database
                )
            }
        }
    }
}

impl fmt::Debug for DatabaseUrl {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "DatabaseUrl({self})")
    }
}

fn decode(text: &str) -> Result<String> {
    percent_decode_str(text)
        .decode_utf8()
        .map(|decoded| decoded.into_owned())
        .map_err(|_| Error::Url("percent encoding is not UTF-8"))
}

/// `connect_timeout` in the range PyMySQL takes.
fn seconds(value: &str) -> Result<u32> {
    value
        .parse()
        .ok()
        .filter(|seconds| (1..=31_536_000).contains(seconds))
        .ok_or(Error::Url(
            "connect_timeout is not a whole number of seconds from 1 to 31536000",
        ))
}

/// A yes-or-no option. Anything PyMySQL would read in a surprising way is refused.
fn switch(value: &str, also_yes: &str, also_no: &str) -> Result<bool> {
    let value = value.to_ascii_lowercase();
    match value.as_str() {
        "true" | "1" | "yes" => Ok(true),
        "false" | "0" | "no" => Ok(false),
        other if other == also_yes => Ok(true),
        other if other == also_no => Ok(false),
        _ => Err(Error::Url(
            "ssl_verify_cert or ssl_verify_identity is neither true nor false",
        )),
    }
}

/// SQLAlchemy's pattern `(user(:password)?@)?` with `user` = `[^:/]*` and `password` = `[^@]*`.
fn credentials(rest: &str) -> Result<(String, Option<String>, &str)> {
    let end = rest.find([':', '/']).unwrap_or(rest.len());
    let (name, after) = rest.split_at(end);
    if let Some((password, rest)) = after.strip_prefix(':').and_then(|a| a.split_once('@')) {
        return Ok((decode(name)?, Some(decode(password)?), rest));
    }
    if let Some(at) = name.rfind('@') {
        return Ok((decode(&name[..at])?, None, &rest[at + 1..]));
    }
    Ok((String::new(), None, rest))
}

impl DatabaseUrl {
    pub fn parse(text: &str) -> Result<Self> {
        let (driver, rest) = text.split_once("://").ok_or(Error::Url("no '://'"))?;
        match driver {
            "sqlite" | "sqlite+pysqlite" => Self::sqlite(rest),
            "mysql+pymysql" | "mariadb+pymysql" => Self::mariadb(rest),
            _ => Err(Error::Url(
                "only sqlite, mysql+pymysql and mariadb+pymysql are supported",
            )),
        }
    }

    fn sqlite(rest: &str) -> Result<Self> {
        let (rest, query) = rest.split_once('?').unwrap_or((rest, ""));
        if !query.is_empty() {
            return Err(Error::Url("options on SQLite URLs are not supported"));
        }
        let database = match rest.split_once('/') {
            Some(("", database)) => database,
            None if rest.is_empty() => "",
            _ => return Err(Error::Url("a SQLite URL has no host: use sqlite:///path")),
        };
        Ok(Self::Sqlite(match database {
            "" | ":memory:" => None,
            path => Some(PathBuf::from(path)),
        }))
    }

    fn mariadb(rest: &str) -> Result<Self> {
        let (username, password, rest) = credentials(rest)?;
        // Only now: a password may contain '?'.
        let (rest, query) = rest.split_once('?').unwrap_or((rest, ""));
        let (address, database) = rest.split_once('/').unwrap_or((rest, ""));
        let (host, port) = if let Some(bracketed) = address.strip_prefix('[') {
            let (host, after) = bracketed
                .split_once(']')
                .ok_or(Error::Url("unclosed '['"))?;
            (host, after.strip_prefix(':').unwrap_or(after))
        } else {
            address.split_once(':').unwrap_or((address, ""))
        };
        let port = match port {
            "" => 3306,
            port => port
                .parse()
                .map_err(|_| Error::Url("the port is not a number"))?,
        };
        if database.is_empty() {
            return Err(Error::Url("the database name is missing"));
        }
        let mut server = MariaDb {
            host: if host.is_empty() { "localhost" } else { host }.to_owned(),
            port,
            username,
            password,
            database: database.to_owned(),
            unix_socket: None,
            charset: None,
            ssl_ca: None,
            ssl_cert: None,
            ssl_key: None,
            connect_timeout: None,
            ssl_verify_cert: None,
            ssl_verify_identity: None,
        };
        for pair in query.split('&') {
            let Some((key, value)) = pair.split_once('=') else {
                continue;
            };
            let value = decode(&value.replace('+', " "))?;
            if value.is_empty() {
                continue;
            }
            match key {
                "charset" => server.charset = Some(value),
                "unix_socket" => server.unix_socket = Some(value.into()),
                "ssl_ca" => server.ssl_ca = Some(value.into()),
                "ssl_cert" => server.ssl_cert = Some(value.into()),
                "ssl_key" => server.ssl_key = Some(value.into()),
                "connect_timeout" => server.connect_timeout = Some(seconds(&value)?),
                "ssl_verify_cert" => {
                    server.ssl_verify_cert = Some(switch(&value, "required", "none")?);
                }
                "ssl_verify_identity" => {
                    server.ssl_verify_identity = Some(switch(&value, "true", "false")?);
                }
                "read_timeout" | "write_timeout" => {
                    return Err(Error::Url(
                        "read_timeout and write_timeout are not supported: \
                         a waiting statement cannot be given up here",
                    ));
                }
                _ => return Err(Error::Url("unsupported MariaDB connection option")),
            }
        }
        Ok(Self::MariaDb(Box::new(server)))
    }
}
