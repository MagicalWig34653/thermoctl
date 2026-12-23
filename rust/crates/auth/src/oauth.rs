//! The OAuth 2.1 authorization server for MCP clients (`domain/oauth.py`).
//!
//! Codes, request ids and refresh tokens are stored as hashes only. An access token is an
//! ordinary [`ApiToken`] with `source = "oauth"`, so [`crate::authz`] limits it like any other.
//!
//! The functions on a [`Tx`] may write something and then refuse: a code presented twice revokes
//! what it issued. Such an [`Error::OAuth`] has to be **committed**. [`run`] does that.

use std::collections::BTreeSet;

use base64::Engine;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use icu_properties::CodePointMapData;
use icu_properties::props::{GeneralCategory, GeneralCategoryGroup};
use jiff::SignedDuration;
use sha2::{Digest, Sha256};
use thermoctl_db::models::{
    ApiToken, OauthAuthorizationCode, OauthAuthorizationRequest, OauthClient, OauthCodePermission,
    OauthRedirectUri, OauthRefreshToken, User,
};
use thermoctl_db::{Cond, DateTime, Db, Op, Query, Tx, Value, rules, utcnow};

use crate::authz::{
    has_permission, permission_codes, permission_ids, principal_for_user, token_grants,
};
use crate::error::{Error, Result, is_collision};
use crate::principal::Grant;
use crate::secret::{
    AuthorizationCode, CodeVerifier, RefreshToken, RequestId, Token, hash_secret, new_secret, same,
    token_secret, token_urlsafe,
};
use crate::text::{length, strip};
use crate::tokens::{issue, revoke_token};
use crate::urls::SplitUrl;

pub const ACCESS_TTL_S: i64 = 60 * 60;
pub const REFRESH_TTL_S: i64 = 30 * 24 * 60 * 60;
pub const CODE_TTL_S: i64 = 5 * 60;
pub const REQUEST_TTL_S: i64 = 10 * 60;

// `/register` and `/authorize` are public: without limits anybody could fill the tables.
pub const MAX_UNUSED_CLIENTS: i64 = 1000;
pub const MAX_PENDING_REQUESTS_PER_CLIENT: i64 = 100;
const DAY_S: i64 = 24 * 60 * 60;

const MAX_REDIRECT_URIS: usize = 10;
const MAX_URI_LENGTH: usize = 512;
const LOOPBACK: [&str; 3] = ["localhost", "127.0.0.1", "::1"];
const FORBIDDEN_SCHEMES: [&str; 9] = [
    "javascript",
    "data",
    "vbscript",
    "file",
    "about",
    "blob",
    "ftp",
    "http",
    "https",
];

/// What a client gets. Neither token is stored in plaintext.
#[derive(Debug, Clone)]
pub struct TokenPair {
    pub access_token: Token,
    pub refresh_token: RefreshToken,
    pub expires_in: i64,
}

pub(crate) fn is_loopback(host: Option<&str>) -> bool {
    host.is_some_and(|host| LOOPBACK.contains(&host))
}

fn shifted(seconds: i64) -> Result<DateTime> {
    utcnow()
        .checked_add(SignedDuration::from_secs(seconds))
        .map_err(|_| Error::Internal("expiry out of range"))
}

/// Runs `operation` in a transaction that is committed unless it failed for a technical reason.
///
/// Two uses of one code at the same time collide in the database. The loser tries again and then
/// sees the code used, which is what has to have consequences.
pub async fn run<T>(db: &Db, operation: impl AsyncFn(&mut Tx<'_>) -> Result<T>) -> Result<T> {
    const ATTEMPTS: usize = 5;
    for _ in 0..ATTEMPTS {
        let mut tx = db.begin_for_writing().await?;
        let result = operation(&mut tx).await;
        let ended = match &result {
            Ok(_) | Err(Error::OAuth { .. }) => tx.commit().await,
            Err(_) => tx.rollback().await,
        };
        match (result, ended) {
            (Err(Error::Db(error)), _) | (_, Err(error))
                if is_collision(&error, db.is_sqlite()) => {}
            (Ok(_), Err(error)) => return Err(error.into()),
            (result, _) => return result,
        }
    }
    Err(Error::ConcurrentChange)
}

fn denied(event: &'static str, client_id: &str, error: &'static str, reason: &str) -> Error {
    tracing::info!(
        target: "thermoctl.oauth", event, outcome = "denied", reason, client_id, "{event}"
    );
    Error::oauth(error, reason)
}

// --- checks on input ---

fn check_redirect_uri(uri: &str) -> Result<()> {
    let bad = |reason| Err(Error::oauth("invalid_redirect_uri", reason));
    if uri.is_empty() || length(uri) > MAX_URI_LENGTH {
        return bad("Redirect-URI fehlt oder ist zu lang");
    }
    // Browsers and parsers disagree about the host behind a backslash.
    if uri.contains(|c: char| c <= ' ' || c == '\u{7f}' || c == '\\') {
        return bad("Redirect-URI enthält Leer-, Steuer- oder Rückstrichzeichen");
    }
    let Ok(url) = SplitUrl::parse(uri) else {
        return bad("Redirect-URI ist keine gültige URL");
    };
    if uri.contains('#') {
        return bad("Redirect-URI darf kein Fragment enthalten");
    }
    if url.has_credentials() {
        return bad("Redirect-URI darf keine Zugangsdaten enthalten");
    }
    match url.scheme.as_str() {
        "https" if url.hostname().is_none() => bad("Redirect-URI braucht einen Host"),
        "http" if !is_loopback(url.hostname().as_deref()) => {
            bad("http ist nur auf localhost oder Loopback erlaubt")
        }
        "http" | "https" => Ok(()),
        scheme
            if scheme.is_empty()
                || FORBIDDEN_SCHEMES.contains(&scheme)
                || !url.netloc.is_empty() =>
        {
            bad("Redirect-URI hat kein zulässiges Schema")
        }
        _ => Ok(()),
    }
}

/// 43 to 128 of the allowed characters. Python's `$` also lets one line feed through at the end.
fn has_pkce_form(text: &str, extra: &str) -> bool {
    let text = text.strip_suffix('\n').unwrap_or(text);
    (43..=128).contains(&text.len())
        && text
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || extra.contains(c))
}

fn verifier_matches(verifier: &CodeVerifier, challenge: &str) -> bool {
    has_pkce_form(verifier.expose(), "._~-") && {
        let digest = Sha256::digest(verifier.expose().as_bytes());
        same(&URL_SAFE_NO_PAD.encode(digest), challenge)
    }
}

// --- clients ---

/// Dynamic client registration. Grants nothing.
pub async fn register_client(
    tx: &mut Tx<'_>,
    name: &str,
    redirect_uris: &[String],
) -> Result<OauthClient> {
    let name = strip(name);
    if name.is_empty() || length(name) > 128 {
        return Err(Error::oauth(
            "invalid_client_metadata",
            "client_name fehlt oder ist zu lang",
        ));
    }
    // The name is shown on the consent page: nothing invisible, nothing that turns text around.
    let categories = CodePointMapData::<GeneralCategory>::new();
    let deceptive = |c: char| {
        let category = categories.get(c);
        c != ' '
            && (GeneralCategoryGroup::Other.contains(category)
                || GeneralCategoryGroup::Separator.contains(category))
    };
    if name.contains(deceptive) {
        return Err(Error::oauth(
            "invalid_client_metadata",
            "client_name enthält unzulässige Zeichen",
        ));
    }
    purge_expired(tx).await?;
    let unused = tx
        .count(Query::<OauthClient>::new().is_null("last_used_at"))
        .await?;
    if unused >= MAX_UNUSED_CLIENTS {
        return Err(Error::oauth(
            "temporarily_unavailable",
            "Zu viele noch unbenutzte Clients",
        ));
    }
    if redirect_uris.is_empty() || redirect_uris.len() > MAX_REDIRECT_URIS {
        return Err(Error::oauth(
            "invalid_redirect_uri",
            &format!("1 bis {MAX_REDIRECT_URIS} Redirect-URIs sind erlaubt"),
        ));
    }
    for uri in redirect_uris {
        check_redirect_uri(uri)?;
    }
    let mut client = OauthClient::new(token_urlsafe::<24>()?, name.to_owned());
    client.id = tx.insert(&client).await?;
    let mut seen = BTreeSet::new();
    for uri in redirect_uris.iter().filter(|uri| seen.insert(*uri)) {
        tx.insert(&OauthRedirectUri::new(client.id, uri.clone()))
            .await?;
    }
    tracing::info!(
        target: "thermoctl.oauth", event = "oauth.register", outcome = "ok",
        client_id = client.client_id, "oauth.register"
    );
    Ok(client)
}

pub async fn client_redirect_uris(tx: &mut Tx<'_>, client: &OauthClient) -> Result<Vec<String>> {
    let query = Query::<OauthRedirectUri>::new()
        .eq("client_id", client.id)
        .ascending("id");
    Ok(tx.select(query).await?.into_iter().map(|r| r.uri).collect())
}

pub async fn find_client(tx: &mut Tx<'_>, client_id: &str) -> Result<Option<OauthClient>> {
    Ok(tx
        .first(Query::<OauthClient>::new().eq("client_id", client_id))
        .await?)
}

/// Deletes what nobody can use any more, a day after it expired. Used clients and revoked
/// tokens stay as history. Returns the number of rows.
pub async fn purge_expired(tx: &mut Tx<'_>) -> Result<u64> {
    let cutoff = shifted(-DAY_S)?;
    let mut removed = tx
        .delete_where(Query::<OauthAuthorizationRequest>::new().lt("expires_at", cutoff))
        .await?;
    removed += tx
        .delete_where(Query::<OauthAuthorizationCode>::new().lt("expires_at", cutoff))
        .await?;
    let dead = Query::<OauthRefreshToken>::new()
        .lt("expires_at", cutoff)
        .is_null("replaced_by_id");
    removed += tx.delete_where(dead).await?;
    // The lock on the client keeps others from attaching something to it meanwhile.
    let unused = Query::<OauthClient>::new()
        .is_null("last_used_at")
        .lt("created_at", cutoff)
        .for_update();
    for client in tx.select(unused).await? {
        let id = client.id;
        let requests = Query::<OauthAuthorizationRequest>::new().eq("client_id", id);
        let codes = Query::<OauthAuthorizationCode>::new().eq("client_id", id);
        let tokens = Query::<OauthRefreshToken>::new().eq("client_id", id);
        if tx.first(requests.for_update()).await?.is_none()
            && tx.first(codes.for_update()).await?.is_none()
            && tx.first(tokens.for_update()).await?.is_none()
        {
            removed += u64::from(tx.delete(&client).await?);
        }
    }
    if removed > 0 {
        tracing::info!(
            target: "thermoctl.oauth", event = "oauth.purge", outcome = "ok", removed, "oauth.purge"
        );
    }
    Ok(removed)
}

// --- request and consent ---

/// What a client asks for at `/authorize`.
#[derive(Debug, Clone, Copy)]
pub struct AuthorizationRequest<'a> {
    pub redirect_uri: &'a str,
    pub code_challenge: &'a str,
    pub resource: &'a str,
    pub state: Option<&'a str>,
}

/// Remembers a request nobody has consented to yet.
pub async fn start_request(
    tx: &mut Tx<'_>,
    client: &OauthClient,
    request: AuthorizationRequest<'_>,
    expected_resource: &str,
) -> Result<RequestId> {
    let registered = client_redirect_uris(tx, client).await?;
    if !registered.iter().any(|uri| uri == request.redirect_uri) {
        return Err(Error::oauth(
            "invalid_request",
            "redirect_uri ist für diesen Client nicht registriert",
        ));
    }
    if !has_pkce_form(request.code_challenge, "_-") {
        return Err(Error::oauth(
            "invalid_request",
            "code_challenge muss ein S256-Wert (43-128 Zeichen) sein",
        ));
    }
    if request.resource != expected_resource {
        return Err(Error::oauth(
            "invalid_target",
            "resource ist nicht der MCP-Server dieser Anlage",
        ));
    }
    if request.state.is_some_and(|state| length(state) > 512) {
        return Err(Error::oauth("invalid_request", "state ist zu lang"));
    }
    let pending = Query::<OauthAuthorizationRequest>::new()
        .eq("client_id", client.id)
        .is_null("consumed_at")
        .gt("expires_at", utcnow());
    if tx.count(pending).await? >= MAX_PENDING_REQUESTS_PER_CLIENT {
        return Err(Error::oauth(
            "temporarily_unavailable",
            "Zu viele offene Anfragen für diesen Client",
        ));
    }
    let id = new_secret()?;
    let mut row = OauthAuthorizationRequest::new(
        hash_secret(&id),
        client.id,
        request.redirect_uri.to_owned(),
        request.code_challenge.to_owned(),
        request.resource.to_owned(),
        shifted(REQUEST_TTL_S)?,
    );
    row.state = request.state.map(str::to_owned);
    tx.insert(&row).await?;
    tracing::info!(
        target: "thermoctl.oauth", event = "oauth.authorize", outcome = "pending",
        client_id = client.client_id, "oauth.authorize"
    );
    Ok(RequestId::new(id))
}

/// The open request of an id. `None` for unknown, used and expired alike.
pub async fn load_request(
    tx: &mut Tx<'_>,
    id: &RequestId,
) -> Result<Option<OauthAuthorizationRequest>> {
    let query =
        Query::<OauthAuthorizationRequest>::new().eq("request_hash", hash_secret(id.expose()));
    let request = tx.first(query).await?;
    Ok(request.filter(is_open))
}

fn is_open(request: &OauthAuthorizationRequest) -> bool {
    request.consumed_at.is_none() && request.expires_at > utcnow()
}

/// Consents for `user` with exactly these grants and returns the code for the client.
/// [`Error::Forbidden`] if the user does not hold one of them.
pub async fn approve(
    tx: &mut Tx<'_>,
    request: &OauthAuthorizationRequest,
    user: &User,
    grants: &BTreeSet<Grant>,
) -> Result<AuthorizationCode> {
    let used = || {
        Error::oauth(
            "invalid_request",
            "Die Anfrage ist abgelaufen oder schon verbraucht",
        )
    };
    if !is_open(request) {
        return Err(used());
    }
    let principal = principal_for_user(tx, user).await?;
    for (code, zone_id) in grants {
        if !has_permission(&principal, code, *zone_id) {
            return Err(Error::Forbidden(format!(
                "{} kann das Recht {code} nicht weitergeben",
                user.username
            )));
        }
    }
    let ids = permission_ids(tx).await?;
    if !rules::claim::<OauthAuthorizationRequest>(tx, request.id, "consumed_at", utcnow(), vec![])
        .await?
    {
        return Err(used());
    }
    let plaintext = new_secret()?;
    let code = OauthAuthorizationCode::new(
        hash_secret(&plaintext),
        request.client_id,
        user.id,
        request.redirect_uri.clone(),
        request.code_challenge.clone(),
        request.resource.clone(),
        shifted(CODE_TTL_S)?,
    );
    let code_id = tx.insert(&code).await?;
    for (code, zone_id) in grants {
        let permission = *ids
            .get(code)
            .ok_or(Error::Internal("grant of an unknown permission"))?;
        let mut row = OauthCodePermission::new(code_id, permission);
        row.zone_id = *zone_id;
        tx.insert(&row).await?;
    }
    let client = tx.get::<OauthClient>(request.client_id).await?;
    tracing::info!(
        target: "thermoctl.oauth", event = "oauth.approve", outcome = "ok",
        client_id = client.map(|client| client.client_id), user_id = user.id, "oauth.approve"
    );
    Ok(AuthorizationCode::new(plaintext))
}

pub async fn deny(tx: &mut Tx<'_>, request: &OauthAuthorizationRequest) -> Result<()> {
    rules::claim::<OauthAuthorizationRequest>(tx, request.id, "consumed_at", utcnow(), vec![])
        .await?;
    tracing::info!(
        target: "thermoctl.oauth", event = "oauth.deny", outcome = "denied", "oauth.deny"
    );
    Ok(())
}

// --- exchange and refresh ---

/// All tokens that came from one code.
fn family(code_hash: &str) -> String {
    code_hash.chars().take(32).collect()
}

/// Locking reads: a pair that another transaction has just issued has to be found too.
async fn revoke_family(tx: &mut Tx<'_>, family: &str) -> Result<()> {
    let now = utcnow();
    let members = Query::<OauthRefreshToken>::new()
        .eq("family", family)
        .for_update();
    for row in tx.select(members).await? {
        if row.revoked_at.is_none() {
            let mut revoked = row.clone();
            revoked.revoked_at = Some(now);
            tx.update(&row, &revoked).await?;
        }
        if let Some(id) = row.api_token_id
            && let Some(token) = tx
                .first(Query::<ApiToken>::new().eq("id", id).for_update())
                .await?
        {
            revoke_token(tx, &token).await?;
        }
    }
    Ok(())
}

async fn issue_pair(
    tx: &mut Tx<'_>,
    client: &OauthClient,
    user: &User,
    grants: &[Grant],
    family: String,
) -> Result<(TokenPair, i64, String)> {
    let name: String = format!("OAuth: {}", client.name)
        .chars()
        .take(128)
        .collect();
    let expires_at = Some(shifted(ACCESS_TTL_S)?);
    let (token, access_token) = issue(tx, user, &name, grants, expires_at, |token| {
        token.source = "oauth".to_owned();
        token.oauth_client_id = Some(client.id);
    })
    .await?;
    let plaintext = new_secret()?;
    let mut row = OauthRefreshToken::new(
        hash_secret(&plaintext),
        family,
        client.id,
        user.id,
        shifted(REFRESH_TTL_S)?,
    );
    row.api_token_id = Some(token.id);
    let refresh_id = tx.insert(&row).await?;
    let mut used = client.clone();
    used.last_used_at = Some(utcnow());
    tx.update(client, &used).await?;
    let pair = TokenPair {
        access_token,
        refresh_token: RefreshToken::new(plaintext),
        expires_in: ACCESS_TTL_S,
    };
    Ok((pair, refresh_id, token.prefix))
}

async fn active_user(tx: &mut Tx<'_>, id: i64) -> Result<Option<User>> {
    Ok(tx.get::<User>(id).await?.filter(|user| user.is_active))
}

/// What a client sends to `/token` for a code.
#[derive(Debug, Clone, Copy)]
pub struct CodeExchange<'a> {
    pub client_id: &'a str,
    pub code: &'a AuthorizationCode,
    pub code_verifier: &'a CodeVerifier,
    pub redirect_uri: &'a str,
    pub resource: Option<&'a str>,
}

/// A code is good for one attempt, successful or not. Presenting it again revokes everything
/// that came from it.
pub async fn exchange_code(
    tx: &mut Tx<'_>,
    request: CodeExchange<'_>,
    expected_resource: &str,
) -> Result<TokenPair> {
    const EVENT: &str = "oauth.token.code";
    let fail = |error, reason| Err(denied(EVENT, request.client_id, error, reason));
    let hash = hash_secret(request.code.expose());
    let query = Query::<OauthAuthorizationCode>::new().eq("code_hash", hash);
    let row = tx.first(query).await?;
    let client = find_client(tx, request.client_id).await?;
    let (Some(row), Some(client)) = (row, client) else {
        return fail(
            "invalid_grant",
            "Code unbekannt oder gehört einem anderen Client",
        );
    };
    if row.client_id != client.id {
        return fail(
            "invalid_grant",
            "Code unbekannt oder gehört einem anderen Client",
        );
    }
    let family = family(&row.code_hash);
    // The database decides which of two simultaneous attempts is the first.
    if row.consumed_at.is_some()
        || !rules::claim::<OauthAuthorizationCode>(tx, row.id, "consumed_at", utcnow(), vec![])
            .await?
    {
        revoke_family(tx, &family).await?;
        return fail("invalid_grant", "Code wurde schon eingelöst");
    }
    if row.expires_at <= utcnow() {
        return fail("invalid_grant", "Code ist abgelaufen");
    }
    if request.redirect_uri != row.redirect_uri {
        return fail("invalid_grant", "redirect_uri weicht von der Anfrage ab");
    }
    if request
        .resource
        .is_some_and(|resource| resource != row.resource)
    {
        return fail("invalid_target", "resource weicht von der Anfrage ab");
    }
    if row.resource != expected_resource {
        return fail(
            "invalid_target",
            "resource ist nicht mehr dieser MCP-Server",
        );
    }
    if !verifier_matches(request.code_verifier, &row.code_challenge) {
        return fail("invalid_grant", "PKCE-Prüfung fehlgeschlagen");
    }
    let Some(user) = active_user(tx, row.user_id).await? else {
        return fail("invalid_grant", "Nutzer nicht mehr aktiv");
    };
    let codes = permission_codes(tx).await?;
    let granted = Query::<OauthCodePermission>::new().eq("code_id", row.id);
    let grants: Vec<Grant> = tx
        .select(granted)
        .await?
        .into_iter()
        .filter_map(|row| Some((codes.get(&row.permission_id)?.clone(), row.zone_id)))
        .collect();
    let (pair, _, prefix) = issue_pair(tx, &client, &user, &grants, family).await?;
    tracing::info!(
        target: "thermoctl.oauth", event = EVENT, outcome = "ok", client_id = request.client_id,
        user_id = user.id, key_prefix = prefix, "{EVENT}"
    );
    Ok(pair)
}

/// Rotates the refresh token and replaces the access token. Presenting a refresh token again
/// revokes its family.
pub async fn refresh(
    tx: &mut Tx<'_>,
    client_id: &str,
    refresh_token: &RefreshToken,
    resource: Option<&str>,
    expected_resource: &str,
) -> Result<TokenPair> {
    const EVENT: &str = "oauth.token.refresh";
    let fail = |error, reason| Err(denied(EVENT, client_id, error, reason));
    let hash = hash_secret(refresh_token.expose());
    let query = Query::<OauthRefreshToken>::new().eq("token_hash", hash);
    let row = tx.first(query).await?;
    let client = find_client(tx, client_id).await?;
    let (Some(row), Some(client)) = (row, client) else {
        return fail(
            "invalid_grant",
            "Refresh-Token unbekannt oder gehört einem anderen Client",
        );
    };
    if row.client_id != client.id {
        return fail(
            "invalid_grant",
            "Refresh-Token unbekannt oder gehört einem anderen Client",
        );
    }
    let reused = "Refresh-Token wurde schon benutzt oder widerrufen";
    if row.revoked_at.is_some() || row.replaced_by_id.is_some() {
        revoke_family(tx, &row.family).await?;
        return fail("invalid_grant", reused);
    }
    if row.expires_at <= utcnow() {
        return fail("invalid_grant", "Refresh-Token ist abgelaufen");
    }
    if resource.is_some_and(|resource| resource != expected_resource) {
        return fail("invalid_target", "resource ist nicht dieser MCP-Server");
    }
    let user = active_user(tx, row.user_id).await?;
    let old = match row.api_token_id {
        Some(id) => tx.get::<ApiToken>(id).await?,
        None => None,
    };
    if old.as_ref().is_some_and(|old| old.revoked_at.is_some()) {
        // Revoked by hand; refreshing must not bring it back.
        revoke_family(tx, &row.family).await?;
        return fail("invalid_grant", "Das Token dieser Sitzung wurde widerrufen");
    }
    let (Some(user), Some(old)) = (user, old) else {
        return fail(
            "invalid_grant",
            "Nutzer oder ursprüngliches Token nicht mehr vorhanden",
        );
    };
    let principal = principal_for_user(tx, &user).await?;
    let kept: Vec<Grant> = token_grants(tx, old.id)
        .await?
        .into_iter()
        .filter(|(code, zone_id)| has_permission(&principal, code, *zone_id))
        .collect();
    if kept.is_empty() {
        revoke_family(tx, &row.family).await?;
        return fail(
            "invalid_grant",
            "Dem Nutzer ist keines der vergebenen Rechte geblieben",
        );
    }
    let not_replaced = vec![Cond::Compare("replaced_by_id", Op::Eq, Value::Null)];
    if !rules::claim::<OauthRefreshToken>(tx, row.id, "revoked_at", utcnow(), not_replaced).await? {
        revoke_family(tx, &row.family).await?;
        return fail("invalid_grant", reused);
    }
    let (pair, new_id, prefix) = issue_pair(tx, &client, &user, &kept, row.family.clone()).await?;
    let used = Query::<OauthRefreshToken>::new().eq("id", row.id);
    tx.update_where(used, &[("replaced_by_id", new_id.into())])
        .await?;
    revoke_token(tx, &old).await?;
    tracing::info!(
        target: "thermoctl.oauth", event = EVENT, outcome = "ok", client_id, user_id = user.id,
        key_prefix = prefix, "{EVENT}"
    );
    Ok(pair)
}

// --- revocation ---

fn revoked(reason: &'static str) {
    tracing::info!(
        target: "thermoctl.oauth", event = "oauth.revoke", outcome = "ok", reason, "oauth.revoke"
    );
}

/// RFC 7009: a refresh token with its family, or an OAuth access token. Anything else, also a
/// token of another kind, is left alone without telling.
pub async fn revoke(tx: &mut Tx<'_>, plaintext: &Token) -> Result<()> {
    let query = Query::<OauthRefreshToken>::new().eq("token_hash", hash_secret(plaintext.expose()));
    if let Some(row) = tx.first(query).await? {
        revoke_family(tx, &row.family).await?;
        revoked("refresh");
        return Ok(());
    }
    if let Some(secret) = token_secret(plaintext.expose()) {
        let query = Query::<ApiToken>::new()
            .eq("token_hash", hash_secret(secret))
            .eq("source", "oauth");
        if let Some(token) = tx.first(query).await? {
            revoke_access_token(tx, &token).await?;
        }
    }
    Ok(())
}

/// An OAuth access token by its row, and the refresh tokens that would replace it.
pub async fn revoke_access_token(tx: &mut Tx<'_>, token: &ApiToken) -> Result<()> {
    if token.source != "oauth" {
        return Err(Error::Internal("only OAuth tokens are revoked here"));
    }
    let query = Query::<OauthRefreshToken>::new().eq("api_token_id", token.id);
    for row in tx.select(query).await? {
        revoke_family(tx, &row.family).await?;
    }
    if let Some(token) = tx.get::<ApiToken>(token.id).await? {
        revoke_token(tx, &token).await?;
    }
    tracing::info!(
        target: "thermoctl.oauth", event = "oauth.revoke", outcome = "ok", reason = "access",
        key_prefix = token.prefix, "oauth.revoke"
    );
    Ok(())
}

/// Revokes all API tokens and OAuth access of an account for good, so that reactivating it does
/// not bring them back. Kiosk tokens stay: they belong to the wall, not to the person. Returns
/// the number of tokens that were still live beyond the OAuth families.
pub async fn revoke_account_access(tx: &mut Tx<'_>, user_id: i64) -> Result<usize> {
    let rows = tx
        .select(Query::<OauthRefreshToken>::new().eq("user_id", user_id))
        .await?;
    let families: BTreeSet<String> = rows.into_iter().map(|row| row.family).collect();
    for family in families {
        revoke_family(tx, &family).await?;
    }
    let open_codes = Query::<OauthAuthorizationCode>::new()
        .eq("user_id", user_id)
        .is_null("consumed_at");
    tx.update_where(open_codes, &[("consumed_at", utcnow().into())])
        .await?;
    let live = Query::<ApiToken>::new()
        .eq("user_id", user_id)
        .eq("is_kiosk", false)
        .is_null("revoked_at");
    let tokens = tx.select(live).await?;
    for token in &tokens {
        revoke_token(tx, token).await?;
    }
    tracing::info!(
        target: "thermoctl.oauth", event = "oauth.revoke", outcome = "ok", reason = "account",
        user_id, "oauth.revoke"
    );
    Ok(tokens.len())
}
