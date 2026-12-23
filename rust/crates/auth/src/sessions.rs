//! Sign-in sessions of the web interface.
//!
//! As in Python a session ends when its lifetime is over, however it was used. There is no idle
//! timeout and the secret is not rotated.

use jiff::SignedDuration;
use thermoctl_db::models::{Session, Setting, User};
use thermoctl_db::{DateTime, Db, Query, Tx, utcnow};

use crate::authz::principal_for_user;
use crate::error::{Error, Result, is_collision};
use crate::principal::Principal;
use crate::secret::{SessionSecret, hash_secret, new_secret};

/// The database default of `setting.session_lifetime_seconds`, for before the setup.
pub const DEFAULT_SESSION_LIFETIME_S: i64 = 60 * 60 * 24 * 14;

/// `last_seen_at` and `last_used_at` are written this often at most: a write per request makes
/// parallel requests contend for the row.
pub const TOUCH_RESOLUTION: SignedDuration = SignedDuration::from_secs(60);

const SETTING_ROW: i64 = 1;

pub(crate) fn after(from: DateTime, seconds: i64) -> Result<DateTime> {
    from.checked_add(SignedDuration::from_secs(seconds))
        .map_err(|_| Error::Internal("expiry out of range"))
}

pub(crate) fn is_due(last: DateTime, now: DateTime) -> bool {
    now.duration_since(last) >= TOUCH_RESOLUTION
}

pub async fn session_lifetime_s(tx: &mut Tx<'_>) -> Result<i64> {
    let setting = tx.get::<Setting>(SETTING_ROW).await?;
    Ok(setting.map_or(DEFAULT_SESSION_LIFETIME_S, |row| {
        row.session_lifetime_seconds
    }))
}

/// Where a request came from, for the session list.
#[derive(Debug, Clone, Default)]
pub struct Device {
    pub user_agent: Option<String>,
    pub ip: Option<String>,
}

/// The secret is for the cookie; only its hash is stored.
pub async fn create_session(
    tx: &mut Tx<'_>,
    user_id: i64,
    lifetime_s: i64,
    device: &Device,
) -> Result<(i64, SessionSecret)> {
    let secret = new_secret()?;
    let expires_at = after(utcnow(), lifetime_s)?;
    let mut session = Session::new(user_id, hash_secret(&secret), expires_at);
    session.user_agent = device.user_agent.clone();
    session.ip_address = device.ip.clone();
    let id = tx.insert(&session).await?;
    Ok((id, SessionSecret::new(secret)))
}

/// The live session of a cookie. `None` for unknown, revoked and expired alike.
pub async fn resolve_session(
    tx: &mut Tx<'_>,
    cookie: &SessionSecret,
    touch: bool,
) -> Result<Option<Session>> {
    let query = Query::<Session>::new().eq("token_hash", hash_secret(cookie.expose()));
    let Some(session) = tx.first(query).await? else {
        return Ok(None);
    };
    let now = utcnow();
    if session.revoked_at.is_some() || session.expires_at <= now {
        return Ok(None);
    }
    if touch && is_due(session.last_seen_at, now) {
        let mut seen = session.clone();
        seen.last_seen_at = now;
        tx.update(&session, &seen).await?;
        return Ok(Some(seen));
    }
    Ok(Some(session))
}

/// Ends every live session of a user, except `keep_id`, and tells how many that were.
///
/// A locking read: it also sees a session whose sign-in was committed after this transaction
/// began, which would otherwise survive a change of the password.
pub async fn revoke_all_sessions(
    tx: &mut Tx<'_>,
    user_id: i64,
    keep_id: Option<i64>,
) -> Result<usize> {
    let now = utcnow();
    let query = Query::<Session>::new()
        .eq("user_id", user_id)
        .is_null("revoked_at")
        .gt("expires_at", now)
        .for_update();
    let mut ended = 0;
    for session in tx.select(query).await? {
        if keep_id == Some(session.id) {
            continue;
        }
        let mut revoked = session.clone();
        revoked.revoked_at = Some(now);
        tx.update(&session, &revoked).await?;
        ended += 1;
    }
    Ok(ended)
}

const ATTEMPTS: usize = 3;

/// A signed-in request with its transaction. Everything the request does belongs in `tx`; end
/// it with [`SignedIn::finish`].
pub struct SignedIn {
    pub tx: Tx<'static>,
    pub session_id: i64,
    pub user: User,
    pub principal: Principal,
    sqlite: bool,
}

/// `current_principal`: the same [`Error::NotSignedIn`] for a missing, unknown, expired or
/// revoked session and for a missing or inactive user.
///
/// If the time stamp of the session meets another writer, it is tried again and in the end left
/// out: nothing depends on it.
pub async fn signed_in(db: &Db, cookie: Option<&SessionSecret>) -> Result<SignedIn> {
    let cookie = cookie.ok_or(Error::NotSignedIn)?;
    for attempt in 0..=ATTEMPTS {
        let mut tx = db.begin().await?;
        let session = match resolve_session(&mut tx, cookie, attempt < ATTEMPTS).await {
            Err(Error::Db(error)) if attempt < ATTEMPTS && is_collision(&error, db.is_sqlite()) => {
                tx.rollback().await?;
                continue;
            }
            other => other?.ok_or(Error::NotSignedIn)?,
        };
        let user = tx
            .get::<User>(session.user_id)
            .await?
            .filter(|user| user.is_active)
            .ok_or(Error::NotSignedIn)?;
        let principal = principal_for_user(&mut tx, &user).await?;
        return Ok(SignedIn {
            tx,
            session_id: session.id,
            user,
            principal,
            sqlite: db.is_sqlite(),
        });
    }
    Err(Error::ConcurrentChange)
}

impl SignedIn {
    /// Commits if the request succeeded, otherwise undoes everything. A collision with somebody
    /// else's change becomes [`Error::ConcurrentChange`].
    pub async fn finish<T>(self, result: Result<T>) -> Result<T> {
        end(self.tx, result, self.sqlite).await
    }
}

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

/// Signing out. An already ended or unknown session is done as well; [`Error::ConcurrentChange`]
/// means that the session may still be alive.
pub async fn sign_out(db: &Db, cookie: Option<&SessionSecret>) -> Result<()> {
    let Some(cookie) = cookie else {
        return Ok(());
    };
    for _ in 0..ATTEMPTS {
        let mut tx = db.begin().await?;
        let result = revoke(&mut tx, cookie).await;
        match end(tx, result, db.is_sqlite()).await {
            Err(Error::ConcurrentChange) => {}
            other => return other,
        }
    }
    Err(Error::ConcurrentChange)
}

async fn revoke(tx: &mut Tx<'_>, cookie: &SessionSecret) -> Result<()> {
    if let Some(session) = resolve_session(tx, cookie, false).await? {
        let mut revoked = session.clone();
        revoked.revoked_at = Some(utcnow());
        tx.update(&session, &revoked).await?;
    }
    Ok(())
}
