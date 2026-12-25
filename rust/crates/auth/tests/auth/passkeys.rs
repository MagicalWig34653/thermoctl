//! Passkeys: a real authenticator in software, its answers judged by Python's application and
//! by Rust, and keys that move between both.

use std::time::Duration;

use serde_json::{Value as Json, json};
use thermoctl_auth::Error;
use thermoctl_auth::csrf::csrf_token;
use thermoctl_auth::login::NewSession;
use thermoctl_auth::passkeys::{Passkeys, Registration, remove_old_challenges, remove_passkey};
use thermoctl_auth::secret::SessionSecret;
use thermoctl_auth::sessions::{Device, create_session, resolve_session, signed_in};
use thermoctl_auth::throttle::{MAX_PARALLEL_ATTEMPTS, Throttle};
use thermoctl_db::models::{PasskeyChallenge, Session, User, UserPasskey};

use crate::common::{Answer, World, app_key, note, seconds_from_now, worlds};

const RP_ID: &str = "heating.example";

fn passkeys() -> Passkeys {
    Passkeys::new(RP_ID, "thermoctl", None).expect("configuration")
}

/// Tests cannot wait for real seconds.
fn no_wait() -> Throttle {
    Throttle::with_second(Duration::ZERO)
}

fn web(world: &mut World, path: &str, cookie: Option<&SessionSecret>, body: &str) -> Answer {
    let mut headers = vec![
        ("content-type", "application/json".to_owned()),
        ("user-agent", "Browser".to_owned()),
    ];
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
    // The bridge sends one byte per character.
    let body: String = body.bytes().map(char::from).collect();
    world.web(json!({"method": "POST", "path": format!("/passkey/{path}"), "headers": headers, "body": body,
                     "env": {"THERMOCTL_PASSKEY_RP_ID": RP_ID}}))
}

struct Person {
    user: i64,
    cookie: SessionSecret,
}

async fn person(world: &World, name: &str) -> Person {
    let user = world.user(name, &[]).await;
    let mut tx = world.tx().await;
    let (_, cookie) = create_session(&mut tx, user, 3600, &Device::default())
        .await
        .expect("session");
    tx.commit().await.expect("commit");
    Person { user, cookie }
}

/// The options of a ceremony, from one of the sides.
async fn options(world: &mut World, person: Option<&Person>, by_python: bool) -> Json {
    let path = if person.is_some() {
        "registration/options"
    } else {
        "authentication/options"
    };
    if by_python {
        let answer = web(world, path, person.map(|p| &p.cookie), "");
        assert_eq!(answer.status, 200, "{answer:?}");
        return answer.json();
    }
    let Some(person) = person else {
        return passkeys().begin_sign_in(&world.db).await.expect("options");
    };
    let mut signed_in = signed_in(&world.db, Some(&person.cookie))
        .await
        .expect("session");
    let options = passkeys()
        .begin_registration(&mut signed_in.tx, &signed_in.user)
        .await;
    signed_in.finish(options).await.expect("options")
}

async fn register(
    world: &mut World,
    person: &Person,
    payload: &Json,
    by_python: bool,
) -> Registration {
    if by_python {
        let answer = web(
            world,
            "registration/verify",
            Some(&person.cookie),
            &payload.to_string(),
        );
        let body = answer.json();
        let text = |name: &str| body[name].as_str().expect("text").to_owned();
        return match (answer.status, body["status"].as_str()) {
            (200, Some("saved")) => Registration::Saved {
                label: text("label"),
            },
            (400, Some("rejected")) => Registration::Rejected(text("notice")),
            _ => panic!("{answer:?}"),
        };
    }
    let mut signed_in = signed_in(&world.db, Some(&person.cookie))
        .await
        .expect("session");
    let result = passkeys()
        .finish_registration(&mut signed_in.tx, &signed_in.user, payload)
        .await;
    signed_in.finish(result).await.expect("answer")
}

fn device() -> Device {
    Device {
        user_agent: Some("Browser".into()),
        ip: Some("peer".into()),
    }
}

/// The cookie of the new session, or `None` for the uniform refusal.
async fn sign_in(world: &mut World, payload: &Json, by_python: bool) -> Option<SessionSecret> {
    if !by_python {
        let session: Option<NewSession> = passkeys()
            .sign_in(&world.db, &no_wait(), payload, &device())
            .await
            .expect("answer");
        return session.map(|session| session.secret);
    }
    let answer = web(world, "authentication/verify", None, &payload.to_string());
    if answer.status == 401 {
        assert_eq!(
            answer.json(),
            json!({"status": "rejected", "notice": thermoctl_auth::passkeys::REJECTED})
        );
        return None;
    }
    assert_eq!(answer.status, 200, "{answer:?}");
    let cookie = answer.header("set-cookie").expect("cookie");
    let value = cookie
        .strip_prefix("thermoctl_session=")
        .and_then(|rest| rest.split(';').next());
    Some(SessionSecret::new(value.expect("session")))
}

fn answer(world: &mut World, options: &Json, more: Json) -> Json {
    let mut argument = json!({"options": options});
    for (name, value) in more.as_object().expect("object") {
        argument[name] = value.clone();
    }
    world.python.call("device_answer", argument)
}

async fn registered(world: &mut World, person: &Person) {
    let options = options(world, Some(person), false).await;
    let payload = answer(world, &options, json!({}));
    let saved = register(world, person, &payload, false).await;
    assert_eq!(
        saved,
        Registration::Saved {
            label: "Passkey".into()
        }
    );
}

async fn challenges(world: &World) -> usize {
    world.all::<PasskeyChallenge>().await.len()
}

#[tokio::test(flavor = "multi_thread")]
async fn a_key_of_one_side_signs_in_at_the_other() {
    for mut world in worlds().await {
        let person = person(&world, "a").await;
        let mut stored = Vec::new();
        for algorithm in [-7, -8, -35, -257] {
            for by_python in [false, true] {
                let name = format!("{algorithm} {by_python}");
                let mine = options(&mut world, Some(&person), false).await;
                let theirs = options(&mut world, Some(&person), true).await;
                let without_challenge = |options: &Json| {
                    let mut options = options.clone();
                    assert_eq!(options["challenge"].take().as_str().map(str::len), Some(43));
                    options
                };
                assert_eq!(without_challenge(&mine), without_challenge(&theirs));
                assert_eq!(
                    mine["excludeCredentials"].as_array().map(Vec::len),
                    Some(stored.len())
                );

                // Options of one side, checked by the other.
                let asked = if by_python { mine } else { theirs };
                let mut payload = answer(
                    &mut world,
                    &asked,
                    json!({"device": name, "algorithm": algorithm}),
                );
                payload["label"] = json!(format!("  {name} "));
                let saved = register(&mut world, &person, &payload, by_python).await;
                assert_eq!(
                    saved,
                    Registration::Saved {
                        label: name.clone()
                    }
                );
                let row = world.all::<UserPasskey>().await.pop().expect("passkey");
                assert_eq!(
                    (
                        row.user_id,
                        row.sign_count,
                        Some(row.credential_id.as_str())
                    ),
                    (person.user, 0, payload["id"].as_str())
                );
                stored.push(row.id);

                for (n, by_python) in [false, true, true, false].into_iter().enumerate() {
                    let asked = options(&mut world, None, !by_python).await;
                    let payload = answer(&mut world, &asked, json!({"device": name}));
                    let cookie = sign_in(&mut world, &payload, by_python)
                        .await
                        .expect("signed in");
                    let used = world.get::<UserPasskey>(row.id).await;
                    assert_eq!(used.sign_count, n as i64 + 1);
                    assert!(used.last_used_at.is_some());
                    let mut tx = world.tx().await;
                    let session = resolve_session(&mut tx, &cookie, false)
                        .await
                        .expect("resolve")
                        .expect("session");
                    tx.commit().await.expect("end");
                    assert_eq!(session.user_id, person.user);
                    assert_eq!(
                        (session.user_agent.as_deref(), session.ip_address.as_deref()),
                        (Some("Browser"), Some("peer"))
                    );
                    // The same answer again is worth nothing at either side.
                    assert!(sign_in(&mut world, &payload, false).await.is_none());
                    assert!(sign_in(&mut world, &payload, true).await.is_none());
                }
            }
        }
        // Both write the same into the audit log.
        let lines = world.audit().await;
        for action in ["passkey.registered", "login"] {
            let entries: Vec<_> = lines.iter().filter(|line| line.action == action).collect();
            assert!(entries.len() >= 8, "{action}");
            for line in entries {
                assert_eq!(
                    (line.source.as_str(), line.user_id, &line.detail),
                    ("web", Some(person.user), &None)
                );
                match action {
                    "login" => {
                        assert_eq!(line.summary, "Anmeldung als 'a' per Passkey");
                        assert_eq!(line.object, ("user".into(), Some(person.user.to_string())));
                    }
                    _ => assert!(
                        line.summary.starts_with("Passkey '-")
                            && line.summary.ends_with("' hinterlegt")
                    ),
                }
            }
        }
        assert!(world.get::<User>(person.user).await.last_login_at.is_some());
        note(&format!(
            "{:?}: passkeys of 4 algorithms, 32 sign-ins across both sides",
            world.backend
        ));
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn an_assertion_is_refused_for_each_reason_with_pythons_entry() {
    for mut world in worlds().await {
        let person = person(&world, "a").await;
        registered(&mut world, &person).await;
        let id = world.all::<UserPasskey>().await[0].id;
        // What is wrong, and whether the reason has the same words on both sides.
        let cases = [
            (
                "a foreign origin",
                json!({"origin": "https://evil.example"}),
                true,
            ),
            (
                "a similar origin",
                json!({"origin": "https://heating.example.evil.example"}),
                true,
            ),
            ("no TLS", json!({"origin": "http://heating.example"}), true),
            (
                "a slash",
                json!({"origin": "https://heating.example/"}),
                true,
            ),
            (
                "another relying party",
                json!({"change": {"rp_id": "evil.example"}}),
                true,
            ),
            ("nobody present", json!({"change": {"clear": 1}}), true),
            ("no verification", json!({"change": {"clear": 4}}), true),
            (
                "the other type",
                json!({"change": {"client": {"type": "webauthn.create"}}}),
                true,
            ),
            ("no type", json!({"change": {"without": ["type"]}}), true),
            (
                "no origin",
                json!({"change": {"without": ["origin"]}}),
                true,
            ),
            (
                "the counter stands still",
                json!({"change": {"counter": 5}}),
                true,
            ),
            (
                "the counter goes back",
                json!({"change": {"counter": 4}}),
                true,
            ),
            (
                "the counter starts again",
                json!({"change": {"counter": 0}}),
                true,
            ),
            (
                "the key of another device",
                json!({"device": "stranger", "change": {}}),
                true,
            ),
            (
                "another raw id",
                json!({"change": {"answer": {"rawId": "AAAA"}}}),
                true,
            ),
            (
                "no raw id",
                json!({"change": {"answer": {"rawId": null}}}),
                true,
            ),
            (
                "another credential type",
                json!({"change": {"answer": {"type": "password"}}}),
                true,
            ),
            (
                "no signature",
                json!({"change": {"response": {"signature": null}}}),
                true,
            ),
            (
                "an empty signature",
                json!({"change": {"response": {"signature": ""}}}),
                true,
            ),
            (
                "no authenticator data",
                json!({"change": {"response": {"authenticatorData": null}}}),
                true,
            ),
            (
                "cut authenticator data",
                json!({"change": {"response": {"authenticatorData": "AAAA"}}}),
                false,
            ),
            (
                "not base64",
                json!({"change": {"response": {"authenticatorData": "\u{e4}"}}}),
                false,
            ),
            (
                "backed up but not eligible",
                json!({"change": {"set": 16}}),
                false,
            ),
        ];
        for (what, mut more, same_words) in cases {
            let mut reasons = Vec::new();
            for by_python in [false, true] {
                world
                    .change::<UserPasskey>(id, |passkey| passkey.sign_count = 5)
                    .await;
                let options = options(&mut world, None, by_python).await;
                if what == "the key of another device" {
                    let known = world.get::<UserPasskey>(id).await.credential_id;
                    more["change"] = json!({"answer": {"id": known, "rawId": known}});
                }
                if more["change"]["counter"].is_null() {
                    more["change"]["counter"] = json!(6);
                }
                let sent = answer(&mut world, &options, more.clone());
                let before = (
                    world.audit().await.len(),
                    world.all::<Session>().await.len(),
                );
                assert!(
                    sign_in(&mut world, &sent, by_python).await.is_none(),
                    "{what} {by_python}"
                );
                assert_eq!(challenges(&world).await, 0, "{what}: used up");
                let after = (
                    world.audit().await.len(),
                    world.all::<Session>().await.len(),
                );
                assert_eq!(after, (before.0 + 1, before.1), "{what} {by_python}");
                assert_eq!(world.get::<UserPasskey>(id).await.sign_count, 5);
                let line = world.audit().await.pop().expect("entry");
                assert_eq!(
                    (line.action.as_str(), line.summary.as_str(), line.user_id),
                    (
                        "login_failed",
                        "Passkey-Anmeldung fehlgeschlagen",
                        Some(person.user)
                    )
                );
                assert_eq!(line.object, ("user".into(), Some(person.user.to_string())));
                reasons.push(line.detail.expect("reason"));
            }
            assert!(
                reasons[0].starts_with("Signatur nicht bestanden: "),
                "{what}: {reasons:?}"
            );
            if same_words {
                assert_eq!(reasons[0], reasons[1], "{what}");
            }
        }
        // Nothing was wrong with the key itself.
        let options = options(&mut world, None, false).await;
        let sent = answer(&mut world, &options, json!({"change": {"counter": 6}}));
        assert!(sign_in(&mut world, &sent, false).await.is_some());
        note(&format!(
            "{:?}: 23 faulty assertions refused as in Python",
            world.backend
        ));
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_registration_is_refused_for_each_reason_with_pythons_words() {
    for mut world in worlds().await {
        let person = person(&world, "a").await;
        let cases = [
            (
                "a foreign origin",
                json!({"origin": "https://evil.example"}),
                true,
            ),
            (
                "another relying party",
                json!({"change": {"rp_id": "evil.example"}}),
                true,
            ),
            ("nobody present", json!({"change": {"clear": 1}}), true),
            ("no verification", json!({"change": {"clear": 4}}), true),
            (
                "the other type",
                json!({"change": {"client": {"type": "webauthn.get"}}}),
                true,
            ),
            (
                "another raw id",
                json!({"change": {"answer": {"rawId": "AAAA"}}}),
                true,
            ),
            ("no id", json!({"change": {"answer": {"id": null}}}), true),
            (
                "another credential type",
                json!({"change": {"answer": {"type": "x"}}}),
                true,
            ),
            (
                "no attestation",
                json!({"change": {"response": {"attestationObject": null}}}),
                true,
            ),
            (
                "broken attestation",
                json!({"change": {"response": {"attestationObject": "AAAA"}}}),
                false,
            ),
            (
                "an algorithm not offered",
                json!({"device": "p521", "algorithm": -36}),
                false,
            ),
            ("no credential", json!({"change": {"clear": 64}}), false),
        ];
        for (what, more, same_words) in &cases {
            let mut notices = Vec::new();
            for by_python in [false, true] {
                let options = options(&mut world, Some(&person), !by_python).await;
                let sent = answer(&mut world, &options, more.clone());
                let Registration::Rejected(notice) =
                    register(&mut world, &person, &sent, by_python).await
                else {
                    panic!("{what} {by_python}: accepted");
                };
                assert_eq!(challenges(&world).await, 0, "{what}: used up");
                notices.push(notice);
            }
            assert!(
                notices[0].starts_with("Registrierung nicht bestanden: "),
                "{what}: {notices:?}"
            );
            if *same_words {
                assert_eq!(notices[0], notices[1], "{what}");
            }
        }
        // Answers that name no challenge.
        let options = options(&mut world, Some(&person), false).await;
        for sent in [
            json!({}),
            json!({"response": null}),
            json!({"response": {}}),
            json!({"response": {"clientDataJSON": 5}}),
            json!({"response": {"clientDataJSON": ""}}),
            json!({"response": {"clientDataJSON": "e30"}}),
            json!({"response": {"clientDataJSON": "W10"}}),
            json!({"response": {"clientDataJSON": "eyJjaGFsbGVuZ2UiOjV9"}}),
            json!({"response": {"clientDataJSON": "eyJjaGFsbGVuZ2UiOiJ4In0="}}),
        ] {
            let mine = register(&mut world, &person, &sent, false).await;
            assert!(matches!(mine, Registration::Rejected(_)));
            assert_eq!(
                mine,
                register(&mut world, &person, &sent, true).await,
                "{sent}"
            );
            for by_python in [false, true] {
                assert!(sign_in(&mut world, &sent, by_python).await.is_none());
            }
        }
        assert_eq!(challenges(&world).await, 1);
        assert!(world.all::<UserPasskey>().await.is_empty());
        assert!(world.audit().await.is_empty());

        // The same authenticator twice.
        let sent = answer(&mut world, &options, json!({}));
        register(&mut world, &person, &sent, false).await;
        for by_python in [false, true] {
            let options = self::options(&mut world, Some(&person), by_python).await;
            let sent = answer(&mut world, &options, json!({}));
            let again = register(&mut world, &person, &sent, by_python).await;
            assert_eq!(
                again,
                Registration::Rejected("Dieser Passkey ist bereits hinterlegt.".into())
            );
        }
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn labels_are_cut_as_in_python() {
    for mut world in worlds().await {
        let person = person(&world, "a").await;
        for (n, label) in [
            json!(null),
            json!(""),
            json!(" \u{1c} "),
            json!("ä".repeat(121)),
            json!(5),
            json!(0),
            json!([]),
            json!("  a b "),
        ]
        .into_iter()
        .enumerate()
        {
            let mut saved = Vec::new();
            for by_python in [false, true] {
                let options = options(&mut world, Some(&person), by_python).await;
                let mut sent = answer(
                    &mut world,
                    &options,
                    json!({"device": format!("{n}{by_python}")}),
                );
                sent["label"] = label.clone();
                saved.push(register(&mut world, &person, &sent, by_python).await);
            }
            assert!(matches!(saved[0], Registration::Saved { .. }));
            assert_eq!(saved[0], saved[1], "{label}");
        }
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_challenge_is_good_for_one_ceremony_two_minutes_and_one_answer() {
    for mut world in worlds().await {
        let person = person(&world, "a").await;
        registered(&mut world, &person).await;
        for by_python in [false, true] {
            // For the other ceremony.
            let asked = options(&mut world, None, by_python).await;
            let mut wrong = json!({"rp": {"id": RP_ID}});
            wrong["challenge"] = asked["challenge"].clone();
            let sent = answer(&mut world, &wrong, json!({"device": "other"}));
            let refused = register(&mut world, &person, &sent, by_python).await;
            assert_eq!(
                refused,
                Registration::Rejected(
                    "Challenge war für 'anmeldung' ausgegeben, nicht für 'registrierung'.".into()
                )
            );
            assert_eq!(challenges(&world).await, 0);
            let asked = options(&mut world, Some(&person), by_python).await;
            let wrong = json!({"rpId": RP_ID, "challenge": asked["challenge"]});
            let sent = answer(&mut world, &wrong, json!({}));
            assert!(sign_in(&mut world, &sent, by_python).await.is_none());
            assert_eq!(challenges(&world).await, 0);

            // Too old, by one side's clock and the other's row.
            for (age, accepted) in [(-125, false), (-110, true)] {
                let asked = options(&mut world, None, !by_python).await;
                let row = world
                    .all::<PasskeyChallenge>()
                    .await
                    .pop()
                    .expect("challenge")
                    .id;
                world
                    .change::<PasskeyChallenge>(row, |c| c.created_at = seconds_from_now(age))
                    .await;
                let sent = answer(&mut world, &asked, json!({}));
                assert_eq!(
                    sign_in(&mut world, &sent, by_python).await.is_some(),
                    accepted,
                    "{age}"
                );
                assert_eq!(challenges(&world).await, 0);
            }
            let asked = options(&mut world, Some(&person), by_python).await;
            let row = world
                .all::<PasskeyChallenge>()
                .await
                .pop()
                .expect("challenge")
                .id;
            world
                .change::<PasskeyChallenge>(row, |c| c.created_at = seconds_from_now(-125))
                .await;
            let sent = answer(&mut world, &asked, json!({"device": "late"}));
            let refused = register(&mut world, &person, &sent, by_python).await;
            assert_eq!(
                refused,
                Registration::Rejected("Challenge ist abgelaufen.".into())
            );
        }

        // Old ones are removed on the side.
        for age in [-125, -60] {
            let mut row = PasskeyChallenge::new(format!("{age}"), "anmeldung".into());
            row.created_at = seconds_from_now(age);
            world.insert(&row).await;
        }
        let mut tx = world.tx().await;
        assert_eq!(remove_old_challenges(&mut tx).await, Ok(1));
        tx.rollback().await.expect("undo");
        options(&mut world, None, false).await;
        let left: Vec<_> = world
            .all::<PasskeyChallenge>()
            .await
            .into_iter()
            .map(|c| c.challenge)
            .collect();
        assert!(left.len() == 2 && left.contains(&"-60".to_owned()));
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn unknown_keys_and_inactive_accounts_look_like_any_failure() {
    for mut world in worlds().await {
        let person = person(&world, "a").await;
        registered(&mut world, &person).await;
        for by_python in [false, true] {
            let asked = options(&mut world, None, by_python).await;
            let sent = answer(
                &mut world,
                &asked,
                json!({"device": format!("unknown {by_python}")}),
            );
            assert!(sign_in(&mut world, &sent, by_python).await.is_none());
            let line = world.audit().await.pop().expect("entry");
            assert_eq!(
                (line.detail.as_deref(), line.user_id, line.object.1),
                (Some("Unbekannter Passkey"), None, None)
            );

            world
                .change::<User>(person.user, |user| user.is_active = false)
                .await;
            let sessions = world.all::<Session>().await.len();
            // A bad signature is named before the account is looked at.
            for (more, reason) in [
                (json!({}), "Konto gesperrt oder gelöscht"),
                (
                    json!({"change": {"rp_id": "x"}}),
                    "Signatur nicht bestanden: Unexpected RP ID hash",
                ),
            ] {
                let asked = options(&mut world, None, by_python).await;
                let sent = answer(&mut world, &asked, more);
                assert!(sign_in(&mut world, &sent, by_python).await.is_none());
                let line = world.audit().await.pop().expect("entry");
                assert_eq!(
                    (line.detail.as_deref(), line.user_id),
                    (Some(reason), Some(person.user))
                );
            }
            assert_eq!(world.all::<Session>().await.len(), sessions);
            world
                .change::<User>(person.user, |user| user.is_active = true)
                .await;

            // No credential named: refused without an entry. An empty `rawId` still counts as named.
            for (change, entries) in [
                (json!({"id": null, "rawId": null}), 0),
                (json!({"id": "", "rawId": ""}), 1),
                (json!({"id": 5}), 0),
            ] {
                let lines = world.audit().await.len();
                let asked = options(&mut world, None, by_python).await;
                let sent = answer(&mut world, &asked, json!({"change": {"answer": change}}));
                assert!(sign_in(&mut world, &sent, by_python).await.is_none());
                assert_eq!(challenges(&world).await, 0);
                assert_eq!(
                    world.audit().await.len(),
                    lines + entries,
                    "{change} {by_python}"
                );
            }
        }
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn an_answer_sent_twice_at_once_opens_one_session() {
    for mut world in worlds().await {
        let person = person(&world, "a").await;
        registered(&mut world, &person).await;
        for _ in 0..6 {
            let asked = options(&mut world, None, false).await;
            // A counter that never moves does not help here; the challenge has to.
            let sent = answer(&mut world, &asked, json!({"change": {"counter": 0}}));
            let (keys, from, throttle) = (passkeys(), device(), no_wait());
            let attempt = || keys.sign_in(&world.db, &throttle, &sent, &from);
            let (a, b, c) = tokio::join!(attempt(), attempt(), attempt());
            let opened = [a, b, c]
                .into_iter()
                .filter(|result| result.as_ref().expect("an answer").is_some());
            assert_eq!(opened.count(), 1, "{:?}", world.backend);
        }
    }
}

#[tokio::test]
async fn failed_sign_ins_of_an_address_are_counted_until_one_succeeds() {
    for mut world in worlds().await {
        let person = person(&world, "a").await;
        registered(&mut world, &person).await;
        let (keys, from, throttle) = (passkeys(), device(), no_wait());
        for failures in 1..=3 {
            let refused = keys.sign_in(&world.db, &throttle, &json!({}), &from).await;
            assert!(refused.expect("answer").is_none());
            assert_eq!(throttle.failures("passkey:peer"), failures);
        }
        let asked = options(&mut world, None, false).await;
        let sent = answer(&mut world, &asked, json!({}));
        let mut held = Vec::new();
        for _ in 0..MAX_PARALLEL_ATTEMPTS {
            held.push(throttle.attempt("passkey:peer").await.expect("slot"));
        }
        // Not carried out, so the answer is still good afterwards.
        let crowded = keys.sign_in(&world.db, &throttle, &sent, &from).await;
        assert!(crowded.expect("answer").is_none());
        drop(held);
        let opened = keys.sign_in(&world.db, &throttle, &sent, &from).await;
        assert!(opened.expect("answer").is_some());
        assert_eq!(throttle.failures("passkey:peer"), 0);
        world.end().await;
    }
}

#[tokio::test]
async fn a_registration_is_good_for_the_account_it_was_issued_to() {
    for mut world in worlds().await {
        let (one, two) = (person(&world, "a").await, person(&world, "b").await);
        for by_python in [false, true] {
            let asked = options(&mut world, Some(&one), by_python).await;
            let sent = answer(&mut world, &asked, json!({}));
            let result = register(&mut world, &two, &sent, by_python).await;
            assert!(matches!(result, Registration::Rejected(_)), "{result:?}");
        }
        assert!(world.all::<UserPasskey>().await.is_empty());
        world.end().await;
    }
}

#[tokio::test]
async fn only_the_owner_removes_a_passkey() {
    for mut world in worlds().await {
        let owner = person(&world, "a").await;
        let other = person(&world, "b").await;
        registered(&mut world, &owner).await;
        let passkey = world.all::<UserPasskey>().await.pop().expect("passkey");
        let (a, b) = (
            world.get::<User>(owner.user).await,
            world.get::<User>(other.user).await,
        );
        let mut tx = world.tx().await;
        let refused = remove_passkey(&mut tx, &b, &passkey).await;
        assert_eq!(
            refused,
            Err(Error::Refused(
                "Dieser Passkey gehört einem anderen Konto.".into()
            ))
        );
        remove_passkey(&mut tx, &a, &passkey)
            .await
            .expect("removed");
        tx.commit().await.expect("commit");
        assert!(world.all::<UserPasskey>().await.is_empty());
        let line = world.audit().await.pop().expect("entry");
        assert_eq!(
            (line.action.as_str(), line.summary.as_str(), line.user_id),
            (
                "passkey.removed",
                "Passkey 'Passkey' entfernt",
                Some(owner.user)
            )
        );
        for by_python in [false, true] {
            let asked = options(&mut world, None, false).await;
            let sent = answer(&mut world, &asked, json!({}));
            assert!(sign_in(&mut world, &sent, by_python).await.is_none());
        }
        world.end().await;
    }
}

#[test]
fn a_relying_party_is_a_host_name() {
    for wrong in [
        "",
        "https://heating.example",
        "heating.example/",
        "heating.example:443",
    ] {
        assert!(Passkeys::new(wrong, "n", None).is_err(), "{wrong}");
    }
}
