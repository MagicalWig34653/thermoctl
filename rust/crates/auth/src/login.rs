//! Signing in with a password.

use icu_casemap::CaseMapper;
use icu_normalizer::DecomposingNormalizer;
use icu_properties::CodePointMapData;
use icu_properties::props::{CanonicalCombiningClass, GeneralCategory};
use thermoctl_db::models::User;
use thermoctl_db::{Db, Query, Tx, rules, utcnow};

use crate::audit::{Entry, record};
use crate::error::{Result, is_collision};
use crate::passwords::{hash_password, verify_password};
use crate::secret::{Password, SessionSecret, hash_secret, new_secret};
use crate::sessions::{Device, create_session, session_lifetime_s};
use crate::text::{length, strip};
use crate::throttle::Throttle;

/// The one answer to every failed sign-in (401).
pub const FAILED: &str = "Benutzername oder Passwort falsch.";

/// The width of `user.username` and `audit_event.object_id`.
pub const MAX_USERNAME_LENGTH: usize = 64;
/// Nobody makes Argon2 hash megabytes.
pub const MAX_PASSWORD_LENGTH: usize = 1024;

/// A session that was just opened, for [`crate::cookies::session_cookies`].
#[derive(Debug, Clone)]
pub struct NewSession {
    pub user_id: i64,
    pub secret: SessionSecret,
    pub lifetime_s: i64,
}

/// What sign-ins share. One per process.
pub struct Login {
    pub throttle: Throttle,
    /// Of a random password: checked for unknown names, so that they take as long as known ones.
    nobody: String,
}

impl Login {
    pub async fn new(throttle: Throttle) -> Result<Self> {
        let nobody = hash_password(&Password::new(new_secret()?)).await?;
        Ok(Self { throttle, nobody })
    }

    /// Checks the password, throttled, and opens a session. `None`: answer [`FAILED`]; the
    /// reason is in the audit log at most.
    ///
    /// No transaction is open during the wait and the check. A stream of invented names would
    /// otherwise use up the connections.
    pub async fn attempt(
        &self,
        db: &Db,
        username: &str,
        password: &Password,
        device: &Device,
    ) -> Result<Option<NewSession>> {
        if length(username) > MAX_USERNAME_LENGTH || length(password.expose()) > MAX_PASSWORD_LENGTH
        {
            return Ok(None);
        }
        let mut tx = db.begin().await?;
        let user = tx
            .first(Query::<User>::new().eq("username", username))
            .await?;
        let key = throttle_key(&mut tx, username).await?;
        tx.commit().await?;

        let Ok(attempt) = self.throttle.attempt(&key).await else {
            return Ok(None);
        };
        let hash = user.as_ref().map_or(&self.nobody, |u| &u.password_hash);
        let matches = verify_password(password, hash).await;
        // Combined only now: an inactive account must not answer faster.
        let user = user.filter(|user| matches && user.is_active);
        if user.is_some() {
            attempt.succeeded();
        }
        drop(attempt);

        if let Some(checked) = user
            && let Some(session) = open(db, &checked, device).await?
        {
            return Ok(Some(session));
        }
        let mut tx = db.begin_for_writing().await?;
        let entry = Entry {
            source: "web",
            action: "login_failed",
            object_type: "user",
            object_id: Some(username.to_owned()),
            summary: format!("Anmeldung als '{username}' fehlgeschlagen"),
            ..Entry::default()
        };
        record(&mut tx, entry).await?;
        tx.commit().await?;
        Ok(None)
    }
}

/// Opens the session if the account is still what the password was checked against.
///
/// The check is slow. A password set meanwhile has ended the sessions that existed then; one
/// opened now on the strength of the old password would live on.
async fn open(db: &Db, checked: &User, device: &Device) -> Result<Option<NewSession>> {
    let mut tx = db.begin_for_writing().await?;
    let locked = tx
        .first(Query::<User>::new().eq("id", checked.id).for_update())
        .await;
    let current = match locked {
        Err(error) if is_collision(&error, db.is_sqlite()) => None,
        other => other?,
    };
    let Some(user) =
        current.filter(|user| user.is_active && user.password_hash == checked.password_hash)
    else {
        tx.rollback().await?;
        return Ok(None);
    };
    let session = welcome(&mut tx, &user, device).await?;
    let entry = Entry {
        source: "web",
        action: "login",
        object_type: "user",
        object_id: Some(user.id.to_string()),
        summary: format!("Anmeldung als '{}'", user.username),
        user_id: Some(user.id),
        ..Entry::default()
    };
    record(&mut tx, entry).await?;
    tx.commit().await?;
    Ok(Some(session))
}

pub(crate) async fn welcome(tx: &mut Tx<'_>, user: &User, device: &Device) -> Result<NewSession> {
    let mut seen = user.clone();
    seen.last_login_at = Some(utcnow());
    tx.update(user, &seen).await?;
    let lifetime_s = session_lifetime_s(tx).await?;
    let (_, secret) = create_session(tx, user.id, lifetime_s, device).await?;
    Ok(NewSession {
        user_id: user.id,
        secret,
        lifetime_s,
    })
}

/// The typed name, folded roughly as a database compares: compatibility forms, accents, case,
/// foreign digits and invisible characters make no difference.
pub fn login_key(username: &str) -> String {
    let categories = CodePointMapData::<GeneralCategory>::new();
    let classes = CodePointMapData::<CanonicalCombiningClass>::new();
    let folded: String = DecomposingNormalizer::new_nfkd()
        .normalize(username)
        .chars()
        .filter(|c| {
            classes.get(*c) == CanonicalCombiningClass::NotReordered
                && !matches!(
                    categories.get(*c),
                    GeneralCategory::Control | GeneralCategory::Format
                )
        })
        .map(|c| match categories.get(c) {
            GeneralCategory::DecimalNumber => digit(c),
            _ => c,
        })
        .collect();
    format!("name:{}", CaseMapper::new().fold_string(strip(&folded)))
}

/// Decimal digits stand in runs of ten, zero first.
fn digit(c: char) -> char {
    let categories = CodePointMapData::<GeneralCategory>::new();
    let code = u32::from(c);
    let run = (1..=code)
        .take_while(|back| categories.get32(code - back) == GeneralCategory::DecimalNumber)
        .count();
    char::from(b"0123456789"[run % 10])
}

/// The key of a sign-in: equal for all spellings that find the same account, and never telling
/// whether there is one.
pub async fn throttle_key(tx: &mut Tx<'_>, username: &str) -> Result<String> {
    Ok(match rules::username_weight(tx, username).await? {
        Some(weight) => format!("kollation:{}", hash_secret(&weight)),
        None => login_key(username),
    })
}
