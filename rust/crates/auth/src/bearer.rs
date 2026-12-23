//! Which bearer token is valid where. A kiosk token works on the kiosk page only, an OAuth token
//! at the MCP server only. What a token may do is decided by [`crate::authz`] afterwards.

use serde_json::json;
use thermoctl_db::models::ApiToken;
use thermoctl_db::{Db, Tx};

use crate::authz::principal_for_token;
use crate::error::{Error, Result};
use crate::oauth;
use crate::principal::Principal;
use crate::reply::Reply;
use crate::secret::Token;
use crate::text::strip;
use crate::tokens::{TokenKind, resolve_token};

const KIOSK_ONLY: &str = "Kiosk-Token sind nur an der Kioskoberflaeche gueltig";

/// The credentials of an `Authorization` header with the scheme `Bearer`.
fn credentials(authorization: Option<&str>) -> Option<Token> {
    let (scheme, credentials) = authorization?.split_once(' ')?;
    let credentials = strip(credentials);
    (scheme.eq_ignore_ascii_case("bearer") && !credentials.is_empty())
        .then(|| Token::new(credentials))
}

/// The token of a REST request.
pub async fn rest(tx: &mut Tx<'_>, authorization: Option<&str>) -> Result<(ApiToken, Principal)> {
    const INVALID: Error = Error::InvalidToken("Ungueltiges Token");
    let plaintext = credentials(authorization).ok_or(INVALID)?;
    let token = resolve_token(tx, &plaintext).await?.ok_or(INVALID)?;
    match TokenKind::of(&token) {
        Some(TokenKind::Bearer) => {}
        Some(TokenKind::Kiosk) => return Err(Error::InvalidToken(KIOSK_ONLY)),
        Some(TokenKind::OAuth) => {
            return Err(Error::InvalidToken(
                "OAuth-Token sind nur am MCP-Server gueltig",
            ));
        }
        None => return Err(INVALID),
    }
    let principal = principal_for_token(tx, &token).await?;
    Ok((token, principal))
}

/// The token of an MCP tool call, over stdio as well as over HTTP.
pub async fn mcp(tx: &mut Tx<'_>, plaintext: &Token) -> Result<(ApiToken, Principal)> {
    const INVALID: Error = Error::InvalidToken("Ungueltiges oder nicht mehr gueltiges MCP-Token");
    let token = resolve_token(tx, plaintext).await?.ok_or(INVALID)?;
    match TokenKind::of(&token) {
        Some(TokenKind::Bearer | TokenKind::OAuth) => {}
        Some(TokenKind::Kiosk) => return Err(Error::InvalidToken(KIOSK_ONLY)),
        None => return Err(INVALID),
    }
    let principal = principal_for_token(tx, &token).await?;
    Ok((token, principal))
}

/// The entrance of the MCP server over HTTP.
#[derive(Debug, Clone)]
pub struct McpGate {
    /// Address of the protected-resource metadata, for `WWW-Authenticate`.
    pub resource_metadata_url: String,
    /// The one `Origin` a browser may send.
    pub allowed_origin: String,
}

#[derive(Debug)]
pub enum Entrance {
    /// Hand `token` to the tools; each of them checks with [`mcp`] and [`crate::authz`].
    Open {
        token: Token,
        key_prefix: String,
    },
    Refused(Reply),
}

fn refused(reason: &str) {
    tracing::info!(
        target: "thermoctl.mcp.http", event = "mcp.http.auth", outcome = "denied", reason,
        "mcp.http.auth"
    );
}

impl McpGate {
    /// Of a header sent several times the last one counts.
    pub async fn enter(
        &self,
        db: &Db,
        origin: Option<&str>,
        authorization: Option<&str>,
    ) -> Result<Entrance> {
        if let Some(origin) = origin.filter(|origin| *origin != self.allowed_origin) {
            let origin: String = origin.chars().take(200).collect();
            tracing::info!(
                target: "thermoctl.mcp.http", event = "mcp.http.auth", outcome = "denied",
                reason = "Origin nicht erlaubt", origin, "mcp.http.auth"
            );
            return Ok(Entrance::Refused(rejection(403, "forbidden_origin")));
        }
        let Some(token) = credentials(authorization) else {
            refused("Kein Bearer-Token im Authorization-Header");
            let challenge = self.challenge("");
            let reply = rejection(401, "invalid_request").with("WWW-Authenticate", challenge);
            return Ok(Entrance::Refused(reply));
        };
        let known = oauth::run(db, async |tx| resolve_token(tx, &token).await).await?;
        let valid = known.filter(|row| {
            matches!(
                TokenKind::of(row),
                Some(TokenKind::Bearer | TokenKind::OAuth)
            )
        });
        let Some(row) = valid else {
            refused("Token ungültig, widerrufen, abgelaufen oder nur für den Kiosk");
            let challenge = self.challenge("error=\"invalid_token\", ");
            let reply = rejection(401, "invalid_token").with("WWW-Authenticate", challenge);
            return Ok(Entrance::Refused(reply));
        };
        let key_prefix = row.prefix;
        tracing::info!(
            target: "thermoctl.mcp.http", event = "mcp.http.auth", outcome = "ok", key_prefix,
            "mcp.http.auth"
        );
        Ok(Entrance::Open { token, key_prefix })
    }

    fn challenge(&self, error: &str) -> String {
        format!(
            "Bearer {error}resource_metadata=\"{}\"",
            self.resource_metadata_url
        )
    }
}

fn rejection(status: u16, error: &str) -> Reply {
    Reply::json(status, &json!({ "error": error })).with("Cache-Control", "no-store")
}
