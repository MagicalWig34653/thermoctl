//! Databases for the tests, the Python side, and a by-name view of the row types.

#![allow(dead_code)]

use std::collections::HashMap;
use std::future::Future;
use std::io::Write;
use std::path::PathBuf;
use std::pin::Pin;
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicU32, Ordering};

use serde_json::{Map, Value as Json, json};
use thermoctl_db::{Column, DateTime, Db, Error, Query, Result, Sql, Table, Tx, Value};

mod skip;
#[allow(unused_imports)]
pub use skip::{REQUIRE, skipped};

pub fn repository() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..")
}

/// The interpreter with thermoctl installed, from `THERMOCTL_TEST_PYTHON`.
pub fn python_interpreter() -> Option<String> {
    let python = std::env::var("THERMOCTL_TEST_PYTHON")
        .ok()
        .filter(|p| !p.is_empty());
    if python.is_none() {
        skipped("THERMOCTL_TEST_PYTHON is not set: no test against the Python models");
    }
    python
}

fn server_url() -> Option<String> {
    let url = std::env::var("THERMOCTL_TEST_DATABASE_URL").unwrap_or_default();
    if url.starts_with("mysql") || url.starts_with("mariadb") {
        return Some(url);
    }
    skipped("THERMOCTL_TEST_DATABASE_URL names no MariaDB: SQLite only");
    None
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Backend {
    Sqlite,
    MariaDb,
}

pub fn backends() -> Vec<Backend> {
    if server_url().is_some() {
        vec![Backend::Sqlite, Backend::MariaDb]
    } else {
        vec![Backend::Sqlite]
    }
}

pub fn python(command: &str, arguments: Json) -> Json {
    let interpreter = std::env::var("THERMOCTL_TEST_PYTHON").expect("checked by the caller");
    let script = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/mixed.py");
    let mut child = Command::new(interpreter)
        .arg(script)
        .arg(command)
        .current_dir(repository())
        // An editable install may point to another checkout.
        .env("PYTHONPATH", repository())
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("start Python");
    let input = serde_json::to_vec(&arguments).expect("JSON");
    child
        .stdin
        .take()
        .expect("stdin")
        .write_all(&input)
        .expect("write to Python");
    let output = child.wait_with_output().expect("wait for Python");
    assert!(
        output.status.success(),
        "python {command} failed:\n{}",
        String::from_utf8_lossy(&output.stderr)
    );
    serde_json::from_slice(&output.stdout).expect("Python prints JSON")
}

/// A database of its own, removed when dropped.
pub struct TestDatabase {
    pub url: String,
    pub backend: Backend,
    directory: Option<PathBuf>,
    name: String,
}

static COUNTER: AtomicU32 = AtomicU32::new(0);

impl TestDatabase {
    pub fn new(backend: Backend) -> Self {
        let name = format!(
            "thermoctl_rs_{}_{}",
            std::process::id(),
            COUNTER.fetch_add(1, Ordering::Relaxed)
        );
        match backend {
            Backend::Sqlite => {
                let directory = std::env::temp_dir().join(&name);
                let _ = std::fs::remove_dir_all(&directory);
                std::fs::create_dir_all(&directory).expect("temporary directory");
                Self {
                    url: format!("sqlite:///{}/thermoctl.db", directory.display()),
                    backend,
                    directory: Some(directory),
                    name,
                }
            }
            Backend::MariaDb => {
                let server = server_url().expect("checked by backends()");
                python(
                    "sql",
                    json!([
                        server,
                        [
                            format!("DROP DATABASE IF EXISTS {name}"),
                            format!("CREATE DATABASE {name}")
                        ]
                    ]),
                );
                let (address, _) = server.rsplit_once('/').expect("database in the URL");
                Self {
                    url: format!("{address}/{name}"),
                    backend,
                    directory: None,
                    name,
                }
            }
        }
    }

    pub fn path(&self, file: &str) -> PathBuf {
        self.directory
            .clone()
            .unwrap_or_else(std::env::temp_dir)
            .join(file)
    }

    /// A new database at today's head, without any row.
    pub fn migrated(backend: Backend) -> Self {
        let database = Self::new(backend);
        python("migrate", json!([database.url]));
        database
    }
}

impl Drop for TestDatabase {
    fn drop(&mut self) {
        if let Some(directory) = &self.directory {
            let _ = std::fs::remove_dir_all(directory);
        } else if let Some(server) = server_url() {
            python(
                "sql",
                json!([server, [format!("DROP DATABASE IF EXISTS {}", self.name)]]),
            );
        }
    }
}

fn datetime(value: DateTime) -> String {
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

/// The canonical text of `tests/mixed.py`.
pub fn canonical(value: &Value) -> Json {
    match value {
        Value::Null => Json::Null,
        Value::Int(v) => v.to_string().into(),
        Value::Bool(v) => v.to_string().into(),
        Value::Float(v) => format!("{:016x}", v.to_bits()).into(),
        Value::Decimal(v) => v.to_string().into(),
        Value::Text(v) => v.clone().into(),
        Value::Date(v) => v.to_string().into(),
        Value::DateTime(v) => datetime(*v).into(),
    }
}

pub fn parsed(column: &Column, text: &Json) -> Value {
    let Some(text) = text.as_str() else {
        return Value::Null;
    };
    match column.sql {
        Sql::Integer => Value::Int(text.parse().expect("integer")),
        Sql::Boolean => Value::Bool(text == "true"),
        Sql::Float => Value::Float(f64::from_bits(
            u64::from_str_radix(text, 16).expect("float bits"),
        )),
        Sql::Numeric(..) => Value::Decimal(text.parse().expect("decimal")),
        Sql::Varchar(_) | Sql::Text => Value::Text(text.to_owned()),
        Sql::Date => Value::Date(text.parse().expect("day")),
        Sql::DateTime | Sql::DateTimeMicro => Value::DateTime(text.parse().expect("instant")),
    }
}

type Task<'a, T> = Pin<Box<dyn Future<Output = T> + 'a>>;

/// One row type, usable by table name.
pub struct Ops {
    pub name: &'static str,
    pub columns: &'static [Column],
    pub key: &'static [&'static str],
    pub required: usize,
    pub dump: for<'a> fn(&'a mut Tx<'static>) -> Task<'a, Result<Vec<Json>>>,
    pub insert: for<'a> fn(&'a mut Tx<'static>, &'a Json) -> Task<'a, Result<i64>>,
    pub insert_minimal: for<'a> fn(&'a mut Tx<'static>, &'a Json) -> Task<'a, Result<i64>>,
    pub patch: for<'a> fn(&'a mut Tx<'static>, &'a Json, &'a Json) -> Task<'a, Result<bool>>,
    pub delete: for<'a> fn(&'a mut Tx<'static>, &'a Json) -> Task<'a, Result<bool>>,
}

fn row_json<T: Table>(row: &T) -> Json {
    let mut object = Map::new();
    for (column, value) in T::COLUMNS.iter().zip(row.to_values()) {
        object.insert(column.name.to_owned(), canonical(&value));
    }
    Json::Object(object)
}

fn values_of<T: Table>(row: &Json) -> Vec<Value> {
    T::COLUMNS
        .iter()
        .map(|column| parsed(column, &row[column.name]))
        .collect()
}

async fn find<T: Table>(tx: &mut Tx<'static>, key: &Json) -> Result<T> {
    let mut query = Query::<T>::new();
    for column in T::COLUMNS {
        if T::PRIMARY_KEY.contains(&column.name) {
            query = query.eq(column.name, parsed(column, &key[column.name]));
        }
    }
    tx.first(query).await?.ok_or(Error::Stale(T::NAME))
}

fn ops<T: Table + 'static>(all: &mut HashMap<&'static str, Ops>) {
    let entry = Ops {
        name: T::NAME,
        columns: T::COLUMNS,
        key: T::PRIMARY_KEY,
        required: T::REQUIRED,
        dump: |tx| {
            Box::pin(async move {
                let mut query = Query::<T>::new();
                for name in T::PRIMARY_KEY {
                    query = query.ascending(name);
                }
                Ok(tx.select(query).await?.iter().map(row_json).collect())
            })
        },
        insert: |tx, row| {
            Box::pin(async move {
                let row = T::from_values(values_of::<T>(row)).expect("row of the spec");
                tx.insert(&row).await
            })
        },
        insert_minimal: |tx, row| {
            Box::pin(async move {
                let mut values = values_of::<T>(row);
                values.truncate(T::REQUIRED);
                let mut built = T::from_required(values).expect("required values");
                // What the spec sets beyond the arguments of `new`.
                let mut all = built.to_values();
                for (column, value) in T::COLUMNS.iter().zip(all.iter_mut()).skip(T::REQUIRED) {
                    if !row[column.name].is_null() {
                        *value = parsed(column, &row[column.name]);
                    }
                }
                built = T::from_values(all).expect("row");
                tx.insert(&built).await
            })
        },
        patch: |tx, key, changes| {
            Box::pin(async move {
                let before: T = find(tx, key).await?;
                let mut values = before.to_values();
                for (column, value) in T::COLUMNS.iter().zip(values.iter_mut()) {
                    if let Some(change) = changes.get(column.name) {
                        *value = parsed(column, change);
                    }
                }
                let after = T::from_values(values).expect("patched row");
                tx.update(&before, &after).await
            })
        },
        delete: |tx, key| {
            Box::pin(async move {
                let row: T = find(tx, key).await?;
                tx.delete(&row).await
            })
        },
    };
    all.insert(T::NAME, entry);
}

pub fn registry() -> HashMap<&'static str, Ops> {
    let mut all = HashMap::new();
    thermoctl_db::for_each_table!(ops(&mut all));
    all
}

/// Every table as Rust reads it.
pub async fn dump(db: &Db) -> Json {
    let mut tx = db.begin().await.expect("begin");
    let mut tables = Map::new();
    for (name, ops) in registry() {
        let rows = (ops.dump)(&mut tx)
            .await
            .unwrap_or_else(|error| panic!("{name}: {error}"));
        tables.insert(name.to_owned(), rows.into());
    }
    tx.commit().await.expect("end of reading");
    Json::Object(tables)
}
