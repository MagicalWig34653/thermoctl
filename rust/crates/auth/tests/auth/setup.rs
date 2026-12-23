//! The first administrator: the same requests at Python's application and at Rust, each on a
//! database without users, with every answer and everything stored compared.

use serde_json::{Value as Json, json};
use thermoctl_auth::Error;
use thermoctl_auth::secret::{Password, SetupCode};
use thermoctl_auth::setup::{self, SetupRequest};
use thermoctl_db::DateTime;
use thermoctl_db::models::SetupToken;

use crate::common::{Backend, World, note, python_interpreter, seconds_from_now, worlds};

const PASSWORD: &str = "a long enough password";

/// What is stored, with the parts that differ by nature reduced to whether they are there.
fn state(world: &mut World) -> Json {
    let tables = [
        "user",
        "access_group",
        "group_permission",
        "user_access_group",
        "setpoint_mode",
        "setting",
        "setup_token",
        "audit_event",
    ];
    let mut state = serde_json::Map::new();
    for table in tables {
        let mut rows = world.python_rows(table);
        for row in rows.as_array_mut().expect("rows") {
            let row = row.as_object_mut().expect("row");
            for (column, value) in row.iter_mut() {
                let by_nature = column.ends_with("_at") || column.ends_with("_hash");
                if by_nature && !value.is_null() {
                    *value = json!("set");
                }
            }
        }
        state.insert(table.to_owned(), rows);
    }
    Json::Object(state)
}

#[derive(Debug, Clone)]
struct Form {
    username: String,
    display_name: String,
    password: String,
    timezone: String,
    token: String,
}

type Outcome = (u16, String, String);

async fn in_rust(world: &World, form: &Form) -> Outcome {
    let password = Password::new(form.password.clone());
    let token = SetupCode::new(form.token.clone());
    let request = SetupRequest {
        username: &form.username,
        display_name: &form.display_name,
        password: &password,
        timezone: &form.timezone,
        setup_token: &token,
    };
    match setup::complete(&world.db, request).await {
        Ok(()) => (200, String::new(), String::new()),
        Err(Error::Denied(refusal)) => (
            refusal.status,
            refusal.field.unwrap_or_default().to_owned(),
            refusal.detail,
        ),
        Err(other) => panic!("{form:?}: {other}"),
    }
}

fn in_python(world: &mut World, form: &Form) -> Outcome {
    let body = json!({
        "username": form.username, "display_name": form.display_name, "password": form.password,
        "timezone": form.timezone, "setup_token": form.token,
    });
    // The bridge takes one character per byte.
    let body: String = body.to_string().bytes().map(char::from).collect();
    let answer = world.web(
        json!({"method": "POST", "path": "/ui-api/setup", "body": body,
        "headers": [["content-type", "application/json"]]}),
    );
    if answer.status == 200 {
        return (200, String::new(), String::new());
    }
    let body = answer.json();
    let text = |name: &str| body[name].as_str().unwrap_or_default().to_owned();
    (answer.status, text("field"), text("detail"))
}

async fn create_token(world: &World) -> String {
    let mut tx = world.tx().await;
    let token = setup::create_setup_token(&mut tx).await.expect("token");
    tx.commit().await.expect("commit");
    token.expose().to_owned()
}

async fn copy_token(world: &World, plaintext: &str) {
    let row = SetupToken::new(thermoctl_auth::secret::hash_secret(plaintext));
    world.insert(&row).await;
}

async fn unused(world: &World) -> bool {
    let mut tx = world.tx().await;
    let unused = setup::unused_setup_token_exists(&mut tx)
        .await
        .expect("token");
    tx.commit().await.expect("end of reading");
    unused
}

async fn needed(world: &World) -> bool {
    let mut tx = world.tx().await;
    let needed = setup::setup_needed(&mut tx).await.expect("users");
    tx.commit().await.expect("end of reading");
    needed
}

async fn age_tokens(world: &World, created: DateTime) {
    for token in world.all::<SetupToken>().await {
        world
            .change::<SetupToken>(token.id, |t| t.created_at = created)
            .await;
    }
}

#[tokio::test]
async fn every_refusal_and_the_setup_itself_as_in_python() {
    let Some(interpreter) = python_interpreter() else {
        return;
    };
    for mut world in worlds().await {
        let backend = world.backend;
        let mut python = World::new(&interpreter, backend).await;
        assert!(needed(&world).await);
        assert!(!unused(&world).await);

        // Each side holds a token the other one made, in rows of the same order.
        let consumed = python.py("setup_token", json!({}));
        let consumed = consumed.as_str().expect("token").to_owned();
        copy_token(&world, &consumed).await;
        let fresh = create_token(&world).await;
        copy_token(&python, &fresh).await;
        assert!(unused(&world).await);

        let good = Form {
            username: "  first ".into(),
            display_name: " Erste Person\t".into(),
            password: PASSWORD.into(),
            timezone: " Europe/Vienna ".into(),
            token: format!(" {consumed}\n"),
        };
        let with = |change: &dyn Fn(&mut Form)| {
            let mut form = good.clone();
            change(&mut form);
            form
        };
        let long = |n: usize| "ä".repeat(n);
        let cases: Vec<(&str, Form, u16, &str)> = vec![
            (
                "long name",
                with(&|f| f.username = long(65)),
                422,
                "username",
            ),
            (
                "long display name",
                with(&|f| f.display_name = long(129)),
                422,
                "display_name",
            ),
            (
                "long zone",
                with(&|f| f.timezone = long(65)),
                422,
                "timezone",
            ),
            (
                "long password",
                with(&|f| f.password = long(1025)),
                422,
                "password",
            ),
            (
                "long token",
                with(&|f| f.token = long(257)),
                422,
                "setup_token",
            ),
            (
                "blank name",
                with(&|f| f.username = " \u{a0}".into()),
                422,
                "username",
            ),
            (
                "blank display name",
                with(&|f| f.display_name = String::new()),
                422,
                "display_name",
            ),
            (
                "blank zone",
                with(&|f| f.timezone = "\n".into()),
                422,
                "timezone",
            ),
            (
                "no token",
                with(&|f| f.token = String::new()),
                403,
                "setup_token",
            ),
            (
                "wrong token",
                with(&|f| f.token = "guess".into()),
                403,
                "setup_token",
            ),
            (
                "short password",
                with(&|f| f.password = "elevenchars".into()),
                422,
                "password",
            ),
            (
                "unknown zone",
                with(&|f| f.timezone = "Mars/Olympus".into()),
                422,
                "timezone",
            ),
            (
                "wrong case",
                with(&|f| f.timezone = "europe/vienna".into()),
                422,
                "timezone",
            ),
            (
                "path",
                with(&|f| f.timezone = "../zone".into()),
                422,
                "timezone",
            ),
        ];
        let before = state(&mut world);
        for (what, form, status, field) in cases {
            let mine = in_rust(&world, &form).await;
            assert_eq!(mine, in_python(&mut python, &form), "{backend:?} {what}");
            assert_eq!(
                (mine.0, mine.1.as_str()),
                (status, field),
                "{backend:?} {what}"
            );
        }
        assert_eq!(state(&mut world), before, "a refusal stores nothing");

        // One hour, to the second.
        age_tokens(&world, seconds_from_now(-3601)).await;
        age_tokens(&python, seconds_from_now(-3601)).await;
        assert!(!unused(&world).await);
        let expired = in_rust(&world, &good).await;
        assert_eq!(
            expired,
            in_python(&mut python, &good),
            "{backend:?} expired"
        );
        assert_eq!(expired.0, 403);
        age_tokens(&world, seconds_from_now(-3500)).await;
        age_tokens(&python, seconds_from_now(-3500)).await;
        assert!(unused(&world).await);

        let done = in_rust(&world, &good).await;
        assert_eq!(done, in_python(&mut python, &good), "{backend:?} setup");
        assert_eq!(done.0, 200);
        assert!(!needed(&world).await);
        let (mine, theirs) = (state(&mut world), state(&mut python));
        for (table, rows) in theirs.as_object().expect("tables") {
            assert_eq!(&mine[table], rows, "{backend:?} {table}");
        }
        // The password set here signs in there, and the reverse.
        for (from, at) in [(&mut world, 0), (&mut python, 1)] {
            let hash = from.python_rows("user")[0]["password_hash"].clone();
            let accepted = from.python.call("verify_password", json!([PASSWORD, hash]));
            assert_eq!(accepted, json!(true), "{backend:?} {at}");
        }

        // Over, also with the token nobody has used.
        for token in [&good.token, &fresh] {
            let again = with(&|f| f.token = token.clone());
            let closed = in_rust(&world, &again).await;
            assert_eq!(closed, in_python(&mut python, &again), "{backend:?} closed");
            assert_eq!(closed, (404, String::new(), setup::CLOSED.to_owned()));
        }
        note(&format!("{backend:?}: setup as in Python"));
        python.end().await;
        world.end().await;
    }
}

#[tokio::test]
async fn a_used_token_stays_used() {
    for world in worlds().await {
        let token = create_token(&world).await;
        for row in world.all::<SetupToken>().await {
            let used = seconds_from_now(0);
            world
                .change::<SetupToken>(row.id, |t| t.consumed_at = Some(used))
                .await;
        }
        assert!(!unused(&world).await);
        let form = Form {
            username: "first".into(),
            display_name: "First".into(),
            password: PASSWORD.into(),
            timezone: "UTC".into(),
            token,
        };
        assert_eq!(in_rust(&world, &form).await.0, 403, "{:?}", world.backend);
        world.end().await;
    }
}

/// Whether Rust takes a zone is compared for every name the system lists.
#[tokio::test]
async fn zone_names_are_those_python_takes() {
    let Some(interpreter) = python_interpreter() else {
        return;
    };
    let mut world = World::new(&interpreter, Backend::Sqlite).await;
    let extra = [
        "UTC",
        "utc",
        "Utc",
        "europe/berlin",
        "EUROPE/BERLIN",
        "Europe/Berlin/",
        "Europe//Berlin",
        "./UTC",
        "/etc/localtime",
        "..",
        "Europe",
        "localtime",
        "posixrules",
        "Factory",
        "posix/Europe/Berlin",
        "right/Europe/Berlin",
        "zone.tab",
        "zone1970.tab",
        "tzdata.zi",
        "leapseconds",
        "+01:00",
        "UTC+1",
        "CET-1CEST,M3.5.0,M10.5.0/3",
        "Europe/Berlin\0",
    ];
    let answers = world.python.call("timezones", json!(extra));
    let answers = answers.as_array().expect("names");
    let mut differing = Vec::new();
    for answer in answers {
        let name = answer[0].as_str().expect("name");
        let mine = setup::is_timezone(name);
        // Zones that count leap seconds are 27 seconds off. Python takes them where the system
        // has them, Rust never does.
        if name.starts_with("right/") {
            assert!(!mine, "{name}");
            continue;
        }
        if Some(mine) != answer[1].as_bool() {
            differing.push((name.to_owned(), mine, answer[1].clone()));
        }
    }
    note(&format!("{} zone names compared", answers.len()));
    assert_eq!(differing, [], "(name, Rust, Python)");
    world.end().await;
}
