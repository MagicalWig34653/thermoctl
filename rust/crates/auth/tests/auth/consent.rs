//! The consent page: the same requests to Python's application and to Rust.

use std::collections::BTreeSet;

use serde_json::json;
use thermoctl_auth::Error;
use thermoctl_auth::consent::{Consent, Decision, HEADERS, Page, RedirectKind, show, submit};
use thermoctl_auth::csrf::csrf_token;
use thermoctl_auth::oauth::{self, AuthorizationRequest};
use thermoctl_auth::reply::Reply;
use thermoctl_auth::secret::{RequestId, SessionSecret};
use thermoctl_auth::sessions::{Device, create_session};
use thermoctl_db::models::{
    OauthAuthorizationCode, OauthAuthorizationRequest, OauthCodePermission, Permission,
};
use thermoctl_db::utcnow;

use crate::common::{Answer, World, app_key, worlds};
use crate::oauth::{RESOURCE, challenge};

async fn session(world: &World, user_id: i64) -> SessionSecret {
    let mut tx = world.tx().await;
    let (_, secret) = create_session(&mut tx, user_id, 3600, &Device::default())
        .await
        .expect("session");
    tx.commit().await.expect("commit");
    secret
}

async fn request(world: &World, name: &str, uri: &str, state: Option<&str>) -> RequestId {
    oauth::run(&world.db, async |tx| {
        let client = oauth::register_client(tx, name, &[uri.to_owned()]).await?;
        let code_challenge = &challenge("x");
        let asked = AuthorizationRequest {
            redirect_uri: uri,
            code_challenge,
            resource: RESOURCE,
            state,
        };
        oauth::start_request(tx, &client, asked, RESOURCE).await
    })
    .await
    .expect("request")
}

const URI: &str = "https://client.example/callback?old=1&x=\u{e4}";

fn get(world: &mut World, cookie: Option<&SessionSecret>, query: &str) -> Answer {
    let headers: Vec<_> = cookie
        .iter()
        .map(|c| ("cookie", format!("thermoctl_session={}", c.expose())))
        .collect();
    world.web(
        json!({"method": "GET", "path": format!("/oauth/consent?{query}"), "headers": headers}),
    )
}

fn post(
    world: &mut World,
    cookie: Option<&SessionSecret>,
    id: &RequestId,
    action: &str,
    permissions: &[&str],
) -> Answer {
    let mut headers = vec![(
        "content-type",
        "application/x-www-form-urlencoded".to_owned(),
    )];
    if let Some(cookie) = cookie {
        headers.push(("cookie", format!("thermoctl_session={}", cookie.expose())));
        headers.push((
            "x-csrf-token",
            csrf_token(cookie.expose(), &app_key())
                .expect("token")
                .expose()
                .to_owned(),
        ));
    }
    let mut body = format!("request={}&action={action}", id.expose());
    for permission in permissions {
        body.push_str(&format!("&permission={permission}"));
    }
    world.web(json!({"method": "POST", "path": "/oauth/consent", "headers": headers, "body": body}))
}

async fn submitted(
    world: &World,
    cookie: Option<&SessionSecret>,
    id: &RequestId,
    action: &str,
    permissions: &[&str],
) -> Result<Consent, Error> {
    let permissions: Vec<String> = permissions.iter().map(|&p| p.to_owned()).collect();
    let decision = Decision {
        request: id,
        action,
        permissions: &permissions,
    };
    submit(&world.db, cookie, decision, "").await
}

fn page(consent: Consent) -> Page {
    match consent {
        Consent::Page(page) => page,
        Consent::Reply(reply) => panic!("{reply:?} {}", reply.body),
    }
}

fn reply(consent: Consent) -> Reply {
    match consent {
        Consent::Reply(reply) => reply,
        Consent::Page(page) => panic!("{page:?}"),
    }
}

fn checked_headers() -> Vec<&'static str> {
    let mut names: Vec<_> = HEADERS.iter().map(|(name, _)| *name).collect();
    names.extend(["Location", "Content-Type"]);
    names
}

/// The page says what Python's HTML says.
fn same_page(page: &Page, theirs: &Answer) {
    assert_eq!(theirs.status, 200, "{theirs:?}");
    for (name, value) in HEADERS {
        assert_eq!(theirs.header(&name.to_ascii_lowercase()), Some(value));
    }
    let escaped = |text: &str| {
        text.replace('&', "&amp;")
            .replace('<', "&lt;")
            .replace('>', "&gt;")
            .replace('\'', "&#39;")
            .replace('"', "&#34;")
    };
    let html = &theirs.body;
    assert!(
        html.contains(&format!(
            "<strong>{}</strong> möchte",
            escaped(&page.client_name)
        )),
        "{html}"
    );
    assert!(
        html.contains(&format!("<code>{}</code>", escaped(&page.redirect_origin))),
        "{html}"
    );
    assert_eq!(
        html.contains("Nur zustimmen, wenn Sie"),
        page.redirect_kind == RedirectKind::Network
    );
    assert_eq!(
        html.contains("auf diesem Rechner"),
        page.redirect_kind == RedirectKind::Loopback
    );
    assert_eq!(html.contains("wurden weggelassen"), page.omitted);
    assert_eq!(
        html.contains("role=\"alert\">Ungültige") || html.contains("role=\"alert\">Mindestens"),
        page.error.is_some()
    );
    assert!(page.error.is_none_or(|error| html.contains(error)));
    let chosen = html.contains(&format!("<option value=\"{}\" selected>", page.preset));
    assert_eq!(
        chosen,
        ["read_only", "read_write", "tenant"].contains(&page.preset.as_str())
    );
    let mut expected = Vec::new();
    for area in &page.areas {
        expected.push(format!("<legend>{}</legend>", area.title));
        expected.push(format!(
            "<p class=\"text-muted\">{}</p>",
            escaped(area.detail)
        ));
        for choice in &area.choices {
            let checked = if page.selected.contains(&choice.value) {
                " checked"
            } else {
                ""
            };
            expected.push(format!(
                "<label><input type=\"checkbox\" name=\"permission\" value=\"{0}\"{checked}> {1} <small>({0})</small></label>",
                choice.value, escaped(&choice.description)
            ));
        }
    }
    let form = html.split("<form method=\"post\"").nth(1).expect("form");
    let lines: Vec<&str> = form
        .lines()
        .map(str::trim)
        .filter(|line| {
            ["<legend", "<label", "<p class"]
                .iter()
                .any(|start| line.starts_with(start))
        })
        .collect();
    assert_eq!(lines, expected);
}

#[tokio::test(flavor = "multi_thread")]
async fn the_page_offers_what_the_user_holds() {
    for mut world in worlds().await {
        let (a, b) = (world.zone("a").await, world.zone("b").await);
        let everything: Vec<String> = world
            .all::<Permission>()
            .await
            .into_iter()
            .map(|p| p.code)
            .collect();
        let everything: Vec<(&str, Option<i64>)> = everything
            .iter()
            .map(|code| (code.as_str(), None))
            .collect();
        let tenant = [
            ("token.self", None),
            ("zone.read", Some(b)),
            ("zone.read", Some(a)),
            ("zone.read", None),
            ("override.create", Some(a)),
            ("schedule.manage", Some(b)),
            ("device.read", None),
        ];
        let some = [
            ("token.self", None),
            ("zone.read", None),
            ("control.arm", None),
        ];
        for (name, grants) in [
            ("all", &everything[..]),
            ("tenant", &tenant),
            ("some", &some),
            ("one", &tenant[..1]),
        ] {
            let user = world.user(name, grants).await;
            let cookie = session(&world, user).await;
            for (client, uri) in [
                ("<script>&\"'", URI),
                ("local", "http://LOCALHOST:4711/cb"),
                ("app", "com.app:/cb"),
                ("port", "https://client.example:8443/"),
                ("v6", "http://[::1]:9/"),
            ] {
                let id = request(&world, client, uri, None).await;
                for preset in [
                    "",
                    "&preset=read_only",
                    "&preset=read_write",
                    "&preset=tenant",
                    "&preset=x",
                    "&preset=",
                    "&preset=tenant&preset=read_write",
                ] {
                    let query = format!("request={}{preset}", id.expose());
                    let mine = page(
                        show(&world.db, Some(&cookie), &query, "")
                            .await
                            .expect("shown"),
                    );
                    same_page(&mine, &get(&mut world, Some(&cookie), &query));
                }
            }
        }
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_request_that_is_not_open_is_not_available() {
    for mut world in worlds().await {
        let user = world
            .user("a", &[("token.self", None), ("zone.read", None)])
            .await;
        let cookie = session(&world, user).await;
        let expired = request(&world, "n", URI, None).await;
        let row = world
            .all::<OauthAuthorizationRequest>()
            .await
            .pop()
            .expect("request")
            .id;
        world
            .change::<OauthAuthorizationRequest>(row, |r| r.expires_at = utcnow())
            .await;
        let used = request(&world, "n", URI, None).await;
        let row = world
            .all::<OauthAuthorizationRequest>()
            .await
            .pop()
            .expect("request")
            .id;
        world
            .change::<OauthAuthorizationRequest>(row, |r| r.consumed_at = Some(utcnow()))
            .await;
        for id in [
            &expired,
            &used,
            &RequestId::new("unknown"),
            &RequestId::new(""),
        ] {
            let query = format!("request={}", id.expose());
            let mine = reply(
                show(&world.db, Some(&cookie), &query, "")
                    .await
                    .expect("reply"),
            );
            assert_eq!(mine.status, 404);
            get(&mut world, Some(&cookie), &query).same_as(&mine, &checked_headers(), id.expose());
            if id.expose().is_empty() {
                continue; // An empty form field is refused by the form parser of the web part.
            }
            for action in ["allow", "deny", "x"] {
                let mine = reply(
                    submitted(&world, Some(&cookie), id, action, &["zone.read"])
                        .await
                        .expect("reply"),
                );
                post(&mut world, Some(&cookie), id, action, &["zone.read"]).same_as(
                    &mine,
                    &checked_headers(),
                    action,
                );
            }
        }
        assert!(world.all::<OauthAuthorizationCode>().await.is_empty());
        world.end().await;
    }
}

#[tokio::test]
async fn without_a_session_the_way_leads_to_the_sign_in() {
    for mut world in worlds().await {
        let id = request(&world, "n", URI, None).await;
        for (query, cookie) in [
            (format!("request={}", id.expose()), None),
            ("request=a%26b%C3%A4".into(), None),
            (String::new(), Some(SessionSecret::new("nonsense"))),
        ] {
            let mine = reply(
                show(&world.db, cookie.as_ref(), &query, "")
                    .await
                    .expect("reply"),
            );
            assert_eq!(mine.status, 303);
            get(&mut world, cookie.as_ref(), &query).same_as(&mine, &checked_headers(), &query);
        }
        let mine = reply(
            submitted(&world, None, &id, "allow", &["zone.read"])
                .await
                .expect("reply"),
        );
        post(&mut world, None, &id, "allow", &["zone.read"]).same_as(
            &mine,
            &checked_headers(),
            "form",
        );
        let below = reply(
            show(&world.db, None, "request=x", "/prefix")
                .await
                .expect("reply"),
        );
        assert!(
            below
                .header("Location")
                .is_some_and(|to| to.starts_with("/prefix/login?return_to="))
        );
        world.end().await;
    }
}

#[tokio::test]
async fn consenting_needs_token_self() {
    for mut world in worlds().await {
        let zone = world.zone("a").await;
        let user = world
            .user("a", &[("zone.read", None), ("token.self", Some(zone))])
            .await;
        let cookie = session(&world, user).await;
        let id = request(&world, "n", URI, None).await;
        let query = format!("request={}", id.expose());
        let shown = show(&world.db, Some(&cookie), &query, "")
            .await
            .map(|_| ())
            .unwrap_err();
        let theirs = get(&mut world, Some(&cookie), &query);
        assert!(matches!(shown, Error::Forbidden(_)));
        assert_eq!(
            (theirs.status, &theirs.json()["detail"]),
            (403, &json!(shown.to_string()))
        );
        for action in ["allow", "deny"] {
            let mine = submitted(&world, Some(&cookie), &id, action, &["zone.read"])
                .await
                .map(|_| ())
                .unwrap_err();
            let theirs = post(&mut world, Some(&cookie), &id, action, &["zone.read"]);
            assert_eq!(
                (theirs.status, &theirs.json()["detail"]),
                (403, &json!(mine.to_string()))
            );
        }
        assert!(
            world.all::<OauthAuthorizationRequest>().await[0]
                .consumed_at
                .is_none()
        );
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn allowing_gives_exactly_the_chosen_grants_and_sends_the_code_back() {
    for mut world in worlds().await {
        let zone = world.zone("a").await;
        let other = world.zone("b").await;
        let user = world
            .user(
                "a",
                &[
                    ("token.self", None),
                    ("zone.read", None),
                    ("setpoint.write", Some(zone)),
                ],
            )
            .await;
        let cookie = session(&world, user).await;
        let in_zone = format!("setpoint.write:{zone}");
        let mut locations = Vec::new();
        for by_python in [false, true] {
            let id = request(&world, "n", URI, Some("a &b")).await;
            // Refused or incomplete, and still open afterwards.
            for wrong in [
                vec!["zone.manage"],
                vec!["zone.read", "user.manage"],
                vec!["setpoint.write"],
                vec!["zone.read:"],
                vec!["zone.read:1"],
                vec!["nonsense"],
                vec!["setpoint.write:0"],
            ] {
                let mine = reply(
                    submitted(&world, Some(&cookie), &id, "allow", &wrong)
                        .await
                        .expect("reply"),
                );
                assert_eq!(mine.status, 403, "{wrong:?}");
                post(&mut world, Some(&cookie), &id, "allow", &wrong).same_as(
                    &mine,
                    &checked_headers(),
                    "refused",
                );
            }
            let foreign = format!("setpoint.write:{other}");
            assert_eq!(
                reply(
                    submitted(&world, Some(&cookie), &id, "allow", &[&foreign])
                        .await
                        .expect("reply")
                )
                .status,
                403
            );
            for (action, chosen) in [
                ("allow", vec![]),
                ("x", vec!["zone.read"]),
                ("Allow", vec![]),
            ] {
                let mine = page(
                    submitted(&world, Some(&cookie), &id, action, &chosen)
                        .await
                        .expect("page"),
                );
                assert!(mine.error.is_some());
                same_page(
                    &mine,
                    &post(&mut world, Some(&cookie), &id, action, &chosen),
                );
            }
            let chosen = [in_zone.as_str(), "zone.read", "zone.read"];
            let location = if by_python {
                let theirs = post(&mut world, Some(&cookie), &id, "allow", &chosen);
                assert_eq!(theirs.status, 303);
                theirs.header("location").expect("location").to_owned()
            } else {
                let mine = reply(
                    submitted(&world, Some(&cookie), &id, "allow", &chosen)
                        .await
                        .expect("reply"),
                );
                assert_eq!(mine.status, 303);
                mine.header("Location").expect("location").to_owned()
            };
            let (before, rest) = location.split_once("code=").expect("code");
            let (code, after) = rest.split_once('&').expect("state");
            assert_eq!(code.len(), 43);
            locations.push((before.to_owned(), after.to_owned()));
            // Not a second time.
            let again = reply(
                submitted(&world, Some(&cookie), &id, "allow", &chosen)
                    .await
                    .expect("reply"),
            );
            assert_eq!(again.status, 404);
            let row = world
                .all::<OauthAuthorizationCode>()
                .await
                .pop()
                .expect("code");
            let granted: BTreeSet<_> = world
                .all::<OauthCodePermission>()
                .await
                .into_iter()
                .filter(|grant| grant.code_id == row.id)
                .map(|grant| (grant.permission_id, grant.zone_id))
                .collect();
            assert_eq!(
                granted,
                [
                    (world.permission_id("setpoint.write").await, Some(zone)),
                    (world.permission_id("zone.read").await, None)
                ]
                .into()
            );
        }
        assert_eq!(locations[0], locations[1]);
        world.end().await;
    }
}

#[tokio::test]
async fn denying_uses_the_request_up_and_tells_the_client() {
    for mut world in worlds().await {
        let user = world.user("a", &[("token.self", None)]).await;
        let cookie = session(&world, user).await;
        for state in [None, Some("opaque")] {
            for uri in [URI, "myapp:/cb", "http://localhost:4711/cb"] {
                let (one, two) = (
                    request(&world, "n", uri, state).await,
                    request(&world, "n", uri, state).await,
                );
                let mine = reply(
                    submitted(&world, Some(&cookie), &one, "deny", &[])
                        .await
                        .expect("reply"),
                );
                post(&mut world, Some(&cookie), &two, "deny", &[]).same_as(
                    &mine,
                    &checked_headers(),
                    uri,
                );
                for id in [&one, &two] {
                    let gone = show(
                        &world.db,
                        Some(&cookie),
                        &format!("request={}", id.expose()),
                        "",
                    )
                    .await;
                    assert_eq!(reply(gone.expect("reply")).status, 404);
                }
            }
        }
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn of_simultaneous_consents_one_gets_a_code() {
    for world in worlds().await {
        let user = world
            .user("a", &[("token.self", None), ("zone.read", None)])
            .await;
        let cookies = [session(&world, user).await, session(&world, user).await];
        for _ in 0..5 {
            let id = request(&world, "n", URI, None).await;
            let before = world.all::<OauthAuthorizationCode>().await.len();
            let (a, b) = tokio::join!(
                submitted(&world, Some(&cookies[0]), &id, "allow", &["zone.read"]),
                submitted(&world, Some(&cookies[1]), &id, "allow", &["zone.read"]),
            );
            let mut won = 0;
            for result in [a, b] {
                match result {
                    Ok(consent) => match reply(consent).status {
                        303 => won += 1,
                        status => assert!([400, 404].contains(&status)),
                    },
                    Err(error) => assert_eq!(error, Error::ConcurrentChange),
                }
            }
            assert_eq!(won, 1);
            assert_eq!(
                world.all::<OauthAuthorizationCode>().await.len(),
                before + 1
            );
        }
    }
}
