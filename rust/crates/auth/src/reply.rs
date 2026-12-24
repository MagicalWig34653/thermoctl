//! Complete answers, where the protocol fixes every part of them.

use std::fmt;

use serde_json::Value as Json;

use crate::urls::location;

/// Status, headers and body to send as they are. May carry a token or a code.
#[derive(Clone, PartialEq, Eq)]
pub struct Reply {
    pub status: u16,
    pub headers: Vec<(&'static str, String)>,
    pub body: String,
}

impl fmt::Debug for Reply {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "Reply({}, <redacted>)", self.status)
    }
}

impl Reply {
    pub(crate) fn empty(status: u16) -> Self {
        Self {
            status,
            headers: Vec::new(),
            body: String::new(),
        }
    }

    pub(crate) fn json(status: u16, body: &Json) -> Self {
        Self {
            body: body.to_string(),
            ..Self::empty(status)
        }
        .with("Content-Type", "application/json")
    }

    pub(crate) fn html(status: u16, body: impl Into<String>) -> Self {
        Self {
            body: body.into(),
            ..Self::empty(status)
        }
        .with("Content-Type", "text/html; charset=utf-8")
    }

    pub(crate) fn see_other(url: &str) -> Self {
        Self::empty(303).with("Location", location(url))
    }

    pub(crate) fn with(mut self, name: &'static str, value: impl Into<String>) -> Self {
        self.headers.push((name, value.into()));
        self
    }

    pub(crate) fn uncached(self) -> Self {
        self.with("Cache-Control", "no-store")
            .with("Pragma", "no-cache")
    }

    pub fn header(&self, name: &str) -> Option<&str> {
        let mut headers = self.headers.iter();
        headers
            .find(|(header, _)| header.eq_ignore_ascii_case(name))
            .map(|(_, value)| value.as_str())
    }
}

/// Python's `html.escape`.
pub(crate) fn escape(text: &str) -> String {
    text.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\'', "&#x27;")
}
