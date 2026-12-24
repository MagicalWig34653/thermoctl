//! The public OAuth endpoints of the MCP server (`mcp/oauth_routes.py`): what a request carries
//! goes in, the complete answer comes out.

use std::collections::{BTreeMap, HashMap};
use std::sync::{Mutex, PoisonError};
use std::time::{Duration, Instant};

use serde_json::{Value as Json, json};
use thermoctl_db::Db;

use crate::error::{Error, Result};
use crate::oauth::{self, AuthorizationRequest, CodeExchange, TokenPair};
use crate::reply::{Reply, escape};
use crate::secret::{AuthorizationCode, CodeVerifier, RefreshToken, Token};
use crate::text::strip;
use crate::urls::{form_encode, parse_query, with_fields};

/// Stop reading a body beyond this and pass `None` for it.
pub const MAX_BODY: usize = 16 * 1024;

const RATE_LIMIT: usize = 20;
const RATE_WINDOW: Duration = Duration::from_secs(3600);
const MAX_ADDRESSES: usize = 10_000;

/// Times of the successful registrations per address, bounded in memory.
#[derive(Debug, Default)]
struct Registrations(HashMap<String, Vec<Instant>>);

impl Registrations {
    fn admit(&mut self, peer: &str, now: Instant) -> bool {
        self.0.retain(|_, stamps| {
            stamps.retain(|stamp| now.duration_since(*stamp) < RATE_WINDOW);
            !stamps.is_empty()
        });
        if self.0.get(peer).map_or(0, Vec::len) >= RATE_LIMIT {
            return false;
        }
        if !self.0.contains_key(peer) && self.0.len() >= MAX_ADDRESSES {
            let oldest = self.0.iter().min_by_key(|(_, stamps)| stamps.last());
            if let Some(oldest) = oldest.map(|(peer, _)| peer.clone()) {
                self.0.remove(&oldest);
            }
        }
        true
    }

    fn record(&mut self, peer: &str, now: Instant) {
        self.0.entry(peer.to_owned()).or_default().push(now);
    }
}

fn error(status: u16, error: &str, description: &str) -> Reply {
    let body = json!({"error": error, "error_description": description});
    Reply::json(status, &body).uncached()
}

fn is_type(content_type: Option<&str>, expected: &str) -> bool {
    let media_type = content_type.unwrap_or_default().split(';').next();
    strip(media_type.unwrap_or_default()).to_lowercase() == expected
}

fn too_large() -> Reply {
    error(413, "invalid_request", "Anfragekörper ist zu groß")
}

/// A form in which every field occurs once.
type Form = BTreeMap<String, String>;

fn once(fields: Vec<(String, String)>) -> Option<Form> {
    let count = fields.len();
    let form: Form = fields.into_iter().collect();
    (form.len() == count).then_some(form)
}

/// A field that is present and not empty.
fn filled<'a>(form: &'a Form, name: &str) -> Option<&'a str> {
    form.get(name)
        .map(String::as_str)
        .filter(|value| !value.is_empty())
}

pub struct Endpoints {
    /// The public address of the MCP server: issuer, and the only valid `resource`.
    issuer: String,
    /// The public address of the web interface, which has the consent page.
    public_url: String,
    registrations: Mutex<Registrations>,
}

impl Endpoints {
    pub fn new(issuer: impl Into<String>, public_url: impl Into<String>) -> Self {
        Self {
            issuer: issuer.into(),
            public_url: public_url.into(),
            registrations: Mutex::default(),
        }
    }

    /// `/.well-known/oauth-protected-resource`
    pub fn protected_resource(&self) -> Reply {
        let body = json!({
            "resource": self.issuer,
            "authorization_servers": [self.issuer],
            "bearer_methods_supported": ["header"],
        });
        Reply::json(200, &body)
    }

    /// `/.well-known/oauth-authorization-server`
    pub fn authorization_server(&self) -> Reply {
        let at = |path: &str| format!("{}{path}", self.issuer);
        let body = json!({
            "issuer": self.issuer,
            "authorization_endpoint": at("/authorize"),
            "token_endpoint": at("/token"),
            "registration_endpoint": at("/register"),
            "revocation_endpoint": at("/revoke"),
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none"],
        });
        Reply::json(200, &body)
    }

    /// `POST /register`. `peer` is the address the server names, see the reverse proxy rules.
    pub async fn register(
        &self,
        db: &Db,
        peer: &str,
        content_type: Option<&str>,
        body: Option<&[u8]>,
        now: Instant,
    ) -> Result<Reply> {
        let invalid = |text: &str| Ok(error(400, "invalid_client_metadata", text));
        let Some(body) = body else {
            return Ok(too_large());
        };
        if !is_type(content_type, "application/json") {
            return Ok(error(
                400,
                "invalid_request",
                "JSON-Körper ist erforderlich",
            ));
        }
        let Ok(data) = serde_json::from_slice::<Json>(body) else {
            return invalid("Ungültiger JSON-Körper");
        };
        let Some(data) = data.as_object() else {
            return invalid("Client-Metadaten müssen ein Objekt sein");
        };
        let uris = data
            .get("redirect_uris")
            .and_then(Json::as_array)
            .and_then(|uris| {
                let texts = uris.iter().map(|uri| uri.as_str().map(str::to_owned));
                texts.collect::<Option<Vec<String>>>()
            });
        let (Some(name), Some(uris)) = (data.get("client_name").and_then(Json::as_str), uris)
        else {
            return invalid("client_name und redirect_uris sind erforderlich");
        };
        if data
            .get("token_endpoint_auth_method")
            .is_some_and(|method| method != "none")
        {
            return invalid("Nur öffentliche Clients sind erlaubt");
        }
        if !self.registrations().admit(peer, now) {
            return Ok(error(
                429,
                "rate_limit_exceeded",
                "Zu viele Registrierungen",
            ));
        }
        let registered = oauth::run(db, async |tx| {
            let client = oauth::register_client(tx, name, &uris).await?;
            let uris = oauth::client_redirect_uris(tx, &client).await?;
            Ok((client, uris))
        })
        .await;
        let (client, uris) = match registered {
            Err(Error::OAuth {
                error: code,
                description,
            }) => {
                let status = if code == "temporarily_unavailable" {
                    503
                } else {
                    400
                };
                return Ok(error(status, code, &description));
            }
            other => other?,
        };
        self.registrations().record(peer, now);
        let body = json!({
            "client_id": client.client_id,
            "client_name": client.name,
            "redirect_uris": uris,
            "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
        });
        Ok(Reply::json(201, &body))
    }

    fn registrations(&self) -> std::sync::MutexGuard<'_, Registrations> {
        self.registrations
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
    }

    /// `GET /authorize`. An error goes to the client's address only once that address is known to
    /// be registered; before that it stays here.
    pub async fn authorize(&self, db: &Db, query: &str) -> Result<Reply> {
        // The last one counts, as in Starlette.
        let fields: Form = parse_query(query, false)
            .unwrap_or_default()
            .into_iter()
            .collect();
        let field = |name: &str| fields.get(name).map(String::as_str).unwrap_or_default();
        let redirect_uri = field("redirect_uri");
        let state = fields.get("state").map(String::as_str);
        let client = oauth::run(db, async |tx| {
            let Some(client) = oauth::find_client(tx, field("client_id")).await? else {
                return Ok(None);
            };
            let uris = oauth::client_redirect_uris(tx, &client).await?;
            Ok(uris.iter().any(|uri| uri == redirect_uri).then_some(client))
        })
        .await?;
        let Some(client) = client else {
            let (title, text) = ("invalid_request", "Client oder Redirect-URI ist unbekannt");
            return Ok(Reply::html(
                400,
                format!(
                    "<!doctype html><html lang=\"de\"><head><meta charset=\"utf-8\"></head>\
                     <body><h1>{}</h1><p>{}</p></body></html>",
                    escape(title),
                    escape(text)
                ),
            ));
        };
        let back = |error: &str, description: &str| {
            let fields = [
                ("error", Some(error)),
                ("error_description", Some(description)),
                ("state", state),
            ];
            Ok(Reply::see_other(&with_fields(redirect_uri, &fields)))
        };
        if field("response_type") != "code" {
            return back("unsupported_response_type", "Nur code ist erlaubt");
        }
        if field("code_challenge_method") != "S256" {
            return back("invalid_request", "S256 ist erforderlich");
        }
        if field("code_challenge").is_empty() {
            return back("invalid_request", "code_challenge fehlt");
        }
        // A token is bound to this server, so the client has to say that it means this one.
        if field("resource").is_empty() {
            return back("invalid_request", "resource fehlt");
        }
        let asked = AuthorizationRequest {
            redirect_uri,
            code_challenge: field("code_challenge"),
            resource: field("resource"),
            state,
        };
        let started = oauth::run(db, async |tx| {
            oauth::start_request(tx, &client, asked, &self.issuer).await
        });
        match started.await {
            Err(Error::OAuth { error, description }) => back(error, &description),
            other => {
                let query = form_encode([("request", other?.expose())]);
                Ok(Reply::see_other(&format!(
                    "{}/oauth/consent?{query}",
                    self.public_url
                )))
            }
        }
    }

    /// `POST /token`
    pub async fn token(
        &self,
        db: &Db,
        content_type: Option<&str>,
        body: Option<&[u8]>,
    ) -> Result<Reply> {
        let invalid = |text: &str| Ok(error(400, "invalid_request", text));
        let Some(body) = body else {
            return Ok(too_large());
        };
        if !is_type(content_type, "application/x-www-form-urlencoded") {
            return invalid("Formulardaten sind erforderlich");
        }
        let fields = std::str::from_utf8(body)
            .ok()
            .and_then(|text| parse_query(text, true));
        let Some(fields) = fields else {
            return invalid("Ungültige Formulardaten");
        };
        let Some(form) = once(fields) else {
            return invalid("Parameter darf nur einmal vorkommen");
        };
        let issued = match form.get("grant_type").map(String::as_str) {
            Some("authorization_code") => self.exchange(db, &form).await,
            Some("refresh_token") => self.refresh(db, &form).await,
            _ => {
                let text = "Grant-Typ wird nicht unterstützt";
                return Ok(error(400, "unsupported_grant_type", text));
            }
        };
        match issued {
            Err(Error::OAuth {
                error: code,
                description,
            }) => Ok(error(400, code, &description)),
            Err(other) => Err(other),
            Ok(None) => invalid("Erforderlicher Parameter fehlt"),
            Ok(Some(pair)) => {
                let body = json!({
                    "access_token": pair.access_token.expose(),
                    "token_type": "Bearer",
                    "expires_in": pair.expires_in,
                    "refresh_token": pair.refresh_token.expose(),
                });
                Ok(Reply::json(200, &body).uncached())
            }
        }
    }

    async fn exchange(&self, db: &Db, form: &Form) -> Result<Option<TokenPair>> {
        let (Some(client_id), Some(code), Some(verifier), Some(redirect_uri)) = (
            filled(form, "client_id"),
            filled(form, "code"),
            filled(form, "code_verifier"),
            filled(form, "redirect_uri"),
        ) else {
            return Ok(None);
        };
        let (code, code_verifier) = (&AuthorizationCode::new(code), &CodeVerifier::new(verifier));
        let resource = form.get("resource").map(String::as_str);
        let request = CodeExchange {
            client_id,
            code,
            code_verifier,
            redirect_uri,
            resource,
        };
        oauth::run(db, async |tx| {
            oauth::exchange_code(tx, request, &self.issuer).await
        })
        .await
        .map(Some)
    }

    async fn refresh(&self, db: &Db, form: &Form) -> Result<Option<TokenPair>> {
        let (Some(client_id), Some(token)) =
            (filled(form, "client_id"), filled(form, "refresh_token"))
        else {
            return Ok(None);
        };
        let token = RefreshToken::new(token);
        let resource = form.get("resource").map(String::as_str);
        oauth::run(db, async |tx| {
            oauth::refresh(tx, client_id, &token, resource, &self.issuer).await
        })
        .await
        .map(Some)
    }

    /// `POST /revoke`. RFC 7009: the answer is the same whatever happened.
    pub async fn revoke(&self, db: &Db, content_type: Option<&str>, body: Option<&[u8]>) -> Reply {
        let token = body
            .filter(|_| is_type(content_type, "application/x-www-form-urlencoded"))
            .and_then(|body| std::str::from_utf8(body).ok())
            .and_then(|text| parse_query(text, false))
            .and_then(once)
            .and_then(|form| filled(&form, "token").map(Token::new));
        if let Some(token) = token {
            let done = oauth::run(db, async |tx| oauth::revoke(tx, &token).await).await;
            if done.is_err() {
                tracing::warn!(
                    target: "thermoctl.oauth", event = "oauth.revoke", outcome = "error",
                    reason = "Widerruf fehlgeschlagen", "oauth.revoke"
                );
            }
        }
        Reply::empty(200).with("Cache-Control", "no-store")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn twenty_registrations_an_hour_per_address() {
        let mut registrations = Registrations::default();
        let start = Instant::now();
        for _ in 0..RATE_LIMIT {
            assert!(registrations.admit("a", start));
            registrations.record("a", start);
        }
        let almost = start + RATE_WINDOW - Duration::from_millis(1);
        assert!(!registrations.admit("a", almost));
        assert!(registrations.admit("b", almost));
        assert!(registrations.admit("a", start + RATE_WINDOW));
        assert!(registrations.0.is_empty(), "nothing old is kept");
    }

    #[test]
    fn a_flood_of_addresses_displaces_the_oldest() {
        let mut registrations = Registrations::default();
        let start = Instant::now();
        let at = |n: usize| start + Duration::from_micros(n as u64);
        for n in 0..=MAX_ADDRESSES {
            assert!(registrations.admit(&n.to_string(), at(n)));
            registrations.record(&n.to_string(), at(n));
        }
        assert_eq!(registrations.0.len(), MAX_ADDRESSES);
        assert!(!registrations.0.contains_key("0"));
        assert!(registrations.0.contains_key("1"));
    }
}
