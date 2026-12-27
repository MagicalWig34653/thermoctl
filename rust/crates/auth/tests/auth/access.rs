//! People and access: the same actions on two equal databases, one driven by Rust and one by
//! Python's application, with every answer and everything stored compared.

use std::collections::{BTreeMap, BTreeSet};
use std::time::Duration;

use serde_json::{Value as Json, json};
use thermoctl_auth::Error;
use thermoctl_auth::access::{self, AccountRequest, KioskRequest, TokenRequest};
use thermoctl_auth::administration::{self, Actor};
use thermoctl_auth::csrf::csrf_token;
use thermoctl_auth::passwords::hash_password_blocking;
use thermoctl_auth::principal::Grant;
use thermoctl_auth::secret::{Password, SessionSecret};
use thermoctl_auth::sessions::{Device, SignedIn, create_session, signed_in};
use thermoctl_auth::throttle::Throttle;
use thermoctl_db::models::{
    AccessGroup, ApiToken, ApiTokenPermission, GroupPermission, Permission, Session, User,
    UserAccessGroup, UserPasskey,
};

use crate::common::{Backend, Random, World, app_key, note, python_interpreter, worlds};

const PASSWORD: &str = "a long enough password";
const ZONES: [&str; 2] = ["a", "b"];

/// The user names; each starts with one session, the first word of the name is their role.
const PEOPLE: [&str; 6] = ["admin", "deputy", "userman", "groupman", "tenant", "nobody"];

/// Group name and permissions; `@a` restricts to a zone.
fn groups() -> Vec<(&'static str, Vec<&'static str>)> {
    vec![
        (
            "admins",
            vec![
                "user.manage",
                "group.manage",
                "token.manage",
                "token.self",
                "zone.read",
                "setpoint.write",
                "override.create",
                "override.cancel",
                "audit.read",
            ],
        ),
        (
            "deputies",
            vec!["user.manage", "group.manage", "zone.read", "token.self"],
        ),
        ("usermen", vec!["user.manage", "zone.read"]),
        (
            "groupmen",
            vec!["group.manage", "zone.read", "token.self", "token.manage"],
        ),
        (
            "tenants",
            vec![
                "token.self",
                "token.manage",
                "zone.read@a",
                "setpoint.write@a",
                "override.create@a",
                "override.cancel@a",
            ],
        ),
        ("empty", vec![]),
    ]
}

async fn seed(world: &World, hash: &str) -> Vec<SessionSecret> {
    let mut zones = BTreeMap::new();
    for name in ZONES {
        zones.insert(name, world.zone(name).await);
    }
    let mut ids = Vec::new();
    for (name, grants) in groups() {
        let grants: Vec<(&str, Option<i64>)> = grants
            .iter()
            .map(|grant| match grant.split_once('@') {
                Some((code, zone)) => (code, Some(zones[zone])),
                None => (*grant, None),
            })
            .collect();
        ids.push(world.group(name, &grants).await);
    }
    let mut builtin = AccessGroup::new("builtin".into());
    builtin.is_builtin = true;
    world.insert(&builtin).await;
    let mut cookies = Vec::new();
    for (n, name) in PEOPLE.into_iter().enumerate() {
        let user = world
            .insert(&User::new(name.into(), name.into(), hash.into()))
            .await;
        if name != "nobody" {
            world.join(user, ids[n]).await;
        }
        world
            .insert(&UserPasskey::new(
                user,
                format!("id-{name}"),
                "key".into(),
                name.into(),
            ))
            .await;
        for _ in 0..2 {
            let mut tx = world.tx().await;
            let (_, secret) = create_session(&mut tx, user, 3600, &Device::default())
                .await
                .expect("session");
            tx.commit().await.expect("commit");
            cookies.push(secret);
        }
    }
    cookies.into_iter().step_by(2).collect()
}

#[derive(Debug, Clone)]
enum Target {
    /// By name, so that both sides mean the same row whatever its id.
    Named(&'static str),
    /// The nth row of a table.
    Nth(usize),
    Missing,
}

#[derive(Debug, Clone)]
enum Op {
    CreateAccount(&'static str, &'static str, Option<Target>),
    SetActive(Target, bool),
    SetGroup(Target, Option<Target>),
    SetPassword(Target, &'static str),
    CreateGroup(&'static str, Option<&'static str>, &'static str),
    SetProfile(Target, &'static str),
    RemoveGroup(Target),
    SetPermissions(Target, Vec<&'static str>),
    IssueToken(
        &'static str,
        Option<Vec<&'static str>>,
        Option<&'static str>,
        Option<i64>,
    ),
    ChangeToken(Target, Vec<&'static str>),
    RevokeToken(Target),
    IssueKiosk(&'static str, Vec<i64>, bool),
    RevokeKiosk(Target),
    OwnPassword(&'static str, &'static str),
    RevokeOthers,
    RevokeSession(Target),
    DeletePasskey(Target),
}

/// The ids one side knows its rows by.
struct Side<'a> {
    world: &'a World,
}

impl Side<'_> {
    async fn user(&self, target: &Target) -> i64 {
        let users = self.world.all::<User>().await;
        match target {
            Target::Named(name) => users
                .iter()
                .find(|u| u.username == *name)
                .map_or(9999, |u| u.id),
            Target::Nth(n) => users.get(*n).map_or(9999, |u| u.id),
            Target::Missing => 9999,
        }
    }

    async fn group(&self, target: &Target) -> i64 {
        let groups = self.world.all::<AccessGroup>().await;
        match target {
            Target::Named(name) => groups
                .iter()
                .find(|g| g.name == *name)
                .map_or(9999, |g| g.id),
            Target::Nth(n) => groups.get(*n).map_or(9999, |g| g.id),
            Target::Missing => 9999,
        }
    }

    async fn nth<T: thermoctl_db::Table>(&self, target: &Target, id: impl Fn(&T) -> i64) -> i64 {
        let mut ids: Vec<i64> = self.world.all::<T>().await.iter().map(&id).collect();
        ids.sort_unstable();
        match target {
            Target::Nth(n) => ids.get(*n).copied().unwrap_or(9999),
            _ => 9999,
        }
    }
}

/// `code`, `code@zone-name` or `code@number`.
async fn grant(world: &World, text: &str) -> Grant {
    let Some((code, zone)) = text.split_once('@') else {
        return (text.to_owned(), None);
    };
    let zones = world.all::<thermoctl_db::models::Zone>().await;
    let id = zones.iter().find(|z| z.name == zone).map(|z| z.id);
    (
        code.to_owned(),
        Some(id.unwrap_or_else(|| zone.parse().expect("number"))),
    )
}

/// Status, code, text and field; `("ok", …)` for any success.
type Outcome = (u16, String, String, String);

fn ok() -> Outcome {
    (200, String::new(), String::new(), String::new())
}

fn outcome(result: Result<(), Error>) -> Outcome {
    match result {
        Ok(()) => ok(),
        Err(Error::Denied(r)) => (
            r.status,
            r.code.into(),
            r.detail,
            r.field.unwrap_or_default().into(),
        ),
        Err(Error::NotSignedIn) => (401, String::new(), "Nicht angemeldet".into(), String::new()),
        Err(Error::Internal(_)) => (500, String::new(), String::new(), String::new()),
        Err(other) => panic!("{other}"),
    }
}

async fn in_rust(world: &World, cookie: &SessionSecret, throttle: &Throttle, op: &Op) -> Outcome {
    let side = Side { world };
    // Everything is looked up before the request holds its transaction.
    let mut grants = Vec::new();
    if let Op::SetPermissions(_, texts)
    | Op::ChangeToken(_, texts)
    | Op::IssueToken(_, Some(texts), _, _) = op
    {
        for text in texts {
            grants.push(grant(world, text).await);
        }
    }
    let (first, second) = match op {
        Op::CreateAccount(_, _, group) => (
            match group {
                Some(g) => side.group(g).await,
                None => 0,
            },
            0,
        ),
        Op::SetActive(u, _) | Op::SetPassword(u, _) => (side.user(u).await, 0),
        Op::SetGroup(u, g) => (
            side.user(u).await,
            match g {
                Some(g) => side.group(g).await,
                None => 0,
            },
        ),
        Op::SetProfile(g, _) | Op::RemoveGroup(g) | Op::SetPermissions(g, _) => {
            (side.group(g).await, 0)
        }
        Op::ChangeToken(t, _) | Op::RevokeToken(t) | Op::RevokeKiosk(t) => {
            (side.nth::<ApiToken>(t, |r| r.id).await, 0)
        }
        Op::RevokeSession(t) => (side.nth::<Session>(t, |r| r.id).await, 0),
        Op::DeletePasskey(t) => (side.nth::<UserPasskey>(t, |r| r.id).await, 0),
        _ => (0, 0),
    };
    let mut s: SignedIn = match signed_in(&world.db, Some(cookie)).await {
        Ok(s) => s,
        Err(error) => return outcome(Err(error)),
    };
    let result = match op {
        Op::CreateAccount(name, password, group) => {
            let new = AccountRequest {
                username: name,
                display_name: name,
                password: &Password::new(*password),
                group_id: group.as_ref().map(|_| first),
            };
            access::create_account(&mut s, new).await.map(drop)
        }
        Op::SetActive(_, active) => access::set_active(&mut s, first, *active).await.map(drop),
        Op::SetGroup(_, group) => {
            access::set_group_of_user(&mut s, first, group.as_ref().map(|_| second)).await
        }
        Op::SetPassword(_, password) => {
            access::set_user_password(&mut s, first, &Password::new(*password)).await
        }
        Op::CreateGroup(name, description, profile) => {
            access::create_access_group(&mut s, name, *description, profile)
                .await
                .map(drop)
        }
        Op::SetProfile(_, profile) => access::set_ui_profile(&mut s, first, profile).await,
        Op::RemoveGroup(_) => access::remove_group(&mut s, first).await,
        Op::SetPermissions(..) => access::set_permissions(&mut s, first, &grants).await,
        Op::IssueToken(name, permissions, preset, days) => {
            let new = TokenRequest {
                name,
                valid_days: *days,
                permissions: permissions.as_ref().map(|_| grants.as_slice()),
                preset: *preset,
            };
            access::issue_own_token(&mut s, new).await.map(drop)
        }
        Op::ChangeToken(..) => access::change_token_permissions(&mut s, first, &grants).await,
        Op::RevokeToken(_) => access::revoke_own_token(&mut s, first).await,
        Op::IssueKiosk(name, zone_ids, control_allowed) => {
            let new = KioskRequest {
                name,
                zone_ids,
                control_allowed: *control_allowed,
                valid_days: None,
            };
            access::issue_kiosk_access(&mut s, new).await.map(drop)
        }
        Op::RevokeKiosk(_) => access::revoke_kiosk_access(&mut s, first).await,
        Op::OwnPassword(current, new) => {
            access::change_own_password(
                &mut s,
                throttle,
                &Password::new(*current),
                &Password::new(*new),
            )
            .await
        }
        Op::RevokeOthers => access::revoke_other_sessions(&mut s).await.map(drop),
        Op::RevokeSession(_) => access::revoke_one_session(&mut s, first).await,
        Op::DeletePasskey(_) => access::delete_own_passkey(&mut s, first).await,
    };
    outcome(s.finish(result).await)
}

async fn in_python(world: &mut World, cookie: &SessionSecret, op: &Op) -> Outcome {
    let mut grants = Vec::new();
    if let Op::SetPermissions(_, texts)
    | Op::ChangeToken(_, texts)
    | Op::IssueToken(_, Some(texts), _, _) = op
    {
        for text in texts {
            let (code, zone_id) = grant(world, text).await;
            grants.push(json!({"code": code, "zone_id": zone_id}));
        }
    }
    let side = Side { world };
    let (method, path, body) = match op {
        Op::CreateAccount(name, password, group) => {
            let group_id = match group {
                Some(g) => Some(side.group(g).await),
                None => None,
            };
            (
                "POST",
                "access/users".to_owned(),
                json!({"username": name, "display_name": name, "password": password, "group_id": group_id}),
            )
        }
        Op::SetActive(u, active) => (
            "PUT",
            format!("access/users/{}/active", side.user(u).await),
            json!({"active": active}),
        ),
        Op::SetGroup(u, g) => {
            let group_id = match g {
                Some(g) => Some(side.group(g).await),
                None => None,
            };
            (
                "PUT",
                format!("access/users/{}/group", side.user(u).await),
                json!({"group_id": group_id}),
            )
        }
        Op::SetPassword(u, password) => (
            "PUT",
            format!("access/users/{}/password", side.user(u).await),
            json!({"password": password}),
        ),
        Op::CreateGroup(name, description, profile) => (
            "POST",
            "access/groups".into(),
            json!({"name": name, "description": description, "ui_profile": profile}),
        ),
        Op::SetProfile(g, profile) => (
            "PUT",
            format!("access/groups/{}/ui-profile", side.group(g).await),
            json!({"ui_profile": profile}),
        ),
        Op::RemoveGroup(g) => (
            "DELETE",
            format!("access/groups/{}", side.group(g).await),
            Json::Null,
        ),
        Op::SetPermissions(g, _) => (
            "PUT",
            format!("access/groups/{}/permissions", side.group(g).await),
            json!({"permissions": grants}),
        ),
        Op::IssueToken(name, permissions, preset, days) => (
            "POST",
            "access/tokens".into(),
            json!({"name": name, "valid_days": days, "preset": preset, "permissions": permissions.as_ref().map(|_| grants.clone())}),
        ),
        Op::ChangeToken(t, _) => (
            "PUT",
            format!(
                "access/tokens/{}/permissions",
                side.nth::<ApiToken>(t, |r| r.id).await
            ),
            json!({"permissions": grants}),
        ),
        Op::RevokeToken(t) => (
            "POST",
            format!(
                "access/tokens/{}/revoke",
                side.nth::<ApiToken>(t, |r| r.id).await
            ),
            Json::Null,
        ),
        Op::IssueKiosk(name, zone_ids, control) => (
            "POST",
            "access/kiosk-tokens".into(),
            json!({"name": name, "zone_ids": zone_ids, "control_allowed": control}),
        ),
        Op::RevokeKiosk(t) => (
            "POST",
            format!(
                "access/kiosk-tokens/{}/revoke",
                side.nth::<ApiToken>(t, |r| r.id).await
            ),
            Json::Null,
        ),
        Op::OwnPassword(current, new) => (
            "PUT",
            "account/password".into(),
            json!({"current_password": current, "new_password": new}),
        ),
        Op::RevokeOthers => ("POST", "account/sessions/revoke-others".into(), Json::Null),
        Op::RevokeSession(t) => (
            "POST",
            format!(
                "account/sessions/{}/revoke",
                side.nth::<Session>(t, |r| r.id).await
            ),
            Json::Null,
        ),
        Op::DeletePasskey(t) => (
            "DELETE",
            format!(
                "account/passkeys/{}",
                side.nth::<UserPasskey>(t, |r| r.id).await
            ),
            Json::Null,
        ),
    };
    let token = csrf_token(cookie.expose(), &app_key()).expect("token");
    let body = if body.is_null() {
        None
    } else {
        Some(body.to_string().bytes().map(char::from).collect::<String>())
    };
    let answer = world.web(json!({"method": method, "path": format!("/ui-api/{path}"), "body": body, "headers": [
        ["content-type", "application/json"], ["cookie", format!("thermoctl_session={}", cookie.expose())],
        ["x-csrf-token", token.expose()]]}));
    if answer.status < 300 {
        return ok();
    }
    if answer.status == 500 {
        return (500, String::new(), String::new(), String::new());
    }
    let body = answer.json();
    let text = |name: &str| body[name].as_str().unwrap_or_default().to_owned();
    (answer.status, text("code"), text("detail"), text("field"))
}

/// Everything the actions can change, by name, without times and secrets.
async fn state(world: &World) -> Json {
    let users = world.all::<User>().await;
    let groups = world.all::<AccessGroup>().await;
    let permissions = world.all::<Permission>().await;
    let code = |id: i64| {
        permissions
            .iter()
            .find(|p| p.id == id)
            .map(|p| p.code.clone())
    };
    let user = |id: i64| {
        users
            .iter()
            .find(|u| u.id == id)
            .map(|u| u.username.clone())
    };
    let group = |id: i64| groups.iter().find(|g| g.id == id).map(|g| g.name.clone());
    let sorted = |mut rows: Vec<Json>| {
        rows.sort_by_key(Json::to_string);
        rows
    };
    let tokens = world.all::<ApiToken>().await;
    let token = |id: i64| tokens.iter().position(|t| t.id == id);
    let audit: Vec<Json> = world
        .audit()
        .await
        .into_iter()
        .map(|line| {
            // Expiry times differ by the moment they were written.
            let detail = line
                .detail
                .map(|d| d.split("Ablauf: ").next().unwrap_or_default().to_owned());
            json!([
                line.source,
                line.action,
                line.object.0,
                line.summary,
                line.user_id.and_then(user),
                detail
            ])
        })
        .collect();
    json!({
        "users": sorted(users.iter().map(|u| json!([u.username, u.display_name, u.is_active])).collect()),
        "groups": sorted(groups.iter().map(|g| json!([g.name, g.description, g.ui_profile, g.is_builtin])).collect()),
        "members": sorted(world.all::<UserAccessGroup>().await.iter().map(|m| json!([user(m.user_id), group(m.access_group_id)])).collect()),
        "grants": sorted(world.all::<GroupPermission>().await.iter().map(|g| json!([group(g.access_group_id), code(g.permission_id), g.zone_id])).collect()),
        "tokens": tokens.iter().map(|t| json!([user(t.user_id), t.name, t.is_kiosk, t.revoked_at.is_some(), t.expires_at.is_some()])).collect::<Vec<_>>(),
        "token_grants": sorted(world.all::<ApiTokenPermission>().await.iter().map(|g| json!([token(g.api_token_id), code(g.permission_id), g.zone_id])).collect()),
        "sessions": world.all::<Session>().await.iter().map(|s| json!([user(s.user_id), s.revoked_at.is_some()])).collect::<Vec<_>>(),
        "passkeys": sorted(world.all::<UserPasskey>().await.iter().map(|p| json!(p.label)).collect()),
        "audit": audit,
    })
}

struct Pair {
    rust: World,
    python: World,
    cookies: [Vec<SessionSecret>; 2],
    throttle: Throttle,
    seen: BTreeMap<String, usize>,
}

impl Pair {
    async fn new(backend: Backend, hash: &str) -> Option<Self> {
        let interpreter = python_interpreter()?;
        let rust = World::new(&interpreter, backend).await;
        let python = World::new(&interpreter, backend).await;
        let cookies = [seed(&rust, hash).await, seed(&python, hash).await];
        Some(Self {
            rust,
            python,
            cookies,
            throttle: Throttle::with_second(Duration::from_millis(1)),
            seen: BTreeMap::new(),
        })
    }

    /// The same action by the same person on both sides.
    async fn act(&mut self, person: &str, op: Op) -> String {
        let n = PEOPLE.iter().position(|p| *p == person).expect("person");
        let mine = in_rust(&self.rust, &self.cookies[0][n], &self.throttle, &op).await;
        let theirs = in_python(&mut self.python, &self.cookies[1][n], &op).await;
        assert_eq!(mine, theirs, "{:?} {person} {op:?}", self.rust.backend);
        let code = if mine.1.is_empty() {
            mine.0.to_string()
        } else {
            mine.1
        };
        *self.seen.entry(code.clone()).or_default() += 1;
        code
    }

    async fn compare(&mut self, what: &str) {
        assert_eq!(state(&self.rust).await, state(&self.python).await, "{what}");
    }
}

fn backends() -> Vec<Backend> {
    if python_interpreter().is_none() {
        return Vec::new();
    }
    let mut backends = vec![Backend::Sqlite];
    if std::env::var("THERMOCTL_TEST_DATABASE_URL")
        .is_ok_and(|url| url.starts_with("mysql") || url.starts_with("mariadb"))
    {
        backends.push(Backend::MariaDb);
    }
    backends
}

fn password_hash() -> String {
    hash_password_blocking(&Password::new(PASSWORD)).expect("hash")
}

use Target::{Missing, Named, Nth};

/// Every guard at least once, in an order that gets the plant into the state it guards against.
#[tokio::test(flavor = "multi_thread")]
async fn every_guard_answers_as_in_python() {
    let hash = password_hash();
    for backend in backends() {
        let Some(mut pair) = Pair::new(backend, &hash).await else {
            return;
        };
        let long: &str = "1234567890123456789012345678901234567890123456789012345678901234x";
        let script: Vec<(&str, Op, &str)> = vec![
            (
                "nobody",
                Op::CreateAccount("x", PASSWORD, None),
                "forbidden",
            ),
            ("nobody", Op::SetActive(Named("admin"), false), "forbidden"),
            ("nobody", Op::SetGroup(Named("admin"), None), "forbidden"),
            (
                "nobody",
                Op::SetPassword(Named("admin"), PASSWORD),
                "forbidden",
            ),
            ("nobody", Op::CreateGroup("x", None, "admin"), "forbidden"),
            ("userman", Op::CreateGroup("x", None, "admin"), "forbidden"),
            (
                "userman",
                Op::SetPermissions(Named("empty"), vec![]),
                "forbidden",
            ),
            (
                "userman",
                Op::SetProfile(Named("empty"), "tenant"),
                "forbidden",
            ),
            ("userman", Op::RemoveGroup(Named("empty")), "forbidden"),
            (
                "userman",
                Op::IssueToken("t", Some(vec![]), None, None),
                "forbidden",
            ),
            ("userman", Op::IssueKiosk("k", vec![], false), "forbidden"),
            ("userman", Op::RevokeKiosk(Nth(0)), "forbidden"),
            (
                "admin",
                Op::CreateAccount("  ", PASSWORD, None),
                "invalid_username",
            ),
            (
                "admin",
                Op::CreateAccount("new", PASSWORD, Some(Missing)),
                "unknown_group",
            ),
            (
                "admin",
                Op::CreateAccount("admin", "short", None),
                "username_taken",
            ),
            (
                "admin",
                Op::CreateAccount("new", "short", None),
                "password_too_short",
            ),
            (
                "admin",
                Op::CreateAccount(long, PASSWORD, None),
                "validation",
            ),
            (
                "userman",
                Op::CreateAccount("new", PASSWORD, Some(Named("admins"))),
                "beyond_own_rights",
            ),
            (
                "userman",
                Op::CreateAccount("new", PASSWORD, Some(Named("usermen"))),
                "200",
            ),
            ("admin", Op::SetActive(Missing, false), "not_found"),
            ("admin", Op::SetActive(Named("admin"), false), "own_account"),
            ("admin", Op::SetGroup(Named("admin"), None), "own_account"),
            (
                "admin",
                Op::SetPassword(Named("admin"), PASSWORD),
                "own_account",
            ),
            ("admin", Op::SetPassword(Missing, PASSWORD), "not_found"),
            (
                "userman",
                Op::SetPassword(Named("admin"), PASSWORD),
                "beyond_own_rights",
            ),
            (
                "userman",
                Op::SetGroup(Named("admin"), None),
                "beyond_own_rights",
            ),
            (
                "userman",
                Op::SetGroup(Named("new"), Some(Named("admins"))),
                "beyond_own_rights",
            ),
            (
                "userman",
                Op::SetGroup(Named("new"), Some(Missing)),
                "unknown_group",
            ),
            (
                "admin",
                Op::SetPassword(Named("new"), "short"),
                "password_too_short",
            ),
            ("admin", Op::SetPassword(Named("new"), PASSWORD), "200"),
            (
                "admin",
                Op::SetGroup(Named("new"), Some(Named("tenants"))),
                "200",
            ),
            (
                "admin",
                Op::SetGroup(Named("new"), Some(Named("tenants"))),
                "200",
            ),
            ("admin", Op::SetActive(Named("new"), false), "200"),
            ("admin", Op::SetActive(Named("new"), true), "200"),
            (
                "userman",
                Op::SetActive(Named("admin"), false),
                "beyond_own_rights",
            ),
            (
                "groupman",
                Op::CreateGroup(" ", None, "admin"),
                "invalid_name",
            ),
            (
                "groupman",
                Op::CreateGroup("x", None, "boss"),
                "unknown_ui_profile",
            ),
            (
                "groupman",
                Op::CreateGroup("admins", None, "admin"),
                "name_taken",
            ),
            (
                "groupman",
                Op::CreateGroup("flat", Some(""), "tenant"),
                "200",
            ),
            ("groupman", Op::SetProfile(Named("flat"), "admin"), "200"),
            ("groupman", Op::SetProfile(Named("flat"), "admin"), "200"),
            (
                "groupman",
                Op::SetProfile(Named("flat"), "x"),
                "unknown_ui_profile",
            ),
            ("groupman", Op::SetProfile(Missing, "x"), "not_found"),
            (
                "groupman",
                Op::SetPermissions(Named("flat"), vec!["no.such"]),
                "unknown_permission",
            ),
            (
                "groupman",
                Op::SetPermissions(Named("flat"), vec!["user.manage@a"]),
                "invalid_scope",
            ),
            (
                "groupman",
                Op::SetPermissions(Named("flat"), vec!["zone.read@9999"]),
                "invalid_scope",
            ),
            (
                "groupman",
                Op::SetPermissions(Named("flat"), vec!["user.manage"]),
                "beyond_own_rights",
            ),
            (
                "groupman",
                Op::SetPermissions(Named("flat"), vec!["zone.read@a", "zone.read"]),
                "200",
            ),
            (
                "groupman",
                Op::SetPermissions(
                    Named("groupmen"),
                    vec![
                        "group.manage",
                        "zone.read",
                        "token.self",
                        "token.manage",
                        "zone.read@a",
                    ],
                ),
                "own_group",
            ),
            (
                "groupman",
                Op::SetPermissions(
                    Named("groupmen"),
                    vec!["group.manage", "zone.read", "token.self"],
                ),
                "200",
            ),
            (
                "groupman",
                Op::SetPermissions(
                    Named("groupmen"),
                    vec!["group.manage", "zone.read", "token.self", "token.manage"],
                ),
                "beyond_own_rights",
            ),
            (
                "admin",
                Op::SetPermissions(
                    Named("groupmen"),
                    vec!["group.manage", "zone.read", "token.self", "token.manage"],
                ),
                "200",
            ),
            (
                "groupman",
                Op::RemoveGroup(Named("builtin")),
                "builtin_group",
            ),
            ("groupman", Op::RemoveGroup(Named("flat")), "200"),
            ("groupman", Op::RemoveGroup(Missing), "not_found"),
            // Tokens.
            (
                "tenant",
                Op::IssueToken(" ", Some(vec![]), None, None),
                "invalid_name",
            ),
            (
                "tenant",
                Op::IssueToken("t", None, None, None),
                "missing_selection",
            ),
            (
                "tenant",
                Op::IssueToken("t", None, Some("root"), None),
                "unknown_preset",
            ),
            (
                "tenant",
                Op::IssueToken("t", Some(vec!["zone.read"]), None, None),
                "permission_not_held",
            ),
            (
                "tenant",
                Op::IssueToken("t", Some(vec!["zone.read@b"]), None, None),
                "permission_not_held",
            ),
            (
                "tenant",
                Op::IssueToken("t", Some(vec!["zone.read:1@a"]), None, None),
                "permission_not_held",
            ),
            (
                "tenant",
                Op::IssueToken("t", Some(vec!["zone.read@a"]), None, Some(0)),
                "validation",
            ),
            (
                "tenant",
                Op::IssueToken("t", Some(vec!["zone.read@a"]), None, Some(3651)),
                "validation",
            ),
            (
                "tenant",
                Op::IssueToken(
                    "t",
                    Some(vec!["zone.read@a", "zone.read@a", "setpoint.write@a"]),
                    None,
                    Some(3650),
                ),
                "200",
            ),
            (
                "tenant",
                Op::IssueToken("p", None, Some("tenant"), None),
                "200",
            ),
            (
                "tenant",
                Op::IssueToken("q", None, Some("read_only"), None),
                "200",
            ),
            (
                "admin",
                Op::IssueToken("a", None, Some("read_write"), None),
                "200",
            ),
            ("admin", Op::ChangeToken(Nth(0), vec![]), "not_found"),
            ("admin", Op::RevokeToken(Nth(0)), "not_found"),
            (
                "tenant",
                Op::ChangeToken(Nth(0), vec!["zone.read@b"]),
                "permission_not_held",
            ),
            (
                "tenant",
                Op::ChangeToken(Nth(0), vec!["override.create@a"]),
                "200",
            ),
            ("tenant", Op::ChangeToken(Nth(1), vec![]), "200"),
            ("tenant", Op::RevokeToken(Nth(0)), "200"),
            ("tenant", Op::RevokeToken(Nth(0)), "200"),
            (
                "tenant",
                Op::ChangeToken(Nth(0), vec!["zone.read@a"]),
                "token_not_active",
            ),
            // Kiosk.
            (
                "tenant",
                Op::IssueKiosk(" ", vec![1], false),
                "invalid_name",
            ),
            (
                "tenant",
                Op::IssueKiosk("k", vec![9999], false),
                "unknown_zone",
            ),
            ("tenant", Op::IssueKiosk("k", vec![], false), "kiosk_scope"),
            ("tenant", Op::IssueKiosk("k", vec![2], false), "kiosk_scope"),
            ("tenant", Op::IssueKiosk("k", vec![1, 1], true), "200"),
            ("admin", Op::IssueKiosk("k2", vec![2, 1], false), "200"),
            ("tenant", Op::ChangeToken(Nth(4), vec![]), "not_found"),
            ("tenant", Op::RevokeToken(Nth(4)), "not_found"),
            ("admin", Op::RevokeKiosk(Nth(0)), "not_found"),
            ("admin", Op::RevokeKiosk(Missing), "not_found"),
            ("admin", Op::RevokeKiosk(Nth(4)), "200"),
            ("admin", Op::RevokeKiosk(Nth(4)), "200"),
            // The own account.
            (
                "tenant",
                Op::OwnPassword("wrong wrong wrong", "another long password"),
                "wrong_password",
            ),
            (
                "tenant",
                Op::OwnPassword(PASSWORD, "short"),
                "password_too_short",
            ),
            ("nobody", Op::RevokeSession(Nth(0)), "not_found"),
            ("nobody", Op::RevokeSession(Missing), "not_found"),
            ("nobody", Op::RevokeSession(Nth(10)), "current_session"),
            ("nobody", Op::RevokeSession(Nth(11)), "200"),
            ("nobody", Op::RevokeSession(Nth(11)), "not_found"),
            ("nobody", Op::RevokeOthers, "200"),
            ("nobody", Op::DeletePasskey(Nth(0)), "not_found"),
            ("nobody", Op::DeletePasskey(Nth(5)), "200"),
            ("nobody", Op::DeletePasskey(Missing), "not_found"),
            (
                "tenant",
                Op::OwnPassword(PASSWORD, "another long password"),
                "200",
            ),
            // The sole holder of a permission: the deputy and the administrator hold
            // `group.manage`, with the group administrator.
            (
                "deputy",
                Op::SetGroup(Named("groupman"), None),
                "beyond_own_rights",
            ),
            ("admin", Op::SetGroup(Named("groupman"), None), "200"),
            ("admin", Op::SetGroup(Named("deputy"), None), "sole_holder"),
            ("admin", Op::SetActive(Named("deputy"), false), "200"),
            // An inactive account still counts as a holder.
            ("admin", Op::SetGroup(Named("userman"), None), "200"),
            ("admin", Op::SetGroup(Named("deputy"), None), "sole_holder"),
            // Sessions and passkeys end with the lock and stay ended after it. Last, because
            // the steps above need the account.
            ("admin", Op::SetActive(Named("tenant"), false), "200"),
            ("admin", Op::SetActive(Named("tenant"), true), "200"),
        ];
        for (person, op, expected) in script {
            assert_eq!(
                pair.act(person, op.clone()).await,
                expected,
                "{person} {op:?}"
            );
        }
        pair.compare("after the script").await;
        note(&format!(
            "{backend:?}: every guard as in Python, {:?}",
            pair.seen
        ));
        pair.rust.end().await;
        pair.python.end().await;
    }
}

/// An administrator alone may give what they do not hold, and may not take themselves out.
#[tokio::test(flavor = "multi_thread")]
async fn the_only_administrator_is_exempt_and_kept() {
    let hash = password_hash();
    for backend in backends() {
        let Some(mut pair) = Pair::new(backend, &hash).await else {
            return;
        };
        // Nobody can be made the only one through the interface, so this is done behind it.
        for world in [&pair.rust, &pair.python] {
            let users = world.all::<User>().await;
            let admin = users.iter().find(|u| u.username == "admin").expect("admin");
            for membership in world.all::<UserAccessGroup>().await {
                if membership.user_id != admin.id {
                    let mut tx = world.tx().await;
                    tx.delete(&membership).await.expect("delete");
                    tx.commit().await.expect("commit");
                }
            }
        }
        for (person, op, expected) in [
            (
                "admin",
                Op::SetPermissions(
                    Named("admins"),
                    vec!["user.manage", "group.manage", "device.manage"],
                ),
                "200",
            ),
            (
                "admin",
                Op::SetPermissions(Named("admins"), vec!["group.manage"]),
                "last_administrator",
            ),
            (
                "admin",
                Op::SetPermissions(Named("admins"), vec!["user.manage"]),
                "last_administrator",
            ),
            (
                "admin",
                Op::SetPermissions(Named("admins"), vec!["user.manage@a", "group.manage"]),
                "invalid_scope",
            ),
            (
                "admin",
                Op::RemoveGroup(Named("admins")),
                "last_administrator",
            ),
            (
                "admin",
                Op::SetPermissions(Named("empty"), vec!["control.arm"]),
                "200",
            ),
        ] {
            assert_eq!(pair.act(person, op.clone()).await, expected, "{op:?}");
        }
        pair.compare("alone").await;
        // The rules of the domain itself, below the guards of the interface.
        let admin = pair
            .rust
            .all::<User>()
            .await
            .into_iter()
            .find(|u| u.username == "admin")
            .expect("admin");
        let actor = Actor {
            user_id: None,
            source: "web",
        };
        let groups = pair.rust.all::<AccessGroup>().await;
        let other = groups
            .iter()
            .find(|g| g.name == "tenants")
            .expect("group")
            .id;
        let mut tx = pair.rust.tx().await;
        let text = |result: Result<(), Error>| result.expect_err("refused").to_string();
        let inactive = text(administration::set_user_active(&mut tx, &admin, false, actor).await);
        assert!(
            inactive.starts_with(
                "'admin' ist der letzte aktive Benutzer mit dem Recht user.manage. Wird er"
            ),
            "{inactive}"
        );
        let moved = text(administration::set_user_group(&mut tx, &admin, Some(other), actor).await);
        assert!(
            moved.starts_with(
                "'admin' ist der letzte aktive Benutzer mit dem Recht user.manage. Diese"
            ),
            "{moved}"
        );
        let gone = text(administration::set_user_group(&mut tx, &admin, Some(9999), actor).await);
        assert_eq!(gone, "Die Gruppe gibt es nicht.");
        tx.rollback().await.expect("end");
        let theirs = |world: &mut World, command: &str| {
            world.ask(
                "domain",
                json!({"command": command, "user_id": admin.id, "group_id": other}),
            )
        };
        for (command, mine) in [("deactivate", inactive), ("move", moved)] {
            let (_, text) = theirs(&mut pair.python, command).expect_err("refused");
            assert_eq!(text, mine);
        }
        pair.rust.end().await;
        pair.python.end().await;
    }
}

fn pick<T: Clone>(random: &mut Random, from: &[T]) -> T {
    from[random.below(from.len())].clone()
}

fn random_op(random: &mut Random) -> Op {
    let user = |r: &mut Random| {
        pick(
            r,
            &[
                Named("admin"),
                Named("deputy"),
                Named("userman"),
                Named("groupman"),
                Named("tenant"),
                Named("nobody"),
                Named("n1"),
                Named("n2"),
                Missing,
            ],
        )
    };
    let group = |r: &mut Random| {
        pick(
            r,
            &[
                Named("admins"),
                Named("deputies"),
                Named("usermen"),
                Named("groupmen"),
                Named("tenants"),
                Named("empty"),
                Named("builtin"),
                Named("g1"),
                Nth(6),
                Missing,
            ],
        )
    };
    let grants = |r: &mut Random| -> Vec<&'static str> {
        let all = [
            "user.manage",
            "group.manage",
            "token.manage",
            "token.self",
            "zone.read",
            "zone.read@a",
            "zone.read@b",
            "setpoint.write@a",
            "override.create",
            "override.cancel@a",
            "audit.read",
            "device.manage",
        ];
        let count = r.below(5);
        (0..count).map(|_| pick(r, &all)).collect()
    };
    let password = |r: &mut Random| pick(r, &[PASSWORD, PASSWORD, "short"]);
    let nth = |r: &mut Random| Nth(r.below(8));
    match random.below(20) {
        0 => Op::CreateAccount(
            pick(random, &["n1", "n2", "admin"]),
            password(random),
            (random.below(3) > 0).then(|| group(random)),
        ),
        1 => Op::SetActive(user(random), random.below(2) == 0),
        2 | 3 => Op::SetGroup(user(random), (random.below(5) > 0).then(|| group(random))),
        4 => Op::SetPassword(user(random), password(random)),
        5 => Op::CreateGroup(
            pick(random, &["g1", "g2", "admins"]),
            None,
            pick(random, &["admin", "tenant"]),
        ),
        6 => Op::SetProfile(group(random), pick(random, &["admin", "tenant"])),
        7 => Op::RemoveGroup(group(random)),
        8..=10 => Op::SetPermissions(group(random), grants(random)),
        11 => {
            if random.below(2) == 0 {
                Op::IssueToken(
                    "t",
                    Some(grants(random)),
                    None,
                    pick(random, &[None, Some(1)]),
                )
            } else {
                Op::IssueToken(
                    "p",
                    None,
                    Some(pick(random, &["read_only", "read_write", "tenant"])),
                    None,
                )
            }
        }
        12 => Op::ChangeToken(nth(random), grants(random)),
        13 => Op::RevokeToken(nth(random)),
        14 => Op::IssueKiosk(
            "k",
            pick(random, &[vec![1], vec![2], vec![1, 2]]),
            random.below(2) == 0,
        ),
        15 => Op::RevokeKiosk(nth(random)),
        16 => Op::OwnPassword(PASSWORD, password(random)),
        17 => Op::RevokeOthers,
        18 => Op::RevokeSession(Nth(random.below(14))),
        _ => Op::DeletePasskey(nth(random)),
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn random_actions_end_in_the_same_plant() {
    let hash = password_hash();
    for backend in backends() {
        let mut total = BTreeMap::new();
        let mut actions = 0;
        for seed in 0..4 {
            let Some(mut pair) = Pair::new(backend, &hash).await else {
                return;
            };
            let mut random = Random::new(100 + seed);
            for n in 0..90 {
                let person = pick(
                    &mut random,
                    &[
                        "admin", "admin", "admin", "admin", "admin", "admin", "deputy", "userman",
                        "groupman", "tenant", "tenant", "nobody",
                    ],
                );
                pair.act(person, random_op(&mut random)).await;
                if n % 30 == 29 {
                    pair.compare(&format!("seed {seed}, action {n}")).await;
                }
                actions += 1;
            }
            for (code, count) in &pair.seen {
                *total.entry(code.clone()).or_insert(0) += count;
            }
            pair.rust.end().await;
            pair.python.end().await;
        }
        assert!(total["200"] > 90 && total.len() > 12, "{total:?}");
        note(&format!(
            "{backend:?}: {actions} random actions, the same answers and the same plant: {total:?}"
        ));
    }
}

/// Two administrators taking the permission from each other at the same moment.
#[tokio::test(flavor = "multi_thread")]
async fn simultaneous_changes_never_leave_nobody() {
    let hash = password_hash();
    for world in worlds().await {
        let cookies = seed(&world, &hash).await;
        let throttle = Throttle::default();
        for round in 0..8 {
            let (one, two) = match round % 4 {
                0 => (
                    Op::SetActive(Named("deputy"), false),
                    Op::SetActive(Named("admin"), false),
                ),
                1 => (
                    Op::SetGroup(Named("deputy"), None),
                    Op::SetGroup(Named("admin"), None),
                ),
                2 => (
                    Op::SetPermissions(Named("deputies"), vec![]),
                    Op::SetPermissions(Named("admins"), vec![]),
                ),
                _ => (
                    Op::RemoveGroup(Named("deputies")),
                    Op::SetActive(Named("admin"), false),
                ),
            };
            // Only these two hold `user.manage`.
            for membership in world.all::<UserAccessGroup>().await {
                let mut tx = world.tx().await;
                tx.delete(&membership).await.expect("delete");
                tx.commit().await.expect("commit");
            }
            let users = world.all::<User>().await;
            for user in &users {
                world.change::<User>(user.id, |u| u.is_active = true).await;
            }
            for session in world.all::<Session>().await {
                world
                    .change::<Session>(session.id, |s| s.revoked_at = None)
                    .await;
            }
            for (name, grants) in [
                ("admins", vec!["user.manage", "group.manage"]),
                ("deputies", vec!["user.manage", "group.manage"]),
            ] {
                let groups = world.all::<AccessGroup>().await;
                let group = match groups.iter().find(|g| g.name == name) {
                    Some(group) => group.id,
                    None => world.group(name, &[]).await,
                };
                for entry in world
                    .all::<GroupPermission>()
                    .await
                    .into_iter()
                    .filter(|g| g.access_group_id == group)
                {
                    let mut tx = world.tx().await;
                    tx.delete(&entry).await.expect("delete");
                    tx.commit().await.expect("commit");
                }
                for code in grants {
                    let id = world.permission_id(code).await;
                    world.insert(&GroupPermission::new(group, id)).await;
                }
                let person = users
                    .iter()
                    .find(|u| u.username == name_of(name))
                    .expect("user");
                world.join(person.id, group).await;
            }
            let (a, b) = tokio::join!(
                in_rust(&world, &cookies[0], &throttle, &one),
                in_rust(&world, &cookies[1], &throttle, &two),
            );
            let won = [&a, &b].iter().filter(|o| o.0 == 200).count();
            assert!(won <= 1, "{:?} {a:?} {b:?}", world.backend);
            let mut tx = world.tx().await;
            for code in ["user.manage", "group.manage"] {
                let holders: BTreeSet<i64> = administration::holders_of(&mut tx, code)
                    .await
                    .expect("holders");
                let mut active = 0;
                for id in holders {
                    active += usize::from(
                        tx.get::<User>(id)
                            .await
                            .expect("read")
                            .expect("user")
                            .is_active,
                    );
                }
                assert!(
                    active >= 1,
                    "{:?} round {round}: nobody holds {code}: {a:?} {b:?}",
                    world.backend
                );
            }
            tx.commit().await.expect("end");
        }
        world.end().await;
    }
}

fn name_of(group: &str) -> &'static str {
    if group == "admins" { "admin" } else { "deputy" }
}
