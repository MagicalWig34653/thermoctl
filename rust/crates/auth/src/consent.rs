//! Consenting to an OAuth client in the browser (`web/oauth_views.py`).

use std::collections::{BTreeMap, BTreeSet};

use thermoctl_db::models::{OauthClient, Permission};
use thermoctl_db::{Db, Query, Tx};

use crate::authz::{PERMISSION_AREAS, require};
use crate::error::{Error, Result};
use crate::oauth::{approve, deny, is_loopback, load_request};
use crate::presets::preset;
use crate::principal::{Grant, Principal};
use crate::reply::Reply;
use crate::secret::{RequestId, SessionSecret};
use crate::sessions::{SignedIn, signed_in};
use crate::urls::{SplitUrl, form_encode, parse_query, with_fields};

/// Belongs on every answer, the page included: in a foreign frame the button could be slipped
/// under somebody's click.
pub const HEADERS: [(&str, &str); 3] = [
    ("Content-Security-Policy", "frame-ancestors 'none'"),
    ("X-Frame-Options", "DENY"),
    ("Cache-Control", "no-store"),
];

const DEFAULT_PRESET: &str = "read_only";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RedirectKind {
    /// The client runs on this computer.
    Loopback,
    /// An address in the network. The page warns.
    Network,
    /// An application with a scheme of its own.
    App,
}

/// `value` is what the form sends: `code` or `code:zone`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Choice {
    pub value: String,
    pub code: &'static str,
    pub description: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ChoiceArea {
    pub title: &'static str,
    pub detail: &'static str,
    pub choices: Vec<Choice>,
}

/// What the page shows. The name of a client is its own claim; only the address is reliable.
#[derive(Debug, Clone)]
pub struct Page {
    pub request: RequestId,
    pub client_name: String,
    pub redirect_origin: String,
    pub redirect_kind: RedirectKind,
    pub areas: Vec<ChoiceArea>,
    pub selected: BTreeSet<String>,
    pub preset: String,
    /// The preset has permissions the user does not hold.
    pub omitted: bool,
    pub error: Option<&'static str>,
}

#[derive(Debug)]
pub enum Consent {
    /// Status 200, with [`HEADERS`].
    Page(Page),
    Reply(Reply),
}

fn reply(reply: Reply) -> Consent {
    let headers = HEADERS.into_iter();
    Consent::Reply(headers.fold(reply, |reply, (name, value)| reply.with(name, value)))
}

fn unavailable() -> Consent {
    reply(Reply::html(
        404,
        "<h1>Diese Anfrage ist nicht verfügbar.</h1>",
    ))
}

fn not_allowed() -> Consent {
    reply(Reply::html(403, "<h1>Recht nicht erlaubt.</h1>"))
}

fn redirect_target(uri: &str) -> (String, RedirectKind) {
    let Ok(url) = SplitUrl::parse(uri) else {
        return (String::new(), RedirectKind::Network);
    };
    if matches!(url.scheme.as_str(), "http" | "https") && !url.netloc.is_empty() {
        let kind = if is_loopback(url.hostname().as_deref()) {
            RedirectKind::Loopback
        } else {
            RedirectKind::Network
        };
        return (format!("{}://{}", url.scheme, url.netloc), kind);
    }
    (format!("{}:", url.scheme), RedirectKind::App)
}

fn value_of((code, zone_id): &Grant) -> String {
    zone_id.map_or_else(|| code.clone(), |zone_id| format!("{code}:{zone_id}"))
}

/// What the user holds and can therefore pass on, by the value in the form.
fn available(principal: &Principal) -> BTreeMap<String, &Grant> {
    let listed = |code: &str| {
        PERMISSION_AREAS
            .iter()
            .any(|area| area.codes.contains(&code))
    };
    let grants = principal.grants.iter().filter(|(code, _)| listed(code));
    grants.map(|grant| (value_of(grant), grant)).collect()
}

async fn choices(tx: &mut Tx<'_>, principal: &Principal) -> Result<Vec<ChoiceArea>> {
    let permissions = tx.select(Query::<Permission>::new()).await?;
    let descriptions: BTreeMap<String, String> = permissions
        .into_iter()
        .map(|row| (row.code, row.description))
        .collect();
    let mut areas = Vec::new();
    for area in &PERMISSION_AREAS {
        let mut choices = Vec::new();
        for code in area.codes {
            // Sorted by zone, "everywhere" first.
            choices.extend(
                principal
                    .grants
                    .iter()
                    .filter(|(held, _)| held == code)
                    .map(|grant| Choice {
                        value: value_of(grant),
                        code,
                        description: descriptions
                            .get(*code)
                            .map_or(*code, String::as_str)
                            .to_owned(),
                    }),
            );
        }
        if !choices.is_empty() {
            areas.push(ChoiceArea {
                title: area.title,
                detail: area.detail,
                choices,
            });
        }
    }
    Ok(areas)
}

async fn page(
    signed_in: &mut SignedIn,
    id: &RequestId,
    preset_name: &str,
    selected: Option<BTreeSet<String>>,
    error: Option<&'static str>,
) -> Result<Consent> {
    let tx = &mut signed_in.tx;
    let principal = &signed_in.principal;
    let Some(pending) = load_request(tx, id).await? else {
        return Ok(unavailable());
    };
    let Some(client) = tx.get::<OauthClient>(pending.client_id).await? else {
        return Ok(unavailable());
    };
    let (redirect_origin, redirect_kind) = redirect_target(&pending.redirect_uri);
    let chosen = preset(preset_name)
        .or_else(|| preset(DEFAULT_PRESET))
        .ok_or(Error::Internal("default preset missing"))?;
    let matching = chosen.grants(&principal.grants);
    let omitted = chosen
        .codes
        .iter()
        .any(|code| !matching.iter().any(|(held, _)| held == code));
    let held = available(principal);
    let preselected = || {
        matching
            .iter()
            .map(value_of)
            .filter(|value| held.contains_key(value))
            .collect()
    };
    Ok(Consent::Page(Page {
        request: id.clone(),
        client_name: client.name,
        redirect_origin,
        redirect_kind,
        areas: choices(tx, principal).await?,
        selected: selected.unwrap_or_else(preselected),
        preset: preset_name.to_owned(),
        omitted,
        error,
    }))
}

/// `GET /oauth/consent`. Without a session to the sign-in and back.
/// [`Error::Forbidden`] without `token.self`.
pub async fn show(
    db: &Db,
    cookie: Option<&SessionSecret>,
    query: &str,
    prefix: &str,
) -> Result<Consent> {
    let fields: BTreeMap<String, String> = parse_query(query, false)
        .unwrap_or_default()
        .into_iter()
        .collect();
    let id = fields.get("request").or_else(|| fields.get("request_id"));
    let id = id.map(String::as_str).unwrap_or_default();
    let preset_name = fields.get("preset").map_or(DEFAULT_PRESET, String::as_str);
    let mut signed_in = match signed_in(db, cookie).await {
        Err(Error::NotSignedIn) => {
            let target = format!("/oauth/consent?{}", form_encode([("request", id)]));
            let login = format!(
                "{prefix}/login?{}",
                form_encode([("return_to", target.as_str())])
            );
            return Ok(reply(Reply::see_other(&login)));
        }
        other => other?,
    };
    let result = match require(&signed_in.principal, "token.self", None) {
        Ok(()) => page(&mut signed_in, &RequestId::new(id), preset_name, None, None).await,
        Err(error) => Err(error),
    };
    signed_in.finish(result).await
}

/// The fields of the consent form.
#[derive(Debug)]
pub struct Decision<'a> {
    pub request: &'a RequestId,
    pub action: &'a str,
    pub permissions: &'a [String],
}

/// `POST /oauth/consent`, after [`crate::csrf::verify`].
pub async fn submit(
    db: &Db,
    cookie: Option<&SessionSecret>,
    decision: Decision<'_>,
    prefix: &str,
) -> Result<Consent> {
    let mut signed_in = match signed_in(db, cookie).await {
        Err(Error::NotSignedIn) => {
            return Ok(reply(Reply::see_other(&format!("{prefix}/login"))));
        }
        other => other?,
    };
    let result = decide(&mut signed_in, decision).await;
    signed_in.finish(result).await
}

async fn decide(signed_in: &mut SignedIn, decision: Decision<'_>) -> Result<Consent> {
    require(&signed_in.principal, "token.self", None)?;
    let id = decision.request;
    let Some(pending) = load_request(&mut signed_in.tx, id).await? else {
        return Ok(unavailable());
    };
    let leave = |fields: &[(&str, Option<&str>)]| {
        reply(Reply::see_other(&with_fields(
            &pending.redirect_uri,
            fields,
        )))
    };
    let state = ("state", pending.state.as_deref());
    match decision.action {
        "allow" => {}
        "deny" => {
            deny(&mut signed_in.tx, &pending).await?;
            return Ok(leave(&[("error", Some("access_denied")), state]));
        }
        _ => {
            return page(
                signed_in,
                id,
                DEFAULT_PRESET,
                None,
                Some("Ungültige Aktion."),
            )
            .await;
        }
    }
    let selected: BTreeSet<String> = decision.permissions.iter().cloned().collect();
    if selected.is_empty() {
        let error = Some("Mindestens ein Recht auswählen.");
        return page(signed_in, id, DEFAULT_PRESET, Some(selected), error).await;
    }
    let held = available(&signed_in.principal);
    let grants: Option<BTreeSet<Grant>> = selected
        .iter()
        .map(|value| held.get(value).map(|grant| (*grant).clone()))
        .collect();
    let Some(grants) = grants else {
        return Ok(not_allowed());
    };
    match approve(&mut signed_in.tx, &pending, &signed_in.user, &grants).await {
        Ok(code) => Ok(leave(&[("code", Some(code.expose())), state])),
        // Answered, not raised: what `approve` wrote before is stored.
        Err(Error::OAuth { .. } | Error::Forbidden(_)) => Ok(reply(Reply::html(
            400,
            "<h1>Diese Anfrage konnte nicht bestätigt werden.</h1>",
        ))),
        Err(other) => Err(other),
    }
}
