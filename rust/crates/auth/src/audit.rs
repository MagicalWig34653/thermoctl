//! `thermoctl/audit.py`: an entry in the same transaction as the change it describes.

use thermoctl_db::models::{ActorSource, AuditEvent};
use thermoctl_db::{Query, Tx};

use crate::error::{Error, Result};

#[derive(Debug, Clone, Default)]
pub struct Entry<'a> {
    /// `web`, `api`, `mcp`, …: a code of `actor_source`.
    pub source: &'a str,
    pub action: &'a str,
    pub object_type: &'a str,
    pub object_id: Option<String>,
    pub summary: String,
    pub user_id: Option<i64>,
    pub token_id: Option<i64>,
    pub detail: Option<String>,
}

pub async fn record(tx: &mut Tx<'_>, entry: Entry<'_>) -> Result<i64> {
    let source = tx
        .first(Query::<ActorSource>::new().eq("code", entry.source))
        .await?
        .ok_or_else(|| Error::Refused(format!("Unbekannte Audit-Quelle '{}'", entry.source)))?;
    let mut event = AuditEvent::new(
        source.id,
        entry.action.to_owned(),
        entry.object_type.to_owned(),
        entry.summary,
    );
    event.object_id = entry.object_id;
    event.actor_user_id = entry.user_id;
    event.actor_token_id = entry.token_id;
    event.detail = entry.detail;
    Ok(tx.insert(&event).await?)
}
