//! The route table, in the order of `api/routes.py`: it decides which route answers and which
//! method a 405 names.

use std::hash::{BuildHasher, Hasher};

use axum::http::Method;
use thermoctl_db::Tx;

use super::{
    Api, Call, Refusal, Reply, devices, monitoring, parameters, pi, plant, schedule,
    sensor_failure, zones,
};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Route {
    Healthz,
    OpenApi,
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
    Parameters,
    SaveParameters,
    SaveParameter,
    MovePoint,
    Control,
    Arm,
    SaveDefaults,
    SaveSolarLocation,
    FailureDefaults,
    SaveFailureDefaults,
    ZoneFailure,
    SaveZoneFailure,
    Devices,
    DeviceCommands,
    PiState,
    PiReset,
    PiIntegral,
    EmergencyState,
    Health,
    StartProbe,
    ProbeStatus,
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
                | Route::SaveParameters
                | Route::SaveParameter
                | Route::MovePoint
                | Route::Arm
                | Route::SaveDefaults
                | Route::SaveSolarLocation
                | Route::SaveFailureDefaults
                | Route::SaveZoneFailure
                | Route::PiIntegral
                | Route::StartProbe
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
    (
        Method::GET,
        "/api/v1/zones/{}/parameters",
        Route::Parameters,
    ),
    (
        Method::PUT,
        "/api/v1/zones/{}/parameters",
        Route::SaveParameters,
    ),
    (
        Method::PUT,
        "/api/v1/zones/{}/parameters/{}",
        Route::SaveParameter,
    ),
    (Method::POST, "/api/v1/zones/{}/boost", Route::Boost),
    (Method::GET, "/api/v1/devices", Route::Devices),
    (
        Method::GET,
        "/api/v1/device-commands",
        Route::DeviceCommands,
    ),
    (
        Method::GET,
        "/api/v1/zones/{}/emergency-state",
        Route::EmergencyState,
    ),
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
    (Method::GET, "/api/v1/health", Route::Health),
    (Method::POST, "/api/v1/control-probe", Route::StartProbe),
    (Method::GET, "/api/v1/control-probe", Route::ProbeStatus),
    (Method::GET, "/api/v1/control", Route::Control),
    (Method::PUT, "/api/v1/control/armed", Route::Arm),
    (Method::PUT, "/api/v1/control/defaults", Route::SaveDefaults),
    (
        Method::PUT,
        "/api/v1/control/solar-location",
        Route::SaveSolarLocation,
    ),
    (
        Method::GET,
        "/api/v1/control/sensor-failure-defaults",
        Route::FailureDefaults,
    ),
    (
        Method::PUT,
        "/api/v1/control/sensor-failure-defaults",
        Route::SaveFailureDefaults,
    ),
    (
        Method::GET,
        "/api/v1/zones/{}/sensor-failure",
        Route::ZoneFailure,
    ),
    (
        Method::PUT,
        "/api/v1/zones/{}/sensor-failure",
        Route::SaveZoneFailure,
    ),
    (
        Method::PUT,
        "/api/v1/zones/{}/schedule/{}",
        Route::MovePoint,
    ),
    (Method::GET, "/api/v1/zones/{}/pi-state", Route::PiState),
    (
        Method::POST,
        "/api/v1/zones/{}/pi-state/reset",
        Route::PiReset,
    ),
    (
        Method::PUT,
        "/api/v1/zones/{}/pi-state/integral",
        Route::PiIntegral,
    ),
    (Method::GET, "/openapi.json", Route::OpenApi),
    (Method::HEAD, "/openapi.json", Route::OpenApi),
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

/// `parse_qsl` keeping blank values.
pub fn parse_query(query: &str) -> Vec<(String, String)> {
    query
        .split('&')
        .filter(|part| !part.is_empty())
        .map(|part| {
            let (name, value) = part.split_once('=').unwrap_or((part, ""));
            (
                decode(&name.replace('+', " ")),
                decode(&value.replace('+', " ")),
            )
        })
        .collect()
}

/// Thirty-two hex digits, only to tell requests apart in logs.
pub fn new_request_id() -> String {
    let random = || std::hash::RandomState::new().build_hasher().finish();
    format!("{:016x}{:016x}", random(), random())
}

pub(super) async fn run(
    api: &Api,
    tx: &mut Tx<'_>,
    route: Route,
    call: &Call,
) -> Result<Reply, Refusal> {
    match route {
        Route::Healthz | Route::OpenApi => Ok(Reply::no_content()),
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
        Route::Parameters => parameters::read(tx, call).await,
        Route::SaveParameters => parameters::save(tx, call).await,
        Route::SaveParameter => parameters::save_one(tx, call).await,
        Route::MovePoint => schedule::move_point(tx, call).await,
        Route::Control => plant::read(tx, call).await,
        Route::Arm => plant::arm(tx, call).await,
        Route::SaveDefaults => plant::save_defaults(tx, call).await,
        Route::SaveSolarLocation => plant::save_solar_location(tx, call).await,
        Route::FailureDefaults => sensor_failure::defaults(tx, call).await,
        Route::SaveFailureDefaults => sensor_failure::save_defaults(tx, call).await,
        Route::ZoneFailure => sensor_failure::zone(tx, call).await,
        Route::SaveZoneFailure => sensor_failure::save_zone(tx, call).await,
        Route::Devices => devices::list(tx, call).await,
        Route::DeviceCommands => devices::commands(tx, call).await,
        Route::PiState => pi::read(tx, call).await,
        Route::PiReset => pi::reset(tx, call).await,
        Route::PiIntegral => pi::set(tx, call).await,
        Route::EmergencyState => monitoring::emergency_state(tx, call).await,
        Route::Health => monitoring::health(api, tx, call).await,
        Route::StartProbe => monitoring::start_probe(api, tx, call).await,
        Route::ProbeStatus => monitoring::probe_status(tx, call).await,
    }
}
