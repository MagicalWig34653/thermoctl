//! The OAuth core: every step done by one side is continued by the other, and every refusal.

use std::collections::BTreeSet;

use base64::Engine;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use serde_json::{Value as Json, json};
use sha2::{Digest, Sha256};
use thermoctl_auth::Error;
use thermoctl_auth::authz::principal_for_token;
use thermoctl_auth::oauth::{
    self, AuthorizationRequest, CodeExchange, MAX_PENDING_REQUESTS_PER_CLIENT, MAX_UNUSED_CLIENTS,
    TokenPair,
};
use thermoctl_auth::principal::Grant;
use thermoctl_auth::secret::{
    AuthorizationCode, CodeVerifier, RefreshToken, RequestId, Token, hash_secret,
};
use thermoctl_auth::tokens::{TokenKind, issue_token, resolve_token};
use thermoctl_db::models::{
    ApiToken, ApiTokenPermission, GroupPermission, OauthAuthorizationCode,
    OauthAuthorizationRequest, OauthClient, OauthRedirectUri, OauthRefreshToken, User,
};
use thermoctl_db::utcnow;

use crate::common::{Logged, Random, World, logged, note, seconds_from_now, worlds};

pub const URI: &str = "http://localhost:4711/callback";
pub const RESOURCE: &str = "https://heating.example/mcp";
pub const VERIFIER: &str = "verifier-verifier-verifier-verifier-verifier";

pub fn challenge(verifier: &str) -> String {
    URL_SAFE_NO_PAD.encode(Sha256::digest(verifier.as_bytes()))
}

fn refusal<T>(result: Result<T, Error>) -> (String, String) {
    match result.map(|_| ()) {
        Err(Error::OAuth { error, description }) => (error.to_owned(), description),
        Err(other) => ("other".to_owned(), other.to_string()),
        Ok(()) => ("ok".to_owned(), String::new()),
    }
}

/// Python's `OAuthError` prints as `<error>: <description>`.
fn python_refusal(result: Result<Json, (String, String)>) -> (String, String) {
    match result {
        Err((kind, text)) if kind == "OAuthError" => {
            let (error, description) = text.split_once(": ").expect("two parts");
            (error.to_owned(), description.to_owned())
        }
        Err(other) => ("other".to_owned(), other.1),
        Ok(_) => ("ok".to_owned(), String::new()),
    }
}

pub struct Flow {
    pub user: i64,
    pub zone: i64,
    pub client: OauthClient,
}

/// A user, a room and a registered client.
pub async fn flow(world: &World) -> Flow {
    let zone = world.zone("bad").await;
    let user = world
        .user(
            "a",
            &[
                ("zone.read", None),
                ("setpoint.write", Some(zone)),
                ("token.self", None),
            ],
        )
        .await;
    let client = oauth::run(&world.db, async |tx| {
        oauth::register_client(tx, "A client", &[URI.to_owned()]).await
    })
    .await
    .expect("client");
    Flow { user, zone, client }
}

impl Flow {
    async fn request(&self, world: &World) -> RequestId {
        self.request_with(
            world,
            challenge(VERIFIER).as_str(),
            RESOURCE,
            Some("a state"),
        )
        .await
        .expect("request")
    }

    async fn request_with(
        &self,
        world: &World,
        code_challenge: &str,
        resource: &str,
        state: Option<&str>,
    ) -> Result<RequestId, Error> {
        let asked = AuthorizationRequest {
            redirect_uri: URI,
            code_challenge,
            resource,
            state,
        };
        oauth::run(&world.db, async |tx| {
            oauth::start_request(tx, &self.client, asked, RESOURCE).await
        })
        .await
    }

    fn grants(&self) -> BTreeSet<Grant> {
        [
            ("zone.read".to_owned(), Some(self.zone)),
            ("setpoint.write".to_owned(), Some(self.zone)),
        ]
        .into()
    }

    async fn approve(&self, world: &World, id: &RequestId) -> Result<AuthorizationCode, Error> {
        oauth::run(&world.db, async |tx| {
            let request = oauth::load_request(tx, id)
                .await?
                .ok_or(Error::Internal("no request"))?;
            let user = tx.get::<User>(self.user).await?.expect("user");
            oauth::approve(tx, &request, &user, &self.grants()).await
        })
        .await
    }

    pub async fn code(&self, world: &World) -> AuthorizationCode {
        let id = self.request(world).await;
        self.approve(world, &id).await.expect("code")
    }

    pub async fn exchange(
        &self,
        world: &World,
        code: &AuthorizationCode,
    ) -> Result<TokenPair, Error> {
        exchange(
            world,
            &self.client.client_id,
            code,
            VERIFIER,
            URI,
            Some(RESOURCE),
            RESOURCE,
        )
        .await
    }

    pub async fn pair(&self, world: &World) -> TokenPair {
        let code = self.code(world).await;
        self.exchange(world, &code).await.expect("tokens")
    }

    async fn refresh(&self, world: &World, token: &RefreshToken) -> Result<TokenPair, Error> {
        refresh(world, &self.client.client_id, token, None, RESOURCE).await
    }
}

async fn exchange(
    world: &World,
    client_id: &str,
    code: &AuthorizationCode,
    verifier: &str,
    redirect_uri: &str,
    resource: Option<&str>,
    expected: &str,
) -> Result<TokenPair, Error> {
    let code_verifier = &CodeVerifier::new(verifier);
    let request = CodeExchange {
        client_id,
        code,
        code_verifier,
        redirect_uri,
        resource,
    };
    oauth::run(&world.db, async |tx| {
        oauth::exchange_code(tx, request, expected).await
    })
    .await
}

async fn refresh(
    world: &World,
    client_id: &str,
    token: &RefreshToken,
    resource: Option<&str>,
    expected: &str,
) -> Result<TokenPair, Error> {
    oauth::run(&world.db, async |tx| {
        oauth::refresh(tx, client_id, token, resource, expected).await
    })
    .await
}

async fn live(world: &World, token: &Token) -> bool {
    let mut tx = world.tx().await;
    let found = resolve_token(&mut tx, token)
        .await
        .expect("resolve")
        .is_some();
    tx.commit().await.expect("end");
    found
}

fn denied(reason: &str) -> (String, String) {
    ("invalid_grant".to_owned(), reason.to_owned())
}

fn py_exchange(flow: &Flow, code: &str) -> Json {
    json!({"client_id": flow.client.client_id, "code": code, "verifier": VERIFIER, "redirect_uri": URI,
           "resource": RESOURCE, "expected": RESOURCE})
}

#[tokio::test(flavor = "multi_thread")]
async fn a_grant_passes_back_and_forth_between_both_sides() {
    for mut world in worlds().await {
        let flow = flow(&world).await;
        // Registered by Rust, requested by Python, approved by Rust, exchanged by Python.
        let id = world.py("oauth_start", json!({"client_id": flow.client.client_id, "uri": URI,
            "challenge": challenge(VERIFIER), "resource": RESOURCE, "state": "s", "expected": RESOURCE}));
        let id = RequestId::new(id.as_str().expect("id"));
        let code = flow.approve(&world, &id).await.expect("code");
        let pair = world.py("oauth_exchange", py_exchange(&flow, code.expose()));
        let access = Token::new(pair["access"].as_str().expect("access"));
        assert!(live(&world, &access).await);
        // Refreshed by Rust, the new pair by Python, and Python's by Rust.
        let first = RefreshToken::new(pair["refresh"].as_str().expect("refresh"));
        let second = flow.refresh(&world, &first).await.expect("refreshed");
        assert!(!live(&world, &access).await);
        let third = world.py(
            "oauth_refresh",
            json!({"client_id": flow.client.client_id,
            "refresh": second.refresh_token.expose(), "resource": RESOURCE, "expected": RESOURCE}),
        );
        assert!(!live(&world, &second.access_token).await);
        let access = Token::new(third["access"].as_str().expect("access"));
        assert!(live(&world, &access).await);

        // Limited to what was consented to.
        let mut tx = world.tx().await;
        let token = resolve_token(&mut tx, &access)
            .await
            .expect("resolve")
            .expect("token");
        assert_eq!(
            (TokenKind::of(&token), token.is_kiosk),
            (Some(TokenKind::OAuth), false)
        );
        assert_eq!(token.oauth_client_id, Some(flow.client.id));
        assert_eq!(token.name, "OAuth: A client");
        let p = principal_for_token(&mut tx, &token)
            .await
            .expect("principal");
        assert_eq!(p.grants, flow.grants());
        tx.commit().await.expect("end");

        // The first refresh token again, this time at Python: the family dies on both sides.
        let again = world.ask(
            "oauth_refresh",
            json!({"client_id": flow.client.client_id,
            "refresh": first.expose(), "resource": null, "expected": RESOURCE}),
        );
        assert_eq!(
            python_refusal(again),
            denied("Refresh-Token wurde schon benutzt oder widerrufen")
        );
        assert!(!live(&world, &access).await);
        let last = RefreshToken::new(third["refresh"].as_str().expect("refresh"));
        assert_eq!(
            refusal(flow.refresh(&world, &last).await),
            denied("Refresh-Token wurde schon benutzt oder widerrufen")
        );

        // The other way round: approved by Python, exchanged by Rust, reused at Rust.
        let id = flow.request(&world).await;
        let code = world.py(
            "oauth_approve",
            json!({"request": id.expose(), "user_id": flow.user,
            "grants": flow.grants()}),
        );
        let code = AuthorizationCode::new(code.as_str().expect("code"));
        let pair = flow.exchange(&world, &code).await.expect("tokens");
        let found = world.py(
            "resolve_token",
            json!({"token": pair.access_token.expose()}),
        );
        assert_eq!(found["source"], json!("oauth"));
        let newer = world.py(
            "oauth_refresh",
            json!({"client_id": flow.client.client_id,
            "refresh": pair.refresh_token.expose(), "resource": null, "expected": RESOURCE}),
        );
        assert_eq!(
            refusal(flow.exchange(&world, &code).await),
            denied("Code wurde schon eingelöst")
        );
        assert_eq!(
            world.py("resolve_token", json!({"token": newer["access"]})),
            Json::Null
        );

        // Revoked by Python, dead in Rust; revoked by Rust, dead in Python.
        let pair = flow.pair(&world).await;
        world.py("oauth_revoke", json!({"token": pair.access_token.expose()}));
        assert!(!live(&world, &pair.access_token).await);
        assert_eq!(
            refusal(flow.refresh(&world, &pair.refresh_token).await).0,
            "invalid_grant"
        );
        let pair = flow.pair(&world).await;
        let refresh_token = Token::new(pair.refresh_token.expose());
        oauth::run(&world.db, async |tx| {
            oauth::revoke(tx, &refresh_token).await
        })
        .await
        .expect("revoke");
        assert_eq!(
            world.py(
                "resolve_token",
                json!({"token": pair.access_token.expose()})
            ),
            Json::Null
        );

        // No plaintext anywhere.
        let rows: String = [
            "oauth_authorization_code",
            "oauth_authorization_request",
            "oauth_refresh_token",
            "api_token",
        ]
        .map(|table| world.python_rows(table).to_string())
        .concat();
        for secret in [
            id.expose(),
            code.expose(),
            pair.refresh_token.expose(),
            pair.access_token.expose(),
        ] {
            assert!(!rows.contains(secret));
        }
        assert!(rows.contains(&hash_secret(code.expose())));
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn redirect_addresses_and_names_are_judged_as_in_python() {
    for mut world in worlds().await {
        let parts = [
            "http",
            "https",
            "HTTPS",
            "myapp",
            "com.app",
            "javascript",
            "data",
            "file",
            "ftp",
            "1x",
            ":",
            ":",
            "//",
            "//",
            "/",
            "?",
            "#",
            "@",
            "localhost",
            "LOCALHOST",
            "127.0.0.1",
            "[::1]",
            "[::2]",
            "example.test",
            "\\",
            " ",
            "\n",
            "\u{7f}",
            "\u{e4}",
            ":80",
            "x=1",
            "[",
            "]",
            "localhost.",
        ];
        let mut random = Random::new(21);
        let mut uris: Vec<String> = [
            "",
            "https://example.test/cb",
            "http://localhost/cb",
            "http://localhost:1/cb",
            "http://127.0.0.1/",
            "http://[::1]:9/cb",
            "http://example.test/cb",
            "https://a@example.test/",
            "https://a:b@example.test/",
            "https://example.test/#x",
            "https://example.test/#",
            "https:///cb",
            "https://:80/",
            "myapp:/cb",
            "myapp://host/cb",
            "javascript:alert(1)",
            "data:text/html,x",
            "http://evil.example\\@localhost/",
            "http://localhost.evil.example/",
            "http://localhost%00/",
            "x",
            "//localhost/",
            "https://[::1",
            "MYAPP:/x",
        ]
        .map(str::to_owned)
        .to_vec();
        uris.push(format!("https://example.test/{}", "ä".repeat(491)));
        uris.push(format!("https://example.test/{}", "ä".repeat(492)));
        for _ in 0..1500 {
            let count = random.below(8) + 1;
            uris.push(
                (0..count)
                    .map(|_| parts[random.below(parts.len())])
                    .collect(),
            );
        }
        let mut names: Vec<String> = [
            "",
            " ",
            "ok",
            "  ok ",
            "Zwei Wörter",
            "a\u{202e}b",
            "a\u{200b}",
            "a\nb",
            "a\u{a0}b",
            "a\tb",
            "\u{e000}",
            "\u{378}",
            "a\u{2028}b",
            "\u{1f600}",
            "a\u{0}",
            "\u{1c}a",
        ]
        .map(str::to_owned)
        .to_vec();
        names.push("ä".repeat(128));
        names.push("ä".repeat(129));
        let one = [URI.to_owned()];
        let mut cases: Vec<(String, Vec<String>)> = uris
            .into_iter()
            .map(|uri| ("n".to_owned(), vec![uri]))
            .collect();
        cases.extend(names.into_iter().map(|name| (name, one.to_vec())));
        cases.push(("n".to_owned(), Vec::new()));
        cases.push(("n".to_owned(), vec![URI.to_owned(); 10]));
        cases.push(("n".to_owned(), vec![URI.to_owned(); 11]));
        let theirs = world.py("oauth_registrations", json!({"cases": cases}));
        let mut accepted = 0;
        for ((name, uris), theirs) in cases.iter().zip(theirs.as_array().expect("list")) {
            let mut tx = world.db.begin_for_writing().await.expect("begin");
            let mine = oauth::register_client(&mut tx, name, uris).await;
            tx.rollback().await.expect("undo");
            accepted += usize::from(mine.is_ok());
            let mine = match mine {
                Ok(client) => json!(["ok", client.name]),
                Err(_) => json!(refusal(mine)),
            };
            assert_eq!(&mine, theirs, "{name:?} {uris:?}");
        }
        assert!(accepted > 20);
        note(&format!(
            "{:?}: {} registrations judged as in Python, {accepted} accepted",
            world.backend,
            cases.len()
        ));
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn an_equal_address_is_stored_once_and_compared_exactly() {
    for world in worlds().await {
        let uris = [URI, "myapp:/cb", URI].map(str::to_owned);
        let client = oauth::run(&world.db, async |tx| {
            oauth::register_client(tx, "n", &uris).await
        })
        .await
        .expect("client");
        assert_eq!(client.client_id.len(), 32);
        assert_eq!(world.all::<OauthRedirectUri>().await.len(), 2);
        let mut tx = world.tx().await;
        for redirect_uri in [
            "http://localhost:4711/callback/",
            "http://localhost:4711/Callback",
            "http://localhost/callback",
            "myapp:/cb?x",
            "",
        ] {
            let asked = AuthorizationRequest {
                redirect_uri,
                code_challenge: &challenge(VERIFIER),
                resource: RESOURCE,
                state: None,
            };
            let refused = refusal(oauth::start_request(&mut tx, &client, asked, RESOURCE).await);
            assert_eq!(
                refused,
                (
                    "invalid_request".to_owned(),
                    "redirect_uri ist für diesen Client nicht registriert".to_owned()
                ),
                "{redirect_uri}"
            );
        }
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_request_is_refused_for_each_reason() {
    for mut world in worlds().await {
        let flow = flow(&world).await;
        let good = challenge(VERIFIER);
        let long = "s".repeat(513);
        let cases = [
            ("short", RESOURCE, None),
            ("", RESOURCE, None),
            (&"a".repeat(129), RESOURCE, None),
            (&format!("{}=", &good[1..]), RESOURCE, None),
            (&format!("{good}\n"), RESOURCE, None),
            (&good, "https://heating.example/mcp/", None),
            (&good, "https://other.example/mcp", None),
            (&good, RESOURCE, Some(long.as_str())),
            (&good, RESOURCE, Some(&long[..512])),
        ];
        for (code_challenge, resource, state) in cases {
            let mine = refusal(
                flow.request_with(&world, code_challenge, resource, state)
                    .await,
            );
            let theirs = world.ask("oauth_start", json!({"client_id": flow.client.client_id, "uri": URI,
                "challenge": code_challenge, "resource": resource, "state": state, "expected": RESOURCE}));
            assert_eq!(
                mine,
                python_refusal(theirs),
                "{code_challenge:?} {resource}"
            );
        }
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn an_expired_used_or_denied_request_is_gone() {
    for mut world in worlds().await {
        let flow = flow(&world).await;
        let found = async |id: &RequestId| {
            let mut tx = world.tx().await;
            oauth::load_request(&mut tx, id)
                .await
                .expect("load")
                .is_some()
        };
        assert!(!found(&RequestId::new("unknown")).await);
        let id = flow.request(&world).await;
        assert!(found(&id).await);
        assert!(
            !found(&RequestId::new(hash_secret(id.expose()))).await,
            "the stored hash is no key"
        );
        let row = world
            .all::<OauthAuthorizationRequest>()
            .await
            .pop()
            .expect("request");
        assert_eq!(row.request_hash, hash_secret(id.expose()));
        assert_eq!(row.state.as_deref(), Some("a state"));
        world
            .change::<OauthAuthorizationRequest>(row.id, |r| r.expires_at = utcnow())
            .await;
        assert!(!found(&id).await);
        let mut tx = world.tx().await;
        let user = tx
            .get::<User>(flow.user)
            .await
            .expect("read")
            .expect("user");
        let mut expired = row.clone();
        expired.expires_at = utcnow();
        let used = (
            "invalid_request".to_owned(),
            "Die Anfrage ist abgelaufen oder schon verbraucht".to_owned(),
        );
        assert_eq!(
            refusal(oauth::approve(&mut tx, &expired, &user, &flow.grants()).await),
            used
        );
        tx.rollback().await.expect("end");

        // Denied by one side, gone for the other.
        let id = flow.request(&world).await;
        oauth::run(&world.db, async |tx| {
            let request = oauth::load_request(tx, &id).await?.expect("request");
            oauth::deny(tx, &request).await
        })
        .await
        .expect("deny");
        assert!(!found(&id).await);
        let gone = world.ask(
            "oauth_approve",
            json!({"request": id.expose(), "user_id": flow.user, "grants": []}),
        );
        assert_eq!(gone, Ok(Json::Null));
        // Read before somebody else used it up: refusing it now is too late.
        let again = oauth::run(&world.db, async |tx| oauth::deny(tx, &row).await).await;
        assert!(again.is_ok(), "the first answer to this one");
        let again = oauth::run(&world.db, async |tx| oauth::deny(tx, &row).await).await;
        assert_eq!(refusal(again), used);

        // Approved once: a second approval of the same request, read before, fails.
        let id = flow.request(&world).await;
        let mut tx = world.tx().await;
        let request = oauth::load_request(&mut tx, &id)
            .await
            .expect("load")
            .expect("request");
        tx.rollback().await.expect("end");
        flow.approve(&world, &id).await.expect("code");
        let again = oauth::run(&world.db, async |tx| {
            oauth::approve(tx, &request, &user, &flow.grants()).await
        })
        .await;
        assert_eq!(refusal(again), used);
        assert_eq!(world.all::<OauthAuthorizationCode>().await.len(), 1);
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn nobody_consents_to_more_than_they_hold() {
    for world in worlds().await {
        let flow = flow(&world).await;
        let id = flow.request(&world).await;
        for (code, zone) in [
            ("user.manage", None),
            ("setpoint.write", None),
            ("setpoint.write", Some(4711)),
        ] {
            let refused = oauth::run(&world.db, async |tx| {
                let request = oauth::load_request(tx, &id).await?.expect("request");
                let user = tx.get::<User>(flow.user).await?.expect("user");
                oauth::approve(tx, &request, &user, &[(code.to_owned(), zone)].into()).await
            })
            .await;
            assert_eq!(
                refused.map(|_| ()).unwrap_err(),
                Error::Forbidden(format!("a kann das Recht {code} nicht weitergeben"))
            );
        }
        assert!(world.all::<OauthAuthorizationCode>().await.is_empty());
        assert!(
            flow.approve(&world, &id).await.is_ok(),
            "a refusal does not use the request up"
        );
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_code_is_refused_and_used_up_for_each_reason() {
    for mut world in worlds().await {
        let flow = flow(&world).await;
        let other = oauth::run(&world.db, async |tx| {
            oauth::register_client(tx, "other", &[URI.to_owned()]).await
        })
        .await
        .expect("client");
        let id = flow.client.client_id.as_str();
        let wrong = "another-verifier-another-verifier-another-verifier";
        let elsewhere = "https://other.example/mcp";
        let unknown = "Code unbekannt oder gehört einem anderen Client";
        // Client, verifier, redirect, resource, what the server is now, error, reason, used up.
        let cases = [
            (
                "nobody",
                VERIFIER,
                URI,
                Some(RESOURCE),
                RESOURCE,
                "invalid_grant",
                unknown,
                false,
            ),
            (
                &other.client_id,
                VERIFIER,
                URI,
                Some(RESOURCE),
                RESOURCE,
                "invalid_grant",
                unknown,
                false,
            ),
            (
                id,
                VERIFIER,
                "http://localhost/",
                Some(RESOURCE),
                RESOURCE,
                "invalid_grant",
                "redirect_uri weicht von der Anfrage ab",
                true,
            ),
            (
                id,
                VERIFIER,
                URI,
                Some(elsewhere),
                RESOURCE,
                "invalid_target",
                "resource weicht von der Anfrage ab",
                true,
            ),
            (
                id,
                VERIFIER,
                URI,
                None,
                elsewhere,
                "invalid_target",
                "resource ist nicht mehr dieser MCP-Server",
                true,
            ),
            (
                id,
                wrong,
                URI,
                None,
                RESOURCE,
                "invalid_grant",
                "PKCE-Prüfung fehlgeschlagen",
                true,
            ),
            (
                id,
                "",
                URI,
                None,
                RESOURCE,
                "invalid_grant",
                "PKCE-Prüfung fehlgeschlagen",
                true,
            ),
            (
                id,
                "short",
                URI,
                None,
                RESOURCE,
                "invalid_grant",
                "PKCE-Prüfung fehlgeschlagen",
                true,
            ),
            (
                id,
                &"ä".repeat(50),
                URI,
                None,
                RESOURCE,
                "invalid_grant",
                "PKCE-Prüfung fehlgeschlagen",
                true,
            ),
            (
                id,
                &challenge(VERIFIER),
                URI,
                None,
                RESOURCE,
                "invalid_grant",
                "PKCE-Prüfung fehlgeschlagen",
                true,
            ),
        ];
        for (client_id, verifier, redirect_uri, resource, expected, error, reason, used) in cases {
            let code = flow.code(&world).await;
            let mine = exchange(
                &world,
                client_id,
                &code,
                verifier,
                redirect_uri,
                resource,
                expected,
            )
            .await;
            assert_eq!(refusal(mine), (error.to_owned(), reason.to_owned()));
            let second = flow.code(&world).await;
            let theirs = world.ask("oauth_exchange", json!({"client_id": client_id, "code": second.expose(),
                "verifier": verifier, "redirect_uri": redirect_uri, "resource": resource, "expected": expected}));
            assert_eq!(
                python_refusal(theirs),
                (error.to_owned(), reason.to_owned())
            );
            let right = flow.exchange(&world, &code).await;
            assert_eq!(right.is_err(), used, "{reason}");
        }
        assert_eq!(
            refusal(
                flow.exchange(&world, &AuthorizationCode::new("nonsense"))
                    .await
            ),
            denied(unknown)
        );

        let code = flow.code(&world).await;
        let row = world
            .all::<OauthAuthorizationCode>()
            .await
            .pop()
            .expect("code")
            .id;
        world
            .change::<OauthAuthorizationCode>(row, |c| c.expires_at = utcnow())
            .await;
        assert_eq!(
            refusal(flow.exchange(&world, &code).await),
            denied("Code ist abgelaufen")
        );
        assert!(
            world
                .get::<OauthAuthorizationCode>(row)
                .await
                .consumed_at
                .is_some()
        );

        let code = flow.code(&world).await;
        world
            .change::<User>(flow.user, |u| u.is_active = false)
            .await;
        assert_eq!(
            refusal(flow.exchange(&world, &code).await),
            denied("Nutzer nicht mehr aktiv")
        );
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_code_used_twice_revokes_what_it_issued() {
    for world in worlds().await {
        let flow = flow(&world).await;
        let bystander = flow.pair(&world).await;
        let code = flow.code(&world).await;
        let first = flow.exchange(&world, &code).await.expect("tokens");
        assert_eq!(first.expires_in, 3600);
        let second = flow
            .refresh(&world, &first.refresh_token)
            .await
            .expect("refreshed");
        assert_eq!(
            refusal(flow.exchange(&world, &code).await),
            denied("Code wurde schon eingelöst")
        );
        assert!(!live(&world, &second.access_token).await);
        assert_eq!(
            refusal(flow.refresh(&world, &second.refresh_token).await).0,
            "invalid_grant"
        );
        assert!(live(&world, &bystander.access_token).await);
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_refresh_is_refused_for_each_reason() {
    for mut world in worlds().await {
        let flow = flow(&world).await;
        let id = flow.client.client_id.clone();
        let other = oauth::run(&world.db, async |tx| {
            oauth::register_client(tx, "other", &[URI.to_owned()]).await
        })
        .await
        .expect("client");
        let unknown = "Refresh-Token unbekannt oder gehört einem anderen Client";
        let newest = async || world.all::<OauthRefreshToken>().await.pop().expect("token");

        let pair = flow.pair(&world).await;
        let token = &pair.refresh_token;
        for client in [other.client_id.as_str(), "nobody"] {
            assert_eq!(
                refusal(refresh(&world, client, token, None, RESOURCE).await),
                denied(unknown)
            );
        }
        let nonsense = RefreshToken::new("nonsense");
        assert_eq!(
            refusal(flow.refresh(&world, &nonsense).await),
            denied(unknown)
        );
        // An access token is no refresh token.
        let access = RefreshToken::new(pair.access_token.expose());
        assert_eq!(
            refusal(flow.refresh(&world, &access).await),
            denied(unknown)
        );
        assert_eq!(
            refusal(refresh(&world, &id, token, Some("https://x.example"), RESOURCE).await),
            (
                "invalid_target".to_owned(),
                "resource ist nicht dieser MCP-Server".to_owned()
            )
        );
        let row = newest().await;
        world
            .change::<OauthRefreshToken>(row.id, |r| r.expires_at = utcnow())
            .await;
        assert_eq!(
            refusal(flow.refresh(&world, token).await),
            denied("Refresh-Token ist abgelaufen")
        );
        world
            .change::<OauthRefreshToken>(row.id, |r| r.expires_at = seconds_from_now(60))
            .await;

        // Used once and expired since: still a reuse, so the successor dies with it.
        let used = flow.pair(&world).await;
        let old = newest().await;
        flow.refresh(&world, &used.refresh_token)
            .await
            .expect("first use");
        let successor = newest().await;
        world
            .change::<OauthRefreshToken>(old.id, |r| r.expires_at = utcnow())
            .await;
        assert_eq!(
            refusal(flow.refresh(&world, &used.refresh_token).await),
            denied("Refresh-Token wurde schon benutzt oder widerrufen")
        );
        let successor = world.get::<OauthRefreshToken>(successor.id).await;
        assert!(successor.revoked_at.is_some());
        let pair = flow.pair(&world).await;
        let token = &pair.refresh_token;
        let row = newest().await;

        world
            .change::<User>(flow.user, |u| u.is_active = false)
            .await;
        let gone = "Nutzer oder ursprüngliches Token nicht mehr vorhanden";
        assert_eq!(refusal(flow.refresh(&world, token).await), denied(gone));
        world
            .change::<User>(flow.user, |u| u.is_active = true)
            .await;
        world
            .change::<OauthRefreshToken>(row.id, |r| r.api_token_id = None)
            .await;
        assert_eq!(refusal(flow.refresh(&world, token).await), denied(gone));
        world
            .change::<OauthRefreshToken>(row.id, |r| r.api_token_id = row.api_token_id)
            .await;

        world
            .change::<ApiToken>(row.api_token_id.expect("id"), |t| {
                t.revoked_at = Some(utcnow())
            })
            .await;
        let by_hand = refusal(flow.refresh(&world, token).await);
        assert_eq!(by_hand, denied("Das Token dieser Sitzung wurde widerrufen"));
        assert!(newest().await.revoked_at.is_some());
        assert_eq!(
            refusal(flow.refresh(&world, token).await),
            denied("Refresh-Token wurde schon benutzt oder widerrufen")
        );

        let pair = flow.pair(&world).await;
        let row = newest().await;
        for grant in world
            .all::<ApiTokenPermission>()
            .await
            .iter()
            .filter(|g| Some(g.api_token_id) == row.api_token_id)
        {
            let mut tx = world.tx().await;
            tx.delete(grant).await.expect("delete");
            tx.commit().await.expect("commit");
        }
        let theirs = world.ask(
            "oauth_refresh",
            json!({"client_id": id, "refresh": pair.refresh_token.expose(),
            "resource": null, "expected": RESOURCE}),
        );
        assert_eq!(
            python_refusal(theirs),
            denied("Dem Nutzer ist keines der vergebenen Rechte geblieben")
        );
        world
            .change::<OauthRefreshToken>(row.id, |r| r.revoked_at = None)
            .await;
        world
            .change::<ApiToken>(row.api_token_id.expect("id"), |t| t.revoked_at = None)
            .await;
        assert_eq!(
            refusal(flow.refresh(&world, &pair.refresh_token).await),
            denied("Dem Nutzer ist keines der vergebenen Rechte geblieben")
        );
        assert!(!live(&world, &pair.access_token).await);
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_code_drops_what_the_owner_lost_before_it_was_exchanged() {
    for world in worlds().await {
        let flow = flow(&world).await;
        let codes = [flow.code(&world).await, flow.code(&world).await];
        for (code, lost) in codes.iter().zip(["setpoint.write", "zone.read"]) {
            let permission = world.permission_id(lost).await;
            for grant in world.all::<GroupPermission>().await {
                if grant.permission_id == permission {
                    let mut tx = world.tx().await;
                    tx.delete(&grant).await.expect("delete");
                    tx.commit().await.expect("commit");
                }
            }
            let exchanged = flow.exchange(&world, code).await;
            if lost == "setpoint.write" {
                exchanged.expect("the right that is left");
                assert_eq!(world.all::<ApiTokenPermission>().await.len(), 1);
            } else {
                assert_eq!(
                    refusal(exchanged),
                    denied("Dem Nutzer ist keines der vergebenen Rechte geblieben")
                );
            }
        }
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_refresh_drops_what_the_owner_lost() {
    for world in worlds().await {
        let flow = flow(&world).await;
        let pair = flow.pair(&world).await;
        let lost = world.permission_id("setpoint.write").await;
        for grant in world
            .all::<GroupPermission>()
            .await
            .iter()
            .filter(|g| g.permission_id == lost)
        {
            let mut tx = world.tx().await;
            tx.delete(grant).await.expect("delete");
            tx.commit().await.expect("commit");
        }
        flow.refresh(&world, &pair.refresh_token)
            .await
            .expect("refreshed");
        let token = world.all::<ApiToken>().await.pop().expect("token");
        let rows = world.all::<ApiTokenPermission>().await;
        assert_eq!(
            rows.iter().filter(|g| g.api_token_id == token.id).count(),
            1
        );
    }
}

/// Both at once, again and again: exactly one may win, and then the family is dead.
async fn race<T>(
    world: &World,
    attempt: impl AsyncFn() -> Result<T, Error>,
    reason: &str,
) -> Vec<T> {
    let mut winners = Vec::new();
    let (a, b, c) = tokio::join!(attempt(), attempt(), attempt());
    for result in [a, b, c] {
        match result {
            Ok(won) => winners.push(won),
            Err(_) => assert_eq!(refusal(result), denied(reason), "{:?}", world.backend),
        }
    }
    assert_eq!(winners.len(), 1, "{:?}", world.backend);
    winners
}

#[tokio::test(flavor = "multi_thread")]
async fn of_simultaneous_uses_one_wins_and_its_tokens_are_revoked() {
    for world in worlds().await {
        let flow = flow(&world).await;
        for _ in 0..8 {
            let code = flow.code(&world).await;
            let won = race(
                &world,
                async || flow.exchange(&world, &code).await,
                "Code wurde schon eingelöst",
            )
            .await;
            assert!(!live(&world, &won[0].access_token).await);
            let pair = flow.pair(&world).await;
            let won = race(
                &world,
                async || flow.refresh(&world, &pair.refresh_token).await,
                "Refresh-Token wurde schon benutzt oder widerrufen",
            )
            .await;
            assert!(!live(&world, &won[0].access_token).await);
        }
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn revoking_reaches_oauth_tokens_only() {
    for world in worlds().await {
        let flow = flow(&world).await;
        let revoke = async |plaintext: &str| {
            let token = Token::new(plaintext);
            oauth::run(&world.db, async |tx| oauth::revoke(tx, &token).await)
                .await
                .expect("silent");
        };
        let owner = world.get::<User>(flow.user).await;
        let mut tx = world.tx().await;
        let grants = [("zone.read".to_owned(), None)];
        let (row, bearer) = issue_token(&mut tx, &owner, "t", &grants, None, false)
            .await
            .expect("token");
        let refused = oauth::revoke_access_token(&mut tx, &row).await;
        assert_eq!(
            refused,
            Err(Error::Internal("only OAuth tokens are revoked here"))
        );
        tx.commit().await.expect("commit");
        for harmless in ["", "nonsense", "tctl_a_b", bearer.expose()] {
            revoke(harmless).await;
        }
        assert!(live(&world, &bearer).await);

        let pair = flow.pair(&world).await;
        revoke(pair.access_token.expose()).await;
        assert!(!live(&world, &pair.access_token).await);
        assert_eq!(
            refusal(flow.refresh(&world, &pair.refresh_token).await).0,
            "invalid_grant"
        );

        // Without a refresh token beside it.
        let pair = flow.pair(&world).await;
        let mut tx = world.tx().await;
        let all = thermoctl_db::Query::<OauthRefreshToken>::new();
        tx.delete_where(all).await.expect("delete");
        tx.commit().await.expect("commit");
        revoke(pair.access_token.expose()).await;
        assert!(!live(&world, &pair.access_token).await);
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn an_account_loses_everything_but_its_kiosk_tokens() {
    for mut world in worlds().await {
        for by_python in [false, true] {
            let zone = world.zone(&format!("z{by_python}")).await;
            let user = world
                .user(
                    &format!("u{by_python}"),
                    &[("zone.read", None), ("setpoint.write", None)],
                )
                .await;
            let client = oauth::run(&world.db, async |tx| {
                oauth::register_client(tx, "c", &[URI.to_owned()]).await
            })
            .await
            .expect("client");
            let flow = Flow { user, zone, client };
            let pair = flow.pair(&world).await;
            let code = flow.code(&world).await;
            let owner = world.get::<User>(user).await;
            let mut tx = world.tx().await;
            let grants = [("zone.read".to_owned(), None)];
            let (_, bearer) = issue_token(&mut tx, &owner, "t", &grants, None, false)
                .await
                .expect("token");
            let (_, kiosk) = issue_token(&mut tx, &owner, "t", &grants, None, true)
                .await
                .expect("token");
            tx.commit().await.expect("commit");
            let count = if by_python {
                world
                    .py("oauth_revoke_account", json!({"user_id": user}))
                    .as_u64()
                    .expect("count")
            } else {
                let count = oauth::run(&world.db, async |tx| {
                    oauth::revoke_account_access(tx, user).await
                })
                .await;
                count.expect("count") as u64
            };
            assert_eq!(count, 1);
            assert!(!live(&world, &pair.access_token).await);
            assert!(!live(&world, &bearer).await);
            assert!(live(&world, &kiosk).await);
            assert_eq!(
                refusal(flow.exchange(&world, &code).await),
                denied("Code wurde schon eingelöst")
            );
        }
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn public_endpoints_cannot_fill_the_tables() {
    for world in worlds().await {
        let flow = flow(&world).await;
        let mut tx = world.db.begin_for_writing().await.expect("begin");
        for n in 0..MAX_PENDING_REQUESTS_PER_CLIENT {
            let mut row = OauthAuthorizationRequest::new(
                format!("{n}"),
                flow.client.id,
                URI.into(),
                "c".into(),
                RESOURCE.into(),
                seconds_from_now(60),
            );
            // One of them does not count.
            row.expires_at = if n == 0 { utcnow() } else { row.expires_at };
            tx.insert(&row).await.expect("insert");
        }
        for n in 1..MAX_UNUSED_CLIENTS {
            tx.insert(&OauthClient::new(format!("{n}"), "n".into()))
                .await
                .expect("insert");
        }
        tx.commit().await.expect("commit");
        flow.request(&world).await;
        let full = flow
            .request_with(&world, &challenge(VERIFIER), RESOURCE, None)
            .await;
        assert_eq!(
            refusal(full),
            (
                "temporarily_unavailable".to_owned(),
                "Zu viele offene Anfragen für diesen Client".to_owned()
            )
        );
        let register = async || {
            let uris = [URI.to_owned()];
            refusal(
                oauth::run(&world.db, async |tx| {
                    oauth::register_client(tx, "n", &uris).await
                })
                .await,
            )
            .0
        };
        assert_eq!(register().await, "temporarily_unavailable");
        world
            .change::<OauthClient>(flow.client.id, |c| c.last_used_at = Some(utcnow()))
            .await;
        assert_eq!(register().await, "ok");
        assert_eq!(register().await, "temporarily_unavailable");
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn cleaning_up_removes_only_what_is_dead_as_in_python() {
    for mut world in worlds().await {
        let mut left = Vec::new();
        for by_python in [false, true] {
            let user = world.user(&format!("u{by_python}"), &[]).await;
            let (old, recent) = (seconds_from_now(-90_000), seconds_from_now(-3600));
            let mut ids = Vec::new();
            for n in 0..7 {
                let mut client = OauthClient::new(format!("{by_python}{n}"), "n".into());
                client.created_at = if n == 0 { recent } else { old };
                client.last_used_at = (n == 1).then_some(old);
                ids.push(world.insert(&client).await);
            }
            // 0 too young, 1 used, 2 has a request, 3 a code, 4 a refresh token, 5 a dead request, 6 nothing.
            for (client, expires) in [(2, recent), (5, old)] {
                let hash = format!("{by_python}{client}");
                world
                    .insert(&OauthAuthorizationRequest::new(
                        hash,
                        ids[client],
                        "u".into(),
                        "c".into(),
                        "r".into(),
                        expires,
                    ))
                    .await;
            }
            for (client, expires) in [(3, recent), (1, old)] {
                let hash = format!("{by_python}{client}");
                world
                    .insert(&OauthAuthorizationCode::new(
                        hash,
                        ids[client],
                        user,
                        "u".into(),
                        "c".into(),
                        "r".into(),
                        expires,
                    ))
                    .await;
            }
            let keep = world
                .insert(&OauthRefreshToken::new(
                    format!("{by_python}a"),
                    "f".into(),
                    ids[4],
                    user,
                    recent,
                ))
                .await;
            world
                .insert(&OauthRefreshToken::new(
                    format!("{by_python}b"),
                    "f".into(),
                    ids[1],
                    user,
                    old,
                ))
                .await;
            let mut replaced =
                OauthRefreshToken::new(format!("{by_python}c"), "f".into(), ids[1], user, old);
            replaced.replaced_by_id = Some(keep);
            world.insert(&replaced).await;
            let removed = if by_python {
                world.py("oauth_purge", json!({})).as_u64().expect("count")
            } else {
                oauth::run(&world.db, async |tx| oauth::purge_expired(tx).await)
                    .await
                    .expect("purge")
            };
            assert_eq!(removed, 5);
            let clients = world.all::<OauthClient>().await;
            let mine: Vec<char> = clients
                .iter()
                .filter(|c| c.client_id.starts_with(&by_python.to_string()))
                .filter_map(|c| c.client_id.chars().last())
                .collect();
            left.push((mine, world.all::<OauthRefreshToken>().await.len()));
        }
        assert_eq!(left[0].0, ['0', '1', '2', '3', '4']);
        assert_eq!(left[0].0, left[1].0);
        assert_eq!((left[0].1, left[1].1), (2, 4));
        world.end().await;
    }
}

#[tokio::test]
async fn the_log_names_events_and_reasons_but_no_secret() {
    for world in worlds().await {
        let flow = flow(&world).await;
        let (pair, code) = {
            let code = flow.code(&world).await;
            (flow.exchange(&world, &code).await.expect("tokens"), code)
        };
        let (_, lines) = logged(async {
            let _ = flow.exchange(&world, &code).await;
            let next = flow.pair(&world).await;
            let next = flow
                .refresh(&world, &next.refresh_token)
                .await
                .expect("refreshed");
            let token = next.access_token.clone();
            oauth::run(&world.db, async |tx| oauth::revoke(tx, &token).await)
                .await
                .expect("revoke");
        })
        .await;
        let events: Vec<(&str, &str)> = lines
            .iter()
            .map(|l: &Logged| (l["event"].as_str(), l["outcome"].as_str()))
            .collect();
        assert_eq!(
            events,
            [
                ("oauth.token.code", "denied"),
                ("oauth.authorize", "pending"),
                ("oauth.approve", "ok"),
                ("oauth.token.code", "ok"),
                ("oauth.token.refresh", "ok"),
                ("oauth.revoke", "ok"),
            ]
        );
        assert_eq!(lines[0]["reason"], "Code wurde schon eingelöst");
        assert_eq!(lines[0]["client_id"], flow.client.client_id);
        assert_eq!(lines[3]["user_id"], flow.user.to_string());
        assert_eq!(lines[3]["key_prefix"].len(), 8);
        let text = format!("{lines:?} {pair:?} {code:?}");
        for secret in [
            pair.access_token.expose(),
            pair.refresh_token.expose(),
            code.expose(),
        ] {
            assert!(!text.contains(secret));
        }
    }
}
