//! One HTTP request on a blocking thread, with the system's certificate authorities.
//! Redirects are never followed: a token must not travel to an address the answer names.

use std::time::Duration;

use ureq::tls::{RootCerts, TlsConfig};

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum HttpError {
    /// Anything outside 200..300.
    Status(u16),
    Timeout,
    Certificate,
    Unreachable,
}

impl std::fmt::Display for HttpError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            HttpError::Status(code) => write!(f, "HTTP status {code}"),
            HttpError::Timeout => f.write_str("timed out"),
            HttpError::Certificate => f.write_str("certificate not accepted"),
            HttpError::Unreachable => f.write_str("not reachable"),
        }
    }
}

impl std::error::Error for HttpError {}

/// The largest answer that is read.
const BODY_LIMIT: u64 = 4 * 1024 * 1024;

#[derive(Debug)]
pub struct Response {
    pub status: u16,
    pub body: Vec<u8>,
}

/// `GET` without `body`, else `POST`.
pub async fn request(
    url: String,
    headers: Vec<(&'static str, String)>,
    body: Option<Vec<u8>>,
    timeout: Duration,
) -> Result<Response, HttpError> {
    tokio::task::spawn_blocking(move || blocking(&url, headers, body, timeout))
        .await
        .unwrap_or(Err(HttpError::Unreachable))
}

fn blocking(
    url: &str,
    headers: Vec<(&'static str, String)>,
    body: Option<Vec<u8>>,
    timeout: Duration,
) -> Result<Response, HttpError> {
    let agent: ureq::Agent = ureq::Agent::config_builder()
        .timeout_global(Some(timeout))
        .max_redirects(0)
        .max_redirects_will_error(false)
        .http_status_as_error(false)
        .tls_config(
            TlsConfig::builder()
                .root_certs(RootCerts::PlatformVerifier)
                .build(),
        )
        .build()
        .into();
    let answer = match body {
        None => {
            let mut call = agent.get(url);
            for (name, value) in headers {
                call = call.header(name, value);
            }
            call.call()
        }
        Some(body) => {
            let mut call = agent.post(url);
            for (name, value) in headers {
                call = call.header(name, value);
            }
            call.send(&body[..])
        }
    };
    let mut answer = answer.map_err(classify)?;
    let status = answer.status().as_u16();
    if !(200..300).contains(&status) {
        return Err(HttpError::Status(status));
    }
    let body = answer
        .body_mut()
        .with_config()
        .limit(BODY_LIMIT)
        .read_to_vec()
        .map_err(classify)?;
    Ok(Response { status, body })
}

/// The error of the library may echo the request; only its kind is kept.
fn classify(error: ureq::Error) -> HttpError {
    match error {
        ureq::Error::Timeout(_) => HttpError::Timeout,
        ureq::Error::Tls(_) | ureq::Error::Rustls(_) => HttpError::Certificate,
        ureq::Error::Io(e) if e.to_string().contains("certificate") => HttpError::Certificate,
        ureq::Error::Io(e) if e.kind() == std::io::ErrorKind::TimedOut => HttpError::Timeout,
        _ => HttpError::Unreachable,
    }
}
