//! Forwarded headers, compared with uvicorn's middleware on generated requests.

use serde_json::{Value as Json, json};
use thermoctl_auth::proxy::{DEFAULT_TRUSTED, TrustedProxies};

use crate::common::{Python, Random, note, python_interpreter};

const HOSTS: &[&str] = &[
    "127.0.0.1",
    "::1",
    "10.0.0.1",
    "10.0.0.200",
    "10.0.1.1",
    "192.0.2.7",
    "192.0.2.007",
    "0:0:0:0:0:0:0:1",
    "::ffff:127.0.0.1",
    "2001:db8::5",
    "2001:DB8::5",
    "2001:db9::1",
    "fe80::1",
    "fe80::1%eth0",
    "fe80::1%",
    "fe80::1%a%b",
    "10.0.0.1%eth0",
    "localhost",
    "/run/proxy.sock",
    "unknown",
    "",
    " ",
    "1.2.3",
    "010.0.0.1",
    "[::1]",
    "a:b",
];

const SETTINGS: &[&str] = &[
    DEFAULT_TRUSTED,
    "127.0.0.1",
    "*",
    " * ",
    "*, 10.0.0.1",
    "",
    ",",
    "10.0.0.0/24",
    "10.0.0.0/255.255.255.0",
    "10.0.0.0/0.0.0.255",
    "10.0.0.1/24",
    "10.0.0.0/33",
    "0.0.0.0/0",
    "::/0",
    "2001:db8::/32",
    "2001:db8::1/32",
    "2001:db8::/ffff::",
    "fe80::/10",
    "fe80::1%eth0",
    "10.0.0.0/024",
    "10.0.0.0/+24",
    "10.0.0.0/",
    "10.0.0.0/24/1",
    "localhost, /run/proxy.sock",
    " 10.0.0.1 ,\t192.0.2.7\u{a0}",
    "unknown",
    "2001:DB8::5",
    "10.0.0.0/255.0.255.0",
    "[::1]",
];

/// Ports and the ways an entry can be written, `{}` for the host.
const SHAPES: &[&str] = &[
    "{}",
    " {} ",
    "{}:80",
    "{}: 80",
    "{}:+80",
    "{}:-1",
    "{}:8_0",
    "{}:8__0",
    "{}:_80",
    "{}:",
    "{}:x",
    "{}:\u{b2}",
    "[{}]",
    "[{}]:443",
    "[{}]:x",
    "[{}]x",
    "[{}",
    "{}]",
    ":{}",
    "{}\u{1c}",
];

const PROTOS: &[&str] = &[
    "http",
    "https",
    "ws",
    "wss",
    " https ",
    "HTTPS",
    "https, http",
    "ftp",
    "",
    "\u{a0}http",
];

fn pick(random: &mut Random, list: &[&'static str]) -> &'static str {
    list[random.below(list.len())]
}

fn entry(random: &mut Random) -> String {
    let shape = if random.below(2) == 0 {
        "{}"
    } else {
        pick(random, SHAPES)
    };
    shape.replace("{}", pick(random, HOSTS))
}

#[test]
fn forwarded_headers_are_read_as_uvicorn_reads_them() {
    let Some(interpreter) = python_interpreter() else {
        return;
    };
    let mut python = Python::start(&interpreter);
    let mut random = Random::new(17);
    let mut cases = Vec::new();
    for _ in 0..30_000 {
        let setting = pick(&mut random, SETTINGS);
        let peer = match random.below(12) {
            0 => None,
            1..=6 => Some(pick(
                &mut random,
                &["127.0.0.1", "::1", "10.0.0.1", "localhost"],
            )),
            _ => Some(pick(&mut random, HOSTS)),
        };
        let mut headers: Vec<(&str, String)> = Vec::new();
        for _ in 0..random.below(4) {
            match random.below(5) {
                0 => headers.push(("x-forwarded-proto", pick(&mut random, PROTOS).to_owned())),
                1 => headers.push(("x-real-ip", entry(&mut random))),
                _ => {
                    let chain: Vec<String> =
                        (0..=random.below(3)).map(|_| entry(&mut random)).collect();
                    headers.push(("x-forwarded-for", chain.join(",")));
                }
            }
        }
        cases.push((setting, peer, headers));
    }
    let answers = python.call("proxy", json!(cases));
    let answers = answers.as_array().expect("answers");
    assert_eq!(answers.len(), cases.len());
    let (mut changed, mut differing) = (0, Vec::new());
    for ((setting, peer, headers), theirs) in cases.iter().zip(answers) {
        let listed = headers.iter().map(|(n, v)| (*n, v.as_str()));
        let mine = TrustedProxies::parse(setting).apply(*peer, listed);
        changed += usize::from(mine.client.as_deref() != *peer);
        let mine: Json = json!([mine.client, mine.scheme]);
        if mine != *theirs {
            differing.push((setting, peer, headers, mine, theirs));
        }
    }
    note(&format!(
        "{} forwarded requests compared, {changed} from another client",
        cases.len()
    ));
    let first: Vec<_> = differing.iter().take(5).collect();
    assert_eq!(differing.len(), 0, "{first:#?}");
}

#[test]
fn only_a_trusted_peer_is_believed() {
    let proxies = TrustedProxies::default();
    let headers = [
        ("x-forwarded-for", "192.0.2.7"),
        ("x-forwarded-proto", "https"),
    ];
    let believed = proxies.apply(Some("127.0.0.1"), headers);
    assert_eq!(believed.client.as_deref(), Some("192.0.2.7"));
    assert_eq!(believed.scheme, Some("https"));
    for peer in [Some("10.0.0.1"), Some(""), None] {
        let ignored = proxies.apply(peer, headers);
        assert_eq!(ignored.client.as_deref(), peer);
        assert_eq!(ignored.scheme, None);
    }
    // What the client wrote itself stays behind what the proxy appended.
    let forged = [("x-forwarded-for", "127.0.0.1, 198.51.100.1, 192.0.2.7")];
    let seen = proxies.apply(Some("::1"), forged);
    assert_eq!(seen.client.as_deref(), Some("192.0.2.7"));
}
