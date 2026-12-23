//! Tokens for a tablet on the wall: an API token restricted to some zones, kept in a cookie.

use std::collections::BTreeSet;

use thermoctl_db::models::{ApiToken, Setting, User};
use thermoctl_db::{DateTime, Tx, utcnow};

use crate::authz::{principal_for_token, token_grants};
use crate::error::{Error, Refusal, Result};
use crate::principal::{Grant, Principal};
use crate::secret::Token;
use crate::tokens::{TokenKind, issue_token, resolve_token};

pub const VIEW_PERMISSION: &str = "zone.read";
pub const CONTROL_PERMISSIONS: [&str; 3] = ["setpoint.write", "override.create", "override.cancel"];

const COOKIE_MAX_AGE_S: i64 = 60 * 60 * 24 * 365;

/// Issues a token that sees these zones and, if `control_allowed`, operates them.
pub async fn issue_kiosk_token(
    tx: &mut Tx<'_>,
    owner: &User,
    name: &str,
    zone_ids: &[i64],
    control_allowed: bool,
    expires_at: Option<DateTime>,
) -> Result<(ApiToken, Token)> {
    if zone_ids.is_empty() {
        return Err(Error::Refused(
            "Ohne Zone gäbe es nichts zu zeigen — bitte mindestens eine Zone wählen.".to_owned(),
        ));
    }
    let control: &[&str] = if control_allowed {
        &CONTROL_PERMISSIONS
    } else {
        &[]
    };
    let grants: Vec<Grant> = std::iter::once(&VIEW_PERMISSION)
        .chain(control)
        .flat_map(|code| zone_ids.iter().map(|id| ((*code).to_owned(), Some(*id))))
        .collect();
    issue_token(tx, owner, name, &grants, expires_at, true)
        .await
        .map_err(|error| match error {
            Error::Forbidden(text) => Error::Refused(text),
            other => other,
        })
}

/// What a kiosk token was set up for: its zones, and whether it may operate them. What it can
/// do right now is [`principal_for_token`].
pub async fn kiosk_scope(tx: &mut Tx<'_>, token_id: i64) -> Result<(BTreeSet<i64>, bool)> {
    let grants = token_grants(tx, token_id).await?;
    let zones = grants.iter().filter_map(|(_, zone)| *zone).collect();
    let control = grants
        .iter()
        .any(|(code, _)| CONTROL_PERMISSIONS.contains(&code.as_str()));
    Ok((zones, control))
}

async fn resolve_kiosk(tx: &mut Tx<'_>, plaintext: &Token) -> Result<Option<ApiToken>> {
    let token = resolve_token(tx, plaintext).await?;
    Ok(token.filter(|token| TokenKind::of(token) == Some(TokenKind::Kiosk)))
}

/// Opening `/kiosk/<token>`: how long the cookie lives, or `None` for the "invalid" page (401).
/// It never outlives the token.
pub async fn redeem(tx: &mut Tx<'_>, plaintext: &Token) -> Result<Option<i64>> {
    // Not possible in a cookie, where Python fails. No issued token contains such characters.
    let impossible = |c: char| c.is_ascii_control() || u32::from(c) > 0xff;
    if plaintext.expose().contains(impossible) {
        return Ok(None);
    }
    let token = resolve_kiosk(tx, plaintext).await?;
    Ok(token.map(|token| {
        token.expires_at.map_or(COOKIE_MAX_AGE_S, |at| {
            at.duration_since(utcnow()).as_secs().max(0)
        })
    }))
}

/// The principal of a kiosk cookie; the only way to be signed in on kiosk routes.
pub async fn kiosk_principal(tx: &mut Tx<'_>, cookie: Option<&Token>) -> Result<Principal> {
    let token = match cookie {
        Some(cookie) => resolve_kiosk(tx, cookie).await?,
        None => None,
    };
    let Some(token) = token else {
        return Err(Refusal::new(
            401,
            "kiosk_token_invalid",
            "Dieser Kiosk-Zugang ist nicht mehr gültig.",
        )
        .into());
    };
    if tx.get::<Setting>(1).await?.is_none() {
        return Err(Refusal::new(
            503,
            "setup_incomplete",
            "Die Einrichtung ist unvollständig.",
        )
        .into());
    }
    principal_for_token(tx, &token).await
}
