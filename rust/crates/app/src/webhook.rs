//! Delivery of a fault notice and the record of it in the settings row (`notification.deliver`).
//! The request runs outside any transaction: an open one would hold the SQLite lock for as long
//! as the far end takes.

use serde_json::json;
use thermoctl_db::models::Setting;
use thermoctl_db::{Db, Tx, utcnow};
use thermoctl_devices::notification::{self, Notice, Webhook};
use thermoctl_devices::secret::Secret;

use crate::config::Config;
use crate::error::Result;
use crate::log::{self, Level};

const LOGGER: &str = "thermoctl.integrations.notification";

/// The stored recipient wins over the environment; an empty column means "deleted".
async fn recipient(tx: &mut Tx<'_>, config: &Config) -> Result<Option<Webhook>> {
    let row = tx.get::<Setting>(1).await?;
    let stored = |value: Option<String>, start: &Option<Secret>| match value {
        None => start.clone(),
        Some(text) => Some(text).filter(|text| !text.is_empty()).map(Secret::new),
    };
    let (url, token) = match row {
        Some(row) => (
            stored(row.notify_webhook, &config.notify_webhook),
            stored(row.notify_webhook_token, &config.notify_webhook_token),
        ),
        None => (
            config.notify_webhook.clone(),
            config.notify_webhook_token.clone(),
        ),
    };
    Ok(url.map(|url| Webhook { url, token }))
}

async fn record(db: &Db, ok: bool, error: Option<String>) -> Result<()> {
    let mut tx = db.begin_for_writing().await?;
    if let Some(before) = tx.get::<Setting>(1).await? {
        let mut after = before.clone();
        after.notify_last_attempt_at = Some(utcnow());
        after.notify_last_ok = Some(ok);
        after.notify_last_error = error;
        tx.update(&before, &after).await?;
    }
    tx.commit().await?;
    Ok(())
}

/// Logs the notice, posts it once if a webhook is set and records the outcome. `false` only if an
/// attempt failed.
pub async fn deliver(db: &Db, config: &Config, notice: &Notice) -> Result<bool> {
    let mut tx = db.begin().await?;
    let webhook = recipient(&mut tx, config).await?;
    tx.rollback().await?;

    log::write(
        Level::Warning,
        LOGGER,
        &format!("{}: {}", notice.title, notice.text),
        &[
            ("schluessel", json!(notice.key)),
            ("schwere", json!(notice.severity)),
        ],
    );
    let Some(webhook) = webhook else {
        return Ok(true);
    };
    let error = match notification::post(&webhook, notice).await {
        Ok(_) => None,
        Err(error) => {
            log::write(
                Level::Error,
                LOGGER,
                "Störungsmeldung konnte nicht an den Webhook gesendet werden",
                &[("schluessel", json!(notice.key))],
            );
            Some(notification::reason(&error))
        }
    };
    let ok = error.is_none();
    record(db, ok, error).await?;
    Ok(ok)
}
