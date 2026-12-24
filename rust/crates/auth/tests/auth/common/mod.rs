//! Databases for the tests and a Python process beside them.

use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};
use std::sync::Mutex;
use std::sync::atomic::{AtomicU32, Ordering};

use serde_json::{Value as Json, json};
use thermoctl_auth::Principal;
use thermoctl_db::models::{
    AccessGroup, ActorSource, ApiToken, ApiTokenPermission, AuditEvent, GroupPermission,
    OperatingMode, Permission, User, UserAccessGroup, Zone,
};
use thermoctl_db::{DateTime, Db, Query, Table, Tx, utcnow};

pub fn repository() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..")
}

/// Printed to the real stderr: the test harness does not capture it.
pub fn note(what: &str) {
    let _ = writeln!(std::io::stderr(), "{what}");
}

pub fn python_interpreter() -> Option<String> {
    let python = std::env::var("THERMOCTL_TEST_PYTHON")
        .ok()
        .filter(|p| !p.is_empty());
    if python.is_none() {
        note("SKIPPED: THERMOCTL_TEST_PYTHON is not set: no test against Python");
    }
    python
}

fn server_url() -> Option<String> {
    let url = std::env::var("THERMOCTL_TEST_DATABASE_URL").unwrap_or_default();
    if url.starts_with("mysql") || url.starts_with("mariadb") {
        return Some(url);
    }
    note("SKIPPED: THERMOCTL_TEST_DATABASE_URL names no MariaDB: SQLite only");
    None
}

/// A running `tests/auth/python_side.py`.
pub struct Python {
    child: Child,
    input: ChildStdin,
    output: BufReader<ChildStdout>,
}

impl Python {
    pub fn start(interpreter: &str) -> Self {
        let script = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/auth/python_side.py");
        let mut child = Command::new(interpreter)
            .arg(script)
            .current_dir(repository())
            // An editable install may point to another checkout.
            .env("PYTHONPATH", repository())
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .expect("start Python");
        let input = child.stdin.take().expect("stdin");
        let output = BufReader::new(child.stdout.take().expect("stdout"));
        Self {
            child,
            input,
            output,
        }
    }

    /// The value, or type and text of the exception.
    pub fn ask(&mut self, command: &str, argument: Json) -> Result<Json, (String, String)> {
        writeln!(self.input, "{}", json!([command, argument])).expect("write to Python");
        let mut line = String::new();
        self.output.read_line(&mut line).expect("read from Python");
        let mut reply: Json = serde_json::from_str(&line).expect("Python answers JSON");
        match reply.get_mut("error") {
            None => Ok(reply["ok"].take()),
            Some(error) => Err((
                error[0].as_str().expect("type").to_owned(),
                error[1].as_str().expect("text").to_owned(),
            )),
        }
    }

    pub fn call(&mut self, command: &str, argument: Json) -> Json {
        self.ask(command, argument)
            .unwrap_or_else(|(kind, text)| panic!("python {command}: {kind}: {text}"))
    }
}

impl Drop for Python {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Backend {
    Sqlite,
    MariaDb,
}

static COUNTER: AtomicU32 = AtomicU32::new(0);

/// A migrated database of its own with the rows the migrations seed, removed when dropped.
pub struct World {
    pub db: Db,
    pub url: String,
    pub backend: Backend,
    pub python: Python,
    directory: Option<PathBuf>,
    name: String,
}

/// Migrating takes seconds, so it is done once per state of the migrations. What it left is kept
/// in Cargo's directory for test files, and every database is a copy.
fn template(python: &mut Python, kind: &str, make: impl FnOnce(&mut Python) -> Vec<u8>) -> Vec<u8> {
    static LOCK: Mutex<()> = Mutex::new(());
    let _one_at_a_time = LOCK.lock();
    let state = python.call("migrations_digest", Json::Null);
    let state = state.as_str().expect("digest");
    let file = PathBuf::from(env!("CARGO_TARGET_TMPDIR")).join(format!("auth-{kind}-{state}"));
    if let Ok(bytes) = std::fs::read(&file) {
        return bytes;
    }
    let bytes = make(python);
    let unfinished = file.with_extension(std::process::id().to_string());
    std::fs::write(&unfinished, &bytes).expect("template");
    std::fs::rename(&unfinished, &file).expect("template");
    bytes
}

fn sqlite_template(python: &mut Python) -> Vec<u8> {
    template(python, "sqlite", |python| {
        let name = format!("thermoctl_auth_{}.db", std::process::id());
        let file = std::env::temp_dir().join(name);
        python.call("migrate", json!(format!("sqlite:///{}", file.display())));
        let bytes = std::fs::read(&file).expect("migrated database");
        let _ = std::fs::remove_file(&file);
        bytes
    })
}

fn fill_mariadb(python: &mut Python, url: &str) {
    let mut migrated_here = false;
    let statements = template(python, "mariadb", |python| {
        migrated_here = true;
        python.call("migrate", json!(url));
        serde_json::to_vec(&python.call("dump_database", json!(url))).expect("JSON")
    });
    if !migrated_here {
        let statements: Json = serde_json::from_slice(&statements).expect("JSON");
        python.call("load_database", json!([url, statements]));
    }
}

impl World {
    pub async fn new(interpreter: &str, backend: Backend) -> Self {
        let mut python = Python::start(interpreter);
        let name = format!(
            "thermoctl_auth_{}_{}",
            std::process::id(),
            COUNTER.fetch_add(1, Ordering::Relaxed)
        );
        let (url, directory) = match backend {
            Backend::Sqlite => {
                let directory = std::env::temp_dir().join(&name);
                let _ = std::fs::remove_dir_all(&directory);
                std::fs::create_dir_all(&directory).expect("temporary directory");
                let file = directory.join("thermoctl.db");
                std::fs::write(&file, sqlite_template(&mut python)).expect("copy of the template");
                (format!("sqlite:///{}", file.display()), Some(directory))
            }
            Backend::MariaDb => {
                let server = server_url().expect("checked by worlds()");
                let create = [
                    format!("DROP DATABASE IF EXISTS {name}"),
                    format!("CREATE DATABASE {name}"),
                ];
                python.call("sql", json!([server, create]));
                let (address, _) = server.rsplit_once('/').expect("database in the URL");
                let url = format!("{address}/{name}");
                fill_mariadb(&mut python, &url);
                (url, None)
            }
        };
        let db = Db::open(&url).await.expect("open");
        Self {
            db,
            url,
            backend,
            python,
            directory,
            name,
        }
    }

    /// Calls a command with an open session on this database.
    pub fn ask(&mut self, command: &str, mut argument: Json) -> Result<Json, (String, String)> {
        argument["url"] = json!(self.url);
        self.python.ask(command, argument)
    }

    pub fn py(&mut self, command: &str, mut argument: Json) -> Json {
        argument["url"] = json!(self.url);
        self.python.call(command, argument)
    }

    /// The same request at Python's application on this database.
    pub fn web(&mut self, request: Json) -> Answer {
        let answer = self.py("web", request);
        let headers = answer[1].as_array().expect("headers").iter();
        Answer {
            status: u16::try_from(answer[0].as_u64().expect("status")).expect("status"),
            headers: headers
                .map(|header| {
                    let text = |n: usize| header[n].as_str().expect("text").to_owned();
                    (text(0), text(1))
                })
                .collect(),
            body: answer[2].as_str().expect("body").to_owned(),
        }
    }

    pub fn python_rows(&mut self, table: &str) -> Json {
        self.py("rows", json!({ "table": table }))
    }

    pub async fn tx(&self) -> Tx<'static> {
        self.db.begin().await.expect("begin")
    }

    pub async fn all<T: Table>(&self) -> Vec<T> {
        let mut tx = self.tx().await;
        let rows = tx.select(Query::<T>::new()).await.expect("rows");
        tx.commit().await.expect("end of reading");
        rows
    }

    pub async fn get<T: Table>(&self, id: i64) -> T {
        let mut tx = self.tx().await;
        let row = tx.get::<T>(id).await.expect("read").expect("row");
        tx.commit().await.expect("end of reading");
        row
    }

    pub async fn insert<T: Table>(&self, row: &T) -> i64 {
        let mut tx = self.tx().await;
        let id = tx.insert(row).await.expect("insert");
        tx.commit().await.expect("commit");
        id
    }

    /// Changes one row behind the back of the code under test.
    pub async fn change<T: Table>(&self, id: i64, change: impl FnOnce(&mut T)) {
        let mut tx = self.tx().await;
        let before = tx.get::<T>(id).await.expect("read").expect("row");
        let mut after = before.clone();
        change(&mut after);
        tx.update(&before, &after).await.expect("update");
        tx.commit().await.expect("commit");
    }

    pub async fn zone(&self, name: &str) -> i64 {
        let mode = self.all::<OperatingMode>().await[0].id;
        self.insert(&Zone::new(name.to_owned(), name.to_owned(), mode))
            .await
    }

    pub async fn permission_id(&self, code: &str) -> i64 {
        self.all::<Permission>()
            .await
            .into_iter()
            .find(|p| p.code == code)
            .expect("permission")
            .id
    }

    /// An active user whose one group holds these permissions. The password hash is no hash.
    pub async fn user(&self, name: &str, grants: &[(&str, Option<i64>)]) -> i64 {
        let user = User::new(name.to_owned(), name.to_owned(), "-".to_owned());
        let id = self.insert(&user).await;
        let group = self.group(&format!("group of {name}"), grants).await;
        self.join(id, group).await;
        id
    }

    pub async fn group(&self, name: &str, grants: &[(&str, Option<i64>)]) -> i64 {
        let group = self.insert(&AccessGroup::new(name.to_owned())).await;
        for (code, zone_id) in grants {
            let mut row = GroupPermission::new(group, self.permission_id(code).await);
            row.zone_id = *zone_id;
            self.insert(&row).await;
        }
        group
    }

    pub async fn join(&self, user_id: i64, group_id: i64) {
        self.insert(&UserAccessGroup::new(user_id, group_id)).await;
    }

    pub async fn grant_token(&self, token_id: i64, code: &str, zone_id: Option<i64>) {
        let mut row = ApiTokenPermission::new(token_id, self.permission_id(code).await);
        row.zone_id = zone_id;
        self.insert(&row).await;
    }

    /// Action, object type, object id, summary, user, token, detail and source of every entry.
    pub async fn audit(&self) -> Vec<AuditLine> {
        let sources = self.all::<ActorSource>().await;
        let mut events = self.all::<AuditEvent>().await;
        events.sort_by_key(|event| event.id);
        events
            .into_iter()
            .map(|event| AuditLine {
                source: sources
                    .iter()
                    .find(|source| source.id == event.source_id)
                    .map(|source| source.code.clone())
                    .unwrap_or_default(),
                action: event.action,
                object: (event.object_type, event.object_id),
                summary: event.summary,
                user_id: event.actor_user_id,
                token_id: event.actor_token_id,
                detail: event.detail,
            })
            .collect()
    }

    pub async fn end(self) {
        self.db.close().await;
    }
}

/// What Python's application answered.
#[derive(Debug, Clone)]
pub struct Answer {
    pub status: u16,
    pub headers: Vec<(String, String)>,
    pub body: String,
}

impl Answer {
    pub fn header(&self, name: &str) -> Option<&str> {
        let mut headers = self.headers.iter();
        headers
            .find(|(header, _)| header == name)
            .map(|(_, value)| value.as_str())
    }

    pub fn json(&self) -> Json {
        serde_json::from_str(&self.body).unwrap_or_else(|_| panic!("no JSON: {self:?}"))
    }

    /// Asserts that status, these headers and the body are the same.
    pub fn same_as(&self, mine: &thermoctl_auth::reply::Reply, headers: &[&str], what: &str) {
        assert_eq!(mine.status, self.status, "{what}: {} / {self:?}", mine.body);
        for header in headers {
            let theirs = self.header(&header.to_ascii_lowercase());
            assert_eq!(mine.header(header), theirs, "{what}: {header}");
        }
        match serde_json::from_str::<Json>(&self.body) {
            Ok(theirs) => {
                let mine: Json = serde_json::from_str(&mine.body).expect("JSON");
                assert_eq!(mine, theirs, "{what}");
            }
            Err(_) => assert_eq!(mine.body, self.body, "{what}"),
        }
    }
}

/// The key of Python's application in these tests.
pub fn app_key() -> thermoctl_auth::secret::SecretKey {
    thermoctl_auth::secret::SecretKey::new("k".repeat(40))
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AuditLine {
    pub source: String,
    pub action: String,
    pub object: (String, Option<String>),
    pub summary: String,
    pub user_id: Option<i64>,
    pub token_id: Option<i64>,
    pub detail: Option<String>,
}

impl Drop for World {
    fn drop(&mut self) {
        if let Some(directory) = &self.directory {
            let _ = std::fs::remove_dir_all(directory);
        } else if let Some(server) = server_url() {
            self.python
                .call("drop_database", json!([server, self.name]));
        }
    }
}

/// One world per database to test against; empty without Python.
pub async fn worlds() -> Vec<World> {
    let Some(interpreter) = python_interpreter() else {
        return Vec::new();
    };
    let mut worlds = vec![World::new(&interpreter, Backend::Sqlite).await];
    if server_url().is_some() {
        worlds.push(World::new(&interpreter, Backend::MariaDb).await);
    }
    worlds
}

pub fn grants(principal: &Principal) -> Json {
    let mut grants: Vec<_> = principal.grants.iter().cloned().collect();
    grants.sort_by_key(|(code, zone)| (code.clone(), zone.unwrap_or(0)));
    json!(grants)
}

pub fn seconds_from_now(seconds: i64) -> DateTime {
    utcnow()
        .checked_add(jiff::SignedDuration::from_secs(seconds))
        .expect("instant")
}

pub fn api_token(user_id: i64, hash: &str) -> ApiToken {
    // Prefixes are unique in the database.
    let prefix = format!("{:08x}", COUNTER.fetch_add(1, Ordering::Relaxed));
    ApiToken::new(user_id, "t".to_owned(), prefix, hash.to_owned())
}

/// Reproducible random numbers for generated cases (xorshift).
pub struct Random(u64);

impl Random {
    pub fn new(seed: u64) -> Self {
        Self(seed.wrapping_mul(0x9e37_79b9_7f4a_7c15) | 1)
    }

    pub fn below(&mut self, limit: usize) -> usize {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        usize::try_from(self.0 % limit as u64).expect("small")
    }
}

/// The fields of one log line.
pub type Logged = std::collections::BTreeMap<String, String>;

struct Recorder(std::sync::Arc<Mutex<Vec<Logged>>>);

/// As the global subscriber. Without one a line that another test logs first, on a thread
/// without a [`Recorder`], can count as unwanted for the whole program.
struct Unheard;

impl tracing::Subscriber for Unheard {
    fn enabled(&self, _: &tracing::Metadata<'_>) -> bool {
        true
    }

    fn new_span(&self, _: &tracing::span::Attributes<'_>) -> tracing::span::Id {
        tracing::span::Id::from_u64(1)
    }

    fn record(&self, _: &tracing::span::Id, _: &tracing::span::Record<'_>) {}
    fn record_follows_from(&self, _: &tracing::span::Id, _: &tracing::span::Id) {}
    fn enter(&self, _: &tracing::span::Id) {}
    fn exit(&self, _: &tracing::span::Id) {}
    fn event(&self, _: &tracing::Event<'_>) {}
}

impl tracing::Subscriber for Recorder {
    fn enabled(&self, metadata: &tracing::Metadata<'_>) -> bool {
        metadata.target().starts_with("thermoctl")
    }

    fn new_span(&self, _: &tracing::span::Attributes<'_>) -> tracing::span::Id {
        tracing::span::Id::from_u64(1)
    }

    fn record(&self, _: &tracing::span::Id, _: &tracing::span::Record<'_>) {}
    fn record_follows_from(&self, _: &tracing::span::Id, _: &tracing::span::Id) {}
    fn enter(&self, _: &tracing::span::Id) {}
    fn exit(&self, _: &tracing::span::Id) {}

    fn event(&self, event: &tracing::Event<'_>) {
        struct Fields(Logged);
        impl tracing::field::Visit for Fields {
            fn record_str(&mut self, field: &tracing::field::Field, value: &str) {
                self.0.insert(field.name().to_owned(), value.to_owned());
            }
            fn record_debug(&mut self, field: &tracing::field::Field, value: &dyn std::fmt::Debug) {
                self.0.insert(field.name().to_owned(), format!("{value:?}"));
            }
        }
        let mut fields = Fields(Logged::new());
        event.record(&mut fields);
        self.0.lock().expect("log").push(fields.0);
    }
}

/// What `task` returns and what it logged. Only on a single-threaded runtime.
pub async fn logged<T>(task: impl Future<Output = T>) -> (T, Vec<Logged>) {
    let lines = std::sync::Arc::new(Mutex::new(Vec::new()));
    // Fails from the second call on, as wanted.
    let _ = tracing::subscriber::set_global_default(Unheard);
    let guard = tracing::subscriber::set_default(Recorder(lines.clone()));
    let result = task.await;
    drop(guard);
    let lines = std::mem::take(&mut *lines.lock().expect("log"));
    (result, lines)
}
