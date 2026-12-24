//! The daily clean-up (`services/retention.py`, `oauth.purge_expired`), in blocks so that no
//! statement grows without bound. The caller runs it inside the cycle's transaction.

use jiff::{SignedDuration, Timestamp};
use serde_json::json;
use thermoctl_db::models::{
    ActuatorDecision, ChangeLog, DeviceCommand, Measurement, OauthAuthorizationCode,
    OauthAuthorizationRequest, OauthClient, OauthRefreshToken, SensorFailureSourceComparison,
    Setting, ShadowDecision,
};
use thermoctl_db::{Query, Table, Tx, rules};

use crate::convert::civil;
use crate::error::{AppError, Result};
use crate::log::{self, Level};

const BLOCK: u32 = 5000;
const CHANGE_LOG_DAYS: i64 = 365;
/// How long expired OAuth rows and clients that never got a token stay.
const OAUTH_KEEP_DAYS: i64 = 1;

const LOGGER: &str = "thermoctl.services.retention";

fn days_before(now: Timestamp, days: i64) -> Result<jiff::civil::DateTime> {
    days.checked_mul(86_400)
        .and_then(|seconds| now.checked_sub(SignedDuration::from_secs(seconds)).ok())
        .map(civil)
        .ok_or_else(|| AppError::data("retention period out of range"))
}

fn report(message: &str, count: u64) {
    log::write(Level::Info, LOGGER, message, &[("anzahl", json!(count))]);
}

async fn delete_blocks<T: Table>(
    tx: &mut Tx<'_>,
    expired: impl Fn() -> Query<T>,
    id: fn(&T) -> i64,
    message: &str,
) -> Result<()> {
    let mut count = 0;
    loop {
        let rows = tx.select(expired().limit(BLOCK)).await?;
        if rows.is_empty() {
            break;
        }
        count += tx
            .delete_where(Query::<T>::new().one_of("id", rows.iter().map(id)))
            .await?;
    }
    report(message, count);
    Ok(())
}

async fn trim_command_log(tx: &mut Tx<'_>, max_mb: i64) -> Result<()> {
    let limit = max_mb.saturating_mul(1024 * 1024);
    let mut excess = rules::command_log_bytes(tx).await?.saturating_sub(limit);
    let mut count = 0;
    while excess > 0 {
        let rows = rules::oldest_command_sizes(tx, BLOCK).await?;
        if rows.is_empty() {
            break;
        }
        let mut ids = Vec::new();
        for (id, size) in rows {
            ids.push(id);
            excess = excess.saturating_sub(size);
            if excess <= 0 {
                break;
            }
        }
        count += tx
            .delete_where(Query::<DeviceCommand>::new().one_of("id", ids))
            .await?;
    }
    report("Schaltprotokoll auf Größengrenze gekürzt", count);
    Ok(())
}

async fn unused_clients(tx: &mut Tx<'_>) -> Result<u64> {
    let created_before = days_before(Timestamp::now(), OAUTH_KEEP_DAYS)?;
    let candidates = tx
        .select(
            Query::<OauthClient>::new()
                .is_null("last_used_at")
                .lt("created_at", created_before),
        )
        .await?;
    let mut unused = Vec::new();
    for client in candidates {
        let referenced = tx
            .count(Query::<OauthAuthorizationRequest>::new().eq("client_id", client.id))
            .await?
            + tx.count(Query::<OauthAuthorizationCode>::new().eq("client_id", client.id))
                .await?
            + tx.count(Query::<OauthRefreshToken>::new().eq("client_id", client.id))
                .await?;
        if referenced == 0 {
            unused.push(client.id);
        }
    }
    if unused.is_empty() {
        return Ok(0);
    }
    Ok(tx
        .delete_where(Query::<OauthClient>::new().one_of("id", unused))
        .await?)
}

async fn purge_oauth(tx: &mut Tx<'_>) -> Result<()> {
    let cutoff = days_before(Timestamp::now(), OAUTH_KEEP_DAYS)?;
    let mut removed = tx
        .delete_where(Query::<OauthAuthorizationRequest>::new().lt("expires_at", cutoff))
        .await?;
    removed += tx
        .delete_where(Query::<OauthAuthorizationCode>::new().lt("expires_at", cutoff))
        .await?;
    removed += tx
        .delete_where(
            Query::<OauthRefreshToken>::new()
                .lt("expires_at", cutoff)
                .is_null("replaced_by_id"),
        )
        .await?;
    removed += unused_clients(tx).await?;
    if removed > 0 {
        log::write(
            Level::Info,
            "thermoctl.domain.oauth",
            "oauth.purge",
            &[
                ("event", json!("oauth.purge")),
                ("outcome", json!("ok")),
                ("removed", json!(removed)),
            ],
        );
    }
    report("Abgelaufene OAuth-Zeilen gelöscht", removed);
    Ok(())
}

pub async fn run(tx: &mut Tx<'_>, now: Timestamp) -> Result<()> {
    let setting = tx
        .get::<Setting>(1)
        .await?
        .ok_or_else(|| AppError::data("the setting row is missing — setup not finished"))?;

    if setting.measurement_retention_days != 0 {
        let limit = days_before(now, setting.measurement_retention_days)?;
        delete_blocks::<Measurement>(
            tx,
            || Query::new().lt("measured_at", limit).ascending("id"),
            |row| row.id,
            "Alte Messwerte gelöscht",
        )
        .await?;
    }
    let history = days_before(now, setting.shadow_decision_retention_days)?;
    delete_blocks::<ShadowDecision>(
        tx,
        || {
            Query::new()
                .lt("decided_at", history)
                .ascending("decided_at")
                .ascending("id")
        },
        |row| row.id,
        "Alte Schattenentscheidungen gelöscht",
    )
    .await?;
    let commands = days_before(now, setting.command_log_retention_days)?;
    delete_blocks::<DeviceCommand>(
        tx,
        || {
            Query::new()
                .lt("sent_at", commands)
                .ascending("sent_at")
                .ascending("id")
        },
        |row| row.id,
        "Altes Schaltprotokoll gelöscht",
    )
    .await?;
    trim_command_log(tx, setting.command_log_max_mb).await?;
    delete_blocks::<SensorFailureSourceComparison>(
        tx,
        || {
            Query::new()
                .lt("measured_at", history)
                .ascending("measured_at")
                .ascending("id")
        },
        |row| row.id,
        "Alte Quellenvergleiche (Notbetrieb) gelöscht",
    )
    .await?;
    delete_blocks::<ActuatorDecision>(
        tx,
        || {
            Query::new()
                .lt("decided_at", history)
                .ascending("decided_at")
                .ascending("id")
        },
        |row| row.id,
        "Alte Notbetriebs-Entscheidungen gelöscht",
    )
    .await?;
    purge_oauth(tx).await?;
    let changes = days_before(now, CHANGE_LOG_DAYS)?;
    delete_blocks::<ChangeLog>(
        tx,
        || {
            Query::new()
                .lt("occurred_at", changes)
                .ascending("occurred_at")
                .ascending("id")
        },
        |row| row.id,
        "Alte Einträge des Änderungsprotokolls gelöscht",
    )
    .await
}
