//! A Python and a Rust process writing to one database at the same time.

mod common;

use std::time::{Duration, Instant};

use common::{TestDatabase, backends, python, python_interpreter};
use serde_json::json;
use thermoctl_db::models::{DashboardLayout, Measurement, ZoneSetpoint};
use thermoctl_db::rules;
use thermoctl_db::{Db, Decimal, Error, Query, Result, Tx, utcnow};

const ROUNDS: i64 = 50;

#[derive(Clone, Copy)]
enum Work {
    Step(i64, i64),
    Save,
    Lead,
    Measure,
}

async fn attempt(tx: &mut Tx<'static>, work: Work, version: i64) -> Result<()> {
    match work {
        Work::Step(mode, direction) => {
            let step = Decimal::new(direction * 5, -1);
            let (low, high) = (Decimal::new(-200, -1), Decimal::new(350, -1));
            assert!(rules::step_setpoint(tx, 1, mode, step, low, high, mode == 1, None).await?);
        }
        Work::Save => rules::advance_dashboard_version(tx, 1, version).await?,
        Work::Lead => {
            rules::try_become_leader(tx, "rust", 0).await?;
        }
        Work::Measure => {
            let now = utcnow();
            let mut row = Measurement::new(1, 1, now, now);
            row.value_numeric = Some(Decimal::new(215, -1));
            tx.insert(&row).await?;
        }
    }
    Ok(())
}

#[derive(Default)]
struct Counters {
    retries: u32,
    conflicts: u32,
}

/// As the app does it: after a refusal for a stale view, repeat holding the write lock.
async fn run(db: &Db, work: Work, counters: &mut Counters) {
    for round in 0..50 {
        let version = match work {
            Work::Save => {
                let mut tx = db.begin().await.expect("begin");
                let head = tx
                    .first(Query::<DashboardLayout>::new().eq("user_id", 1_i64))
                    .await
                    .expect("read");
                tx.commit().await.expect("commit");
                head.expect("layout").version
            }
            _ => 0,
        };
        let mut tx = if round == 0 {
            db.begin().await.expect("begin")
        } else {
            db.begin_for_writing().await.expect("begin")
        };
        let result = match attempt(&mut tx, work, version).await {
            Ok(()) => tx.commit().await,
            Err(error) => {
                tx.rollback().await.expect("rollback");
                Err(error)
            }
        };
        match (result, work) {
            (Ok(()), _) => return,
            (Err(Error::Conflict), Work::Save) => counters.conflicts += 1,
            // Only a transaction that reads before it writes may be refused.
            (Err(Error::Busy), Work::Save) => counters.retries += 1,
            (Err(Error::Conflict), Work::Step(..)) if !db.is_sqlite() => counters.retries += 1,
            (Err(error), _) => panic!("{error}"),
        }
    }
    panic!("no progress");
}

#[tokio::test(flavor = "multi_thread")]
async fn python_and_rust_write_at_the_same_time() {
    if python_interpreter().is_none() {
        return;
    }
    for backend in backends() {
        let database = TestDatabase::migrated(backend);
        let spec = python("generate", json!([600]));
        python("insert", json!([database.url, spec]));
        python(
            "sql",
            json!([
                database.url,
                [
                    "UPDATE zone_setpoint SET temperature_c = 10 WHERE zone_id = 1",
                    "INSERT INTO zone_setpoint (zone_id, setpoint_mode_id, temperature_c) \
                     VALUES (1, 2, -20)",
                    "UPDATE actor_source SET code = 'web' WHERE id = 1",
                    "UPDATE dashboard_layout SET version = 10 WHERE user_id = 1",
                    "UPDATE cluster_claim SET expires_at = '1970-01-01 00:00:00.000000'"
                ]
            ]),
        );
        let db = Db::open(&database.url).await.expect("open");
        let mut tx = db.begin().await.expect("begin");
        let measured = tx.count(Query::<Measurement>::new()).await.expect("count");
        tx.commit().await.expect("commit");

        let go = database.path(&format!("go-{backend:?}-{}", std::process::id()));
        let ready = std::path::PathBuf::from(format!("{}.ready", go.display()));
        let other = {
            let arguments = json!([database.url, ROUNDS, go.display().to_string()]);
            std::thread::spawn(move || python("concurrent", arguments))
        };
        let deadline = Instant::now() + Duration::from_secs(60);
        while !ready.exists() {
            assert!(Instant::now() < deadline, "Python did not start");
            tokio::time::sleep(Duration::from_millis(10)).await;
        }
        std::fs::write(&go, b"").expect("start signal");

        let mut counters = Counters::default();
        for round in 0..ROUNDS {
            let direction = if round % 2 == 0 { 1 } else { -1 };
            run(&db, Work::Step(1, direction), &mut counters).await;
            run(&db, Work::Step(2, 1), &mut counters).await;
            run(&db, Work::Save, &mut counters).await;
            run(&db, Work::Lead, &mut counters).await;
            run(&db, Work::Measure, &mut counters).await;
        }
        let theirs = other.join().expect("Python side");
        assert_eq!(theirs["failures"], json!([]), "{backend:?}");
        let _ = std::fs::remove_file(&go);
        let _ = std::fs::remove_file(&ready);

        let mut tx = db.begin().await.expect("begin");
        let setpoints = tx
            .select(
                Query::<ZoneSetpoint>::new()
                    .eq("zone_id", 1_i64)
                    .one_of("setpoint_mode_id", [1_i64, 2])
                    .ascending("setpoint_mode_id"),
            )
            .await
            .expect("setpoints");
        // Up and down cancel; 2 x 50 half degrees up from -20.
        assert_eq!(setpoints[0].temperature_c, Decimal::new(10, 0));
        assert_eq!(setpoints[1].temperature_c, Decimal::new(30, 0));
        let layout = tx
            .first(Query::<DashboardLayout>::new().eq("user_id", 1_i64))
            .await
            .expect("read")
            .expect("layout");
        assert_eq!(layout.version, 10 + 2 * ROUNDS, "no lost save");
        let after = tx.count(Query::<Measurement>::new()).await.expect("count");
        assert_eq!(after, measured + ROUNDS);
        tx.commit().await.expect("commit");
        use std::io::Write;
        let _ = writeln!(
            std::io::stderr(),
            "concurrent {backend:?}: Rust retries {} conflicts {}, Python retries {} conflicts {} led {}",
            counters.retries,
            counters.conflicts,
            theirs["retries"],
            theirs["conflicts"],
            theirs["led"],
        );
        db.close().await;
    }
}
