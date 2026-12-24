//! Proof that a state-changing request comes from thermoctl's own page: a value bound to the
//! session, which a foreign origin can make the browser send but not read.

use crate::error::Result;
use crate::secret::{CsrfToken, SecretKey, hmac_sha256, same};

pub const CSRF_HEADER: &str = "X-CSRF-Token";
pub const CSRF_FIELD_NAME: &str = "csrf_token";
pub const INVALID: &str = "Ungültiges CSRF-Token";

pub fn csrf_token(cookie: &str, key: &SecretKey) -> Result<CsrfToken> {
    Ok(CsrfToken::new(hmac_sha256(key.expose(), cookie)?))
}

fn check(submitted: Option<&str>, cookie: &str, key: &SecretKey) -> bool {
    submitted.is_some_and(|submitted| {
        csrf_token(cookie, key).is_ok_and(|expected| same(submitted, expected.expose()))
    })
}

/// The parts of a request the check needs. `cookie` is the session cookie, or the kiosk cookie
/// on kiosk routes.
#[derive(Debug, Clone, Copy)]
pub struct Submission<'a> {
    pub method: &'a str,
    pub path: &'a str,
    pub cookie: Option<&'a str>,
    /// `X-CSRF-Token`. If there is one, the form field does not count.
    pub header: Option<&'a str>,
    /// `csrf_token` of a form body.
    pub field: Option<&'a str>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Verdict {
    Pass,
    /// Answer 403 with [`INVALID`]. `clear_cookies`: the request wanted to sign in or out, and
    /// an outdated page must not be what prevents that, so delete session and CSRF cookie.
    Refuse {
        clear_cookies: bool,
    },
}

const RECOVERY_PATHS: [&str; 2] = ["/ui-api/login", "/ui-api/logout"];

/// Without a cookie there is nothing a foreign origin could abuse. Unknown methods are checked.
pub fn verify(submission: Submission<'_>, key: &SecretKey) -> Verdict {
    if matches!(submission.method, "GET" | "HEAD" | "OPTIONS" | "TRACE") {
        return Verdict::Pass;
    }
    let Some(cookie) = submission.cookie else {
        return Verdict::Pass;
    };
    if check(submission.header.or(submission.field), cookie, key) {
        return Verdict::Pass;
    }
    Verdict::Refuse {
        clear_cookies: RECOVERY_PATHS.contains(&submission.path),
    }
}
