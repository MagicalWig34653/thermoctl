//! `thermoctl/db/schema_state.py`: whether this code fits the database. Rust never migrates;
//! Alembic owns the schema.

use crate::conn::Db;
use crate::error::{Error, Result};
use crate::value::{Sql, Value};

/// The Alembic head this code is written for. A test compares it with the migrations.
pub const HEAD: &str = "d3a9f1c7b5e2";

const COMMAND: &str = "alembic upgrade head";
const RESTORE_MARKER_TABLE: &str = "datenpunkt_wiederherstellung_offen";

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SchemaState {
    Current,
    /// Tables without an Alembic stamp, so the version cannot be compared. Log a warning.
    Unstamped,
    /// A newer schema whose upgrade recorded that this code may run on it. Log a warning.
    RolledBack {
        database: String,
    },
}

pub(crate) fn missing() -> Error {
    Error::Schema(format!(
        "Die Datenbank hat kein Schema. Vor dem ersten Start einmal '{COMMAND}' \
         ausführen; das Container-Abbild erledigt das selbst."
    ))
}

async fn texts(db: &Db, sql: String, params: &[Value]) -> Result<Vec<String>> {
    let mut tx = db.begin().await?;
    let rows = tx
        .fetch("schema", sql, params, &[("value", Sql::Text)])
        .await?;
    tx.commit().await?;
    Ok(rows
        .into_iter()
        .flatten()
        .filter_map(|value| match value {
            Value::Text(text) => Some(text),
            _ => None,
        })
        .collect())
}

async fn has_table(db: &Db, name: &str) -> Result<bool> {
    let sql = if db.is_sqlite() {
        "SELECT name FROM sqlite_master WHERE type IN ('table', 'view') AND name = ?"
    } else {
        "SELECT CAST(table_name AS CHAR) FROM information_schema.tables \
         WHERE table_schema = DATABASE() AND table_name = ?"
    };
    Ok(!texts(db, sql.to_owned(), &[name.into()]).await?.is_empty())
}

pub(crate) async fn check(db: &Db) -> Result<SchemaState> {
    if has_table(db, RESTORE_MARKER_TABLE).await? {
        return Err(Error::Schema(
            "Eine Datenpunkt-Wiederherstellung ist unvollständig. Sie mit derselben \
             Kennung wiederholen, bevor der Dienst startet."
                .to_owned(),
        ));
    }
    // An absent or unreadable stamp yields no heads.
    let heads = texts(
        db,
        "SELECT version_num FROM alembic_version".to_owned(),
        &[],
    )
    .await
    .unwrap_or_default();
    match heads.as_slice() {
        [] => {
            if has_table(db, "user").await? {
                Ok(SchemaState::Unstamped)
            } else {
                Err(missing())
            }
        }
        [head] if head == HEAD => Ok(SchemaState::Current),
        [head] if rollback_allowed(db, head).await? => Ok(SchemaState::RolledBack {
            database: head.clone(),
        }),
        _ => Err(Error::Schema(format!(
            "Das Datenbankschema steht auf {}, der Code erwartet {HEAD}. \
             Ist die Datenbank älter: '{COMMAND}' ausführen. Ist sie neuer (Rückfall auf \
             eine ältere Version), fehlt eine gültige Rückfallfreigabe: Sie entsteht nur durch \
             ein vollständig abgeschlossenes Upgrade ohne N−1-Ausnahme und verfällt bei Stamp, \
             Downgrade oder einem abgebrochenen Upgrade. Dann die neuere Version wieder starten \
             oder die Datensicherung von vor dem Upgrade zurückspielen.",
            heads.join(", ")
        ))),
    }
}

async fn rollback_allowed(db: &Db, database_head: &str) -> Result<bool> {
    if !has_table(db, "schema_rollback_compatibility").await? {
        return Ok(false);
    }
    let sql = "SELECT previous_revision FROM schema_rollback_compatibility WHERE revision = ?";
    let previous = texts(db, sql.to_owned(), &[database_head.into()]).await?;
    Ok(previous.first().is_some_and(|previous| previous == HEAD))
}
