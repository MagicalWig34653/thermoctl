//! The row types against the recorded schema, and the schema check against Python's.

mod common;

use std::collections::BTreeMap;
use std::fs;

use common::{Backend, TestDatabase, backends, python, python_interpreter, registry};
use serde_json::{Value as Json, json};
use thermoctl_db::{Db, Error, HEAD, SchemaState, Sql};

fn contract() -> Json {
    let path = thermoctl_contracts::contracts_dir().join("documents/db_schema.json");
    serde_json::from_str(&fs::read_to_string(path).expect("contract")).expect("JSON")
}

#[test]
fn every_table_and_column_is_declared_as_the_migrations_create_it() {
    let contract = contract();
    assert_eq!(contract["alembic_head"], HEAD);
    let registry = registry();
    let mut expected: Vec<&str> = contract["tables"]
        .as_object()
        .expect("tables")
        .keys()
        .map(String::as_str)
        .filter(|name| *name != "alembic_version")
        .collect();
    expected.sort_unstable();
    let mut declared: Vec<&str> = registry.keys().copied().collect();
    declared.sort_unstable();
    assert_eq!(declared, expected);

    let mut compared = 0;
    for (name, ops) in &registry {
        let table = &contract["tables"][name];
        let recorded: BTreeMap<&str, (String, bool, bool)> = table["columns"]
            .as_array()
            .expect("columns")
            .iter()
            .map(|column| {
                (
                    column["name"].as_str().expect("name"),
                    (
                        column["type"].as_str().expect("type").to_owned(),
                        column["nullable"].as_bool().expect("nullable"),
                        column["primary_key"].as_i64().expect("key") > 0,
                    ),
                )
            })
            .collect();
        let own: BTreeMap<&str, (String, bool, bool)> = ops
            .columns
            .iter()
            .map(|column| {
                let sql = match column.sql {
                    // SQLite has no precision; MariaDB is checked below.
                    Sql::DateTimeMicro => Sql::DateTime,
                    sql => sql,
                };
                (
                    column.name,
                    (
                        sql.to_string(),
                        column.nullable,
                        ops.key.contains(&column.name),
                    ),
                )
            })
            .collect();
        assert_eq!(own, recorded, "{name}");
        compared += own.len();
    }
    assert!(compared > 600, "{compared}");
}

#[test]
fn mariadb_columns_have_the_declared_types() {
    if python_interpreter().is_none() || !backends().contains(&Backend::MariaDb) {
        return;
    }
    let database = TestDatabase::migrated(Backend::MariaDb);
    let registry = registry();
    let rows = python("columns", json!([database.url]));
    let mut compared = 0;
    for row in rows.as_array().expect("rows") {
        let text = |index: usize| row[index].as_str().expect("text");
        let Some(ops) = registry.get(text(0)) else {
            continue;
        };
        let column = ops
            .columns
            .iter()
            .find(|column| column.name == text(1))
            .unwrap_or_else(|| panic!("{}.{}", text(0), text(1)));
        let declared = match column.sql {
            Sql::Integer => "int(11)".to_owned(),
            Sql::Boolean => "tinyint(1)".to_owned(),
            Sql::Float => "float".to_owned(),
            Sql::Numeric(precision, scale) => format!("decimal({precision},{scale})"),
            Sql::Varchar(length) => format!("varchar({length})"),
            Sql::Text => "text".to_owned(),
            Sql::Date => "date".to_owned(),
            Sql::DateTime => "datetime".to_owned(),
            Sql::DateTimeMicro => "datetime(6)".to_owned(),
        };
        assert_eq!(text(2), declared, "{}.{}", text(0), column.name);
        assert_eq!(
            text(3) == "YES",
            column.nullable,
            "{}.{}",
            text(0),
            column.name
        );
        compared += 1;
    }
    assert!(compared > 600, "{compared}");
}

/// What `Db::open` says, in the words of `check_schema`.
async fn opened(url: &str) -> String {
    match Db::open(url).await {
        Ok(db) => {
            db.close().await;
            "ok".to_owned()
        }
        Err(Error::Schema(text) | Error::InUse(text)) => text,
        Err(error) => panic!("{error}"),
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn schema_states_are_judged_like_python() {
    if python_interpreter().is_none() {
        return;
    }
    let newer = "ffffffffffff";
    for backend in backends() {
        let database = TestDatabase::migrated(backend);
        let change = |statements: &[String]| {
            python("sql", json!([database.url, statements]));
        };
        let stamp =
            |revision: &str| format!("UPDATE alembic_version SET version_num = '{revision}'");
        let mut cases = 0;
        let mut judged = async |expect_ok: bool| {
            let rust = opened(&database.url).await;
            let reference = python("schema_check", json!([database.url]));
            assert_eq!(rust, reference.as_str().expect("text"), "{backend:?}");
            assert_eq!(rust == "ok", expect_ok, "{rust}");
            cases += 1;
        };

        judged(true).await;
        change(&[stamp("6d4bb757dca0")]);
        judged(false).await; // behind
        change(&[stamp(newer)]);
        judged(false).await; // ahead or unknown, no rollback recorded
        change(&[format!(
            "INSERT INTO schema_rollback_compatibility VALUES ('{newer}', 'd3d3d3d3d3d3')"
        )]);
        judged(false).await; // recorded for another predecessor
        change(&[format!(
            "UPDATE schema_rollback_compatibility SET previous_revision = '{HEAD}'"
        )]);
        judged(true).await;
        let db = Db::open(&database.url).await.expect("rolled back");
        assert_eq!(
            db.schema(),
            &SchemaState::RolledBack {
                database: newer.to_owned()
            }
        );
        db.close().await;
        change(&["INSERT INTO alembic_version VALUES ('6d4bb757dca0')".to_owned()]);
        judged(false).await; // two heads
        change(&["DELETE FROM alembic_version".to_owned()]);
        judged(true).await; // unstamped
        let db = Db::open(&database.url).await.expect("unstamped");
        assert_eq!(db.schema(), &SchemaState::Unstamped);
        db.close().await;
        change(&[
            "CREATE TABLE datenpunkt_wiederherstellung_offen (id INT PRIMARY KEY)".to_owned(),
        ]);
        judged(false).await; // interrupted restore
        assert_eq!(cases, 8);

        let empty = TestDatabase::new(backend);
        if backend == Backend::Sqlite {
            fs::write(empty.path("thermoctl.db"), b"").expect("empty file");
        }
        let rust = opened(&empty.url).await;
        assert!(rust.starts_with("Die Datenbank hat kein Schema."), "{rust}");
        assert_eq!(json!(rust), python("schema_check", json!([empty.url])));
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_restore_in_progress_keeps_readers_out() {
    if python_interpreter().is_none() {
        return;
    }
    let database = TestDatabase::migrated(Backend::Sqlite);

    // A database in memory opens and has no schema.
    let message = opened("sqlite://").await;
    assert!(message.starts_with("Die Datenbank hat kein Schema."));

    // A missing file is not created.
    let elsewhere = database.path("missing.db");
    let message = opened(&format!("sqlite:///{}", elsewhere.display())).await;
    assert!(message.starts_with("Die Datenbank hat kein Schema."));
    assert!(!elsewhere.exists());

    let marker = database.path("thermoctl.db.restore-pending");
    fs::write(&marker, b"").expect("marker");
    let message = opened(&database.url).await;
    assert!(
        message.starts_with("Eine Datenpunkt-Wiederherstellung"),
        "{message}"
    );
    fs::remove_file(marker).expect("remove");

    // While open, a restore cannot take the lock; a second reader can.
    let db = Db::open(&database.url).await.expect("open");
    let lock = fs::File::open(database.path("thermoctl.db.use-lock")).expect("lock file");
    assert!(lock.try_lock().is_err(), "held shared");
    lock.try_lock_shared().expect("others may read");
    lock.unlock().expect("unlock");
    db.close().await;
    drop(db);
    lock.try_lock().expect("released");
    lock.unlock().expect("unlock");

    // A link in place of the lock file is not followed.
    let path = database.path("thermoctl.db.use-lock");
    fs::remove_file(&path).expect("remove");
    std::os::unix::fs::symlink(database.path("target"), &path).expect("link");
    assert!(matches!(
        Db::open(&database.url).await,
        Err(Error::InUse(_))
    ));
    assert!(!database.path("target").exists());
}
