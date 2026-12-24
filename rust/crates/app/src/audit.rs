//! `thermoctl/audit.py`: an entry in the transaction of the change.

use thermoctl_db::models::{ActorSource, AuditEvent};
use thermoctl_db::{Query, Tx, utcnow};

use crate::error::{AppError, Result};

pub struct Entry<'a> {
    pub source: &'a str,
    pub action: &'a str,
    pub object_type: &'a str,
    pub object_id: Option<String>,
    pub summary: String,
    pub detail: Option<String>,
}

pub async fn record(tx: &mut Tx<'_>, entry: Entry<'_>) -> Result<()> {
    let source = tx
        .first(Query::<ActorSource>::new().eq("code", entry.source))
        .await?
        .ok_or_else(|| AppError::data(format!("Unbekannte Audit-Quelle {:?}", entry.source)))?;
    let mut event = AuditEvent::new(
        source.id,
        entry.action.to_owned(),
        entry.object_type.to_owned(),
        entry.summary,
    );
    event.occurred_at = utcnow();
    event.object_id = entry.object_id;
    event.detail = entry.detail;
    tx.insert(&event).await?;
    Ok(())
}
