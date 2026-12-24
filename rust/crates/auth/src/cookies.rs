//! Cookies as Starlette reads and writes them.

use std::collections::HashMap;

use crate::csrf::csrf_token;
use crate::error::Result;
use crate::secret::{SecretKey, SessionSecret, Token};
use crate::text::strip;

pub const SESSION: &str = "thermoctl_session";
/// Readable by the page, which sends it back as a header.
pub const CSRF: &str = "thermoctl_csrf";
pub const KIOSK: &str = "thermoctl_kiosk";
pub const KIOSK_CSRF: &str = "thermoctl_kiosk_csrf";

/// All `Cookie` headers of a request, each decoded as Latin-1. The last of equal names counts.
pub fn parse<'a>(headers: impl IntoIterator<Item = &'a str>) -> HashMap<String, String> {
    let mut cookies = HashMap::new();
    for chunk in headers.into_iter().flat_map(|header| header.split(';')) {
        let (name, value) = chunk.split_once('=').unwrap_or(("", chunk));
        let (name, value) = (strip(name), strip(value));
        if !name.is_empty() || !value.is_empty() {
            cookies.insert(name.to_owned(), unquote(value));
        }
    }
    cookies
}

fn unquote(value: &str) -> String {
    let inner = value
        .strip_prefix('"')
        .and_then(|rest| rest.strip_suffix('"'));
    let Some(mut rest) = inner else {
        return value.to_owned();
    };
    let mut text = String::new();
    while let Some(at) = rest.find('\\') {
        text.push_str(&rest[..at]);
        let escaped = &rest[at + 1..];
        let octal = escaped.get(..3).filter(|digits| {
            digits.bytes().all(|b| matches!(b, b'0'..=b'7')) && digits.as_bytes()[0] <= b'3'
        });
        if let Some(code) = octal.and_then(|digits| u8::from_str_radix(digits, 8).ok()) {
            text.push(char::from(code));
            rest = &escaped[3..];
        } else if let Some(next) = escaped.chars().next().filter(|c| *c != '\n') {
            text.push(next);
            rest = &escaped[next.len_utf8()..];
        } else {
            text.push('\\');
            rest = escaped;
        }
    }
    text.push_str(rest);
    text
}

const LEGAL: &str = "!#$%&'*+-.^_`|~:";
const LEGAL_IF_QUOTED: &str = " ()/<=>?@[]{}";

fn quote(value: &str) -> String {
    let legal = |c: char| c.is_ascii_alphanumeric() || LEGAL.contains(c);
    if !value.is_empty() && value.chars().all(legal) {
        return value.to_owned();
    }
    let mut quoted = String::from('"');
    for c in value.chars() {
        match c {
            '"' => quoted.push_str("\\\""),
            '\\' => quoted.push_str("\\\\"),
            c if legal(c) || LEGAL_IF_QUOTED.contains(c) => quoted.push(c),
            c => quoted.push_str(&format!("\\{:03o}", u32::from(c))),
        }
    }
    quoted.push('"');
    quoted
}

/// Where cookies are valid and whether only over HTTPS.
#[derive(Debug, Clone, Copy)]
pub struct Scope<'a> {
    /// The prefix the request came in under ([`crate::urls::cookie_path`]).
    pub path: &'a str,
    /// `THERMOCTL_SECURE_COOKIES`.
    pub secure: bool,
}

/// A `Set-Cookie` value. The page cannot read the cookie if `http_only`.
fn set(name: &str, value: &str, max_age: i64, http_only: bool, scope: Scope<'_>) -> String {
    let mut header = format!("{name}={}", quote(value));
    if http_only {
        header.push_str("; HttpOnly");
    }
    header.push_str(&format!(
        "; Max-Age={max_age}; Path={}; SameSite=lax",
        scope.path
    ));
    if scope.secure {
        header.push_str("; Secure");
    }
    header
}

fn delete(name: &str, path: &str) -> String {
    let now = jiff::Timestamp::now()
        .to_zoned(jiff::tz::TimeZone::UTC)
        .strftime("%a, %d %b %Y %H:%M:%S GMT");
    format!("{name}=\"\"; expires={now}; Max-Age=0; Path={path}; SameSite=lax")
}

/// The two `Set-Cookie` headers of a sign-in.
pub fn session_cookies(
    secret: &SessionSecret,
    lifetime_s: i64,
    key: &SecretKey,
    scope: Scope<'_>,
) -> Result<[String; 2]> {
    let csrf = csrf_token(secret.expose(), key)?;
    Ok([
        set(SESSION, secret.expose(), lifetime_s, true, scope),
        set(CSRF, csrf.expose(), lifetime_s, false, scope),
    ])
}

/// The two `Set-Cookie` headers that end a session in the browser.
pub fn cleared_session_cookies(path: &str) -> [String; 2] {
    [delete(SESSION, path), delete(CSRF, path)]
}

pub fn kiosk_cookies(
    token: &Token,
    max_age: i64,
    key: &SecretKey,
    scope: Scope<'_>,
) -> Result<[String; 2]> {
    let csrf = csrf_token(token.expose(), key)?;
    Ok([
        set(KIOSK, token.expose(), max_age, true, scope),
        set(KIOSK_CSRF, csrf.expose(), max_age, false, scope),
    ])
}
