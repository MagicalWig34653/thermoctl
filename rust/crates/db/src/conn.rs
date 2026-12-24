//! Connections and transactions. Every statement runs inside a transaction, as under SQLAlchemy.
//!
//! A MariaDB transaction ends for good with [`Error::Conflict`] or [`Error::Busy`]: the server
//! may have rolled all of it back, and whatever came next would be committed without the rest.
//! Every further statement and `commit` repeat that error. SQLAlchemy goes on in this state
//! and commits the rest.

use std::sync::{Arc, OnceLock};
use std::time::Duration;

use sqlx::mysql::{MySqlConnectOptions, MySqlPool, MySqlPoolOptions, MySqlSslMode};
use sqlx::sqlite::{SqliteConnectOptions, SqlitePool, SqlitePoolOptions, SqliteRow};
use sqlx::{Acquire, AssertSqlSafe, ConnectOptions, Executor, MySql, Row, Sqlite, ValueRef};

use crate::error::{Error, Result};
use crate::lock;
use crate::schema::{self, SchemaState};
use crate::url::{DatabaseUrl, MariaDb};
use crate::value::{Sql, Value, datetime_text};

/// Fixed SQLite profile of `thermoctl/db/engine.py`, in the same order.
const SQLITE_PROFILE: [&str; 5] = [
    "PRAGMA page_size=4096",
    "PRAGMA journal_mode=WAL",
    "PRAGMA synchronous=FULL",
    "PRAGMA wal_autocheckpoint=1000",
    "PRAGMA journal_size_limit=4194304",
];

/// sqlx announces `CLIENT_IGNORE_SPACE`, which makes the server add the mode; PyMySQL does not.
const DROP_IGNORE_SPACE: &str = "SET SESSION sql_mode = IF(\
    FIND_IN_SET('IGNORE_SPACE', @@GLOBAL.sql_mode), @@SESSION.sql_mode, \
    REPLACE(@@SESSION.sql_mode, 'IGNORE_SPACE', ''))";

const POOL_TIMEOUT: Duration = Duration::from_secs(30);

#[derive(Debug, Clone)]
enum Pool {
    Sqlite(SqlitePool),
    MariaDb(MySqlPool),
}

/// An open database whose schema has been checked. Cloning shares the pool.
#[derive(Debug, Clone)]
pub struct Db {
    pool: Pool,
    url: DatabaseUrl,
    schema: SchemaState,
    _use_lock: Option<Arc<lock::UseLock>>,
}

async fn sqlite_pool(path: Option<&std::path::Path>) -> Result<SqlitePool> {
    let mut options = SqliteConnectOptions::new()
        .busy_timeout(Duration::from_secs(5))
        .foreign_keys(true)
        .disable_statement_logging();
    options = match path {
        Some(path) => options.filename(path),
        None => options.in_memory(true),
    };
    let file_backed = path.is_some();
    let mut pool = SqlitePoolOptions::new()
        .acquire_timeout(POOL_TIMEOUT)
        .idle_timeout(None)
        .after_connect(move |connection, _| {
            Box::pin(async move {
                connection.execute("PRAGMA foreign_keys=ON").await?;
                connection.execute("PRAGMA busy_timeout=5000").await?;
                if file_backed {
                    for pragma in SQLITE_PROFILE {
                        connection.execute(pragma).await?;
                    }
                }
                Ok(())
            })
        });
    // SQLAlchemy's pool for a file holds 5 and overflows by 10. A database in memory lives
    // as long as its one connection.
    pool = if file_backed {
        pool.max_connections(15)
    } else {
        pool.max_connections(1)
            .min_connections(1)
            .max_lifetime(None)
    };
    pool.connect_with(options)
        .await
        .map_err(|error| Error::Connect(Error::from(error).to_string()))
}

/// The TLS mode for the URL, never weaker than PyMySQL's or than what the URL says.
///
/// PyMySQL encrypts without being asked if the server can, and requires TLS once an option
/// names it. Where it checks less than the option says (`ssl_verify_identity=true` checks
/// nothing without a CA), the written meaning counts. Without `ssl_ca` a certificate is
/// checked against the Mozilla roots built into the program, not the system's.
fn tls_mode(server: &MariaDb) -> MySqlSslMode {
    let ca = server.ssl_ca.is_some();
    match (server.ssl_verify_identity, server.ssl_verify_cert) {
        (Some(true), _) => MySqlSslMode::VerifyIdentity,
        (Some(false), _) if ca => MySqlSslMode::VerifyCa,
        _ if ca => MySqlSslMode::VerifyIdentity,
        (_, Some(true)) => MySqlSslMode::VerifyCa,
        (None, None) if server.ssl_cert.is_none() && server.ssl_key.is_none() => {
            MySqlSslMode::Preferred
        }
        _ => MySqlSslMode::Required,
    }
}

async fn mariadb_pool(server: &MariaDb) -> Result<MySqlPool> {
    // PyMySQL sets no session variables of its own, so neither does this: no sql_mode, no
    // time zone (`now()` of the cluster claim follows the server), only the character set.
    // CLIENT_FOUND_ROWS stays on, as under SQLAlchemy: rows matched, not rows changed.
    let mut options = MySqlConnectOptions::new()
        .host(&server.host)
        .port(server.port)
        .username(&server.username)
        .database(&server.database)
        .charset(server.charset.as_deref().unwrap_or("utf8mb4"))
        .pipes_as_concat(false)
        .no_engine_substitution(false)
        .timezone(None)
        .disable_statement_logging();
    if let Some(password) = &server.password {
        options = options.password(password);
    }
    if let Some(socket) = &server.unix_socket {
        options = options.socket(socket);
    }
    options = options.ssl_mode(tls_mode(server));
    if let Some(path) = &server.ssl_ca {
        options = options.ssl_ca(path);
    }
    if let Some(path) = &server.ssl_cert {
        options = options.ssl_client_cert(path);
    }
    if let Some(path) = &server.ssl_key {
        options = options.ssl_client_key(path);
    }
    // sqlx has no timeout for connecting alone, so this one also limits the wait for a free
    // connection of the pool.
    let acquire = server
        .connect_timeout
        .map_or(POOL_TIMEOUT, |seconds| Duration::from_secs(seconds.into()));
    MySqlPoolOptions::new()
        .max_connections(30)
        .acquire_timeout(acquire)
        .idle_timeout(None)
        .max_lifetime(Duration::from_secs(1800))
        .test_before_acquire(true)
        .after_connect(|connection, _| {
            Box::pin(async move {
                // As PyMySQL. With autocommit on, a statement after the server has rolled a
                // transaction back would be committed on its own.
                connection.execute("SET autocommit=0").await?;
                connection.execute(DROP_IGNORE_SPACE).await.map(drop)
            })
        })
        .connect_with(options)
        .await
        .map_err(|error| Error::Connect(Error::from(error).to_string()))
}

impl Db {
    /// Connects and refuses a schema this code does not fit (see [`SchemaState`]).
    ///
    /// Unlike Python, a missing SQLite file is not created: without Alembic it would stay empty.
    pub async fn open(url: &str) -> Result<Self> {
        let url = DatabaseUrl::parse(url)?;
        let (pool, use_lock) = match &url {
            DatabaseUrl::Sqlite(path) => {
                let mut held = None;
                if let Some(path) = path {
                    held = Some(Arc::new(lock::use_lock(path).await?));
                    if !path.is_file() {
                        return Err(schema::missing());
                    }
                }
                (Pool::Sqlite(sqlite_pool(path.as_deref()).await?), held)
            }
            DatabaseUrl::MariaDb(server) => (Pool::MariaDb(mariadb_pool(server).await?), None),
        };
        let mut db = Self {
            pool,
            url,
            schema: SchemaState::Current,
            _use_lock: use_lock,
        };
        db.schema = schema::check(&db).await?;
        Ok(db)
    }

    /// SQLite without the schema check, for tests of single statements.
    #[cfg(test)]
    pub(crate) async fn unchecked_sqlite(path: Option<std::path::PathBuf>) -> Self {
        Self {
            pool: Pool::Sqlite(sqlite_pool(path.as_deref()).await.expect("open")),
            url: DatabaseUrl::Sqlite(path),
            schema: SchemaState::Current,
            _use_lock: None,
        }
    }

    /// The schema check of [`Db::open`], asked again (health confirmation).
    pub async fn recheck_schema(&self) -> Result<SchemaState> {
        schema::check(self).await
    }

    /// `PRAGMA quick_check`; MariaDB checks its pages itself and always answers "ok".
    pub async fn quick_check(&self) -> Result<Vec<String>> {
        match &self.pool {
            Pool::Sqlite(pool) => Ok(sqlx::query_scalar("PRAGMA quick_check")
                .fetch_all(pool)
                .await?),
            Pool::MariaDb(_) => Ok(vec!["ok".to_owned()]),
        }
    }

    pub fn schema(&self) -> &SchemaState {
        &self.schema
    }

    /// For logs: the password is replaced.
    pub fn url(&self) -> &DatabaseUrl {
        &self.url
    }

    pub fn is_sqlite(&self) -> bool {
        matches!(self.pool, Pool::Sqlite(_))
    }

    /// A transaction as SQLAlchemy opens it: plain `BEGIN`, the server's isolation level.
    /// Dropping it rolls back, but only once the runtime gets to it: end a transaction with
    /// `commit` or `rollback` to release its locks at once.
    pub async fn begin(&self) -> Result<Tx<'static>> {
        Ok(Tx::new(match &self.pool {
            Pool::Sqlite(pool) => Inner::Sqlite(pool.begin().await?),
            Pool::MariaDb(pool) => Inner::MariaDb(pool.begin().await?),
        }))
    }

    /// Like [`Db::begin`], but on SQLite the write lock is taken at once and waited for
    /// (`restart_for_writing`): use it to repeat a transaction that failed with
    /// [`Error::Busy`] because it read before it wrote.
    pub async fn begin_for_writing(&self) -> Result<Tx<'static>> {
        Ok(Tx::new(match &self.pool {
            Pool::Sqlite(pool) => Inner::Sqlite(pool.begin_with("BEGIN IMMEDIATE").await?),
            Pool::MariaDb(pool) => Inner::MariaDb(pool.begin().await?),
        }))
    }

    /// Waits for the connections to close.
    pub async fn close(&self) {
        match &self.pool {
            Pool::Sqlite(pool) => pool.close().await,
            Pool::MariaDb(pool) => pool.close().await,
        }
    }
}

enum Inner<'c> {
    Sqlite(sqlx::Transaction<'c, Sqlite>),
    MariaDb(sqlx::Transaction<'c, MySql>),
}

/// One transaction. It has the typed operations; more are in [`crate::rules`].
pub struct Tx<'c> {
    inner: Inner<'c>,
    /// The error that ended the transaction; shared with its savepoints.
    lost: Arc<OnceLock<Error>>,
}

/// A MariaDB statement failed. Remembers an error after which the transaction may be gone.
/// Error 1205 counts too: with `innodb_rollback_on_timeout` it rolls everything back.
fn failed(lost: &OnceLock<Error>, error: sqlx::Error) -> Error {
    let error = Error::from(error);
    if matches!(error, Error::Conflict | Error::Busy) {
        let _ = lost.set(error.clone());
    }
    error
}

pub(crate) struct Done {
    pub(crate) rows: u64,
    pub(crate) last_id: i64,
}

macro_rules! bind_common {
    ($query:ident, $value:ident) => {
        match $value {
            Value::Null => $query.bind(None::<String>),
            Value::Int(value) => $query.bind(*value),
            Value::Bool(value) => $query.bind(*value),
            Value::Float(value) => $query.bind(*value),
            Value::Text(value) => $query.bind(value.clone()),
            Value::Date(value) => $query.bind(value.to_string()),
            Value::DateTime(value) => $query.bind(datetime_text(*value)),
            // Handled by the caller.
            Value::Decimal(_) => $query,
        }
    };
}

impl<'c> Tx<'c> {
    fn new(inner: Inner<'c>) -> Self {
        Self {
            inner,
            lost: Arc::default(),
        }
    }
}

impl Tx<'_> {
    pub(crate) fn is_sqlite(&self) -> bool {
        matches!(self.inner, Inner::Sqlite(_))
    }

    fn usable(&self) -> Result<()> {
        self.lost.get().map_or(Ok(()), |error| Err(error.clone()))
    }
    /// Placeholder for one value. MariaDB takes a decimal as text and must not treat it as
    /// a float in arithmetic.
    pub(crate) fn mark(&self, value: &Value) -> &'static str {
        if !self.is_sqlite() && matches!(value, Value::Decimal(_)) {
            "CAST(? AS DECIMAL(65,30))"
        } else {
            "?"
        }
    }

    pub async fn commit(self) -> Result<()> {
        self.usable()?;
        match self.inner {
            Inner::Sqlite(tx) => tx.commit().await?,
            Inner::MariaDb(tx) => tx.commit().await?,
        }
        Ok(())
    }

    pub async fn rollback(self) -> Result<()> {
        let done = match self.inner {
            Inner::Sqlite(tx) => tx.rollback().await,
            Inner::MariaDb(tx) => tx.rollback().await,
        };
        // Where the server has rolled back already, its savepoints are gone and going back
        // to one fails. Nothing is left to undo.
        if self.lost.get().is_none() {
            done?;
        }
        Ok(())
    }

    /// A savepoint (`begin_nested`): commit keeps its work, dropping undoes it.
    pub async fn savepoint(&mut self) -> Result<Tx<'_>> {
        self.usable()?;
        let inner = match &mut self.inner {
            Inner::Sqlite(tx) => Inner::Sqlite(tx.begin().await?),
            Inner::MariaDb(tx) => Inner::MariaDb(tx.begin().await?),
        };
        Ok(Tx {
            inner,
            lost: Arc::clone(&self.lost),
        })
    }

    pub(crate) async fn execute(&mut self, sql: String, params: &[Value]) -> Result<Done> {
        self.usable()?;
        match &mut self.inner {
            Inner::Sqlite(tx) => {
                let mut query = sqlx::query(AssertSqlSafe(sql));
                for value in params {
                    query = match value {
                        // As SQLAlchemy: SQLite has no decimal type, the value goes in as float.
                        Value::Decimal(value) => query.bind(value.to_string().parse::<f64>().ok()),
                        other => bind_common!(query, other),
                    };
                }
                let done = query.execute(&mut **tx).await?;
                Ok(Done {
                    rows: done.rows_affected(),
                    last_id: done.last_insert_rowid(),
                })
            }
            Inner::MariaDb(tx) => {
                let mut query = sqlx::query(AssertSqlSafe(sql));
                for value in params {
                    query = match value {
                        Value::Decimal(value) => query.bind(value.to_string()),
                        other => bind_common!(query, other),
                    };
                }
                let done = query
                    .execute(&mut **tx)
                    .await
                    .map_err(|error| failed(&self.lost, error))?;
                Ok(Done {
                    rows: done.rows_affected(),
                    last_id: i64::try_from(done.last_insert_id()).unwrap_or_default(),
                })
            }
        }
    }

    /// Runs a query whose result columns are `kinds`, named for error messages.
    pub(crate) async fn fetch(
        &mut self,
        table: &'static str,
        sql: String,
        params: &[Value],
        kinds: &[(&'static str, Sql)],
    ) -> Result<Vec<Vec<Value>>> {
        let bad = |column| Error::Value { table, column };
        self.usable()?;
        match &mut self.inner {
            Inner::Sqlite(tx) => {
                let mut query = sqlx::query(AssertSqlSafe(sql));
                for value in params {
                    query = match value {
                        Value::Decimal(value) => query.bind(value.to_string().parse::<f64>().ok()),
                        other => bind_common!(query, other),
                    };
                }
                let rows = query.fetch_all(&mut **tx).await?;
                rows.iter()
                    .map(|row| {
                        kinds
                            .iter()
                            .enumerate()
                            .map(|(index, (column, sql))| {
                                sqlite_value(row, index, *sql)
                                    .or_else(|| {
                                        DEVICE_NUMBERS
                                            .contains(&(table, *column))
                                            .then_some(Value::Null)
                                    })
                                    .ok_or_else(|| bad(column))
                            })
                            .collect()
                    })
                    .collect()
            }
            Inner::MariaDb(tx) => {
                let mut query = sqlx::query(AssertSqlSafe(sql));
                for value in params {
                    query = match value {
                        Value::Decimal(value) => query.bind(value.to_string()),
                        other => bind_common!(query, other),
                    };
                }
                let rows = query
                    .fetch_all(&mut **tx)
                    .await
                    .map_err(|error| failed(&self.lost, error))?;
                rows.iter()
                    .map(|row| {
                        kinds
                            .iter()
                            .enumerate()
                            .map(|(index, (column, sql))| {
                                mariadb_value(row, index, *sql).ok_or_else(|| bad(column))
                            })
                            .collect()
                    })
                    .collect()
            }
        }
    }

    /// The expression to select a column with. MariaDB sends decimals, floats and times as
    /// text, which is what PyMySQL reads; a binary float would differ in the last digits.
    pub(crate) fn selected(&self, column: &str, sql: Sql) -> String {
        match sql {
            Sql::Numeric(..) | Sql::Float | Sql::Date | Sql::DateTime | Sql::DateTimeMicro
                if !self.is_sqlite() =>
            {
                format!("CAST(`{column}` AS CHAR)")
            }
            _ => format!("`{column}`"),
        }
    }
}

/// Numbers stored as a device reports them. SQLite keeps ones no decimal can hold (MariaDB
/// refuses them); these read as no value, so that one message cannot stop the control.
const DEVICE_NUMBERS: [(&str, &str); 5] = [
    ("device_health", "battery_percent"),
    ("device_property", "last_value_number"),
    ("device_property", "max_value"),
    ("device_property", "min_value"),
    ("measurement", "value_numeric"),
];

/// What SQLAlchemy's result processors make of the stored value.
fn sqlite_value(row: &SqliteRow, index: usize, sql: Sql) -> Option<Value> {
    let raw = row.try_get_raw(index).ok()?;
    if raw.is_null() {
        return Some(Value::Null);
    }
    let integer = || row.try_get_unchecked::<i64, _>(index).ok();
    let float = || row.try_get_unchecked::<f64, _>(index).ok();
    let text = || row.try_get_unchecked::<String, _>(index).ok();
    Some(match sql {
        Sql::Integer => Value::Int(integer()?),
        Sql::Boolean => Value::Bool(integer()? != 0),
        Sql::Float => Value::Float(float()?),
        // `"%.{scale}f" % value`
        Sql::Numeric(_, scale) => Value::Decimal(
            format!("{:.*}", usize::from(scale), float()?)
                .parse()
                .ok()?,
        ),
        Sql::Varchar(_) | Sql::Text => Value::Text(text()?),
        Sql::Date => Value::Date(text()?.parse().ok()?),
        Sql::DateTime | Sql::DateTimeMicro => Value::DateTime(text()?.parse().ok()?),
    })
}

fn mariadb_value(row: &sqlx::mysql::MySqlRow, index: usize, sql: Sql) -> Option<Value> {
    if row.try_get_raw(index).ok()?.is_null() {
        return Some(Value::Null);
    }
    let integer = || row.try_get_unchecked::<i64, _>(index).ok();
    let text = || row.try_get_unchecked::<String, _>(index).ok();
    Some(match sql {
        Sql::Integer => Value::Int(integer()?),
        Sql::Boolean => Value::Bool(integer()? != 0),
        Sql::Float => Value::Float(text()?.parse().ok()?),
        Sql::Numeric(..) => Value::Decimal(text()?.parse().ok()?),
        Sql::Varchar(_) | Sql::Text => Value::Text(text()?),
        Sql::Date => Value::Date(text()?.parse().ok()?),
        Sql::DateTime | Sql::DateTimeMicro => Value::DateTime(text()?.parse().ok()?),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The values `thermoctl/db/engine.py` leaves on a file-backed connection.
    #[tokio::test]
    async fn sqlite_connections_have_the_fixed_profile() {
        let path = std::env::temp_dir().join(format!("thermoctl_rs_pragma_{}", std::process::id()));
        std::fs::write(&path, b"").expect("empty database");
        let pool = sqlite_pool(Some(&path)).await.expect("open");
        for (pragma, expected) in [
            ("foreign_keys", "1"),
            ("busy_timeout", "5000"),
            ("page_size", "4096"),
            ("journal_mode", "wal"),
            ("synchronous", "2"),
            ("wal_autocheckpoint", "1000"),
            ("journal_size_limit", "4194304"),
        ] {
            let row = sqlx::query(AssertSqlSafe(format!("PRAGMA {pragma}")))
                .fetch_one(&pool)
                .await
                .expect(pragma);
            let value = row
                .try_get::<i64, _>(0)
                .map(|number| number.to_string())
                .or_else(|_| row.try_get::<String, _>(0))
                .expect(pragma);
            assert_eq!(value, expected, "{pragma}");
        }
        pool.close().await;
        for suffix in ["", "-wal", "-shm"] {
            let _ = std::fs::remove_file(format!("{}{suffix}", path.display()));
        }
    }

    const SESSION: &str = "SELECT CONCAT_WS('|', @@sql_mode, @@time_zone, @@tx_isolation, \
                           @@character_set_client, @@character_set_connection, \
                           @@character_set_results, @@collation_connection, \
                           @@innodb_lock_wait_timeout, @@wait_timeout, @@autocommit, \
                           (SELECT VARIABLE_VALUE != '' FROM information_schema.SESSION_STATUS \
                            WHERE VARIABLE_NAME = 'SSL_CIPHER'))";

    fn test_server() -> Option<(String, Box<MariaDb>)> {
        let server = std::env::var("THERMOCTL_TEST_DATABASE_URL").unwrap_or_default();
        match DatabaseUrl::parse(&server) {
            Ok(DatabaseUrl::MariaDb(url)) => Some((server, url)),
            _ => {
                crate::skip::skipped("THERMOCTL_TEST_DATABASE_URL names no MariaDB");
                None
            }
        }
    }

    /// Compared with what the Python engine gets from the same server.
    #[tokio::test]
    async fn mariadb_sessions_are_like_pythons() {
        let Some((server, url)) = test_server() else {
            return;
        };
        let python = std::env::var("THERMOCTL_TEST_PYTHON").unwrap_or_default();
        if python.is_empty() {
            crate::skip::skipped("THERMOCTL_TEST_PYTHON is not set: sessions not compared");
            return;
        }
        let script = "import sys\n\
            from thermoctl.config import Settings\n\
            from thermoctl.db.engine import create_engine_from_settings\n\
            s = Settings(_env_file=None, database_url=sys.argv[1], secret_key='t' * 40)\n\
            with create_engine_from_settings(s).connect() as c:\n\
            \x20   print(c.exec_driver_sql(sys.argv[2]).scalar(), end='')";
        let output = std::process::Command::new(python)
            .args(["-c", script, &server, SESSION])
            .current_dir(concat!(env!("CARGO_MANIFEST_DIR"), "/../../.."))
            .output()
            .expect("start Python");
        assert!(output.status.success(), "Python failed");
        let pool = mariadb_pool(&url).await.expect("open");
        let row = sqlx::query(SESSION).fetch_one(&pool).await.expect("query");
        let own: String = row.try_get_unchecked(0).expect("text");
        assert_eq!(own, String::from_utf8_lossy(&output.stdout));
        pool.close().await;
    }

    /// Nothing is left open on a pooled connection: no snapshot, no lock.
    #[tokio::test]
    async fn pooled_mariadb_connections_are_outside_a_transaction() {
        let Some((_, url)) = test_server() else {
            return;
        };
        let pool = mariadb_pool(&url).await.expect("open");
        const STATE: &str = "SELECT CONCAT_WS('|', @@autocommit, @@in_transaction)";
        let state = async |pool: &MySqlPool| -> String {
            let row = sqlx::query(STATE).fetch_one(pool).await.expect("query");
            row.try_get_unchecked(0).expect("text")
        };
        assert_eq!(state(&pool).await, "OFF|0", "new connection");
        for commit in [true, false] {
            let mut tx = pool.begin().await.expect("begin");
            sqlx::query("SELECT COUNT(*) FROM information_schema.tables")
                .fetch_one(&mut *tx)
                .await
                .expect("read");
            if commit {
                tx.commit().await.expect("commit");
            } else {
                drop(tx);
            }
            assert_eq!(state(&pool).await, "OFF|0", "commit: {commit}");
        }
        pool.close().await;
    }

    /// A lock wait ends as `Busy`. The server may have rolled back the whole transaction
    /// (`innodb_rollback_on_timeout`), so it takes nothing more.
    #[tokio::test]
    async fn a_lock_wait_timeout_is_busy_and_ends_the_transaction() {
        let Some((server, _)) = test_server() else {
            return;
        };
        let url = DatabaseUrl::parse(&server).expect("url");
        let DatabaseUrl::MariaDb(maria) = url.clone() else {
            return;
        };
        let db = Db {
            pool: Pool::MariaDb(mariadb_pool(&maria).await.expect("open")),
            url,
            schema: SchemaState::Current,
            _use_lock: None,
        };
        let table = format!("thermoctl_rs_wait_{}", std::process::id());
        let run = async |sql: String| {
            let mut tx = db.begin().await.expect("begin");
            tx.execute(sql, &[]).await.expect("setup");
            tx.commit().await.expect("commit");
        };
        run(format!("DROP TABLE IF EXISTS {table}")).await;
        run(format!("CREATE TABLE {table} (id INT PRIMARY KEY, n INT)")).await;
        run(format!("INSERT INTO {table} VALUES (1, 0)")).await;

        let mut holder = db.begin().await.expect("begin");
        let update = format!("UPDATE {table} SET n = n + 1 WHERE id = 1");
        holder.execute(update.clone(), &[]).await.expect("lock");
        let mut waiter = db.begin().await.expect("begin");
        let short = "SET SESSION innodb_lock_wait_timeout = 1".to_owned();
        waiter.execute(short, &[]).await.expect("set");
        let refused = waiter.execute(update, &[]).await.map(|done| done.rows);
        assert_eq!(refused, Err(Error::Busy));
        let other = format!("INSERT INTO {table} VALUES (2, 0)");
        let after = waiter.execute(other, &[]).await.map(|done| done.rows);
        assert_eq!(after, Err(Error::Busy), "no further statement");
        assert_eq!(waiter.commit().await, Err(Error::Busy));
        holder.rollback().await.expect("rollback");
        run(format!("DROP TABLE {table}")).await;
        db.close().await;
    }

    /// SQLite: the write lock is taken at once, so a second one has to wait for it.
    #[tokio::test]
    async fn begin_for_writing_takes_the_write_lock() {
        let path = std::env::temp_dir().join(format!("thermoctl_rs_begin_{}", std::process::id()));
        std::fs::write(&path, b"").expect("empty database");
        let db = Db::unchecked_sqlite(Some(path.clone())).await;
        let first = db.begin_for_writing().await.expect("begin");
        let second = tokio::time::timeout(Duration::from_millis(300), db.begin_for_writing()).await;
        assert!(second.is_err(), "has to wait");
        first.commit().await.expect("commit");
        let third = db.begin_for_writing().await.expect("free again");
        third.commit().await.expect("commit");
        db.close().await;
        for suffix in ["", "-wal", "-shm"] {
            let _ = std::fs::remove_file(format!("{}{suffix}", path.display()));
        }
    }

    /// A server that only greets and notes what the client sends first.
    fn greeting_server(offers_tls: bool) -> (u16, std::thread::JoinHandle<Option<usize>>) {
        use std::io::{Read, Write};
        let listener = std::net::TcpListener::bind("127.0.0.1:0").expect("listen");
        let port = listener.local_addr().expect("address").port();
        let server = std::thread::spawn(move || {
            let (mut stream, _) = listener.accept().expect("accept");
            // LONG_PASSWORD, PROTOCOL_41, SECURE_CONNECTION, PLUGIN_AUTH, and SSL.
            let capabilities: u32 = 0x0008_8201 | if offers_tls { 0x0800 } else { 0 };
            let [c0, c1, c2, c3] = capabilities.to_le_bytes();
            let mut greeting = vec![10];
            greeting.extend_from_slice(b"11.8.0-MariaDB\0");
            greeting.extend_from_slice(&[1, 0, 0, 0]);
            greeting.extend_from_slice(b"abcdefgh\0");
            greeting.extend_from_slice(&[c0, c1, 45, 2, 0, c2, c3, 21]);
            greeting.extend_from_slice(&[0; 10]);
            greeting.extend_from_slice(b"ijklmnopqrst\0mysql_native_password\0");
            let length = u8::try_from(greeting.len()).expect("short");
            stream.write_all(&[length, 0, 0, 0]).expect("header");
            stream.write_all(&greeting).expect("greeting");
            stream
                .set_read_timeout(Some(Duration::from_secs(5)))
                .expect("timeout");
            let mut header = [0; 4];
            stream.read_exact(&mut header).ok()?;
            Some(usize::from(header[0]))
        });
        (port, server)
    }

    /// The length of the first packet the client sends; a TLS request has 32 bytes, a login
    /// is longer.
    async fn first_packet(options: &str, offers_tls: bool) -> Option<usize> {
        let (port, server) = greeting_server(offers_tls);
        let url = format!("mysql+pymysql://u:topsecret@127.0.0.1:{port}/db{options}");
        let DatabaseUrl::MariaDb(url) = DatabaseUrl::parse(&url).expect("url") else {
            return None;
        };
        let opened = tokio::time::timeout(Duration::from_secs(10), mariadb_pool(&url)).await;
        assert!(
            !matches!(opened, Ok(Ok(_))),
            "a greeting alone is no server"
        );
        server.join().expect("server")
    }

    /// Without any option PyMySQL encrypts if the server can (`PREFERRED`).
    #[tokio::test(flavor = "multi_thread")]
    async fn tls_is_used_without_being_asked_for() {
        assert_eq!(first_packet("", true).await, Some(32));
        assert!(first_packet("", false).await.is_some_and(|n| n > 32));
    }

    /// Once TLS is asked for, nothing is sent to a server without it.
    #[tokio::test(flavor = "multi_thread")]
    async fn a_server_without_tls_is_refused_when_tls_is_asked_for() {
        for options in [
            "?ssl_ca=/nonexistent/ca.pem",
            "?ssl_cert=/nonexistent/c.pem&ssl_key=/nonexistent/k.pem",
            "?ssl_verify_cert=true",
            "?ssl_verify_cert=false",
            "?ssl_verify_identity=true",
        ] {
            assert_eq!(first_packet(options, false).await, None, "{options}");
        }
    }

    /// The options never make the check weaker than the one written down.
    #[test]
    fn tls_options_choose_the_check() {
        for (options, expected) in [
            ("", "Preferred"),
            ("?ssl_ca=/ca", "VerifyIdentity"),
            ("?ssl_cert=/c&ssl_key=/k", "Required"),
            ("?ssl_key=/k", "Required"),
            ("?ssl_verify_cert=true", "VerifyCa"),
            ("?ssl_verify_cert=false", "Required"),
            ("?ssl_verify_identity=true", "VerifyIdentity"),
            ("?ssl_verify_identity=false", "Required"),
            (
                "?ssl_verify_cert=false&ssl_verify_identity=true",
                "VerifyIdentity",
            ),
            ("?ssl_ca=/ca&ssl_verify_cert=true", "VerifyIdentity"),
            ("?ssl_ca=/ca&ssl_verify_cert=false", "VerifyIdentity"),
            ("?ssl_ca=/ca&ssl_verify_identity=true", "VerifyIdentity"),
            ("?ssl_ca=/ca&ssl_verify_identity=false", "VerifyCa"),
        ] {
            let url = format!("mysql+pymysql://u@h/db{options}");
            let DatabaseUrl::MariaDb(url) = DatabaseUrl::parse(&url).expect("url") else {
                panic!("not a server");
            };
            assert_eq!(format!("{:?}", tls_mode(&url)), expected, "{options}");
        }
    }

    #[tokio::test(flavor = "multi_thread")]
    async fn connect_timeout_ends_the_wait_for_a_silent_server() {
        let listener = std::net::TcpListener::bind("127.0.0.1:0").expect("listen");
        let port = listener.local_addr().expect("address").port();
        let url = format!("mysql+pymysql://u@127.0.0.1:{port}/db?connect_timeout=1");
        let DatabaseUrl::MariaDb(url) = DatabaseUrl::parse(&url).expect("url") else {
            return;
        };
        let opened = tokio::time::timeout(Duration::from_secs(10), mariadb_pool(&url)).await;
        assert!(matches!(opened, Ok(Err(_))), "gave up by itself");
        drop(listener);
    }
}
