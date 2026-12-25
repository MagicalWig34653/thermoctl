//! Writes whose outcome the database decides, so that two processes (the standby instance, a web
//! request beside the control loop) cannot both win.

use jiff::{SignedDuration, civil::DateTime};

use crate::conn::Tx;
use crate::error::{Error, Result};
use crate::models::{
    ClusterClaim, DashboardLayout, MapLayout, MapLayoutDefault, PiManualRequest, Setting,
    ZoneSetpoint,
};
use crate::table::{Cond, Query, Table};
use crate::value::{Sql, Value, utcnow};
use thermoctl_types::Decimal;

const CLAIM_ROW: i64 = 1;

/// `modes.FROST_FALLBACK_C`: what is shown for a stored frost setpoint of 0 °C.
const FROST_FALLBACK_C: Decimal = Decimal::from_parts(160, 0, 0, false, 1);

/// The database's clock: two hosts never agree closely enough to decide who may switch.
async fn database_now(tx: &mut Tx<'_>) -> Result<DateTime> {
    let sql = if tx.is_sqlite() {
        "SELECT CURRENT_TIMESTAMP"
    } else {
        "SELECT CAST(now() AS CHAR)"
    };
    let kinds = [("now", Sql::DateTime)];
    let rows = tx.fetch("now", sql.to_owned(), &[], &kinds).await?;
    match rows.first().and_then(|row| row.first()) {
        Some(Value::DateTime(now)) => Ok(*now),
        _ => Err(Error::Value {
            table: "now",
            column: "now",
        }),
    }
}

/// `cluster.try_become_leader`: claims or renews the lead with one conditional update, sent
/// before anything reads the table. Without a claim row (a schema not made by Alembic)
/// everybody leads.
pub async fn try_become_leader(
    tx: &mut Tx<'_>,
    holder: &str,
    timeout_seconds: i64,
) -> Result<bool> {
    let now = database_now(tx).await?;
    let expires = now
        .checked_add(SignedDuration::from_secs(timeout_seconds))
        .map_err(|_| Error::Value {
            table: ClusterClaim::NAME,
            column: "expires_at",
        })?;
    let query = Query::<ClusterClaim>::new()
        .eq("id", CLAIM_ROW)
        .filter(Cond::Any(vec![
            Cond::Compare("holder_id", crate::Op::Eq, holder.into()),
            Cond::Compare("expires_at", crate::Op::Le, now.into()),
        ]));
    let changes = [("holder_id", holder.into()), ("expires_at", expires.into())];
    if tx.update_where(query, &changes).await? == 1 {
        return Ok(true);
    }
    Ok(tx.get::<ClusterClaim>(CLAIM_ROW).await?.is_none())
}

/// `cluster.is_leader`: whether `holder` may switch right now. Ask before every command.
pub async fn is_leader(tx: &mut Tx<'_>, holder: &str) -> Result<bool> {
    if tx.get::<ClusterClaim>(CLAIM_ROW).await?.is_none() {
        return Ok(true);
    }
    // The server's `now` inside the statement, as Python writes it.
    let now = if tx.is_sqlite() {
        "CURRENT_TIMESTAMP"
    } else {
        "now()"
    };
    let sql = format!(
        "SELECT `id` FROM `cluster_claim` WHERE `id` = ? AND `holder_id` = ? \
         AND `expires_at` > {now}"
    );
    let params = [CLAIM_ROW.into(), holder.into()];
    let kinds = [("id", Sql::Integer)];
    let rows = tx.fetch(ClusterClaim::NAME, sql, &params, &kinds).await?;
    Ok(!rows.is_empty())
}

/// `cluster.release`: an orderly shutdown hands over at once.
pub async fn release_leadership(tx: &mut Tx<'_>, holder: &str) -> Result<()> {
    let query = Query::<ClusterClaim>::new()
        .eq("id", CLAIM_ROW)
        .eq("holder_id", holder);
    let unclaimed = jiff::civil::date(1970, 1, 1).at(0, 0, 0, 0);
    let changes = [("holder_id", "".into()), ("expires_at", unclaimed.into())];
    tx.update_where(query, &changes).await?;
    Ok(())
}

/// `setting_row.lock_setting`: holds the settings row until the transaction ends. No effect on
/// SQLite.
pub async fn lock_setting(tx: &mut Tx<'_>) -> Result<()> {
    tx.select(Query::<Setting>::new().eq("id", CLAIM_ROW).for_update())
        .await?;
    Ok(())
}

/// The estimated size of one command log row (`retention._device_command_row_bytes`). `LENGTH`
/// counts characters on SQLite and bytes on MariaDB, as it does for Python.
const COMMAND_ROW_BYTES: &str = "160 + COALESCE(LENGTH(`zone_name`), 0) \
    + COALESCE(LENGTH(`device_name`), 0) + COALESCE(LENGTH(`command`), 0) \
    + COALESCE(LENGTH(`payload`), 0) + COALESCE(LENGTH(`error`), 0) \
    + COALESCE(LENGTH(`reason`), 0) + COALESCE(LENGTH(`reason_code`), 0)";

/// The estimated size of the whole command log.
pub async fn command_log_bytes(tx: &mut Tx<'_>) -> Result<i64> {
    let sql = format!(
        "SELECT CAST(COALESCE(SUM({COMMAND_ROW_BYTES}), 0) AS SIGNED) FROM `device_command`"
    );
    let kinds = [("bytes", Sql::Integer)];
    let rows = tx.fetch("device_command", sql, &[], &kinds).await?;
    match rows.first().and_then(|row| row.first()) {
        Some(Value::Int(bytes)) => Ok(*bytes),
        _ => Err(Error::Value {
            table: "device_command",
            column: "bytes",
        }),
    }
}

/// Id and estimated size of the oldest command log rows.
pub async fn oldest_command_sizes(tx: &mut Tx<'_>, limit: u32) -> Result<Vec<(i64, i64)>> {
    let sql = format!(
        "SELECT `id`, CAST({COMMAND_ROW_BYTES} AS SIGNED) FROM `device_command` \
         ORDER BY `sent_at`, `id` LIMIT {limit}"
    );
    let kinds = [("id", Sql::Integer), ("bytes", Sql::Integer)];
    let rows = tx.fetch("device_command", sql, &[], &kinds).await?;
    rows.iter()
        .map(|row| match row.as_slice() {
            [Value::Int(id), Value::Int(bytes)] => Ok((*id, *bytes)),
            _ => Err(Error::Value {
                table: "device_command",
                column: "bytes",
            }),
        })
        .collect()
}

/// Sets a "used up" column that is still empty (`consumed_at`, `reverted_at`): exactly one
/// caller gets `true`. `extra` are further conditions, for example "not replaced".
pub async fn claim<T: Table>(
    tx: &mut Tx<'_>,
    id: i64,
    column: &'static str,
    at: DateTime,
    extra: Vec<Cond>,
) -> Result<bool> {
    let mut query = Query::<T>::new().eq("id", id).is_null(column);
    for condition in extra {
        query = query.filter(condition);
    }
    Ok(tx.update_where(query, &[(column, at.into())]).await? == 1)
}

/// Saving the dashboard: counts the version up if it is still the one the caller read,
/// otherwise [`Error::Conflict`]. Version 0 means there is no row yet.
pub async fn advance_dashboard_version(tx: &mut Tx<'_>, user_id: i64, version: i64) -> Result<()> {
    let head = tx
        .first(Query::<DashboardLayout>::new().eq("user_id", user_id))
        .await?;
    if head.is_none() {
        if version != 0 {
            return Err(Error::Conflict);
        }
        return insert_head(tx, &DashboardLayout::new(user_id, 1, true)).await;
    }
    let query = Query::<DashboardLayout>::new()
        .eq("user_id", user_id)
        .eq("version", version);
    let changes = [
        ("version", version.saturating_add(1).into()),
        ("customized", true.into()),
        ("updated_at", utcnow().into()),
    ];
    match tx.update_where(query, &changes).await? {
        1 => Ok(()),
        _ => Err(Error::Conflict),
    }
}

/// Pan and zoom of a device map.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct View {
    pub x: f64,
    pub y: f64,
    pub k: f64,
}

/// Saving the device map, like [`advance_dashboard_version`]. `None` as user is the shared
/// default.
pub async fn advance_map_version(
    tx: &mut Tx<'_>,
    user_id: Option<i64>,
    version: i64,
    view: Option<View>,
) -> Result<()> {
    let (x, y, k) = (view.map(|v| v.x), view.map(|v| v.y), view.map(|v| v.k));
    let changes = [
        ("version", version.saturating_add(1).into()),
        ("customized", true.into()),
        ("view_x", x.into()),
        ("view_y", y.into()),
        ("view_k", k.into()),
        ("updated_at", utcnow().into()),
    ];
    let matched = match user_id {
        Some(user_id) => {
            let row = Query::<MapLayout>::new().eq("user_id", user_id);
            if tx.first(row.clone()).await?.is_none() {
                if version != 0 {
                    return Err(Error::Conflict);
                }
                let mut head = MapLayout::new(user_id, 1, true);
                (head.view_x, head.view_y, head.view_k) = (x, y, k);
                return insert_head(tx, &head).await;
            }
            tx.update_where(row.eq("version", version), &changes)
                .await?
        }
        None => {
            let row = Query::<MapLayoutDefault>::new().eq("id", CLAIM_ROW);
            if tx.first(row.clone()).await?.is_none() {
                if version != 0 {
                    return Err(Error::Conflict);
                }
                let mut head = MapLayoutDefault::new(1, true);
                (head.view_x, head.view_y, head.view_k) = (x, y, k);
                return insert_head(tx, &head).await;
            }
            tx.update_where(row.eq("version", version), &changes)
                .await?
        }
    };
    if matched == 1 {
        Ok(())
    } else {
        Err(Error::Conflict)
    }
}

/// The first save: the loser of two hits the primary key.
async fn insert_head<T: Table>(tx: &mut Tx<'_>, head: &T) -> Result<()> {
    let mut savepoint = tx.savepoint().await?;
    match savepoint.insert(head).await {
        Ok(_) => savepoint.commit().await,
        Err(Error::UniqueViolation(_)) => Err(Error::Conflict),
        Err(error) => Err(error),
    }
}

fn setpoint(zone_id: i64, mode_id: i64) -> Query<ZoneSetpoint> {
    Query::<ZoneSetpoint>::new()
        .eq("zone_id", zone_id)
        .eq("setpoint_mode_id", mode_id)
}

/// `modes._write_setpoint`: update, else insert, and if that loses the race update again.
pub async fn write_setpoint(
    tx: &mut Tx<'_>,
    zone_id: i64,
    mode_id: i64,
    temperature: Decimal,
) -> Result<()> {
    let changes = [("temperature_c", temperature.into())];
    if tx
        .update_where(setpoint(zone_id, mode_id), &changes)
        .await?
        > 0
    {
        return Ok(());
    }
    insert_setpoint(tx, zone_id, mode_id, temperature).await
}

/// The second half of [`write_setpoint`], after an update that found no row.
async fn insert_setpoint(
    tx: &mut Tx<'_>,
    zone_id: i64,
    mode_id: i64,
    temperature: Decimal,
) -> Result<()> {
    let changes = [("temperature_c", temperature.into())];
    let mut savepoint = tx.savepoint().await?;
    let row = ZoneSetpoint::new(zone_id, mode_id, temperature);
    match savepoint.insert(&row).await {
        Ok(_) => savepoint.commit().await,
        Err(error) => {
            savepoint.rollback().await?;
            if tx
                .update_where(setpoint(zone_id, mode_id), &changes)
                .await?
                > 0
            {
                Ok(())
            } else {
                Err(error)
            }
        }
    }
}

/// `modes.adjust_setpoint`: adds `step` in the database if the result stays within the limits,
/// so that two clicks are two steps. `false`: out of the limits, there is no row, or the step
/// lands on 0 °C and `refuse_zero` is set (the frost mode, `modes.check_setpoint`).
///
/// `shown` is the value the caller shows. A stored frost setpoint of 0 °C is stepped from it, or
/// from [`FROST_FALLBACK_C`] without one. Other modes ignore it.
#[allow(clippy::too_many_arguments)]
pub async fn step_setpoint(
    tx: &mut Tx<'_>,
    zone_id: i64,
    mode_id: i64,
    step: Decimal,
    minimum: Decimal,
    maximum: Decimal,
    refuse_zero: bool,
    shown: Option<Decimal>,
) -> Result<bool> {
    if refuse_zero {
        let target = shown.unwrap_or(FROST_FALLBACK_C) + step;
        // Conditional on the 0 still being there, so that the second of two steps adds to the first.
        if !target.is_zero() && target >= minimum && target <= maximum {
            let stored_zero = setpoint(zone_id, mode_id).eq("temperature_c", Decimal::ZERO);
            let changes = [("temperature_c", target.into())];
            if tx.update_where(stored_zero, &changes).await? > 0 {
                return Ok(true);
            }
        }
    }
    let mark = tx.mark(&Value::Decimal(step));
    let sql = format!(
        "UPDATE `zone_setpoint` SET `temperature_c` = `temperature_c` + {mark} \
         WHERE `zone_id` = ? AND `setpoint_mode_id` = ? \
         AND `temperature_c` + {mark} >= {mark} AND `temperature_c` + {mark} <= {mark} \
         AND (`temperature_c` + {mark} <> 0 OR ? = 0)"
    );
    let params = [
        step.into(),
        zone_id.into(),
        mode_id.into(),
        step.into(),
        minimum.into(),
        step.into(),
        maximum.into(),
        step.into(),
        i64::from(refuse_zero).into(),
    ];
    Ok(tx.execute(sql, &params).await?.rows > 0)
}

/// `shadow_run._claim_manual_request`: the newest waiting request of a zone counts, exactly the
/// rows seen are deleted, one by one by key so MariaDB locks no other rows.
pub async fn take_manual_request(tx: &mut Tx<'_>, zone_id: i64) -> Result<Option<PiManualRequest>> {
    let query = Query::<PiManualRequest>::new()
        .eq("zone_id", zone_id)
        .ascending("id");
    let waiting = tx.select(query).await?;
    for row in &waiting {
        tx.delete(row).await?;
    }
    Ok(waiting.into_iter().next_back())
}

/// How the database compares a user name: equal for all spellings that find the same `user` row.
/// Reads no row of any table, so it does not tell whether the name exists.
///
/// `None` on SQLite, which compares bytes, and if the collation cannot be read.
pub async fn username_weight(tx: &mut Tx<'_>, username: &str) -> Result<Option<String>> {
    if tx.is_sqlite() {
        return Ok(None);
    }
    let sql = "SELECT CAST(`character_set_name` AS CHAR), CAST(`collation_name` AS CHAR) \
               FROM information_schema.columns WHERE `table_schema` = DATABASE() \
               AND `table_name` = 'user' AND `column_name` = 'username'";
    let kinds = [
        ("character_set_name", Sql::Varchar(64)),
        ("collation_name", Sql::Varchar(64)),
    ];
    let rows = tx
        .fetch("information_schema", sql.to_owned(), &[], &kinds)
        .await?;
    let plain = |name: &str| {
        !name.is_empty() && name.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
    };
    let (charset, collation) = match rows.first().map(Vec::as_slice) {
        Some([Value::Text(charset), Value::Text(collation)])
            if plain(charset) && plain(collation) =>
        {
            (charset, collation)
        }
        _ => return Ok(None),
    };
    // Padded by the database, because in some collations blanks weigh in the middle.
    let sql = format!(
        "SELECT HEX(WEIGHT_STRING(CONVERT(? USING {charset}) COLLATE {collation} AS CHAR(512)))"
    );
    let kinds = [("weight", Sql::Text)];
    let rows = tx.fetch("weight", sql, &[username.into()], &kinds).await?;
    match rows
        .into_iter()
        .next()
        .and_then(|row| row.into_iter().next())
    {
        Some(Value::Text(weight)) => Ok(Some(weight)),
        _ => Ok(None),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::conn::Db;

    async fn memory(table: &str) -> Db {
        let db = Db::unchecked_sqlite(None).await;
        let mut tx = db.begin().await.expect("begin");
        tx.execute(table.to_owned(), &[]).await.expect("table");
        tx.commit().await.expect("commit");
        db
    }

    #[tokio::test]
    async fn the_loser_of_the_first_save_conflicts() {
        let db = memory(
            "CREATE TABLE dashboard_layout (user_id INTEGER PRIMARY KEY, version INTEGER, \
             customized BOOLEAN, updated_at DATETIME)",
        )
        .await;
        let mut tx = db.begin().await.expect("begin");
        let head = DashboardLayout::new(1, 1, true);
        insert_head(&mut tx, &head).await.expect("first");
        assert_eq!(insert_head(&mut tx, &head).await, Err(Error::Conflict));
        tx.commit().await.expect("the transaction still works");
        db.close().await;
    }

    /// Card D97A8012, as `tests/test_frost_zero_setpoint.py`.
    #[tokio::test]
    async fn a_step_from_a_stored_frost_zero_starts_at_the_shown_value() {
        let db = memory(
            "CREATE TABLE zone_setpoint (zone_id INTEGER, setpoint_mode_id INTEGER, \
             temperature_c NUMERIC, PRIMARY KEY (zone_id, setpoint_mode_id))",
        )
        .await;
        let c = |tenths| Decimal::new(tenths, -1);
        let shown_16 = Some(c(160));
        // (frost mode, shown value, steps in tenths, expected result in tenths)
        let cases: [(bool, Option<Decimal>, &[i64], i64); 7] = [
            (true, shown_16, &[5], 165),
            (true, None, &[-5], 155),
            (true, shown_16, &[5, 5], 170),
            (true, shown_16, &[-5, -5], 150),
            (true, shown_16, &[5, -5], 160),
            (true, Some(c(0)), &[5], 5),
            (false, shown_16, &[5], 5),
        ];
        for (mode, (frost, shown, steps, expected)) in (1_i64..).zip(cases) {
            let mut tx = db.begin().await.expect("begin");
            tx.insert(&ZoneSetpoint::new(1, mode, c(0)))
                .await
                .expect("stored zero");
            for step in steps {
                let (step, low, high) = (c(*step), c(-200), c(350));
                let changed = step_setpoint(&mut tx, 1, mode, step, low, high, frost, shown).await;
                assert_eq!(changed, Ok(true));
            }
            let row = tx
                .first(setpoint(1, mode))
                .await
                .expect("read")
                .expect("row");
            assert_eq!(row.temperature_c, c(expected), "case {mode}");
            tx.commit().await.expect("commit");
        }
        db.close().await;
    }

    #[tokio::test]
    async fn a_lost_insert_is_followed_by_the_update() {
        let db = memory(
            "CREATE TABLE zone_setpoint (zone_id INTEGER, setpoint_mode_id INTEGER, \
             temperature_c NUMERIC, PRIMARY KEY (zone_id, setpoint_mode_id))",
        )
        .await;
        let mut tx = db.begin().await.expect("begin");
        // The row another writer made between the first update and the insert.
        tx.insert(&ZoneSetpoint::new(1, 1, Decimal::new(200, -1)))
            .await
            .expect("theirs");
        let ours = Decimal::new(215, -1);
        insert_setpoint(&mut tx, 1, 1, ours).await.expect("saved");
        let row = tx.first(setpoint(1, 1)).await.expect("read").expect("row");
        assert_eq!(row.temperature_c, ours);
        tx.commit().await.expect("commit");
        db.close().await;
    }
}
