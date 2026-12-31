//! The writes the database decides: same outcome as the Python code that performs them.

mod common;

use common::{Backend, TestDatabase, backends, dump, python, python_interpreter, registry};
use serde_json::{Value as Json, json};
use thermoctl_db::models::{
    ChangeLog, ClusterClaim, DeviceHealth, DeviceProperty, Measurement, OauthAuthorizationCode,
    Zone, ZoneSetpoint,
};
use thermoctl_db::rules::{self, View};
use thermoctl_db::{Db, Decimal, Error, Query, Result, Tx, utcnow};

/// Two identical databases: Rust works on the first, Python on the second.
struct Pair {
    rust: TestDatabase,
    python: TestDatabase,
    db: Db,
}

impl Pair {
    async fn new(backend: Backend, seed: u64) -> Self {
        let rust = TestDatabase::migrated(backend);
        let python_side = TestDatabase::migrated(backend);
        let spec = python("generate", json!([seed]));
        python("insert", json!([rust.url, spec]));
        python("insert", json!([python_side.url, spec]));
        let db = Db::open(&rust.url).await.expect("open");
        Self {
            rust,
            python: python_side,
            db,
        }
    }

    fn operation(&self, name: &str, arguments: Json) -> String {
        python("operation", json!([self.python.url, name, arguments]))
            .as_str()
            .expect("outcome")
            .to_owned()
    }

    /// The tables are equal, clock columns aside.
    fn same_tables(&self, tables: &[&str]) {
        let left = python("dump", json!([self.rust.url]));
        let right = python("dump", json!([self.python.url]));
        for table in tables {
            let strip = |dump: &Json| {
                let mut rows = dump["typed"][table].as_array().expect("rows").clone();
                for row in &mut rows {
                    let row = row.as_object_mut().expect("row");
                    for clock in ["updated_at", "consumed_at", "expires_at"] {
                        row.remove(clock);
                    }
                }
                rows
            };
            assert_eq!(strip(&left), strip(&right), "{table}");
        }
    }
}

fn outcome(result: Result<()>) -> String {
    match result {
        Ok(()) => "ok".into(),
        Err(Error::Conflict) => "conflict".into(),
        Err(error) => panic!("{error}"),
    }
}

async fn end(tx: Tx<'static>) {
    tx.commit().await.expect("commit");
}

fn decimal(text: &str) -> Decimal {
    text.parse().expect("decimal")
}

#[tokio::test(flavor = "multi_thread")]
async fn versioned_saves_conflict_like_python() {
    if python_interpreter().is_none() {
        return;
    }
    for backend in backends() {
        let pair = Pair::new(backend, 500).await;
        // The generated versions include the largest integer, which cannot be counted up.
        for url in [&pair.rust.url, &pair.python.url] {
            python(
                "sql",
                json!([
                    url,
                    [
                        "UPDATE dashboard_layout SET version = 7",
                        "UPDATE map_layout SET version = 7",
                        "UPDATE map_layout_default SET version = 7"
                    ]
                ]),
            );
        }
        let version = |table: &str| -> i64 {
            python("dump", json!([pair.python.url]))["typed"][table][0]["version"]
                .as_str()
                .expect("version")
                .parse()
                .expect("number")
        };
        let mut cases = 0;
        let start = version("dashboard_layout");
        for wanted in [start - 1, start, start, start + 1, 0] {
            let mut tx = pair.db.begin().await.expect("begin");
            let rust = outcome(rules::advance_dashboard_version(&mut tx, 1, wanted).await);
            end(tx).await;
            assert_eq!(
                rust,
                pair.operation("dashboard_claim", json!([1, wanted])),
                "{wanted}"
            );
            cases += 1;
        }
        let view = View {
            x: 12.5,
            y: -3.0,
            k: 0.5,
        };
        let view_json = json!({"x": view.x, "y": view.y, "k": view.k});
        for (user, table) in [(Some(1), "map_layout"), (None, "map_layout_default")] {
            let start = version(table);
            for (wanted, with) in [
                (start + 1, true),
                (start, true),
                (start, false),
                (start + 1, false),
            ] {
                let mut tx = pair.db.begin().await.expect("begin");
                let rust = outcome(
                    rules::advance_map_version(&mut tx, user, wanted, with.then_some(view)).await,
                );
                end(tx).await;
                let with = with.then_some(&view_json);
                assert_eq!(
                    rust,
                    pair.operation("map_claim", json!([user, wanted, with]))
                );
                cases += 1;
            }
        }
        // Without a head row: version 0 creates it, anything else conflicts.
        for url in [&pair.rust.url, &pair.python.url] {
            python(
                "sql",
                json!([
                    url,
                    [
                        "DELETE FROM dashboard_layout",
                        "DELETE FROM map_layout",
                        "DELETE FROM map_layout_default"
                    ]
                ]),
            );
        }
        for wanted in [1, 0, 0] {
            let mut tx = pair.db.begin().await.expect("begin");
            let dashboard = outcome(rules::advance_dashboard_version(&mut tx, 1, wanted).await);
            let own = outcome(rules::advance_map_version(&mut tx, Some(1), wanted, None).await);
            let shared = outcome(rules::advance_map_version(&mut tx, None, wanted, None).await);
            end(tx).await;
            assert_eq!(
                dashboard,
                pair.operation("dashboard_claim", json!([1, wanted]))
            );
            assert_eq!(own, pair.operation("map_claim", json!([1, wanted, null])));
            assert_eq!(
                shared,
                pair.operation("map_claim", json!([null, wanted, null]))
            );
            cases += 3;
        }
        pair.same_tables(&["dashboard_layout", "map_layout", "map_layout_default"]);
        assert_eq!(cases, 22);
        pair.db.close().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn claims_setpoints_and_requests_like_python() {
    if python_interpreter().is_none() {
        return;
    }
    for backend in backends() {
        let pair = Pair::new(backend, 501).await;
        // Python's setpoint step records who changed it.
        let web = "UPDATE actor_source SET code = 'web' WHERE id = 1";
        for url in [&pair.rust.url, &pair.python.url] {
            python("sql", json!([url, [web]]));
        }

        // A code is used once. Row 2 of the generated codes has no `consumed_at`.
        for _ in 0..2 {
            let mut tx = pair.db.begin().await.expect("begin");
            let won = rules::claim::<OauthAuthorizationCode>(
                &mut tx,
                2,
                "consumed_at",
                utcnow(),
                Vec::new(),
            )
            .await
            .expect("claim");
            end(tx).await;
            assert_eq!(won.to_string(), pair.operation("claim_code", json!([2])));
        }

        for (mode, value) in [(1, "21.5"), (3, "18.0"), (3, "-20.0")] {
            let mut tx = pair.db.begin().await.expect("begin");
            rules::write_setpoint(&mut tx, 1, mode, decimal(value))
                .await
                .expect("write");
            end(tx).await;
            assert_eq!(
                "ok",
                pair.operation("write_setpoint", json!([1, mode, value]))
            );
        }
        // A mode that does not exist is refused, not reported as saved.
        let mut tx = pair.db.begin().await.expect("begin");
        let refused = rules::write_setpoint(&mut tx, 1, 99, decimal("20.0")).await;
        assert!(
            matches!(refused, Err(Error::ForeignKeyViolation(_))),
            "{refused:?}"
        );
        tx.rollback().await.expect("rollback");

        // Up to the limit and not beyond; the frost mode (1) never lands on 0 °C, another may.
        let frost = "UPDATE setting SET frost_protection_mode_id = 1";
        for url in [&pair.rust.url, &pair.python.url] {
            python("sql", json!([url, [frost]]));
        }
        for (mode, value) in [
            (1, "34.0"),
            (1, "34.6"),
            (1, "-0.5"),
            (1, "0.5"),
            (3, "-0.5"),
            (1, "0.0"),
            (3, "0.0"),
        ] {
            let mut tx = pair.db.begin().await.expect("begin");
            rules::write_setpoint(&mut tx, 1, mode, decimal(value))
                .await
                .expect("write");
            end(tx).await;
            pair.operation("write_setpoint", json!([1, mode, value]));
            for direction in [1_i64, 1, 1, -1] {
                let step = Decimal::new(direction * 5, -1);
                let mut tx = pair.db.begin().await.expect("begin");
                let changed = rules::step_setpoint(
                    &mut tx,
                    1,
                    mode,
                    step,
                    decimal("-20.0"),
                    decimal("35.0"),
                    mode == 1,
                    None,
                )
                .await
                .expect("step");
                end(tx).await;
                let python_side = pair.operation("step_setpoint", json!([1, mode, direction]));
                assert_eq!(
                    changed.to_string(),
                    python_side,
                    "{mode} {value} {direction} {backend:?}"
                );
            }
        }

        for zone in [1, 1, 2] {
            let mut tx = pair.db.begin().await.expect("begin");
            let taken = rules::take_manual_request(&mut tx, zone)
                .await
                .expect("take");
            end(tx).await;
            let text = taken.map_or("none".to_owned(), |row| {
                format!("{} {}", row.reason, row.integral)
            });
            assert_eq!(text, pair.operation("take_manual_request", json!([zone])));
        }
        pair.same_tables(&[
            "oauth_authorization_code",
            "zone_setpoint",
            "pi_manual_request",
        ]);
        pair.db.close().await;
    }
}

/// Rust and Python share one claim row: at most one of them leads.
#[tokio::test(flavor = "multi_thread")]
async fn the_cluster_claim_fences_both() {
    if python_interpreter().is_none() {
        return;
    }
    for backend in backends() {
        let database = TestDatabase::migrated(backend);
        let db = Db::open(&database.url).await.expect("open");

        // No row: a schema not made by Alembic, everybody leads.
        let mut tx = db.begin().await.expect("begin");
        assert!(
            rules::try_become_leader(&mut tx, "rust", 300)
                .await
                .expect("claim")
        );
        assert!(rules::is_leader(&mut tx, "rust").await.expect("leader"));
        end(tx).await;

        let mut tx = db.begin().await.expect("begin");
        tx.insert(&ClusterClaim::new(
            "1970-01-01T00:00:00".parse().expect("instant"),
        ))
        .await
        .expect("seed");
        end(tx).await;

        let rust = async |timeout: i64| {
            let mut tx = db.begin().await.expect("begin");
            let won = rules::try_become_leader(&mut tx, "rust", timeout)
                .await
                .expect("claim");
            end(tx).await;
            let mut tx = db.begin().await.expect("begin");
            let leads = rules::is_leader(&mut tx, "rust").await.expect("leader");
            end(tx).await;
            [won, leads]
        };
        let other =
            |timeout: i64| python("leader", json!([database.url, "python", timeout])).to_string();

        assert_eq!(rust(300).await, [true, true]);
        assert_eq!(other(300), "[false,false]");
        assert_eq!(rust(300).await, [true, true], "renewal");
        let mut tx = db.begin().await.expect("begin");
        rules::release_leadership(&mut tx, "python")
            .await
            .expect("not the holder");
        end(tx).await;
        assert_eq!(other(300), "[false,false]");
        let mut tx = db.begin().await.expect("begin");
        rules::release_leadership(&mut tx, "rust")
            .await
            .expect("release");
        end(tx).await;
        assert_eq!(other(300), "[true,true]");
        assert_eq!(rust(300).await, [false, false]);
        python("release", json!([database.url, "python"]));
        // A claim that expires at once: the other may take it.
        assert!(rust(0).await[0]);
        assert_eq!(other(300), "[true,true]");
        db.close().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn refusals_match_and_say_nothing_secret() {
    if python_interpreter().is_none() {
        return;
    }
    for backend in backends() {
        let pair = Pair::new(backend, 502).await;
        let tables = dump(&pair.db).await;
        let first = |table: &str| tables[table][0].clone();
        let mut broken = Vec::new();
        // Unique: a second row with the same token hash.
        let mut session = first("session");
        session["id"] = "100".into();
        broken.push(("session", session, "unique"));
        // Foreign key: a zone that does not exist.
        let mut point = first("schedule_point");
        point["id"] = "100".into();
        point["zone_id"] = "99".into();
        broken.push(("schedule_point", point, "foreign key"));
        // Check: weekday 8.
        let mut point = first("schedule_point");
        point["id"] = "101".into();
        point["weekday"] = "8".into();
        broken.push(("schedule_point", point, "check"));

        let secret = tables["session"][0]["token_hash"]
            .as_str()
            .expect("hash")
            .to_owned();
        let registry = registry();
        for (table, row, kind) in broken {
            let mut tx = pair.db.begin().await.expect("begin");
            let error = (registry[table].insert)(&mut tx, &row)
                .await
                .expect_err(kind);
            tx.rollback().await.expect("rollback");
            let matches = match kind {
                "unique" => matches!(error, Error::UniqueViolation(_)),
                "foreign key" => matches!(error, Error::ForeignKeyViolation(_)),
                _ => matches!(error, Error::CheckViolation(_)),
            };
            assert!(matches, "{kind} {backend:?}: {error:?}");
            let shown = format!("{error} {error:?}");
            assert!(!shown.contains(&secret), "{shown}");
            assert_eq!(
                python("violate", json!([pair.python.url, [table, row]])),
                "integrity"
            );
        }
        pair.db.close().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn updates_of_vanished_rows_and_savepoints() {
    if python_interpreter().is_none() {
        return;
    }
    for backend in backends() {
        let database = TestDatabase::migrated(backend);
        let spec = python("generate", json!([503]));
        python("insert", json!([database.url, spec]));
        let db = Db::open(&database.url).await.expect("open");
        let mut tx = db.begin().await.expect("begin");

        let entry: ChangeLog = tx.get(1).await.expect("read").expect("row");
        let mut changed = entry.clone();
        changed.forced = !changed.forced;
        assert!(tx.delete(&entry).await.expect("delete"));
        assert_eq!(
            tx.update(&entry, &changed).await,
            Err(Error::Stale("change_log"))
        );
        assert!(!tx.delete(&entry).await.expect("gone"));

        let before = tx.count(Query::<Measurement>::new()).await.expect("count");
        let mut savepoint = tx.savepoint().await.expect("savepoint");
        savepoint
            .delete_where(Query::<Measurement>::new())
            .await
            .expect("delete");
        drop(savepoint);
        assert_eq!(
            tx.count(Query::<Measurement>::new()).await.expect("count"),
            before
        );

        let unknown = tx.select(Query::<Zone>::new().eq("no_such", 1_i64)).await;
        assert!(matches!(unknown, Err(Error::UnknownColumn { .. })));
        let none = tx
            .select(Query::<ZoneSetpoint>::new().one_of("zone_id", Vec::<i64>::new()))
            .await
            .expect("empty IN");
        assert!(none.is_empty());
        tx.rollback().await.expect("rollback");
        db.close().await;
    }
}

/// A device may report any number, and Python stores it on SQLite as it comes. One that is too
/// large to read counts as no value; it must not stop everything that reads the table.
#[tokio::test]
async fn an_absurd_number_from_a_device_reads_as_no_value() {
    if python_interpreter().is_none() {
        return;
    }
    let database = TestDatabase::migrated(Backend::Sqlite);
    python(
        "insert",
        json!([database.url, python("generate", json!([5]))]),
    );
    let db = Db::open(&database.url).await.expect("open");
    for number in ["1e60", "-1e308", "1e400"] {
        let mut tx = db.begin_for_writing().await.expect("begin");
        let properties = tx
            .select(Query::<DeviceProperty>::new())
            .await
            .expect("properties");
        let measurements = tx
            .select(Query::<Measurement>::new())
            .await
            .expect("measurements");
        assert!(!properties.is_empty() && !measurements.is_empty());
        for before in &properties {
            let mut after = before.clone();
            after.last_value_number = Some(decimal(number));
            after.min_value = Some(decimal(number));
            after.max_value = Some(decimal(number));
            tx.update(before, &after).await.expect("update");
        }
        let healths = tx
            .select(Query::<DeviceHealth>::new())
            .await
            .expect("health");
        assert!(!healths.is_empty());
        for before in &healths {
            let mut after = before.clone();
            after.battery_percent = Some(decimal(number));
            tx.update(before, &after).await.expect("update");
        }
        let healths = tx.select(Query::<DeviceHealth>::new()).await.expect(number);
        assert!(healths.iter().all(|h| h.battery_percent.is_none()));
        for before in &measurements {
            let mut after = before.clone();
            after.value_numeric = Some(decimal(number));
            after.value_text = None;
            tx.update(before, &after).await.expect("update");
        }
        let properties = tx
            .select(Query::<DeviceProperty>::new())
            .await
            .expect(number);
        assert!(properties.iter().all(|p| {
            p.last_value_number.is_none() && p.min_value.is_none() && p.max_value.is_none()
        }));
        let measurements = tx.select(Query::<Measurement>::new()).await.expect(number);
        assert!(measurements.iter().all(|m| m.value_numeric.is_none()));
        tx.rollback().await.expect("rollback");
    }
}
