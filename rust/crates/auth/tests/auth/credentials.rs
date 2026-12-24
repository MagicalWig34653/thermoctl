//! Passwords, sessions, API and kiosk tokens, each made on one side and used on the other.

use serde_json::{Value as Json, json};
use thermoctl_auth::authz::{has_permission, principal_for_token};
use thermoctl_auth::bearer::{Entrance, McpGate};
use thermoctl_auth::kiosk::{issue_kiosk_token, kiosk_principal, kiosk_scope, redeem};
use thermoctl_auth::oauth_http::Endpoints;
use thermoctl_auth::passwords::{hash_password, verify_password};
use thermoctl_auth::secret::{
    AuthorizationCode, CodeVerifier, CsrfToken, Password, RefreshToken, RequestId, SecretKey,
    SessionSecret, SetupCode, Token, hash_secret,
};
use thermoctl_auth::sessions::{
    DEFAULT_SESSION_LIFETIME_S, Device, create_session, resolve_session, revoke_all_sessions,
    session_lifetime_s, sign_out, signed_in,
};
use thermoctl_auth::setup::{self, SetupRequest};
use thermoctl_auth::tokens::{TokenKind, issue_token, resolve_token, revoke_token};
use thermoctl_auth::{Error, UiProfile};
use thermoctl_db::models::{AccessGroup, ApiToken, Session, SetpointMode, Setting, User};
use thermoctl_db::utcnow;

use crate::common::{
    Backend, Python, World, api_token, python_interpreter, seconds_from_now, worlds,
};

const LONG: &str = "correct horse battery";

#[tokio::test(flavor = "multi_thread")]
async fn a_password_hash_works_on_both_sides() {
    let Some(interpreter) = python_interpreter() else {
        return;
    };
    let mut python = Python::start(&interpreter);
    for plaintext in [
        LONG,
        "äöüß€𝄞 zwölf Zeichen",
        "            ",
        "x\u{0}y with a NUL inside",
    ] {
        let password = Password::new(plaintext);
        let mine = hash_password(&password).await.expect("hash");
        assert!(
            mine.starts_with("$argon2id$v=19$m=65536,t=3,p=4$"),
            "{mine}"
        );
        assert!(!mine.contains(plaintext));
        assert_eq!(
            python.call("verify_password", json!([plaintext, mine])),
            json!(true)
        );
        assert_eq!(
            python.call("verify_password", json!(["wrong password", mine])),
            json!(false)
        );
        let theirs = python.call("hash_password", json!(plaintext));
        let theirs = theirs.as_str().expect("hash");
        assert!(verify_password(&password, theirs).await);
        assert!(!verify_password(&Password::new("wrong password"), theirs).await);
        assert_eq!(mine.len(), theirs.len());
        assert_ne!(mine, theirs);
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn eleven_characters_are_too_few_and_twelve_enough() {
    let refused = hash_password(&Password::new("ääääääääääa")).await;
    assert_eq!(
        refused,
        Err(Error::Refused(
            "Das Passwort muss mindestens 12 Zeichen haben.".to_owned()
        ))
    );
    assert!(hash_password(&Password::new("ääääääääääab")).await.is_ok());
}

#[tokio::test(flavor = "multi_thread")]
async fn a_broken_hash_never_verifies() {
    let good = hash_password(&Password::new(LONG)).await.expect("hash");
    let cut = &good[..good.len() - 5];
    let zero_cost = good.replace("t=3", "t=0");
    for hash in [
        "",
        "nonsense",
        "$argon2id$",
        "$2b$12$abcdefghijklmnopqrstuv",
        cut,
        &zero_cost,
    ] {
        assert!(!verify_password(&Password::new(LONG), hash).await, "{hash}");
    }
}

#[test]
fn no_secret_is_printed() {
    let secret = "do-not-print-me";
    let printed = [
        format!("{:?}", Password::new(secret)),
        format!("{:?}", SecretKey::new(secret)),
        format!("{:?}", SessionSecret::new(secret)),
        format!("{:?}", Token::new(secret)),
        format!("{:?}", RefreshToken::new(secret)),
        format!("{:?}", RequestId::new(secret)),
        format!("{:?}", AuthorizationCode::new(secret)),
        format!("{:?}", CodeVerifier::new(secret)),
        format!("{:?}", SetupCode::new(secret)),
        format!("{:?}", CsrfToken::new(secret)),
    ];
    for text in printed {
        assert!(text.ends_with("(<redacted>)"), "{text}");
        assert!(!text.contains(secret));
    }
}

async fn start(world: &World, user_id: i64, lifetime: i64) -> (i64, SessionSecret) {
    let mut tx = world.tx().await;
    let device = Device {
        user_agent: Some("a browser".to_owned()),
        ip: Some("192.0.2.1".to_owned()),
    };
    let made = create_session(&mut tx, user_id, lifetime, &device)
        .await
        .expect("session");
    tx.commit().await.expect("commit");
    made
}

async fn is_live(world: &World, secret: &SessionSecret) -> bool {
    let mut tx = world.tx().await;
    resolve_session(&mut tx, secret, true)
        .await
        .expect("resolve")
        .is_some()
}

#[tokio::test(flavor = "multi_thread")]
async fn a_session_is_accepted_limited_and_ended_on_both_sides() {
    for mut world in worlds().await {
        let user = world.user("a", &[("zone.read", None)]).await;

        let made = world.py(
            "create_session",
            json!({"user_id": user, "lifetime": 600, "ip": "::1"}),
        );
        let (theirs, plaintext) = (
            made[0].as_i64().expect("id"),
            made[1].as_str().expect("secret"),
        );
        let secret = SessionSecret::new(plaintext);
        let request = signed_in(&world.db, Some(&secret))
            .await
            .expect("signed in");
        assert_eq!((request.session_id, request.user.id), (theirs, user));
        assert!(has_permission(&request.principal, "zone.read", None));
        request.finish(Ok(())).await.expect("commit");
        assert!(!world.python_rows("session").to_string().contains(plaintext));

        let (mine, own) = start(&world, user, 600).await;
        let cookie = json!({"cookie": own.expose()});
        assert_eq!(
            world.py("resolve_session", cookie.clone())["id"],
            json!(mine)
        );
        let row = world.get::<Session>(mine).await;
        assert_eq!(row.token_hash, hash_secret(own.expose()));
        assert_eq!(
            world.python.call("hash_secret", json!(own.expose())),
            json!(row.token_hash)
        );
        assert_eq!(row.ip_address.as_deref(), Some("192.0.2.1"));

        // Rust ends both, Python refuses both; then the other way round.
        sign_out(&world.db, Some(&own)).await.expect("sign out");
        assert_eq!(world.py("resolve_session", cookie), Json::Null);
        assert!(is_live(&world, &secret).await);
        assert_eq!(
            world.py("revoke_all_sessions", json!({"user_id": user})),
            json!(1)
        );
        assert!(!is_live(&world, &secret).await);
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_session_ends_exactly_when_its_time_is_over() {
    for mut world in worlds().await {
        let user = world.user("a", &[]).await;
        let (id, secret) = start(&world, user, 600).await;
        assert!(is_live(&world, &secret).await);
        world
            .change::<Session>(id, |s| s.expires_at = utcnow())
            .await;
        assert!(!is_live(&world, &secret).await);
        assert_eq!(
            world.py("resolve_session", json!({"cookie": secret.expose()})),
            Json::Null
        );
        assert_eq!(
            signed_in(&world.db, Some(&secret)).await.err(),
            Some(Error::NotSignedIn)
        );
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn every_reason_not_to_be_signed_in_gets_the_same_answer() {
    for world in worlds().await {
        let refused = async |cookie: Option<&SessionSecret>| {
            let error = signed_in(&world.db, cookie).await.err().expect("refused");
            assert_eq!(error, Error::NotSignedIn);
            assert_eq!(error.to_string(), "Nicht angemeldet");
        };
        let user = world.user("a", &[("zone.read", None)]).await;
        let (id, secret) = start(&world, user, 600).await;
        refused(None).await;
        refused(Some(&SessionSecret::new(""))).await;
        refused(Some(&SessionSecret::new("unknown"))).await;
        // The stored hash itself is no key.
        refused(Some(&SessionSecret::new(hash_secret(secret.expose())))).await;
        world.change::<User>(user, |u| u.is_active = false).await;
        refused(Some(&secret)).await;
        world.change::<User>(user, |u| u.is_active = true).await;
        assert!(signed_in(&world.db, Some(&secret)).await.is_ok());
        world
            .change::<Session>(id, |s| s.revoked_at = Some(utcnow()))
            .await;
        refused(Some(&secret)).await;
        // Signing out with a dead or without a cookie is no error.
        sign_out(&world.db, Some(&secret)).await.expect("sign out");
        sign_out(&world.db, None).await.expect("sign out");
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn the_time_stamp_is_written_once_a_minute() {
    for world in worlds().await {
        let user = world.user("a", &[]).await;
        let (id, secret) = start(&world, user, 600).await;
        for (age, written) in [(58, false), (61, true)] {
            let old = seconds_from_now(-age);
            world.change::<Session>(id, |s| s.last_seen_at = old).await;
            let before = world.get::<Session>(id).await.last_seen_at;
            let mut tx = world.tx().await;
            resolve_session(&mut tx, &secret, true)
                .await
                .expect("resolve");
            tx.commit().await.expect("commit");
            let after = world.get::<Session>(id).await.last_seen_at;
            assert_eq!(after != before, written, "{age}");
        }
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_request_works_while_somebody_else_holds_the_write_lock() {
    for world in worlds().await {
        if world.backend == Backend::MariaDb {
            continue;
        }
        let user = world.user("a", &[]).await;
        let (id, secret) = start(&world, user, 600).await;
        world
            .change::<Session>(id, |s| s.last_seen_at = seconds_from_now(-120))
            .await;
        let writer = world.db.begin_for_writing().await.expect("lock");
        let request = signed_in(&world.db, Some(&secret))
            .await
            .expect("signed in");
        assert_eq!(request.session_id, id);
        writer.rollback().await.expect("release");
    }
}

/// Strangers must not queue up among those who write, the control loop for example.
#[tokio::test(flavor = "multi_thread")]
async fn a_refused_stranger_does_not_wait_for_the_write_lock() {
    for world in worlds().await {
        if world.backend == Backend::MariaDb {
            continue;
        }
        world.user("a", &[]).await;
        let gate = McpGate {
            resource_metadata_url: "https://heating.example/metadata".into(),
            allowed_origin: "https://heating.example".into(),
        };
        let endpoints = Endpoints::new("https://heating.example/mcp", "https://heating.example");
        let (password, code) = (Password::new("long enough pw"), SetupCode::new("invented"));
        let setup = SetupRequest {
            username: "b",
            display_name: "b",
            password: &password,
            timezone: "UTC",
            setup_token: &code,
        };
        let writer = world.db.begin_for_writing().await.expect("lock");
        let started = std::time::Instant::now();
        let entrance = gate
            .enter(&world.db, None, Some("Bearer tctl_0_invented"))
            .await;
        assert!(matches!(entrance, Ok(Entrance::Refused(reply)) if reply.status == 401));
        let page = endpoints
            .authorize(&world.db, "client_id=invented")
            .await
            .expect("page");
        assert_eq!(page.status, 400);
        let closed = setup::complete(&world.db, setup).await;
        assert!(matches!(closed, Err(Error::Denied(refusal)) if refusal.status == 404));
        assert!(started.elapsed() < std::time::Duration::from_secs(2));
        writer.rollback().await.expect("release");
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn ending_all_sessions_spares_one_and_counts_live_ones() {
    for world in worlds().await {
        let user = world.user("a", &[]).await;
        let other = world.user("b", &[]).await;
        let (keep, kept) = start(&world, user, 600).await;
        let (_, second) = start(&world, user, 600).await;
        let (expired, _) = start(&world, user, 600).await;
        let (_, foreign) = start(&world, other, 600).await;
        world
            .change::<Session>(expired, |s| s.expires_at = seconds_from_now(-1))
            .await;
        let mut tx = world.tx().await;
        assert_eq!(revoke_all_sessions(&mut tx, user, Some(keep)).await, Ok(1));
        tx.commit().await.expect("commit");
        assert!(is_live(&world, &kept).await);
        assert!(!is_live(&world, &second).await);
        assert!(is_live(&world, &foreign).await);
        let mut tx = world.tx().await;
        assert_eq!(revoke_all_sessions(&mut tx, user, None).await, Ok(1));
        tx.commit().await.expect("commit");
        assert!(!is_live(&world, &kept).await);
        assert_eq!(world.get::<Session>(expired).await.revoked_at, None);
    }
}

pub async fn settings(world: &World) {
    let mode = SetpointMode::new("frost".to_owned(), "Frost".to_owned());
    let mode = world.insert(&mode).await;
    world.insert(&Setting::new(mode)).await;
}

#[tokio::test(flavor = "multi_thread")]
async fn the_lifetime_comes_from_the_settings() {
    for world in worlds().await {
        let lifetime = async || session_lifetime_s(&mut world.tx().await).await;
        assert_eq!(lifetime().await, Ok(1_209_600));
        assert_eq!(DEFAULT_SESSION_LIFETIME_S, 1_209_600);
        settings(&world).await;
        world
            .change::<Setting>(1, |s| s.session_lifetime_seconds = 77)
            .await;
        assert_eq!(lifetime().await, Ok(77));
    }
}

async fn holder(world: &World, token: &str) -> Option<ApiToken> {
    let mut tx = world.tx().await;
    let found = resolve_token(&mut tx, &Token::new(token))
        .await
        .expect("resolve");
    tx.commit().await.expect("commit");
    found
}

#[tokio::test(flavor = "multi_thread")]
async fn a_token_is_accepted_limited_and_revoked_on_both_sides() {
    for mut world in worlds().await {
        let zone = world.zone("bad").await;
        let user = world
            .user("a", &[("zone.read", None), ("setpoint.write", Some(zone))])
            .await;
        let owner = world.get::<User>(user).await;

        let wanted = json!([["zone.read", zone], ["setpoint.write", zone]]);
        let made = world.py(
            "issue_token",
            json!({"user_id": user, "name": "py", "grants": wanted}),
        );
        let theirs = made[1].as_str().expect("token").to_owned();
        let token = holder(&world, &theirs).await.expect("token");
        assert_eq!(TokenKind::of(&token), Some(TokenKind::Bearer));
        let mut tx = world.tx().await;
        let p = principal_for_token(&mut tx, &token)
            .await
            .expect("principal");
        tx.rollback().await.expect("end");
        assert!(has_permission(&p, "setpoint.write", Some(zone)));
        assert!(
            !has_permission(&p, "zone.read", None),
            "the token is limited to the zone"
        );

        let mut tx = world.tx().await;
        let grants = [("zone.read".to_owned(), Some(zone))];
        let expiry = Some(seconds_from_now(600));
        let (row, mine) = issue_token(&mut tx, &owner, "rs", &grants, expiry, false)
            .await
            .expect("token");
        tx.commit().await.expect("commit");
        assert!(mine.expose().starts_with(&format!("tctl_{}_", row.prefix)));
        assert_eq!((row.prefix.len(), mine.expose().len()), (8, 5 + 8 + 1 + 43));
        let mine = json!({"token": mine.expose()});
        assert_eq!(world.py("resolve_token", mine.clone())["id"], json!(row.id));
        let matrix = world.py("matrix", json!({"codes": [], "zones": []}));
        assert_eq!(
            matrix[format!("token {}", row.id)]["principal"]["grants"],
            json!([["zone.read", zone]])
        );

        world
            .change::<ApiToken>(row.id, |t| t.expires_at = Some(utcnow()))
            .await;
        assert_eq!(world.py("resolve_token", mine), Json::Null);
        world.py("revoke_token", json!({"token_id": token.id}));
        assert_eq!(holder(&world, &theirs).await, None);
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_token_is_refused_for_each_reason() {
    for world in worlds().await {
        let user = world.user("a", &[]).await;
        let mut token = api_token(user, &hash_secret("a_b"));
        token.expires_at = Some(seconds_from_now(600));
        token.id = world.insert(&token).await;
        // The prefix is for people; what counts is the part behind it, underscores included.
        assert!(holder(&world, "tctl_00000000_a_b").await.is_some());
        for malformed in [
            "",
            "a_b",
            "tctl",
            "tctl_a_b",
            "tctl_x",
            "TCTL_x_a_b",
            "xtctl_x_a_b",
            "tctl_x_a_b ",
        ] {
            assert_eq!(holder(&world, malformed).await, None, "{malformed:?}");
        }
        world
            .change::<ApiToken>(token.id, |t| t.expires_at = Some(utcnow()))
            .await;
        assert_eq!(holder(&world, "tctl_x_a_b").await, None);
        world
            .change::<ApiToken>(token.id, |t| t.expires_at = None)
            .await;
        let live = holder(&world, "tctl_x_a_b").await.expect("live");
        let mut tx = world.tx().await;
        revoke_token(&mut tx, &live).await.expect("revoke");
        tx.commit().await.expect("commit");
        assert_eq!(holder(&world, "tctl_x_a_b").await, None);
        // Revoking again keeps the first time.
        let revoked = world.get::<ApiToken>(token.id).await;
        let mut tx = world.tx().await;
        revoke_token(&mut tx, &revoked).await.expect("revoke");
        tx.commit().await.expect("commit");
        assert_eq!(
            world.get::<ApiToken>(token.id).await.revoked_at,
            revoked.revoked_at
        );
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn nobody_issues_a_token_with_more_than_they_hold() {
    for mut world in worlds().await {
        let (bad, flur) = (world.zone("bad").await, world.zone("flur").await);
        let user = world.user("a", &[("zone.read", Some(bad))]).await;
        let owner = world.get::<User>(user).await;
        for (code, zone) in [
            ("zone.read", None),
            ("zone.read", Some(flur)),
            ("user.manage", None),
            ("no.such", Some(bad)),
        ] {
            let mut tx = world.tx().await;
            let grants = [("zone.read".to_owned(), Some(bad)), (code.to_owned(), zone)];
            let mine = issue_token(&mut tx, &owner, "t", &grants, None, false).await;
            tx.rollback().await.expect("end");
            let text = mine.map(|_| ()).unwrap_err().to_string();
            let theirs = world.ask(
                "issue_token",
                json!({"user_id": user, "name": "t", "grants": grants}),
            );
            assert_eq!(theirs, Err(("Forbidden".to_owned(), text)));
        }
        assert!(world.all::<ApiToken>().await.is_empty());
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_kiosk_token_opens_the_kiosk_and_only_its_zones() {
    for mut world in worlds().await {
        let (bad, flur) = (world.zone("bad").await, world.zone("flur").await);
        let every = [
            "zone.read",
            "setpoint.write",
            "override.create",
            "override.cancel",
        ]
        .map(|c| (c, None));
        let user = world.user("a", &every).await;
        let group = world.all::<AccessGroup>().await.last().expect("group").id;
        world
            .change::<AccessGroup>(group, |g| g.ui_profile = "tenant".into())
            .await;
        let owner = world.get::<User>(user).await;

        let mut tx = world.tx().await;
        let nothing = issue_kiosk_token(&mut tx, &owner, "k", &[], true, None).await;
        assert_eq!(
            nothing.map(|_| ()).unwrap_err().to_string(),
            "Ohne Zone gäbe es nichts zu zeigen — bitte mindestens eine Zone wählen."
        );
        let expiry = Some(seconds_from_now(600));
        let (row, look) = issue_kiosk_token(&mut tx, &owner, "k", &[bad], false, None)
            .await
            .expect("token");
        let (_, operate) = issue_kiosk_token(&mut tx, &owner, "k", &[bad, flur], true, expiry)
            .await
            .expect("token");
        assert_eq!(
            kiosk_scope(&mut tx, row.id).await,
            Ok(([bad].into(), false))
        );
        tx.commit().await.expect("commit");

        let theirs = world.py(
            "issue_kiosk_token",
            json!({"user_id": user, "zones": [bad], "control": true, "seconds": 50}),
        );
        let theirs = Token::new(theirs[1].as_str().expect("token"));
        for (token, zones, control, life) in [
            (&look, 1, false, 31_536_000),
            (&operate, 2, true, 600),
            (&theirs, 1, true, 50),
        ] {
            let shown = world.py("kiosk", json!({"token": token.expose()}));
            assert_eq!(
                (&shown["zones"], &shown["control"]),
                (&json!(&[bad, flur][..zones]), &json!(control))
            );
            let mut tx = world.tx().await;
            let age = redeem(&mut tx, token)
                .await
                .expect("redeem")
                .expect("cookie");
            assert!((age - life).abs() <= 3, "{age} {life}");
            let unready = kiosk_principal(&mut tx, Some(token)).await.unwrap_err();
            assert_eq!(unready.to_string(), "Die Einrichtung ist unvollständig.");
        }
        settings(&world).await;
        let mut tx = world.tx().await;
        let p = kiosk_principal(&mut tx, Some(&look))
            .await
            .expect("principal");
        assert_eq!(p.ui_profile, UiProfile::Tenant);
        assert_eq!(p.grants, [("zone.read".to_owned(), Some(bad))].into());
        let p = kiosk_principal(&mut tx, Some(&operate))
            .await
            .expect("principal");
        assert_eq!(p.grants.len(), 8);

        // An ordinary token in the kiosk cookie, a revoked one, garbage and nothing.
        let grants = [("zone.read".to_owned(), None)];
        let (_, bearer) = issue_token(&mut tx, &owner, "t", &grants, None, false)
            .await
            .expect("token");
        revoke_token(&mut tx, &row).await.expect("revoke");
        let odd = Token::new(bearer.expose().replacen('_', "_\r\n", 1));
        for refused in [Some(&bearer), Some(&look), Some(&odd), None] {
            if let Some(token) = refused {
                assert_eq!(redeem(&mut tx, token).await, Ok(None));
            }
            let Err(Error::Denied(refusal)) = kiosk_principal(&mut tx, refused).await else {
                panic!("accepted");
            };
            assert_eq!((refusal.status, refusal.code), (401, "kiosk_token_invalid"));
            assert_eq!(refusal.detail, "Dieser Kiosk-Zugang ist nicht mehr gültig.");
        }
        tx.commit().await.expect("commit");
        assert_eq!(
            world.py("kiosk", json!({"token": look.expose()})),
            Json::Null
        );
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_kiosk_token_needs_an_issuer_who_holds_the_permissions() {
    for world in worlds().await {
        let bad = world.zone("bad").await;
        let user = world.user("a", &[("zone.read", None)]).await;
        let owner = world.get::<User>(user).await;
        let mut tx = world.tx().await;
        let refused = issue_kiosk_token(&mut tx, &owner, "k", &[bad], true, None).await;
        assert_eq!(
            refused.map(|_| ()).unwrap_err(),
            Error::Refused(
                "a kann kein Token mit setpoint.write ausstellen — das Recht fehlt ihm selbst."
                    .to_owned()
            )
        );
    }
}
