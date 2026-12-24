//! API tokens: those a person issues, the access tokens of OAuth, and kiosk tokens.

use thermoctl_db::models::{ApiToken, ApiTokenPermission, User};
use thermoctl_db::{DateTime, Query, Tx, utcnow};

use crate::authz::{has_permission, permission_ids, principal_for_user};
use crate::error::{Error, Result};
use crate::principal::Grant;
use crate::secret::{Token, hash_secret, new_token, token_secret};
use crate::sessions::is_due;

/// Where a token is good for. A `source` this does not know is good for nothing.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TokenKind {
    Bearer,
    OAuth,
    Kiosk,
}

impl TokenKind {
    pub fn of(token: &ApiToken) -> Option<Self> {
        match token.source.as_str() {
            "bearer" | "oauth" if token.is_kiosk => Some(Self::Kiosk),
            "bearer" => Some(Self::Bearer),
            "oauth" => Some(Self::OAuth),
            _ => None,
        }
    }
}

/// Issues a token with these grants, each of which the owner must hold. The plaintext is
/// nowhere else but in the returned value.
pub async fn issue_token(
    tx: &mut Tx<'_>,
    owner: &User,
    name: &str,
    grants: &[Grant],
    expires_at: Option<DateTime>,
    is_kiosk: bool,
) -> Result<(ApiToken, Token)> {
    issue(tx, owner, name, grants, expires_at, |token| {
        token.is_kiosk = is_kiosk;
    })
    .await
}

pub(crate) async fn issue(
    tx: &mut Tx<'_>,
    owner: &User,
    name: &str,
    grants: &[Grant],
    expires_at: Option<DateTime>,
    adjust: impl FnOnce(&mut ApiToken),
) -> Result<(ApiToken, Token)> {
    let principal = principal_for_user(tx, owner).await?;
    for (code, zone_id) in grants {
        if !has_permission(&principal, code, *zone_id) {
            return Err(Error::Forbidden(format!(
                "{} kann kein Token mit {code} ausstellen — das Recht fehlt ihm selbst.",
                owner.username
            )));
        }
    }
    let new = new_token()?;
    let mut token = ApiToken::new(owner.id, name.to_owned(), new.prefix, new.hash);
    token.expires_at = expires_at;
    adjust(&mut token);
    token.id = tx.insert(&token).await?;
    insert_grants(tx, token.id, grants).await?;
    Ok((token, new.plaintext))
}

pub(crate) async fn insert_grants(tx: &mut Tx<'_>, token_id: i64, grants: &[Grant]) -> Result<()> {
    let ids = permission_ids(tx).await?;
    for (code, zone_id) in grants {
        let permission = *ids
            .get(code)
            .ok_or(Error::Internal("grant of an unknown permission"))?;
        let mut row = ApiTokenPermission::new(token_id, permission);
        row.zone_id = *zone_id;
        tx.insert(&row).await?;
    }
    Ok(())
}

/// The live token of a plaintext, of whatever kind. `None` for malformed, unknown, revoked and
/// expired alike.
pub async fn resolve_token(tx: &mut Tx<'_>, plaintext: &Token) -> Result<Option<ApiToken>> {
    let Some(secret) = token_secret(plaintext.expose()) else {
        return Ok(None);
    };
    let query = Query::<ApiToken>::new().eq("token_hash", hash_secret(secret));
    let Some(token) = tx.first(query).await? else {
        return Ok(None);
    };
    let now = utcnow();
    if token.revoked_at.is_some() || token.expires_at.is_some_and(|at| at <= now) {
        return Ok(None);
    }
    if token.last_used_at.is_none_or(|last| is_due(last, now)) {
        let mut used = token.clone();
        used.last_used_at = Some(now);
        tx.update(&token, &used).await?;
        return Ok(Some(used));
    }
    Ok(Some(token))
}

/// The row stays as history. An already revoked token keeps its time.
pub async fn revoke_token(tx: &mut Tx<'_>, token: &ApiToken) -> Result<()> {
    if token.revoked_at.is_none() {
        let mut revoked = token.clone();
        revoked.revoked_at = Some(utcnow());
        tx.update(token, &revoked).await?;
    }
    Ok(())
}
