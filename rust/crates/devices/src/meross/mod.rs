//! The Meross cloud over HTTP: sign in and list the devices (`integrations/meross.py`).

pub mod session;
pub mod switch;

use std::fmt;
use std::time::Duration;

use base64::Engine as _;
use base64::engine::general_purpose::STANDARD;
use md5::{Digest as _, Md5};
use serde_json::Value;

use crate::http::{self, HttpError};
use crate::pyjson::{Json, python_str};
use crate::secret::Secret;

/// The manufacturer's app secret: a constant of the protocol, public for years, not a
/// credential of this installation.
const APP_SECRET: &str = "23x17ahWarFH6w29";
pub const LOGIN_PATH: &str = "/v1/Auth/signIn";
pub const DEVICE_LIST_PATH: &str = "/v1/Device/devList";
const TIMEOUT: Duration = Duration::from_secs(20);
/// `apiStatus` codes of a login that time alone will not repair. 1301 (login limit) is not one.
const PERMANENT_LOGIN_FAILURES: [i64; 4] = [1004, 1005, 1006, 1008];

/// Prescribed by the protocol, not a safeguard: the transport's security is TLS.
pub fn md5_hex(text: &str) -> String {
    Md5::digest(text.as_bytes())
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

/// `count` characters of `alphabet`. Only ever a nonce, never a secret.
pub(crate) fn random_text(alphabet: &[u8], count: usize) -> String {
    let mut bytes = vec![0; count];
    // Without the system's randomness the nonce is constant; the request is still signed.
    let _ = getrandom::getrandom(&mut bytes);
    bytes
        .into_iter()
        .map(|b| char::from(alphabet[usize::from(b) % alphabet.len()]))
        .collect()
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MerossError {
    pub message: String,
    pub api_status: Option<i64>,
}

impl MerossError {
    pub(crate) fn new(message: impl Into<String>) -> Self {
        Self {
            message: message.into(),
            api_status: None,
        }
    }

    /// Retrying the same credentials would not help.
    pub fn permanent(&self) -> bool {
        self.api_status
            .is_some_and(|status| PERMANENT_LOGIN_FAILURES.contains(&status))
    }
}

impl fmt::Display for MerossError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.message)
    }
}

impl std::error::Error for MerossError {}

/// Why a call to the cloud gave nothing. Python tells these three apart, and so does the
/// session cache.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Failure {
    /// The cloud refused or answered something unexpected.
    Cloud(MerossError),
    /// It never answered usably (`OSError`: DNS, timeout, reset, HTTP status).
    Network(HttpError),
    /// An answer that is no JSON at all.
    Unreadable,
}

impl fmt::Display for Failure {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Failure::Cloud(error) => error.fmt(f),
            Failure::Network(error) => error.fmt(f),
            Failure::Unreadable => f.write_str("the answer is not JSON"),
        }
    }
}

impl std::error::Error for Failure {}

impl From<MerossError> for Failure {
    fn from(error: MerossError) -> Self {
        Failure::Cloud(error)
    }
}

pub type Headers = Vec<(&'static str, String)>;

/// A POST with a JSON body; narrow, so tests can stand in for the network.
pub trait JsonTransport {
    fn post_json(
        &self,
        url: String,
        body: String,
        headers: Headers,
    ) -> impl Future<Output = Result<Value, Failure>> + Send;
}

#[derive(Debug, Clone, Copy, Default)]
pub struct HttpJsonTransport;

impl JsonTransport for HttpJsonTransport {
    async fn post_json(
        &self,
        url: String,
        body: String,
        headers: Headers,
    ) -> Result<Value, Failure> {
        let answer = http::request(url, headers, Some(body.into_bytes()), TIMEOUT)
            .await
            .map_err(Failure::Network)?;
        let parsed: Value =
            serde_json::from_slice(&answer.body).map_err(|_| Failure::Unreadable)?;
        if !parsed.is_object() {
            return Err(MerossError::new("Meross-Antwort ist kein Objekt").into());
        }
        Ok(parsed)
    }
}

/// The signed envelope; `nonce` and `timestamp` make it single use.
pub fn envelope(payload: &Json, nonce: &str, timestamp_ms: i64) -> Json {
    let params = STANDARD.encode(payload.dumps());
    let sign = md5_hex(&format!("{APP_SECRET}{timestamp_ms}{nonce}{params}"));
    Json::object([
        ("params", Json::Str(params)),
        ("sign", Json::Str(sign)),
        ("timestamp", Json::Int(timestamp_ms)),
        ("nonce", Json::text(nonce)),
    ])
}

fn fresh_envelope(payload: &Json) -> String {
    let nonce = random_text(b"ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789", 16);
    envelope(payload, &nonce, jiff::Timestamp::now().as_millisecond()).dumps()
}

fn headers(token: Option<&Secret>) -> Headers {
    let mut headers: Headers = [
        ("Content-Type", "application/json"),
        ("AppVersion", "1.3.0"),
        ("AppType", "MerossIOT"),
        ("AppLanguage", "DE"),
        ("User-Agent", "MerossIOT/1.3.0"),
    ]
    .map(|(name, value)| (name, value.to_owned()))
    .into();
    if let Some(token) = token {
        headers.push(("Authorization", format!("Basic {}", token.expose())));
    }
    headers
}

/// Python's truth of a JSON value.
fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64() != Some(0.0),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}

fn data<'a>(answer: &'a Value, what: &str) -> Result<Option<&'a Value>, MerossError> {
    let status = answer.get("apiStatus");
    // `status != 0` in Python: `0`, `0.0` and `False` are all equal to zero.
    let accepted = match status {
        Some(Value::Number(n)) => n.as_f64() == Some(0.0),
        Some(Value::Bool(b)) => !b,
        _ => false,
    };
    if accepted {
        return Ok(answer.get("data"));
    }
    let info = answer
        .get("info")
        .filter(|v| truthy(v))
        .map_or_else(|| "ohne Begründung".to_owned(), python_str);
    let shown = status.map_or_else(|| "None".to_owned(), python_str);
    Err(MerossError {
        message: format!("{what} abgelehnt: apiStatus={shown}, {info}"),
        api_status: status.and_then(Value::as_i64),
    })
}

/// What a sign-in returns. `key` and `user_id` are the credentials of the MQTT path.
#[derive(Debug, Clone, PartialEq)]
pub struct CloudSession {
    pub token: Secret,
    pub key: Secret,
    pub user_id: String,
    pub mqtt_domain: String,
}

pub async fn sign_in(
    transport: &impl JsonTransport,
    api_base: &str,
    email: &str,
    password: &Secret,
) -> Result<CloudSession, Failure> {
    let payload = Json::object([
        ("email", Json::text(email)),
        ("password", Json::Str(md5_hex(password.expose()))),
        ("accountCountryCode", Json::text("DE")),
        ("encryption", Json::Int(1)),
        ("agree", Json::Int(0)),
        (
            "mobileInfo",
            Json::object([
                ("deviceModel", Json::text("")),
                ("mobileOsVersion", Json::text("")),
                ("mobileOs", Json::text("android")),
                ("uuid", Json::text("")),
                ("carrier", Json::text("")),
            ]),
        ),
    ]);
    let answer = transport
        .post_json(
            format!("{}{LOGIN_PATH}", api_base.trim_end_matches('/')),
            fresh_envelope(&payload),
            headers(None),
        )
        .await?;
    let Some(Value::Object(fields)) = data(&answer, "Anmeldung")? else {
        return Err(MerossError::new("Anmeldung lieferte keine Daten").into());
    };
    let text = |name: &str| fields.get(name).filter(|v| truthy(v)).map(python_str);
    let (Some(token), Some(key), Some(user_id)) = (text("token"), text("key"), text("userid"))
    else {
        let missing: Vec<&str> = ["token", "key", "userid"]
            .into_iter()
            .filter(|name| text(name).is_none())
            .collect();
        return Err(MerossError::new(format!("Anmeldung ohne {}", missing.join(", "))).into());
    };
    Ok(CloudSession {
        token: Secret::new(token),
        key: Secret::new(key),
        user_id,
        mqtt_domain: text("mqttDomain").unwrap_or_default(),
    })
}

/// A device as the account reports it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CloudDevice {
    pub uuid: String,
    pub name: String,
    pub model: String,
    pub online: bool,
    pub channels: usize,
}

/// Only entries with an identifier and a name: the others could not be found again or told
/// apart.
pub async fn device_list(
    transport: &impl JsonTransport,
    api_base: &str,
    session: &CloudSession,
) -> Result<Vec<CloudDevice>, Failure> {
    let answer = transport
        .post_json(
            format!("{}{DEVICE_LIST_PATH}", api_base.trim_end_matches('/')),
            fresh_envelope(&Json::Object(Vec::new())),
            headers(Some(&session.token)),
        )
        .await?;
    let Some(Value::Array(entries)) = data(&answer, "Geräteliste")? else {
        return Err(MerossError::new("Geräteliste ist keine Liste").into());
    };
    Ok(entries
        .iter()
        .filter_map(|entry| {
            let text = |name: &str| {
                entry
                    .get(name)
                    .and_then(Value::as_str)
                    .filter(|s| !s.is_empty())
                    .map(str::to_owned)
            };
            Some(CloudDevice {
                uuid: text("uuid")?,
                name: text("devName")?,
                model: entry
                    .get("deviceType")
                    .filter(|v| truthy(v))
                    .map(python_str)
                    .unwrap_or_default(),
                online: entry
                    .get("onlineStatus")
                    .is_some_and(|v| v.as_f64() == Some(1.0) || v.as_bool() == Some(true)),
                channels: entry
                    .get("channels")
                    .and_then(Value::as_array)
                    .map_or(1, Vec::len),
            })
        })
        .collect())
}

/// Whether the model is a Meross switching socket (`mss…`). A hub, bulb or valve is listed
/// but never offered as an actuator.
pub fn switches(model: &str) -> bool {
    model.trim().to_lowercase().starts_with("mss")
}
