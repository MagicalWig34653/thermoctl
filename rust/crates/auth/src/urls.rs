//! Python's `urllib.parse` as far as decisions depend on how it takes an address apart, and
//! `web/urls.py`.

use std::net::Ipv6Addr;

use icu_normalizer::ComposingNormalizer;
use percent_encoding::{AsciiSet, NON_ALPHANUMERIC, percent_decode_str, utf8_percent_encode};

/// Not a URL for `urlsplit`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct InvalidUrl;

/// `urlsplit(url)`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SplitUrl {
    pub scheme: String,
    pub netloc: String,
    pub path: String,
    pub query: String,
    pub fragment: String,
}

fn split_at(text: &str, delimiter: char) -> (&str, Option<&str>) {
    match text.split_once(delimiter) {
        Some((before, after)) => (before, Some(after)),
        None => (text, None),
    }
}

impl SplitUrl {
    pub fn parse(url: &str) -> Result<Self, InvalidUrl> {
        let url: String = url
            .trim_start_matches(|c| c <= ' ')
            .chars()
            .filter(|c| !matches!(c, '\t' | '\r' | '\n'))
            .collect();
        let (scheme, rest) = match url.split_once(':') {
            Some((scheme, rest))
                if scheme.starts_with(|c: char| c.is_ascii_alphabetic())
                    && scheme
                        .chars()
                        .all(|c| c.is_ascii_alphanumeric() || "+-.".contains(c)) =>
            {
                (scheme.to_ascii_lowercase(), rest)
            }
            _ => (String::new(), url.as_str()),
        };
        let (netloc, rest) = match rest.strip_prefix("//") {
            Some(rest) => rest.split_at(rest.find(['/', '?', '#']).unwrap_or(rest.len())),
            None => ("", rest),
        };
        check_brackets(netloc)?;
        let (rest, fragment) = split_at(rest, '#');
        let (path, query) = split_at(rest, '?');
        check_normalized(netloc)?;
        Ok(Self {
            scheme,
            netloc: netloc.to_owned(),
            path: path.to_owned(),
            query: query.unwrap_or_default().to_owned(),
            fragment: fragment.unwrap_or_default().to_owned(),
        })
    }

    pub fn has_credentials(&self) -> bool {
        self.netloc.contains('@')
    }

    pub fn hostname(&self) -> Option<String> {
        let address = host_and_port(&self.netloc);
        let host = match address.split_once('[') {
            Some((_, bracketed)) => split_at(bracketed, ']').0,
            None => split_at(address, ':').0,
        };
        if host.is_empty() {
            return None;
        }
        Some(match host.split_once('%') {
            Some((name, zone)) => format!("{}%{zone}", name.to_lowercase()),
            None => host.to_lowercase(),
        })
    }

    /// `urlunsplit` with this query and the fragment kept.
    pub fn with_query(&self, query: &str) -> String {
        // The schemes of `urllib.parse.uses_netloc` keep an empty host: `file:///x`.
        const USES_NETLOC: [&str; 26] = [
            "ftp",
            "http",
            "gopher",
            "nntp",
            "telnet",
            "imap",
            "wais",
            "file",
            "mms",
            "https",
            "shttp",
            "snews",
            "prospero",
            "rtsp",
            "rtsps",
            "rtspu",
            "rsync",
            "svn",
            "svn+ssh",
            "sftp",
            "nfs",
            "git",
            "git+ssh",
            "ws",
            "wss",
            "itms-services",
        ];
        let path = &self.path;
        let empty_host = USES_NETLOC.contains(&self.scheme.as_str())
            && (path.is_empty() || path.starts_with('/'));
        let mut url = if !self.netloc.is_empty() || empty_host {
            let slash = if path.is_empty() || path.starts_with('/') {
                ""
            } else {
                "/"
            };
            format!("//{}{slash}{path}", self.netloc)
        } else if path.starts_with("//") {
            format!("//{path}")
        } else {
            path.clone()
        };
        if !self.scheme.is_empty() {
            url = format!("{}:{url}", self.scheme);
        }
        if !query.is_empty() {
            url = format!("{url}?{query}");
        }
        if !self.fragment.is_empty() {
            url = format!("{url}#{}", self.fragment);
        }
        url
    }
}

fn host_and_port(netloc: &str) -> &str {
    netloc
        .rsplit_once('@')
        .map_or(netloc, |(_, address)| address)
}

fn check_brackets(netloc: &str) -> Result<(), InvalidUrl> {
    match (netloc.contains('['), netloc.contains(']')) {
        (false, false) => return Ok(()),
        (true, true) => {}
        _ => return Err(InvalidUrl),
    }
    let address = host_and_port(netloc);
    let host = match address.split_once('[') {
        Some((before, bracketed)) => {
            let (host, port) = split_at(bracketed, ']');
            let port = port.unwrap_or_default();
            if !before.is_empty() || !(port.is_empty() || port.starts_with(':')) {
                return Err(InvalidUrl);
            }
            host
        }
        None => split_at(address, ':').0,
    };
    let valid = match host.strip_prefix(['v', 'V']) {
        Some(future) => future.split_once('.').is_some_and(|(version, address)| {
            !version.is_empty()
                && version.bytes().all(|b| b.is_ascii_hexdigit())
                && !address.is_empty()
                && !address.contains('\n')
        }),
        None => match host.split_once('%') {
            Some((address, zone)) => {
                address.parse::<Ipv6Addr>().is_ok() && !zone.is_empty() && !zone.contains('%')
            }
            None => host.parse::<Ipv6Addr>().is_ok(),
        },
    };
    if valid { Ok(()) } else { Err(InvalidUrl) }
}

/// Characters that turn into a delimiter under NFKC, such as U+2100 into `a/c`.
fn check_normalized(netloc: &str) -> Result<(), InvalidUrl> {
    if netloc.is_ascii() {
        return Ok(());
    }
    let bare = netloc.replace(['@', ':', '#', '?'], "");
    let normalized = ComposingNormalizer::new_nfkc()
        .normalize(&bare)
        .into_owned();
    if normalized != bare && normalized.contains(['/', '?', '#', '@', ':']) {
        return Err(InvalidUrl);
    }
    Ok(())
}

/// `unquote`: percent escapes as UTF-8, broken ones replaced.
pub(crate) fn unquote(text: &str) -> String {
    percent_decode_str(text).decode_utf8_lossy().into_owned()
}

/// `parse_qsl(query, keep_blank_values=True)`; `strict` refuses a field without `=`.
pub(crate) fn parse_query(query: &str, strict: bool) -> Option<Vec<(String, String)>> {
    let plus = |text: &str| unquote(&text.replace('+', " "));
    let mut fields = Vec::new();
    if query.is_empty() {
        return Some(fields);
    }
    for field in query.split('&') {
        let (name, value) = split_at(field, '=');
        if strict && value.is_none() {
            return None;
        }
        if !field.is_empty() {
            fields.push((plus(name), plus(value.unwrap_or_default())));
        }
    }
    Some(fields)
}

const FORM: &AsciiSet = &NON_ALPHANUMERIC
    .remove(b'_')
    .remove(b'.')
    .remove(b'-')
    .remove(b'~')
    .remove(b' ');

/// `urlencode`.
pub(crate) fn form_encode<'a>(fields: impl IntoIterator<Item = (&'a str, &'a str)>) -> String {
    let encode = |text: &str| {
        utf8_percent_encode(text, FORM)
            .to_string()
            .replace(' ', "+")
    };
    fields
        .into_iter()
        .map(|(name, value)| format!("{}={}", encode(name), encode(value)))
        .collect::<Vec<_>>()
        .join("&")
}

/// Kept in a `Location` header: `:/%#?=@[]!$&'()*+,;` and what never needs an escape.
const LOCATION: &AsciiSet = &percent_encoding::CONTROLS
    .add(b' ')
    .add(b'"')
    .add(b'<')
    .add(b'>')
    .add(b'\\')
    .add(b'^')
    .add(b'`')
    .add(b'{')
    .add(b'|')
    .add(b'}');

/// The value of a `Location` header, percent-encoded as Starlette does it.
pub(crate) fn location(url: &str) -> String {
    utf8_percent_encode(url, LOCATION).to_string()
}

/// `address` with these fields added to its query.
pub(crate) fn with_fields(address: &str, fields: &[(&str, Option<&str>)]) -> String {
    let Ok(url) = SplitUrl::parse(address) else {
        return address.to_owned();
    };
    let kept = parse_query(&url.query, false).unwrap_or_default();
    let kept = kept
        .iter()
        .map(|(name, value)| (name.as_str(), value.as_str()));
    let added = fields
        .iter()
        .filter_map(|(name, value)| value.map(|value| (*name, value)));
    url.with_query(&form_encode(kept.chain(added)))
}

/// The prefix of a request that came through Home Assistant's Ingress: `X-Ingress-Path` counts
/// only if it repeats the configured `THERMOCTL_ROOT_PATH` exactly. Otherwise no prefix.
pub fn request_prefix<'a>(root_path: &'a str, ingress_header: Option<&str>) -> &'a str {
    if !root_path.is_empty() && ingress_header == Some(root_path) {
        root_path
    } else {
        ""
    }
}

pub fn cookie_path(prefix: &str) -> &str {
    if prefix.is_empty() { "/" } else { prefix }
}

const MAX_RETURN_LENGTH: usize = 2048;
/// Never sensible to return to after signing in.
const NO_RETURN: [&str; 7] = [
    "/login",
    "/logout",
    "/setup",
    "/api/",
    "/mcp",
    "/static/",
    "/oauth/token",
];

/// The address if it is a path inside the application, checked as written and percent-decoded.
pub fn safe_return_to(value: Option<&str>) -> Option<&str> {
    let value = value?;
    let long = value.chars().count() > MAX_RETURN_LENGTH;
    (value.starts_with('/') && !long && inside(value) && inside(&unquote(value))).then_some(value)
}

fn inside(address: &str) -> bool {
    let control = |c: char| c < ' ' || c == '\u{7f}';
    if address.starts_with("//") || address.contains('\\') || address.contains(control) {
        return false;
    }
    let Ok(url) = SplitUrl::parse(address) else {
        return false;
    };
    let path = url.path.as_str();
    url.scheme.is_empty()
        && url.netloc.is_empty()
        && url.fragment.is_empty()
        && !path.split('/').any(|part| part == "." || part == "..")
        && !NO_RETURN
            .iter()
            .any(|start| path == start.trim_end_matches('/') || path.starts_with(start))
}
