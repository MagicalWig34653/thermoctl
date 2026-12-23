//! Python and Rust on the same databases: the real models on one side, the row types on the other.

mod common;

use std::collections::BTreeSet;

use common::{Backend, TestDatabase, backends, dump, python, python_interpreter, registry};
use serde_json::{Value as Json, json};
use thermoctl_db::{Db, Error};

const SEED: u64 = 20_261_223;

/// Tables in the order of their foreign keys, as SQLAlchemy sorts them.
fn order(spec_tables: &Json) -> Vec<String> {
    spec_tables
        .as_array()
        .expect("list of names")
        .iter()
        .map(|name| name.as_str().expect("name").to_owned())
        .collect()
}

fn table_order() -> Vec<String> {
    order(&python("table_order", json!([])))
}

async fn write(db: &Db, spec: &Json, minimal: bool) {
    let registry = registry();
    let mut tx = db.begin().await.expect("begin");
    for name in table_order() {
        let Some(rows) = spec.get(&name).and_then(Json::as_array) else {
            continue;
        };
        let ops = &registry[name.as_str()];
        for row in rows {
            let insert = if minimal {
                ops.insert_minimal
            } else {
                ops.insert
            };
            insert(&mut tx, row)
                .await
                .unwrap_or_else(|error| panic!("{name}: {error}"));
        }
    }
    tx.commit().await.expect("commit");
}

/// Compares table by table and row by row, so a difference is readable.
fn same(rust: &Json, python: &Json, what: &str) -> usize {
    let names = |json: &Json| -> BTreeSet<String> {
        json.as_object().expect("tables").keys().cloned().collect()
    };
    assert_eq!(names(rust), names(python), "{what}: tables");
    let mut values = 0;
    for name in names(rust) {
        let (left, right) = (
            rust[&name].as_array().expect("rows"),
            python[&name].as_array().expect("rows"),
        );
        assert_eq!(left.len(), right.len(), "{what}: rows of {name}");
        for (left, right) in left.iter().zip(right) {
            assert_eq!(left, right, "{what}: {name}");
            values += left.as_object().map_or(0, serde_json::Map::len)
                + left.as_array().map_or(0, Vec::len);
        }
    }
    values
}

fn report(what: &str, backend: Backend, values: usize) {
    use std::io::Write;
    let _ = writeln!(
        std::io::stderr(),
        "compared {values} values: {what}, {backend:?}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn rust_reads_what_python_wrote() {
    if python_interpreter().is_none() {
        return;
    }
    for backend in backends() {
        let mut total = 0;
        for seed in [SEED, SEED + 1, SEED + 2] {
            let database = TestDatabase::migrated(backend);
            let spec = python("generate", json!([seed]));
            python("insert", json!([database.url, spec]));
            let db = Db::open(&database.url).await.expect("open");
            let expected = python("dump", json!([database.url]));
            total += same(&dump(&db).await, &expected["typed"], "read");
            db.close().await;
        }
        report("Rust reads Python's rows", backend, total);
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn rust_stores_what_python_would_store() {
    if python_interpreter().is_none() {
        return;
    }
    for backend in backends() {
        let mut total = 0;
        for seed in [SEED + 10, SEED + 11, SEED + 12] {
            let by_rust = TestDatabase::migrated(backend);
            let by_python = TestDatabase::migrated(backend);
            let spec = python("generate", json!([seed]));
            let db = Db::open(&by_rust.url).await.expect("open");
            write(&db, &spec, false).await;
            python("insert", json!([by_python.url, spec]));
            let rust = python("dump", json!([by_rust.url]));
            let reference = python("dump", json!([by_python.url]));
            total += same(&rust["raw"], &reference["raw"], "stored form");
            total += same(&rust["typed"], &reference["typed"], "read by Python");
            total += same(&dump(&db).await, &rust["typed"], "read by Rust");
            db.close().await;
        }
        report("Rust writes like Python", backend, total);
    }
}

/// `new` fills in what SQLAlchemy fills in, `server_default` columns included.
#[tokio::test(flavor = "multi_thread")]
async fn defaults_are_those_of_the_models() {
    if python_interpreter().is_none() {
        return;
    }
    fn without_clock(mut dump: Json) -> Json {
        for rows in dump.as_object_mut().expect("tables").values_mut() {
            for row in rows.as_array_mut().expect("rows") {
                let columns = row.as_object_mut().expect("columns");
                for name in [
                    "created_at",
                    "updated_at",
                    "last_seen_at",
                    "occurred_at",
                    "sent_at",
                ] {
                    if let Some(value) = columns.get_mut(name)
                        && value.as_str().is_some_and(|text| text.starts_with("20"))
                    {
                        *value = "now".into();
                    }
                }
            }
        }
        dump
    }
    for backend in backends() {
        let by_rust = TestDatabase::migrated(backend);
        let by_python = TestDatabase::migrated(backend);
        let spec = python("minimal", json!([SEED + 20]));
        let db = Db::open(&by_rust.url).await.expect("open");
        write(&db, &spec, true).await;
        python("insert", json!([by_python.url, spec]));
        let rust = python("dump", json!([by_rust.url]));
        let reference = python("dump", json!([by_python.url]));
        let values = same(
            &without_clock(rust["typed"].clone()),
            &without_clock(reference["typed"].clone()),
            "defaults",
        );
        report("defaults", backend, values);
        db.close().await;
    }
}

/// Both take turns on one database; each changes only its own columns.
#[tokio::test(flavor = "multi_thread")]
async fn both_alternate_on_one_database() {
    if python_interpreter().is_none() {
        return;
    }
    for backend in backends() {
        let database = TestDatabase::migrated(backend);
        let spec = python("generate", json!([SEED + 30]));
        python("insert", json!([database.url, spec]));
        let db = Db::open(&database.url).await.expect("open");
        let registry = registry();
        let mut total = 0;
        for round in 1..=4_u32 {
            let key = json!({"id": "1"});
            python(
                "patch",
                json!([
                    database.url,
                    [
                        ["zone", key, {"display_name": format!("Python {round} 🔥")}],
                        ["setting", key, {"timezone": format!("Zone/{round}")}],
                    ]
                ]),
            );
            total += same(
                &dump(&db).await,
                &python("dump", json!([database.url]))["typed"],
                "after Python",
            );

            // The transaction reads before Python writes; the update must keep Python's column.
            let mut tx = db.begin().await.expect("begin");
            let change = json!({"sort_order": round.to_string(), "hysteresis_k": "0.1250"});
            let zone = (registry["zone"].patch)(&mut tx, &key, &change).await;
            assert!(zone.expect("zone"));
            (registry["setting"].patch)(
                &mut tx,
                &key,
                &json!({"polling_interval_seconds": (30 + round).to_string()}),
            )
            .await
            .expect("setting");
            tx.commit().await.expect("commit");

            let seen = python("dump", json!([database.url]));
            assert_eq!(
                seen["typed"]["zone"][0]["display_name"],
                format!("Python {round} 🔥")
            );
            assert_eq!(seen["typed"]["zone"][0]["sort_order"], round.to_string());
            total += same(&dump(&db).await, &seen["typed"], "after Rust");

            // Without a change nothing is written, so `updated_at` stays.
            let mut tx = db.begin().await.expect("begin");
            let unchanged = (registry["zone"].patch)(&mut tx, &key, &json!({})).await;
            assert!(!unchanged.expect("no-op"));
            tx.commit().await.expect("commit");
            assert_eq!(
                python("dump", json!([database.url]))["typed"]["zone"][0],
                seen["typed"]["zone"][0]
            );
        }
        report("alternating writes", backend, total);
        db.close().await;
    }
}

/// Deleting a row does the same in both: cascades, `SET NULL` and refusals are the database's.
#[tokio::test(flavor = "multi_thread")]
async fn deletes_have_the_same_outcome() {
    if python_interpreter().is_none() {
        return;
    }
    let single = |id: &str| json!({ "id": id });
    for backend in backends() {
        let by_rust = TestDatabase::migrated(backend);
        let by_python = TestDatabase::migrated(backend);
        let spec = python("generate", json!([SEED + 40]));
        python("insert", json!([by_rust.url, spec]));
        python("insert", json!([by_python.url, spec]));
        let db = Db::open(&by_rust.url).await.expect("open");
        let registry = registry();
        let mut refused = Vec::new();
        let mut total = 0;
        for name in [
            // Referenced without a cascade: refused.
            "setpoint_mode",
            "operating_mode",
            "actor_source",
            "command_outcome",
            "permission",
            "device_role",
            "integration",
            "sensor_status",
            "channel_kind",
            "controller_command",
            "device_capability",
            // Cascades and `SET NULL`.
            "dashboard_section",
            "dashboard_template",
            "change_log",
            "absence",
            "oauth_refresh_token",
            "api_token",
            "oauth_client",
            "access_group",
            "device_property",
            "zone_device",
            "sensor_failure_episode",
            "sensor_failure_profile",
            "zone",
            "device",
            "user",
        ] {
            let mut tx = db.begin().await.expect("begin");
            let rust = match (registry[name].delete)(&mut tx, &single("1")).await {
                Ok(deleted) => {
                    assert!(deleted, "{name}");
                    tx.commit().await.expect("commit");
                    "ok"
                }
                Err(Error::ForeignKeyViolation(_) | Error::NotNullViolation(_)) => {
                    tx.rollback().await.expect("rollback");
                    "integrity"
                }
                Err(error) => panic!("{name}: {error}"),
            };
            let reference = python("delete", json!([by_python.url, name, single("1")]));
            assert_eq!(rust, reference, "delete from {name}, {backend:?}");
            if rust == "integrity" {
                refused.push(name);
            }
            total += same(
                &python("dump", json!([by_rust.url]))["typed"],
                &python("dump", json!([by_python.url]))["typed"],
                name,
            );
        }
        assert!(!refused.is_empty());
        report(
            &format!("after 26 deletes, {} refused", refused.len()),
            backend,
            total,
        );
        db.close().await;
    }
}
