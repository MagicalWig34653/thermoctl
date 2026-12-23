//! Signing in with a password: throttle, audit entries, and what must not be told apart.

use std::sync::Arc;
use std::time::{Duration, Instant};

use serde_json::{Value as Json, json};
use thermoctl_auth::login::{Login, login_key, throttle_key};
use thermoctl_auth::passwords::hash_password;
use thermoctl_auth::secret::Password;
use thermoctl_auth::sessions::{Device, signed_in};
use thermoctl_auth::throttle::{MAX_ENTRIES, MAX_PARALLEL_ATTEMPTS, Throttle, TooManyAttempts};
use thermoctl_db::models::{AuditEvent, Session, Setting, User};

use crate::common::{Backend, Python, World, note, python_interpreter, worlds};
use crate::credentials::settings;

const PASSWORD: &str = "correct horse battery";
const QUICK: Duration = Duration::from_micros(10);

async fn login() -> Login {
    Login::new(Throttle::with_second(QUICK))
        .await
        .expect("login")
}

async fn user(world: &World, name: &str) -> i64 {
    let id = world.user(name, &[("zone.read", None)]).await;
    let hash = hash_password(&Password::new(PASSWORD)).await.expect("hash");
    world.change::<User>(id, |u| u.password_hash = hash).await;
    id
}

async fn opens(login: &Login, world: &World, name: &str, password: &str) -> bool {
    let session = login
        .attempt(
            &world.db,
            name,
            &Password::new(password),
            &Device::default(),
        )
        .await;
    session.expect("answer").is_some()
}

#[tokio::test(flavor = "multi_thread")]
async fn sign_in_opens_a_session_and_writes_what_python_writes() {
    for mut world in worlds().await {
        let id = user(&world, "Lino").await;
        settings(&world).await;
        world
            .change::<Setting>(1, |s| s.session_lifetime_seconds = 321)
            .await;
        let login = login().await;
        let device = Device {
            user_agent: Some("ua".into()),
            ip: Some("192.0.2.7".into()),
        };
        let made = login
            .attempt(&world.db, "Lino", &Password::new(PASSWORD), &device)
            .await;
        let made = made.expect("answer").expect("session");
        assert_eq!((made.user_id, made.lifetime_s), (id, 321));
        let request = signed_in(&world.db, Some(&made.secret))
            .await
            .expect("signed in");
        assert!(request.user.last_login_at.is_some());
        let row = world.get::<Session>(request.session_id).await;
        request.finish(Ok(())).await.expect("end");
        assert_eq!(
            (row.user_agent.as_deref(), row.ip_address.as_deref()),
            (Some("ua"), Some("192.0.2.7"))
        );
        assert_eq!(
            world.py("resolve_session", json!({"cookie": made.secret.expose()}))["user_id"],
            json!(id)
        );
        assert!(!opens(&login, &world, "Lino", "wrong password").await);
        assert!(!opens(&login, &world, "nobody", PASSWORD).await);

        for (name, password) in [
            ("Lino", PASSWORD),
            ("Lino", "wrong password"),
            ("nobody", PASSWORD),
        ] {
            let answer = world.py(
                "attempt_login",
                json!({"username": name, "password": password}),
            );
            if let Some(secret) = answer.as_str() {
                let secret = thermoctl_auth::secret::SessionSecret::new(secret);
                assert!(signed_in(&world.db, Some(&secret)).await.is_ok());
            }
            assert_eq!(answer.is_string(), (name, password) == ("Lino", PASSWORD));
        }
        let lines = world.audit().await;
        assert_eq!(lines.len(), 6);
        assert_eq!(lines[..3], lines[3..]);
        assert_eq!(lines[1].summary, "Anmeldung als 'Lino' fehlgeschlagen");
        assert_eq!(lines[1].user_id, None);
        assert!(!format!("{lines:?}").contains(PASSWORD));
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn an_inactive_or_unknown_account_is_refused_after_the_same_work() {
    for world in worlds().await {
        let id = user(&world, "a").await;
        let login = login().await;
        let started = Instant::now();
        assert!(opens(&login, &world, "a", PASSWORD).await);
        let known = started.elapsed();
        world.change::<User>(id, |u| u.is_active = false).await;
        for name in ["a", "unknown"] {
            let started = Instant::now();
            assert!(!opens(&login, &world, name, PASSWORD).await);
            assert!(started.elapsed() * 3 > known, "{name} answers too fast");
        }
        // The right password of an inactive account is a failure like any other.
        let key = {
            let mut tx = world.tx().await;
            let key = throttle_key(&mut tx, "a").await.expect("key");
            tx.commit().await.expect("end of reading");
            key
        };
        assert_eq!(login.throttle.failures(&key), 1);
        assert_eq!(world.all::<Session>().await.len(), 1);
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn too_long_input_is_refused_without_check_or_entry() {
    for world in worlds().await {
        let login = login().await;
        assert!(!opens(&login, &world, &"n".repeat(65), PASSWORD).await);
        assert!(!opens(&login, &world, "n", &"p".repeat(1025)).await);
        assert_eq!(login.throttle.remembered(), 0);
        assert!(world.all::<AuditEvent>().await.is_empty());
        assert!(!opens(&login, &world, &"ä".repeat(64), &"p".repeat(1024)).await);
        assert_eq!(world.all::<AuditEvent>().await.len(), 1);
    }
}

/// Changes the account while the attempt waits, after the old hash was read.
async fn changed_meanwhile(change: impl Fn(&mut User)) {
    for world in worlds().await {
        let id = user(&world, "a").await;
        let login = Arc::new(
            Login::new(Throttle::with_second(Duration::from_millis(400)))
                .await
                .expect("login"),
        );
        let attempt = async { opens(&login, &world, "a", PASSWORD).await };
        let meanwhile = async {
            tokio::time::sleep(Duration::from_millis(150)).await;
            world.change::<User>(id, &change).await;
        };
        let (opened, ()) = tokio::join!(attempt, meanwhile);
        assert!(!opened);
        assert!(world.all::<Session>().await.is_empty());
        assert_eq!(
            world.audit().await.last().expect("entry").action,
            "login_failed"
        );
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_password_set_during_the_check_leaves_no_session() {
    let other = hash_password(&Password::new("another password"))
        .await
        .expect("hash");
    changed_meanwhile(|user| user.password_hash = other.clone()).await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_deactivation_during_the_check_leaves_no_session() {
    changed_meanwhile(|user| user.is_active = false).await;
}

#[tokio::test(flavor = "multi_thread")]
async fn the_wait_holds_no_transaction() {
    for world in worlds().await {
        user(&world, "a").await;
        let login = Login::new(Throttle::with_second(Duration::from_secs(60)))
            .await
            .expect("login");
        // More waiting sign-ins than the pool has connections, and still one to work with.
        let names: Vec<String> = (0..40).map(|n| format!("invented {n}")).collect();
        let mut waiting: Vec<_> = names
            .iter()
            .map(|name| Box::pin(opens(&login, &world, name, "wrong password")))
            .collect();
        for (before, attempt) in waiting.iter_mut().enumerate() {
            // Drives each up to its wait.
            let deadline = Instant::now() + Duration::from_secs(20);
            while login.throttle.remembered() == before {
                assert!(
                    Instant::now() < deadline,
                    "attempt {before} does not get to its wait"
                );
                let driven = tokio::time::timeout(Duration::from_millis(10), &mut *attempt).await;
                assert!(driven.is_err());
            }
        }
        let started = Instant::now();
        world.all::<User>().await;
        assert!(started.elapsed() < Duration::from_secs(2));
        assert_eq!(login.throttle.remembered(), names.len());
    }
}

#[tokio::test(start_paused = true)]
async fn waits_double_up_to_five_seconds_and_start_again_after_a_success() {
    let throttle = Throttle::default();
    for seconds in [1, 2, 4, 5, 5, 5] {
        let started = tokio::time::Instant::now();
        throttle.attempt("a").await.expect("slot");
        assert_eq!(started.elapsed().as_secs(), seconds);
    }
    assert_eq!(throttle.failures("a"), 6);
    throttle.attempt("a").await.expect("slot").succeeded();
    assert_eq!(throttle.failures("a"), 0);
    let started = tokio::time::Instant::now();
    throttle.attempt("a").await.expect("slot");
    assert_eq!(started.elapsed().as_secs(), 1);
}

#[tokio::test(start_paused = true)]
async fn parallel_attempts_are_counted_before_they_wait_and_bounded() {
    let throttle = Throttle::default();
    let started = tokio::time::Instant::now();
    let wait = async || {
        let attempt = throttle.attempt("a").await;
        (attempt.is_ok(), started.elapsed().as_secs())
    };
    let answers = tokio::join!(wait(), wait(), wait(), wait(), wait(), wait());
    assert_eq!(
        answers,
        (
            (true, 1),
            (true, 2),
            (true, 4),
            (true, 5),
            (true, 5),
            (false, 0)
        )
    );
    assert_eq!(
        throttle.failures("a"),
        MAX_PARALLEL_ATTEMPTS,
        "the refused one is not counted"
    );
    assert!(
        throttle.attempt("a").await.is_ok(),
        "the places are free again"
    );
}

#[tokio::test(start_paused = true)]
async fn an_abandoned_attempt_gives_its_place_back() {
    let throttle = Throttle::default();
    for _ in 0..20 {
        let waiting = throttle.attempt("a");
        assert!(
            tokio::time::timeout(Duration::from_millis(1), waiting)
                .await
                .is_err()
        );
    }
    let mut held = Vec::new();
    for _ in 0..MAX_PARALLEL_ATTEMPTS {
        held.push(throttle.attempt("a").await.expect("slot"));
    }
    assert!(matches!(throttle.attempt("a").await, Err(TooManyAttempts)));
}

#[tokio::test(start_paused = true)]
async fn the_memory_is_bounded_and_forgets_the_oldest_name() {
    let throttle = Throttle::default();
    for number in 0..MAX_ENTRIES + 10 {
        throttle
            .attempt(&format!("name {number}"))
            .await
            .expect("slot");
    }
    assert_eq!(throttle.remembered(), MAX_ENTRIES);
    assert_eq!(throttle.failures("name 9"), 0);
    assert_eq!(throttle.failures("name 10"), 1);
}

#[test]
fn a_name_is_folded_as_in_python_for_every_character() {
    let Some(interpreter) = python_interpreter() else {
        return;
    };
    let mut python = Python::start(&interpreter);
    // Pairs of code point and key, for all keys that are not simply `name:x<c>x`.
    let theirs = python.call("login_keys", Json::Null);
    let theirs: std::collections::HashMap<u32, Option<&str>> = theirs
        .as_array()
        .expect("list")
        .iter()
        .map(|pair| {
            (
                u32::try_from(pair[0].as_u64().expect("code")).expect("code"),
                pair[1].as_str(),
            )
        })
        .collect();
    let (mut compared, mut newer) = (0, 0);
    for c in '\0'..=char::MAX {
        let mine = login_key(&format!("x{c}x"));
        let plain = format!("name:x{c}x");
        match theirs.get(&u32::from(c)) {
            // Not assigned yet in Python's older Unicode tables.
            Some(None) => newer += usize::from(mine != plain),
            Some(Some(key)) => assert_eq!(&mine, key, "{c:?}"),
            None => assert_eq!(mine, plain, "{c:?}"),
        }
        compared += 1;
    }
    assert!(newer < 2000, "{newer}");
    note(&format!(
        "{compared} characters folded as in Python, {newer} of them newer than its Unicode"
    ));
}

#[test]
fn names_that_differ_keep_their_own_counter() {
    let keys: std::collections::HashSet<String> =
        ["lino", "lina", "li no", "lino1", "", "l", "лино"]
            .iter()
            .map(|name| login_key(name))
            .collect();
    assert_eq!(keys.len(), 7);
    for same in [
        "LINO",
        " lino\t",
        "ｌｉｎｏ",
        "li\u{ad}no",
        "l\u{ed}no",
        "lino\u{0}",
        "\u{feff}lino",
    ] {
        assert_eq!(login_key(same), "name:lino", "{same:?}");
    }
    assert_eq!(login_key("Stra\u{df}e \u{664}"), "name:strasse 4");
}

#[tokio::test(flavor = "multi_thread")]
async fn every_spelling_of_an_account_has_one_key_on_both_sides() {
    for mut world in worlds().await {
        let names = [
            "lino",
            "LINO",
            "lino ",
            "l\u{ed}no",
            "li\u{34f}no",
            "li\u{640}no",
            "lin\u{f8}",
            "o'neill",
            "",
            "invented",
            "日本",
            "\u{1f600}",
            "a\u{0}b",
            "%_",
        ];
        let mut keys = Vec::new();
        for name in names {
            let mut tx = world.tx().await;
            keys.push(throttle_key(&mut tx, name).await.expect("key"));
            tx.commit().await.expect("end");
        }
        assert_eq!(
            json!(keys),
            world.py("throttle_keys", json!({"names": names}))
        );
        if world.backend == Backend::MariaDb {
            assert!(keys.iter().all(|key| key.starts_with("kollation:")));
            assert!(keys[1..7].iter().all(|key| *key == keys[0]));
        }
        assert_ne!(keys[0], keys[7]);
        // The counter of one spelling slows down the others.
        user(&world, "lino").await;
        let login = login().await;
        for name in ["lino", "LINO", " l\u{ed}no".trim()] {
            assert!(!opens(&login, &world, name, "wrong password").await);
        }
        assert_eq!(login.throttle.failures(&keys[0]), 3);
        assert_eq!(login.throttle.remembered(), 1);
        world.end().await;
    }
}
