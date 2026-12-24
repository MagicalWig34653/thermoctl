//! What MariaDB decides between two transactions: deadlocks, row locks, the cluster claim.
//! SQLite has one writer at a time and no row locks.

mod common;

use std::time::Duration;

use common::{Backend, TestDatabase, backends, python, python_interpreter};
use serde_json::json;
use thermoctl_db::models::{
    ActorSource, ClusterClaim, DashboardLayout, Measurement, PiManualRequest, Setting, Zone,
    ZoneSetpoint,
};
use thermoctl_db::rules;
use thermoctl_db::{Db, Decimal, Error, Query, Result, Tx, utcnow};

/// A migrated MariaDB with generated rows, or nothing without a server.
async fn mariadb() -> Option<(TestDatabase, Db)> {
    python_interpreter()?;
    if !backends().contains(&Backend::MariaDb) {
        return None;
    }
    let database = TestDatabase::migrated(Backend::MariaDb);
    let spec = python("generate", json!([504]));
    python("insert", json!([database.url, spec]));
    let db = Db::open(&database.url).await.expect("open");
    Some((database, db))
}

async fn begin(db: &Db) -> Tx<'static> {
    db.begin().await.expect("begin")
}

fn setpoint(mode: i64) -> Query<ZoneSetpoint> {
    Query::new()
        .eq("zone_id", 1_i64)
        .eq("setpoint_mode_id", mode)
}

fn measurement() -> Measurement {
    let now = utcnow();
    let mut row = Measurement::new(1, 1, now, now);
    row.value_numeric = Some(Decimal::new(215, -1));
    row
}

const SHARED: i64 = 1;

async fn rename(tx: &mut Tx<'static>, label: &str) -> Result<u64> {
    let row = Query::<ActorSource>::new().eq("id", SHARED);
    tx.update_where(row, &[("label", label.into())]).await
}

async fn label(db: &Db) -> String {
    let mut tx = begin(db).await;
    let row: ActorSource = tx.get(SHARED).await.expect("read").expect("row");
    tx.commit().await.expect("commit");
    row.label
}

async fn measurements(db: &Db) -> i64 {
    let mut tx = begin(db).await;
    let count = tx.count(Query::<Measurement>::new()).await.expect("count");
    tx.commit().await.expect("commit");
    count
}

#[derive(Debug, Clone, Copy)]
enum Victim {
    /// The insert inside the savepoint of `write_setpoint`.
    WriteSetpoint,
    /// The insert inside the savepoint of the first save of a dashboard.
    FirstSave,
    /// A plain statement of the transaction.
    Insert,
}

/// `heavy` holds the gap the victim inserts into and then wants the row the victim holds.
/// The server ends the lighter of the two. Returns the victim's transaction and its error.
async fn deadlock(db: &Db, kind: Victim) -> (Tx<'static>, Result<()>) {
    let mut tx = begin(db).await;
    tx.delete_where(Query::<ZoneSetpoint>::new().eq("zone_id", 1_i64))
        .await
        .expect("delete");
    tx.delete_where(Query::<DashboardLayout>::new())
        .await
        .expect("delete");
    tx.commit().await.expect("commit");

    let mut heavy = begin(db).await;
    for _ in 0..50 {
        heavy.insert(&measurement()).await.expect("weight");
    }
    match kind {
        Victim::FirstSave => {
            let row = Query::<DashboardLayout>::new().eq("user_id", 1_i64);
            heavy.delete_where(row).await.expect("gap");
        }
        _ => {
            heavy.delete_where(setpoint(3)).await.expect("gap");
        }
    }
    let mut victim = begin(db).await;
    assert_eq!(rename(&mut victim, "victim").await, Ok(1));
    let value = Decimal::new(215, -1);
    let (result, won) = tokio::join!(
        async {
            match kind {
                Victim::WriteSetpoint => rules::write_setpoint(&mut victim, 1, 3, value).await,
                Victim::FirstSave => rules::advance_dashboard_version(&mut victim, 1, 0).await,
                Victim::Insert => victim
                    .insert(&ZoneSetpoint::new(1, 3, value))
                    .await
                    .map(drop),
            }
        },
        async {
            tokio::time::sleep(Duration::from_millis(300)).await;
            rename(&mut heavy, "heavy").await
        },
    );
    assert_eq!(won, Ok(1), "{kind:?}");
    heavy.commit().await.expect("the other one goes on");
    (victim, result)
}

/// The pool is whole afterwards: what is committed is there for every other connection.
async fn still_works(db: &Db) {
    for round in 0..4 {
        let before = measurements(db).await;
        let mut tx = begin(db).await;
        tx.insert(&measurement()).await.expect("insert");
        tx.commit().await.expect("commit");
        assert_eq!(measurements(db).await, before + 1, "round {round}");
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_deadlock_is_a_conflict_and_ends_the_transaction() {
    let Some((_database, db)) = mariadb().await else {
        return;
    };
    for kind in [Victim::WriteSetpoint, Victim::FirstSave, Victim::Insert] {
        let before = measurements(&db).await;
        let (mut victim, result) = deadlock(&db, kind).await;
        assert_eq!(result, Err(Error::Conflict), "{kind:?}");

        let written = rename(&mut victim, "after the rollback").await;
        assert_eq!(written, Err(Error::Conflict), "{kind:?}: write");
        let inserted = victim.insert(&measurement()).await;
        assert_eq!(inserted, Err(Error::Conflict), "{kind:?}: insert");
        let read = victim.count(Query::<Measurement>::new()).await;
        assert_eq!(read, Err(Error::Conflict), "{kind:?}: read");
        assert!(
            matches!(victim.savepoint().await, Err(Error::Conflict)),
            "{kind:?}: savepoint"
        );
        assert_eq!(victim.commit().await, Err(Error::Conflict), "{kind:?}");

        assert_eq!(label(&db).await, "heavy", "{kind:?}");
        assert_eq!(measurements(&db).await, before + 50, "{kind:?}");
        still_works(&db).await;
    }
    db.close().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn after_a_deadlock_rollback_and_drop_are_clean() {
    let Some((_database, db)) = mariadb().await else {
        return;
    };
    for kind in [Victim::WriteSetpoint, Victim::FirstSave] {
        let (victim, _) = deadlock(&db, kind).await;
        assert_eq!(victim.rollback().await, Ok(()), "{kind:?}");
        still_works(&db).await;
        let (victim, _) = deadlock(&db, kind).await;
        drop(victim);
        still_works(&db).await;
    }
    // Inside a savepoint of the caller, which is then rolled back or dropped.
    for explicit in [true, false] {
        let mut outer = begin(&db).await;
        let mut heavy = begin(&db).await;
        for _ in 0..50 {
            heavy.insert(&measurement()).await.expect("weight");
        }
        let zone = |id: i64| Query::<Zone>::new().eq("id", id).for_update();
        let mut savepoint = outer.savepoint().await.expect("savepoint");
        savepoint.select(zone(1)).await.expect("lock");
        heavy.select(zone(2)).await.expect("lock");
        let (lost, won) = tokio::join!(savepoint.select(zone(2)), async {
            tokio::time::sleep(Duration::from_millis(300)).await;
            heavy.select(zone(1)).await
        });
        assert_eq!(lost.map(|rows| rows.len()), Err(Error::Conflict));
        won.expect("goes on");
        heavy.commit().await.expect("commit");
        if explicit {
            assert_eq!(savepoint.rollback().await, Ok(()));
        } else {
            drop(savepoint);
        }
        let after = outer.count(Query::<Zone>::new()).await;
        assert_eq!(after, Err(Error::Conflict), "the outer one is gone too");
        assert_eq!(outer.rollback().await, Ok(()));
        still_works(&db).await;
    }
    db.close().await;
}

/// `second` has to wait until `first` ends.
async fn waits(db: &Db, settings: bool) {
    let lock = async |tx: &mut Tx<'static>| -> Result<()> {
        if settings {
            rules::lock_setting(tx).await
        } else {
            let zone = Query::<Zone>::new().eq("id", 1_i64).for_update();
            tx.select(zone).await.map(drop)
        }
    };
    let mut first = begin(db).await;
    lock(&mut first).await.expect("lock");
    let mut second = begin(db).await;
    {
        let waiting = lock(&mut second);
        tokio::pin!(waiting);
        let early = tokio::time::timeout(Duration::from_millis(700), &mut waiting).await;
        assert!(early.is_err(), "settings: {settings}: not locked");
        first.commit().await.expect("commit");
        waiting.await.expect("free again");
    }
    second.commit().await.expect("commit");
}

#[tokio::test(flavor = "multi_thread")]
async fn row_locks_are_taken() {
    let Some((_database, db)) = mariadb().await else {
        return;
    };
    let mut tx = begin(&db).await;
    let settings = tx.count(Query::<Setting>::new()).await.expect("count");
    assert_eq!(settings, 1, "the row to lock");
    tx.commit().await.expect("commit");
    waits(&db, true).await;
    waits(&db, false).await;
    db.close().await;
}

/// A request filed while the control loop works stays for its next round.
#[tokio::test(flavor = "multi_thread")]
async fn only_the_requests_seen_are_taken() {
    let Some((_database, db)) = mariadb().await else {
        return;
    };
    let request =
        |reason: &str| PiManualRequest::new(1, reason.to_owned(), Decimal::ZERO, utcnow());
    let mut tx = begin(&db).await;
    tx.delete_where(Query::<PiManualRequest>::new())
        .await
        .expect("delete");
    tx.insert(&request("seen")).await.expect("insert");
    tx.commit().await.expect("commit");

    let mut control = begin(&db).await;
    // The first read fixes what this transaction sees.
    let seen = control.count(Query::<PiManualRequest>::new()).await;
    assert_eq!(seen, Ok(1));
    let mut web = begin(&db).await;
    web.insert(&request("meanwhile")).await.expect("insert");
    web.commit().await.expect("commit");
    let taken = rules::take_manual_request(&mut control, 1)
        .await
        .expect("take")
        .expect("one");
    assert_eq!(taken.reason, "seen");
    control.commit().await.expect("commit");

    let mut tx = begin(&db).await;
    let left = tx
        .select(Query::<PiManualRequest>::new())
        .await
        .expect("read");
    tx.commit().await.expect("commit");
    let left: Vec<&str> = left.iter().map(|row| row.reason.as_str()).collect();
    assert_eq!(left, ["meanwhile"]);
    db.close().await;
}

/// The claim runs out at `expires_at`: in that second another may take it, and its holder may
/// switch no more.
#[tokio::test(flavor = "multi_thread")]
async fn the_claim_ends_in_the_second_it_runs_out() {
    let Some((_database, db)) = mariadb().await else {
        return;
    };
    let mut tx = begin(&db).await;
    tx.delete_where(Query::<ClusterClaim>::new())
        .await
        .expect("delete");
    let long_ago = "1970-01-01T00:00:00".parse().expect("instant");
    tx.insert(&ClusterClaim::new(long_ago)).await.expect("seed");
    tx.commit().await.expect("commit");

    // Each round is a few milliseconds, so most of them stay within one second of the server.
    for round in 0..8 {
        let mut tx = begin(&db).await;
        let claimed = rules::try_become_leader(&mut tx, "first", 0).await;
        assert_eq!(claimed, Ok(true), "round {round}");
        assert_eq!(
            rules::is_leader(&mut tx, "first").await,
            Ok(false),
            "round {round}: run out"
        );
        let taken = rules::try_become_leader(&mut tx, "second", 0).await;
        assert_eq!(taken, Ok(true), "round {round}: takeover");
        rules::release_leadership(&mut tx, "second")
            .await
            .expect("release");
        tx.commit().await.expect("commit");
    }
    db.close().await;
}
