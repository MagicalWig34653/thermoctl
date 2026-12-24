//! Connection strings are split like `sqlalchemy.make_url` splits them, and never shown with
//! their password.

mod common;

use common::{Backend, backends, python, python_interpreter};
use serde_json::{Value as Json, json};
use thermoctl_db::{DatabaseUrl, Db};

const URLS: &[&str] = &[
    "sqlite:////data/thermoctl.db",
    "sqlite:///./data/thermoctl.db",
    "sqlite+pysqlite:///relative.db",
    "sqlite://",
    "sqlite:///:memory:",
    "mysql+pymysql://benutzer:passwort@host:3306/thermoctl",
    "mariadb+pymysql://u@host/db",
    "mysql+pymysql://u:p%40ss%3Aw%2Fo%25rd@host/db",
    "mysql+pymysql://u:with?question:and/slash@db.example:3307/thermoctl",
    "mysql+pymysql://u@x:pw@host/db",
    "mysql+pymysql://u@[::1]:3307/db?charset=utf8mb4",
    "mysql+pymysql://u:pw@/db?unix_socket=/run/mysqld/mysqld.sock",
    "mysql+pymysql://u:pw@h/db?ssl_ca=/etc/ssl/ca.pem&ssl_cert=%2Fc.pem&ssl_key=/k.pem",
    "mysql+pymysql://ü:pässword@h/db",
    "mysql+pymysql://h:3306/db",
];

/// `[host, port, user, password, database, query]` as far as it decides the connection.
fn split(url: &DatabaseUrl) -> Json {
    match url {
        DatabaseUrl::Sqlite(path) => json!([path]),
        DatabaseUrl::MariaDb(server) => {
            let mut query = serde_json::Map::new();
            for (name, value) in [
                (
                    "charset",
                    server.charset.clone().map(std::path::PathBuf::from),
                ),
                ("unix_socket", server.unix_socket.clone()),
                ("ssl_ca", server.ssl_ca.clone()),
                ("ssl_cert", server.ssl_cert.clone()),
                ("ssl_key", server.ssl_key.clone()),
            ] {
                if let Some(value) = value {
                    query.insert(name.to_owned(), json!(value));
                }
            }
            json!([
                server.host,
                server.port,
                server.username,
                server.password,
                server.database,
                query
            ])
        }
    }
}

#[test]
fn split_like_sqlalchemy() {
    if python_interpreter().is_none() {
        return;
    }
    let reference = python("urls", json!([URLS]));
    for (text, expected) in URLS.iter().zip(reference.as_array().expect("list")) {
        let url = DatabaseUrl::parse(text).unwrap_or_else(|error| panic!("{text}: {error}"));
        let expected = if text.starts_with("sqlite") {
            match expected[4].as_str() {
                None | Some("" | ":memory:") => json!([null]),
                Some(path) => json!([path]),
            }
        } else {
            let text = |value: &Json, default: &str| value.as_str().unwrap_or(default).to_owned();
            json!([
                text(&expected[0], "localhost"),
                expected[1].as_u64().unwrap_or(3306),
                text(&expected[2], ""),
                expected[3],
                expected[4],
                expected[5]
            ])
        };
        assert_eq!(split(&url), expected, "{text}");
    }
}

#[test]
fn unusable_urls_are_refused_without_repeating_them() {
    for text in [
        "",
        "thermoctl.db",
        "mysql://u:topsecret@h/db",
        "postgresql://u:topsecret@h/db",
        "mysql+pymysql://u:topsecret@h",
        "mysql+pymysql://u:topsecret@h:port/db",
        "mysql+pymysql://u:topsecret@[::1/db",
        "mysql+pymysql://u:topsecret@h/db?sql_mode=x",
        "mysql+pymysql://u:%ff@h/db",
        "sqlite://host/db",
        "sqlite:///db?uri=true",
    ] {
        let error = DatabaseUrl::parse(text).expect_err(text);
        let shown = format!("{error} {error:?}");
        assert!(!shown.contains("topsecret"), "{shown}");
    }
    let url = DatabaseUrl::parse("mysql+pymysql://u:topsecret@h/db").expect("url");
    let shown = format!("{url} {url:?}");
    assert!(
        shown.contains("u:***@h:3306/db") && !shown.contains("topsecret"),
        "{shown}"
    );
}

/// The options of the URL PyMySQL takes beyond the ones above.
#[test]
fn timeout_and_verification_options() {
    let server = |query: &str| match DatabaseUrl::parse(&format!("mysql+pymysql://u@h/db?{query}"))
    {
        Ok(DatabaseUrl::MariaDb(server)) => server,
        other => panic!("{query}: {other:?}"),
    };
    assert_eq!(server("connect_timeout=5").connect_timeout, Some(5));
    for (text, value) in [
        ("true", true),
        ("1", true),
        ("Yes", true),
        ("required", true),
    ] {
        assert_eq!(
            server(&format!("ssl_verify_cert={text}")).ssl_verify_cert,
            Some(value)
        );
    }
    for (text, value) in [
        ("false", false),
        ("0", false),
        ("no", false),
        ("none", false),
    ] {
        assert_eq!(
            server(&format!("ssl_verify_cert={text}")).ssl_verify_cert,
            Some(value)
        );
    }
    assert_eq!(
        server("ssl_verify_identity=true").ssl_verify_identity,
        Some(true)
    );
    assert_eq!(
        server("ssl_verify_identity=false").ssl_verify_identity,
        Some(false)
    );
}

/// What cannot keep its meaning is refused, and the value is not repeated.
#[test]
fn options_without_their_meaning_are_refused() {
    for query in [
        "connect_timeout=0",
        "connect_timeout=31536001",
        "connect_timeout=topsecret",
        "read_timeout=5",
        "write_timeout=5",
        "ssl_verify_cert=optional",
        "ssl_verify_cert=topsecret",
        "ssl_verify_identity=topsecret",
        "ssl_check_hostname=false",
        "ssl_disabled=true",
        "ssl_capath=/topsecret",
    ] {
        let url = format!("mysql+pymysql://u@h/db?{query}");
        let error = DatabaseUrl::parse(&url).expect_err(query);
        let shown = format!("{error} {error:?}");
        assert!(!shown.contains("topsecret"), "{shown}");
    }
    let error = DatabaseUrl::parse("mysql+pymysql://u@h/db?read_timeout=5").expect_err("refused");
    assert!(error.to_string().contains("read_timeout"), "{error}");
}

#[tokio::test]
async fn a_failed_connection_does_not_show_the_password() {
    if !backends().contains(&Backend::MariaDb) {
        return;
    }
    let server = std::env::var("THERMOCTL_TEST_DATABASE_URL").expect("server");
    let DatabaseUrl::MariaDb(server) = DatabaseUrl::parse(&server).expect("url") else {
        panic!("not a server");
    };
    let url = format!(
        "mysql+pymysql://{}:wrong-topsecret@{}:{}/mysql",
        server.username, server.host, server.port
    );
    let error = Db::open(&url).await.expect_err("wrong password");
    let shown = format!("{error} {error:?}");
    assert!(!shown.contains("topsecret"), "{shown}");
}
