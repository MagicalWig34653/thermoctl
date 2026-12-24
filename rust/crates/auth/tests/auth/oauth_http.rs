//! The OAuth endpoints: the same requests to Python's application and to Rust.

use std::time::Instant;

use serde_json::{Value as Json, json};
use thermoctl_auth::oauth_http::{Endpoints, MAX_BODY};
use thermoctl_auth::reply::Reply;
use thermoctl_db::models::{OauthAuthorizationCode, OauthAuthorizationRequest, OauthClient};

use crate::common::{Answer, Random, World, logged, note, worlds};
use crate::oauth::{RESOURCE, URI, VERIFIER, challenge, flow};

const HEADERS: [&str; 4] = ["Content-Type", "Cache-Control", "Pragma", "Location"];
const FORM: &str = "application/x-www-form-urlencoded";

fn endpoints() -> Endpoints {
    Endpoints::new(RESOURCE, "https://heating.example")
}

fn post(world: &mut World, path: &str, content_type: Option<&str>, body: &str) -> Answer {
    let headers: Vec<_> = content_type
        .iter()
        .map(|kind| ("content-type", *kind))
        .collect();
    // The bridge sends one byte per character.
    let body: String = body.bytes().map(char::from).collect();
    world.web(json!({"method": "POST", "path": path, "headers": headers, "body": body}))
}

fn body_of(reply: &Reply) -> Json {
    serde_json::from_str(&reply.body).expect("JSON")
}

#[tokio::test]
async fn metadata_is_the_same() {
    for mut world in worlds().await {
        let mine = endpoints();
        for (path, reply) in [
            ("oauth-protected-resource", mine.protected_resource()),
            ("oauth-authorization-server", mine.authorization_server()),
        ] {
            for path in [
                format!("/.well-known/{path}/mcp"),
                format!("/mcp/.well-known/{path}"),
            ] {
                let theirs = world.web(json!({"method": "GET", "path": path}));
                theirs.same_as(&reply, &HEADERS, &path);
            }
        }
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn registering_is_answered_as_in_python() {
    for mut world in worlds().await {
        let json_type = Some("application/json");
        let good = json!({"client_name": "Zwei Wörter", "redirect_uris": [URI, "myapp:/cb", URI]})
            .to_string();
        let large = format!("{{\"client_name\": \"{}\"}}", "x".repeat(MAX_BODY));
        let cases = [
            (json_type, good.clone()),
            (Some(" Application/JSON ; charset=utf-8"), good.clone()),
            (Some("application/jsonx"), good.clone()),
            (Some("text/plain"), good),
            (json_type, large),
            (json_type, "{".into()),
            (json_type, String::new()),
            (json_type, "[]".into()),
            (json_type, "\"x\"".into()),
            (json_type, "{}".into()),
            (json_type, json!({"client_name": 5, "redirect_uris": [URI]}).to_string()),
            (json_type, json!({"client_name": null, "redirect_uris": [URI]}).to_string()),
            (json_type, json!({"client_name": "n", "redirect_uris": URI}).to_string()),
            (json_type, json!({"client_name": "n", "redirect_uris": [URI, 5]}).to_string()),
            (json_type, json!({"client_name": "n", "redirect_uris": []}).to_string()),
            (json_type, json!({"client_name": "", "redirect_uris": [URI]}).to_string()),
            (json_type, json!({"client_name": "n", "redirect_uris": ["http://x.example/"]}).to_string()),
            (json_type, json!({"client_name": "n", "redirect_uris": [URI], "token_endpoint_auth_method": "none"}).to_string()),
            (json_type, json!({"client_name": "n", "redirect_uris": [URI], "token_endpoint_auth_method": "client_secret_basic"}).to_string()),
            (json_type, json!({"client_name": "n", "redirect_uris": [URI], "token_endpoint_auth_method": null}).to_string()),
        ];
        let mine = endpoints();
        let mut accepted = 0;
        for (content_type, body) in cases {
            let theirs = post(&mut world, "/mcp/register", content_type, &body);
            let bytes = Some(body.as_bytes()).filter(|bytes| bytes.len() <= MAX_BODY);
            let reply = mine
                .register(&world.db, "peer", content_type, bytes, Instant::now())
                .await
                .expect("reply");
            let what = body.chars().take(100).collect::<String>();
            if reply.status != 201 {
                theirs.same_as(&reply, &HEADERS, &what);
                continue;
            }
            accepted += 1;
            let (mut reply, mut theirs) = (body_of(&reply), theirs.json());
            for answer in [&mut reply, &mut theirs] {
                let id = answer["client_id"].take();
                assert_eq!(id.as_str().map(str::len), Some(32));
            }
            assert_eq!(reply, theirs);
        }
        assert_eq!(accepted, 3);

        let good = json!({"client_name": "n", "redirect_uris": [URI]}).to_string();
        let mut register = async |peer: &str| {
            let reply = mine
                .register(
                    &world.db,
                    peer,
                    json_type,
                    Some(good.as_bytes()),
                    Instant::now(),
                )
                .await;
            let reply = reply.expect("reply");
            let theirs = world.web(
                json!({"method": "POST", "path": "/mcp/register", "peer": peer,
                "headers": [["content-type", "application/json"]], "body": good}),
            );
            assert_eq!(reply.status, theirs.status);
            if reply.status != 201 {
                theirs.same_as(&reply, &HEADERS, peer);
            }
            reply.status
        };
        for _ in 0..20 {
            assert_eq!(register("busy").await, 201);
        }
        assert_eq!(register("busy").await, 429);
        assert_eq!(register("another").await, 201);

        let mut tx = world.db.begin_for_writing().await.expect("begin");
        for n in 0..1000 {
            tx.insert(&OauthClient::new(format!("{n}"), "n".into()))
                .await
                .expect("insert");
        }
        tx.commit().await.expect("commit");
        let mut full = async |peer: &str| {
            let reply = mine
                .register(
                    &world.db,
                    peer,
                    json_type,
                    Some(good.as_bytes()),
                    Instant::now(),
                )
                .await;
            let theirs = world.web(
                json!({"method": "POST", "path": "/mcp/register", "peer": peer,
                "headers": [["content-type", "application/json"]], "body": good}),
            );
            theirs.same_as(reply.as_ref().expect("reply"), &HEADERS, peer);
            reply.expect("reply").status
        };
        assert_eq!(full("late").await, 503);
        world.end().await;
    }
}

/// `urlencode` without its finer points; enough for these values.
fn query(fields: &[(&str, &str)]) -> String {
    let encoded =
        |text: &str| -> String { text.bytes().map(|byte| format!("%{byte:02X}")).collect() };
    let fields = fields
        .iter()
        .map(|(name, value)| format!("{name}={}", encoded(value)));
    fields.collect::<Vec<_>>().join("&")
}

fn without_request(location: &str) -> String {
    location
        .split_once("consent?request=")
        .map_or(location, |(before, _)| before)
        .to_owned()
}

#[tokio::test(flavor = "multi_thread")]
async fn authorizing_is_answered_as_in_python() {
    for mut world in worlds().await {
        let odd = "https://client.example/r\u{e4}um?a=1&b=&c&a=%C3%A4+x";
        let uris = [URI, odd, "myapp:/cb"].map(str::to_owned);
        let client = thermoctl_auth::oauth::run(&world.db, async |tx| {
            thermoctl_auth::oauth::register_client(tx, "n", &uris).await
        })
        .await
        .expect("client");
        let good = challenge(VERIFIER);
        let base: Vec<(&str, &str)> = vec![
            ("response_type", "code"),
            ("client_id", &client.client_id),
            ("redirect_uri", URI),
            ("code_challenge", &good),
            ("code_challenge_method", "S256"),
            ("resource", RESOURCE),
            ("state", "a b&c=\u{e4}/~"),
        ];
        let mut queries = vec![query(&base), String::new(), "&&=&x".to_owned()];
        for (n, (name, _)) in base.iter().enumerate() {
            for value in [
                None,
                Some(""),
                Some("plain"),
                Some(odd),
                Some("myapp:/cb"),
                Some("https://evil.example/"),
            ] {
                let mut fields = base.clone();
                match value {
                    Some(value) => fields[n].1 = value,
                    None => drop(fields.remove(n)),
                }
                queries.push(query(&fields));
                // Twice: the last one counts.
                queries.push(format!(
                    "{}&{}",
                    query(&fields),
                    query(&[(name, base[n].1)])
                ));
                queries.push(format!(
                    "{}&{}",
                    query(&base),
                    query(&[(name, value.unwrap_or("x"))])
                ));
            }
        }
        let mut long = base.clone();
        let state = "s".repeat(513);
        long[6].1 = &state;
        queries.push(query(&long));
        let mut random = Random::new(31);
        for _ in 0..40 {
            let mut fields = base.clone();
            for _ in 0..random.below(3) {
                let n = random.below(fields.len());
                fields.remove(n);
            }
            let n = random.below(fields.len());
            fields[n].1 = ["", "x", odd, "S256", "code"][random.below(5)];
            queries.push(query(&fields));
        }
        let mine = endpoints();
        let mut seen = std::collections::BTreeMap::new();
        for query in &queries {
            let theirs =
                world.web(json!({"method": "GET", "path": format!("/mcp/authorize?{query}")}));
            let mut reply = mine.authorize(&world.db, query).await.expect("reply");
            let mut theirs = theirs;
            // The ids differ, and nothing else.
            for (_, value) in reply.headers.iter_mut() {
                *value = without_request(value);
            }
            for (_, value) in &mut theirs.headers {
                *value = without_request(value);
            }
            theirs.same_as(&reply, &HEADERS, query);
            let kind = match reply.header("Location") {
                None => "page",
                Some(to) if to.starts_with("https://heating.example/oauth/") => "consent",
                Some(_) => "back",
            };
            *seen.entry(kind).or_insert(0) += 1;
        }
        assert!(
            seen.len() == 3 && seen.values().all(|count| *count >= 10),
            "{seen:?}"
        );
        note(&format!(
            "{:?}: {} authorization requests answered as in Python: {seen:?}",
            world.backend,
            queries.len()
        ));

        // Too many open requests go back to the client too.
        let open = world.all::<OauthAuthorizationRequest>().await.len();
        let mut tx = world.db.begin_for_writing().await.expect("begin");
        for n in open..100 {
            let row = OauthAuthorizationRequest::new(
                format!("{n}"),
                client.id,
                URI.into(),
                "c".into(),
                RESOURCE.into(),
                crate::common::seconds_from_now(60),
            );
            tx.insert(&row).await.expect("insert");
        }
        tx.commit().await.expect("commit");
        let theirs =
            world.web(json!({"method": "GET", "path": format!("/mcp/authorize?{}", query(&base))}));
        let reply = mine
            .authorize(&world.db, &query(&base))
            .await
            .expect("reply");
        assert!(
            reply
                .header("Location")
                .is_some_and(|to| to.contains("error=temporarily_unavailable"))
        );
        theirs.same_as(&reply, &HEADERS, "full");
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn tokens_are_answered_as_in_python() {
    for mut world in worlds().await {
        let flow = flow(&world).await;
        let id = flow.client.client_id.clone();
        let mine = endpoints();
        let exchange = [
            ("grant_type", "authorization_code"),
            ("client_id", &id),
            ("code", "none"),
            ("code_verifier", VERIFIER),
            ("redirect_uri", URI),
        ];
        let refresh = [
            ("grant_type", "refresh_token"),
            ("client_id", &id),
            ("refresh_token", "none"),
        ];
        let mut bodies = vec![
            query(&exchange),
            query(&refresh),
            String::new(),
            "a".into(),
            "a=1&&b=2".into(),
            "&".into(),
            "%ff=1".into(),
            "grant_type=password".into(),
            "grant_type=".into(),
            "\u{e4}=\u{e4}".into(),
            format!("{}&client_id=x", query(&exchange)),
            format!("{}&a=1&a=1", query(&refresh)),
            format!("x={}", "x".repeat(MAX_BODY)),
        ];
        for fields in [&exchange[..], &refresh[..]] {
            for n in 1..fields.len() {
                let mut fields = fields.to_vec();
                fields[n].1 = "";
                bodies.push(query(&fields));
                fields.remove(n);
                bodies.push(query(&fields));
            }
        }
        let mut cases: Vec<(Option<&str>, String)> =
            bodies.into_iter().map(|body| (Some(FORM), body)).collect();
        for kind in [
            None,
            Some("application/json"),
            Some("APPLICATION/x-www-form-urlencoded; charset=x"),
        ] {
            cases.push((kind, query(&refresh)));
        }
        for (content_type, body) in &cases {
            let theirs = post(&mut world, "/mcp/token", *content_type, body);
            let bytes = Some(body.as_bytes()).filter(|bytes| bytes.len() <= MAX_BODY);
            let reply = mine
                .token(&world.db, *content_type, bytes)
                .await
                .expect("reply");
            assert!((400..=413).contains(&reply.status));
            theirs.same_as(
                &reply,
                &HEADERS,
                &body.chars().take(200).collect::<String>(),
            );
        }
        let not_text = mine
            .token(&world.db, Some(FORM), Some(b"a=\xff"))
            .await
            .expect("reply");
        let theirs = world.web(json!({"method": "POST", "path": "/mcp/token",
            "headers": [["content-type", FORM]], "body": "a=\u{ff}"}));
        theirs.same_as(&not_text, &HEADERS, "not UTF-8");

        // A code at one side, its refresh token at the other, the used code again.
        let code = flow.code(&world).await;
        let body = query(&[
            ("grant_type", "authorization_code"),
            ("client_id", &id),
            ("code", code.expose()),
            ("code_verifier", VERIFIER),
            ("redirect_uri", URI),
            ("resource", RESOURCE),
        ]);
        let first = mine
            .token(&world.db, Some(FORM), Some(body.as_bytes()))
            .await
            .expect("reply");
        assert_eq!(first.header("Cache-Control"), Some("no-store"));
        let first = body_of(&first);
        let next = |pair: &Json| {
            let token = pair["refresh_token"].as_str().expect("token");
            query(&[
                ("grant_type", "refresh_token"),
                ("client_id", &id),
                ("refresh_token", token),
            ])
        };
        let second = post(&mut world, "/mcp/token", Some(FORM), &next(&first));
        assert_eq!(
            (second.status, second.header("cache-control")),
            (200, Some("no-store"))
        );
        let second = second.json();
        for pair in [&first, &second] {
            assert_eq!(
                (&pair["token_type"], &pair["expires_in"]),
                (&json!("Bearer"), &json!(3600))
            );
            assert_eq!(pair.as_object().map(serde_json::Map::len), Some(4));
        }
        let reused = mine
            .token(&world.db, Some(FORM), Some(body.as_bytes()))
            .await
            .expect("reply");
        assert_eq!(body_of(&reused)["error"], "invalid_grant");
        let dead = post(&mut world, "/mcp/token", Some(FORM), &next(&second));
        assert_eq!(dead.status, 400);
        world.end().await;
    }
}

#[tokio::test]
async fn revoking_answers_the_same_whatever_happened() {
    for mut world in worlds().await {
        let flow = flow(&world).await;
        let mine = endpoints();
        let pair = flow.pair(&world).await;
        let token = pair.access_token.expose().to_owned();
        let live = async |world: &World| {
            let mut tx = world.tx().await;
            thermoctl_auth::tokens::resolve_token(&mut tx, &pair.access_token)
                .await
                .expect("resolve")
                .is_some()
        };
        let good = format!("token={token}");
        for (content_type, body) in [
            (Some(FORM), String::new()),
            (Some(FORM), "token=".into()),
            (Some(FORM), "token=nonsense".into()),
            (Some(FORM), format!("{good}&{good}")),
            (Some(FORM), format!("{good}&a=1&a=2")),
            (Some("application/json"), good.clone()),
            (None, good.clone()),
            (Some(FORM), format!("{good}&x={}", "x".repeat(MAX_BODY))),
        ] {
            let theirs = post(&mut world, "/mcp/revoke", content_type, &body);
            let bytes = Some(body.as_bytes()).filter(|bytes| bytes.len() <= MAX_BODY);
            let reply = mine.revoke(&world.db, content_type, bytes).await;
            theirs.same_as(
                &reply,
                &HEADERS,
                &body.chars().take(100).collect::<String>(),
            );
            assert!(live(&world).await);
        }
        let reply = mine
            .revoke(&world.db, Some(FORM), Some(good.as_bytes()))
            .await;
        assert_eq!((reply.status, reply.body.as_str()), (200, ""));
        assert!(!live(&world).await);

        world.db.close().await;
        let (reply, lines) =
            logged(mine.revoke(&world.db, Some(FORM), Some(good.as_bytes()))).await;
        assert_eq!(reply.status, 200);
        assert_eq!(lines[0]["reason"], "Widerruf fehlgeschlagen");
        assert!(!format!("{lines:?}").contains(&token));
    }
}

#[tokio::test]
async fn an_answer_shows_no_token_in_debug() {
    for world in worlds().await {
        let flow = flow(&world).await;
        let code = flow.code(&world).await;
        let body = query(&[
            ("grant_type", "authorization_code"),
            ("client_id", &flow.client.client_id),
            ("code", code.expose()),
            ("code_verifier", VERIFIER),
            ("redirect_uri", URI),
        ]);
        let reply = endpoints()
            .token(&world.db, Some(FORM), Some(body.as_bytes()))
            .await
            .expect("reply");
        assert_eq!(format!("{reply:?}"), "Reply(200, <redacted>)");
        assert!(
            world.all::<OauthAuthorizationCode>().await[0]
                .consumed_at
                .is_some()
        );
    }
}
