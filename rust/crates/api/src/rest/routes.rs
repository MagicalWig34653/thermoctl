//! The route table, in the order of `api/routes.py`: it decides which route answers and which
//! method a 405 names.

use std::hash::{BuildHasher, Hasher};

use axum::http::Method;
use thermoctl_db::Tx;

use super::{Api, Call, Refusal, Reply, schedule, zones};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Route {
    Healthz,
    Zones,
    Zone,
    CreateZone,
    SaveZone,
    DeleteZone,
    Modes,
    CreateMode,
    Setpoints,
    SaveSetpoints,
    Schedule,
    CreatePoint,
    DeletePoint,
    Boost,
    State,
    Me,
    Override,
    CancelOverride,
    Vacation,
    CreateVacation,
    CancelVacation,
}

impl Route {
    pub fn takes_body(self) -> bool {
        matches!(
            self,
            Route::CreateZone
                | Route::SaveZone
                | Route::CreateMode
                | Route::SaveSetpoints
                | Route::CreatePoint
                | Route::Override
                | Route::CreateVacation
        )
    }
}

const TABLE: &[(Method, &str, Route)] = &[
    (Method::GET, "/api/v1/zones", Route::Zones),
    (Method::GET, "/api/v1/zones/{}", Route::Zone),
    (Method::POST, "/api/v1/zones", Route::CreateZone),
    (Method::PUT, "/api/v1/zones/{}", Route::SaveZone),
    (Method::DELETE, "/api/v1/zones/{}", Route::DeleteZone),
    (Method::GET, "/api/v1/modes", Route::Modes),
    (Method::POST, "/api/v1/modes", Route::CreateMode),
    (Method::GET, "/api/v1/zones/{}/setpoints", Route::Setpoints),
    (
        Method::PUT,
        "/api/v1/zones/{}/setpoints",
        Route::SaveSetpoints,
    ),
    (Method::GET, "/api/v1/zones/{}/schedule", Route::Schedule),
    (
        Method::POST,
        "/api/v1/zones/{}/schedule",
        Route::CreatePoint,
    ),
    (
        Method::DELETE,
        "/api/v1/zones/{}/schedule/{}",
        Route::DeletePoint,
    ),
    (Method::POST, "/api/v1/zones/{}/boost", Route::Boost),
    (Method::GET, "/api/v1/zones/{}/state", Route::State),
    (Method::GET, "/api/v1/me", Route::Me),
    (Method::POST, "/api/v1/zones/{}/override", Route::Override),
    (
        Method::DELETE,
        "/api/v1/zones/{}/override",
        Route::CancelOverride,
    ),
    (Method::GET, "/api/v1/vacation", Route::Vacation),
    (Method::POST, "/api/v1/vacation", Route::CreateVacation),
    (Method::DELETE, "/api/v1/vacation", Route::CancelVacation),
    (Method::GET, "/healthz", Route::Healthz),
];

pub enum Found {
    Route(Route, Vec<String>),
    WrongMethod(Method),
    Redirect(String),
    Nothing,
}

/// The path parameters if the path fits the pattern.
fn fits(pattern: &str, path: &str) -> Option<Vec<String>> {
    let mut params = Vec::new();
    let mut parts = path.split('/');
    for wanted in pattern.split('/') {
        let part = parts.next()?;
        if wanted == "{}" && !part.is_empty() {
            params.push(part.to_owned());
        } else if wanted != part {
            return None;
        }
    }
    parts.next().is_none().then_some(params)
}

pub fn find(method: &Method, path: &str) -> Found {
    let mut partial = None;
    for (wanted, pattern, route) in TABLE {
        if let Some(params) = fits(pattern, path) {
            if wanted == method {
                return Found::Route(*route, params);
            }
            partial.get_or_insert_with(|| wanted.clone());
        }
    }
    if let Some(allowed) = partial {
        return Found::WrongMethod(allowed);
    }
    if path != "/" {
        let other = match path.strip_suffix('/') {
            Some(shorter) => shorter.to_owned(),
            None => format!("{path}/"),
        };
        if TABLE
            .iter()
            .any(|(_, pattern, _)| fits(pattern, &other).is_some())
        {
            return Found::Redirect(other);
        }
    }
    Found::Nothing
}

fn hex(byte: u8) -> Option<u8> {
    char::from(byte).to_digit(16).map(|digit| digit as u8)
}

/// Percent decoding.
pub fn decode(text: &str) -> String {
    let bytes = text.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut at = 0;
    while let Some(&byte) = bytes.get(at) {
        let escaped = (byte == b'%')
            .then(|| Some(hex(*bytes.get(at + 1)?)? * 16 + hex(*bytes.get(at + 2)?)?))
            .flatten();
        match escaped {
            Some(value) => {
                out.push(value);
                at += 3;
            }
            None => {
                out.push(byte);
                at += 1;
            }
        }
    }
    String::from_utf8_lossy(&out).into_owned()
}

/// Thirty-two hex digits, only to tell requests apart in logs.
pub fn new_request_id() -> String {
    let random = || std::hash::RandomState::new().build_hasher().finish();
    format!("{:016x}{:016x}", random(), random())
}

pub(super) async fn run(
    _api: &Api,
    tx: &mut Tx<'_>,
    route: Route,
    call: &Call,
) -> Result<Reply, Refusal> {
    match route {
        Route::Healthz => Ok(Reply::no_content()),
        Route::Zones => zones::list(tx, call).await,
        Route::Zone => zones::one(tx, call).await,
        Route::CreateZone => zones::create(tx, call).await,
        Route::SaveZone => zones::save(tx, call).await,
        Route::DeleteZone => zones::delete(tx, call).await,
        Route::Modes => zones::modes(tx, call).await,
        Route::CreateMode => zones::create_mode(tx, call).await,
        Route::Setpoints => zones::setpoints(tx, call).await,
        Route::SaveSetpoints => zones::save_setpoints(tx, call).await,
        Route::State => zones::state(tx, call).await,
        Route::Me => zones::me(call),
        Route::Schedule => schedule::list(tx, call).await,
        Route::CreatePoint => schedule::create(tx, call).await,
        Route::DeletePoint => schedule::delete(tx, call).await,
        Route::Boost => schedule::boost(tx, call).await,
        Route::Override => schedule::override_zone(tx, call).await,
        Route::CancelOverride => schedule::cancel_override(tx, call).await,
        Route::Vacation => schedule::vacation(tx, call).await,
        Route::CreateVacation => schedule::create_vacation(tx, call).await,
        Route::CancelVacation => schedule::cancel_vacation(tx, call).await,
    }
}
