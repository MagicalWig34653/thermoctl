//! How a request ends its transaction.

use thermoctl_db::{Db, Tx};

use crate::error::{Error, Result, is_collision};

/// Runs `operation` in a transaction that is committed unless it failed for a technical reason.
///
/// Two uses of one code at the same time collide in the database. The loser tries again and then
/// sees the code used, which is what has to have consequences.
pub async fn run<T>(db: &Db, operation: impl AsyncFn(&mut Tx<'_>) -> Result<T>) -> Result<T> {
    const ATTEMPTS: usize = 5;
    for attempt in 0..ATTEMPTS {
        // Most strangers are refused after reading. Only what met a writer queues up as one.
        let mut tx = if attempt == 0 {
            db.begin().await?
        } else {
            db.begin_for_writing().await?
        };
        let result = operation(&mut tx).await;
        let ended = match &result {
            Ok(_) | Err(Error::OAuth { .. }) => tx.commit().await,
            Err(_) => tx.rollback().await,
        };
        match (result, ended) {
            (Err(Error::Db(error)), _) | (_, Err(error))
                if is_collision(&error, db.is_sqlite()) => {}
            // A refusal whose consequences are not stored is none.
            (Ok(_) | Err(Error::OAuth { .. }), Err(error)) => return Err(error.into()),
            (result, _) => return result,
        }
    }
    Err(Error::ConcurrentChange)
}

/// Commits after a success, otherwise undoes everything.
pub(crate) async fn end<T>(tx: Tx<'_>, result: Result<T>, sqlite: bool) -> Result<T> {
    let result = match result {
        Ok(value) => tx.commit().await.map(|()| value).map_err(Error::Db),
        Err(error) => {
            // The refusal is the answer; a transaction that cannot roll back is gone anyway.
            let _ = tx.rollback().await;
            Err(error)
        }
    };
    result.map_err(|error| match error {
        Error::Db(error) if is_collision(&error, sqlite) => Error::ConcurrentChange,
        other => other,
    })
}
