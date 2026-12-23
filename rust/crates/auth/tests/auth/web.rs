//! Cookies, CSRF and addresses, compared with Python's functions on generated input.

use serde_json::{Value as Json, json};
use thermoctl_auth::cookies;
use thermoctl_auth::csrf::{Submission, Verdict, csrf_token, verify};
use thermoctl_auth::presets::{PRESETS, preset};
use thermoctl_auth::secret::{SecretKey, SessionSecret, Token};
use thermoctl_auth::urls::{SplitUrl, cookie_path, request_prefix, safe_return_to};

use crate::common::{Python, Random, note, python_interpreter};

fn python() -> Option<Python> {
    python_interpreter().map(|interpreter| Python::start(&interpreter))
}

fn key() -> SecretKey {
    SecretKey::new("k".repeat(40))
}

/// Strings put together from fragments that mean something to a parser.
fn generated(random: &mut Random, parts: &[&str], longest: usize) -> String {
    let count = random.below(longest) + 1;
    (0..count)
        .map(|_| parts[random.below(parts.len())])
        .collect()
}

#[test]
fn cookie_headers_are_read_as_starlette_does() {
    let Some(mut python) = python() else { return };
    let parts = [
        "a",
        "b",
        "=",
        "=",
        ";",
        "; ",
        " ",
        "\"",
        "\"",
        "\\",
        "\\\"",
        "\\073",
        "\\400",
        "\\12",
        "\t",
        "\u{1c}",
        "\u{a0}",
        "\u{e4}",
        "thermoctl_session",
        ",",
    ];
    let mut random = Random::new(11);
    let mut compared = 0;
    for _ in 0..3000 {
        let headers: Vec<String> = (0..=random.below(2))
            .map(|_| generated(&mut random, &parts, 14))
            .collect();
        let mine = cookies::parse(headers.iter().map(String::as_str));
        assert_eq!(
            json!(mine),
            python.call("cookies", json!(headers)),
            "{headers:?}"
        );
        compared += 1;
    }
    note(&format!("{compared} cookie headers read as in Python"));
}

/// `Expires` is the current second; everything else has to be equal.
fn without_time(header: &str) -> String {
    let Some((before, rest)) = header.split_once("expires=") else {
        return header.to_owned();
    };
    let (_, after) = rest.split_once(" GMT").expect("a date");
    format!("{before}{after}")
}

#[test]
fn cookies_are_set_and_deleted_as_in_python() {
    let Some(mut python) = python() else { return };
    let parts = [
        "a", "_", "-", ";", " ", "\"", "\\", ",", "\u{e4}", "=", "/", "~", "\u{ff}",
    ];
    let mut random = Random::new(12);
    for round in 0..60 {
        let value = if round == 0 {
            "abc_-123".to_owned()
        } else {
            generated(&mut random, &parts, 9)
        };
        let scope = cookies::Scope {
            path: if round % 2 == 0 {
                "/"
            } else {
                "/api/hassio_ingress/x"
            },
            secure: round % 3 == 0,
        };
        let csrf = csrf_token(&value, &key()).expect("token");
        assert_eq!(
            python.call("csrf_token", json!([value, "k".repeat(40)])),
            json!(csrf.expose())
        );
        let theirs = python.call(
            "cookie_headers",
            json!({"set": [["thermoctl_session", value, true], ["thermoctl_csrf", csrf.expose(), false],
                           ["thermoctl_kiosk", value, true], ["thermoctl_kiosk_csrf", csrf.expose(), false]],
                   "delete": ["thermoctl_session", "thermoctl_csrf"],
                   "max_age": 1234, "secure": scope.secure, "path": scope.path}),
        );
        let secret = SessionSecret::new(value.clone());
        let session = cookies::session_cookies(&secret, 1234, &key(), scope).expect("cookies");
        let kiosk =
            cookies::kiosk_cookies(&Token::new(value), 1234, &key(), scope).expect("cookies");
        let mine: Vec<String> = session
            .into_iter()
            .chain(kiosk)
            .chain(cookies::cleared_session_cookies(scope.path))
            .map(|header| without_time(&header))
            .collect();
        let theirs: Vec<String> = theirs
            .as_array()
            .expect("list")
            .iter()
            .map(|header| without_time(header.as_str().expect("text")))
            .collect();
        assert_eq!(mine, theirs);
        assert!(mine.iter().all(|header| !header.contains(['\r', '\n'])));
    }
}

#[test]
fn csrf_is_checked_as_in_python() {
    let good = csrf_token("secret", &key())
        .expect("token")
        .expose()
        .to_owned();
    let foreign = csrf_token("another session", &key())
        .expect("token")
        .expose()
        .to_owned();
    let values = [
        None,
        Some(good.as_str()),
        Some(foreign.as_str()),
        Some(""),
        Some("abc"),
    ];
    let mut cases = Vec::new();
    let mut mine = Vec::new();
    for method in [
        "GET", "HEAD", "OPTIONS", "TRACE", "POST", "PUT", "PATCH", "DELETE", "get", "BREW",
    ] {
        for path in [
            "/ui-api/login",
            "/ui-api/logout",
            "/ui-api/access/users",
            "/oauth/consent",
        ] {
            for cookie in [None, Some("secret")] {
                for header in values {
                    for field in values {
                        let submission = Submission {
                            method,
                            path,
                            cookie,
                            header,
                            field,
                        };
                        cases.push(json!({"method": method, "path": path, "cookie": cookie,
                                          "header": header, "field": field}));
                        mine.push(match verify(submission, &key()) {
                            Verdict::Pass => "pass",
                            Verdict::Refuse {
                                clear_cookies: true,
                            } => "clear",
                            Verdict::Refuse {
                                clear_cookies: false,
                            } => "refuse",
                        });
                    }
                }
            }
        }
    }
    let at = |method: &str, cookie: Option<&str>, header: Option<&str>, field: Option<&str>| {
        verify(
            Submission {
                method,
                path: "/x",
                cookie,
                header,
                field,
            },
            &key(),
        ) == Verdict::Pass
    };
    assert!(at("POST", Some("secret"), Some(&good), None));
    assert!(at("POST", Some("secret"), None, Some(&good)));
    assert!(!at("POST", Some("secret"), None, None));
    assert!(
        !at("POST", Some("secret"), Some(&foreign), Some(&good)),
        "the header counts"
    );
    // Python fails on a token that is not ASCII; here it is a refusal like any other.
    assert!(!at("POST", Some("secret"), Some("\u{e4}"), None));
    let Some(mut python) = python() else { return };
    assert_eq!(json!(mine), python.call("csrf_verdicts", json!(cases)));
    note(&format!("{} CSRF checks equal to Python", cases.len()));
}

const URL_PARTS: [&str; 46] = [
    "http",
    "https",
    "HTTP",
    "myapp",
    "com.example.app",
    "javascript",
    "file",
    ":",
    ":",
    "//",
    "//",
    "/",
    "/",
    "?",
    "#",
    "@",
    "localhost",
    "127.0.0.1",
    "[::1]",
    "[",
    "]",
    "::1",
    "example.test",
    "EXAMPLE.test",
    ".",
    "..",
    "%2e",
    "%2F",
    "%5c",
    "\\",
    " ",
    "\t",
    "\n",
    "\u{0}",
    "\u{7f}",
    "a",
    "b=1",
    "&",
    "8080",
    "[v1.x]",
    "[fe80::1%Eth0]",
    "\u{2100}",
    "\u{ff0f}",
    "\u{e4}",
    "+",
    "[1.2.3.4]",
];

fn addresses(seed: u64, count: usize) -> Vec<String> {
    let mut random = Random::new(seed);
    let mut all: Vec<String> = [
        "",
        "/",
        "http://localhost/cb",
        "https://a.example/x?y=1#z",
        "http://user:pw@localhost/",
        "x:y",
        "file:///a",
        "http://[::1]:80/",
        "http://[::1]x/",
        "http://x[::1]/",
        "https://",
        "myapp:/cb",
        "myapp://cb",
        "//a/b",
        "http://[::1%]/",
        "http://a@b@c/",
        "http://\u{212a}elvin.example/",
        "/login",
        "/loginx",
        "/login/x",
        "/api",
        "/apix",
        "/setup?x",
        "/zonen?x=//b",
        "/%2f/x",
        "/a/%2e%2e/b",
        "/oauth/tokens",
        "/oauth/consent?request=x",
    ]
    .map(str::to_owned)
    .to_vec();
    while all.len() < count {
        let mut address = generated(&mut random, &URL_PARTS, 9);
        if random.below(2) == 0 {
            address.insert(0, '/');
        }
        all.push(address);
    }
    all
}

#[test]
fn addresses_are_split_as_in_python() {
    let Some(mut python) = python() else { return };
    let cases = addresses(13, 20_000);
    let theirs = python.call("split_urls", json!(cases));
    for (address, theirs) in cases.iter().zip(theirs.as_array().expect("list")) {
        let mine = match SplitUrl::parse(address) {
            Err(_) => Json::Null,
            Ok(url) => json!([
                url.scheme,
                url.netloc,
                url.path,
                url.query,
                url.fragment,
                url.hostname(),
                url.has_credentials(),
                url.with_query("q=1")
            ]),
        };
        assert_eq!(&mine, theirs, "{address:?}");
    }
    note(&format!("{} addresses split as in Python", cases.len()));
}

#[test]
fn a_return_address_stays_inside_the_application() {
    let mut cases = addresses(14, 20_000);
    cases.push(format!("/{}", "ä".repeat(2047)));
    cases.push(format!("/{}", "ä".repeat(2048)));
    let mine: Vec<Option<&str>> = cases
        .iter()
        .map(|case| safe_return_to(Some(case)))
        .collect();
    assert_eq!(safe_return_to(None), None);
    for refused in [
        "//evil.example",
        "/\\evil.example",
        "https://evil.example/",
        "/%2f/evil",
        "/a/../b",
        "/%2e%2e/b",
        "/login",
        "/logout",
        "/setup",
        "/api/x",
        "/mcp",
        "/static/x",
        "/x#y",
        "/a\nb",
        "x",
    ] {
        assert_eq!(safe_return_to(Some(refused)), None, "{refused:?}");
    }
    assert_eq!(safe_return_to(Some("/zonen?x=1")), Some("/zonen?x=1"));
    let Some(mut python) = python() else { return };
    let theirs = python.call("safe_returns", json!(cases));
    for ((case, mine), theirs) in cases
        .iter()
        .zip(&mine)
        .zip(theirs.as_array().expect("list"))
    {
        assert_eq!(&json!(mine), theirs, "{case:?}");
    }
    note(&format!(
        "{} return addresses judged as in Python",
        cases.len()
    ));
}

#[test]
fn the_ingress_prefix_counts_only_if_it_is_the_configured_one() {
    let configured = "/api/hassio_ingress/abc";
    assert_eq!(request_prefix(configured, Some(configured)), configured);
    for header in [
        None,
        Some(""),
        Some("/"),
        Some("/api/hassio_ingress/abc/"),
        Some("/API/hassio_ingress/abc"),
        Some(" /api/hassio_ingress/abc"),
        Some("https://evil.example"),
    ] {
        assert_eq!(request_prefix(configured, header), "", "{header:?}");
        assert_eq!(request_prefix("", header), "", "{header:?}");
    }
    assert_eq!(
        (cookie_path(""), cookie_path(configured)),
        ("/", configured)
    );
}

#[test]
fn presets_are_pythons_and_none_is_dangerous() {
    let held = [
        ("zone.read", None),
        ("zone.read", Some(1)),
        ("device.read", Some(2)),
        ("zone.manage", None),
        ("zone.manage", Some(1)),
        ("user.manage", None),
        ("audit.read", None),
        ("override.create", Some(3)),
    ]
    .map(|(code, zone)| (code.to_owned(), zone));
    let set = held.clone().into();
    let mine: Json = PRESETS
        .iter()
        .map(|p| (p.name.to_owned(), json!([p.codes, p.grants(&set)])))
        .collect::<serde_json::Map<_, _>>()
        .into();
    for forbidden in [
        "control.arm",
        "user.manage",
        "group.manage",
        "token.manage",
        "token.self",
        "device.manage",
    ] {
        assert!(PRESETS.iter().all(|p| !p.codes.contains(&forbidden)));
    }
    assert!(preset("everything").is_none());
    let Some(mut python) = python() else { return };
    assert_eq!(mine, python.call("presets", json!(held)));
}
