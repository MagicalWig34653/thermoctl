//! Routing and the order in which a request is refused, as FastAPI does it: unknown route,
//! unreadable body, token, validation, then what the handler and the domain refuse.

mod body;
mod devices;
pub(crate) mod monitoring;
mod openapi;
mod parameters;
mod pi;
mod plant;
mod routes;
mod schedule;
pub(crate) mod sensor_failure;
mod zones;

use std::sync::{Arc, RwLock};
use std::time::Duration;

use axum::Router;
use axum::body::{Body, to_bytes};
use axum::extract::{Request, State};
use axum::http::{HeaderValue, Method, StatusCode, header};
use axum::response::Response;
use thermoctl_auth::bearer;
use thermoctl_db::models::ApiToken;
use thermoctl_db::{Db, Tx};
use thermoctl_devices::pyjson::Json;
use thermoctl_domain::health::Bridge;
use thermoctl_domain::{Error, Principal};

use crate::json::{self, Failure, Value};
use crate::validate::Errors;

/// Larger bodies are refused; the largest real one is a few kilobytes.
const BODY_LIMIT: usize = 1 << 20;
const TIME_LIMIT: Duration = Duration::from_secs(60);

#[derive(Debug)]
pub struct Api {
    pub db: Db,
    pub version: String,
    /// Whether this process may switch, decided when it started.
    pub sending_allowed: bool,
    /// This process's name in the cluster.
    pub instance: String,
    /// What the process knows about the Zigbee bridge.
    pub bridge: RwLock<Bridge>,
    /// Output tests start one at a time.
    pub probe_start: tokio::sync::Mutex<()>,
}

/// The routes of `/api/v1` and `/healthz`, for the process to mount at its root.
pub fn rest_router(api: Arc<Api>) -> Router {
    Router::new().fallback(handle).with_state(api)
}

/// Who calls and with what.
pub(crate) struct Call {
    pub principal: Principal,
    pub token: ApiToken,
    pub path: Vec<String>,
    /// The query parameters in the order given.
    pub query: Vec<(String, String)>,
    pub body: Option<Value>,
}

impl Call {
    /// The last value of a query parameter, as Starlette reads it.
    pub fn query(&self, name: &str) -> Option<&str> {
        self.query
            .iter()
            .rev()
            .find(|(known, _)| known == name)
            .map(|(_, value)| value.as_str())
    }
}

/// An answer that is not the good one.
pub(crate) enum Refusal {
    Invalid(Errors),
    Status(StatusCode, String),
    Domain(Error),
}

impl From<Error> for Refusal {
    fn from(error: Error) -> Self {
        Self::Domain(error)
    }
}

impl From<thermoctl_db::Error> for Refusal {
    fn from(error: thermoctl_db::Error) -> Self {
        Self::Domain(Error::Db(error))
    }
}

pub(crate) struct Reply {
    pub status: StatusCode,
    pub body: Option<Json>,
}

impl Reply {
    pub fn ok(body: Json) -> Self {
        Self {
            status: StatusCode::OK,
            body: Some(body),
        }
    }

    pub fn created(body: Json) -> Self {
        Self {
            status: StatusCode::CREATED,
            body: Some(body),
        }
    }

    pub fn no_content() -> Self {
        Self {
            status: StatusCode::NO_CONTENT,
            body: None,
        }
    }
}

fn response(status: StatusCode, content_type: Option<&str>, body: Vec<u8>) -> Response {
    let mut response = Response::new(Body::from(body));
    *response.status_mut() = status;
    if let Some(content_type) = content_type.and_then(|v| HeaderValue::from_str(v).ok()) {
        response
            .headers_mut()
            .insert(header::CONTENT_TYPE, content_type);
    }
    response
}

fn json_response(status: StatusCode, body: &Json) -> Response {
    response(
        status,
        Some("application/json"),
        body.compact().into_bytes(),
    )
}

fn detail(status: StatusCode, text: &str) -> Response {
    json_response(status, &Json::object([("detail", Json::text(text))]))
}

/// What a fault of the service looks like: nothing about it.
fn internal() -> Response {
    response(
        StatusCode::INTERNAL_SERVER_ERROR,
        Some("text/plain; charset=utf-8"),
        b"Internal Server Error".to_vec(),
    )
}

fn refused(refusal: Refusal) -> Response {
    match refusal {
        Refusal::Invalid(errors) if errors.unwritable => internal(),
        Refusal::Invalid(errors) => response(
            StatusCode::UNPROCESSABLE_ENTITY,
            Some("application/json"),
            errors.body().into_bytes(),
        ),
        Refusal::Status(status, text) => detail(status, &text),
        Refusal::Domain(error) => match error {
            Error::NotFound(text) => detail(StatusCode::NOT_FOUND, &text),
            Error::Forbidden(text) => detail(StatusCode::FORBIDDEN, &text),
            Error::Conflict(text) => detail(StatusCode::CONFLICT, &text),
            Error::Invalid { field, notice } => detail(
                StatusCode::UNPROCESSABLE_ENTITY,
                &format!("{field}: {notice}"),
            ),
            Error::Db(error) => {
                eprintln!("api: database error: {error}");
                internal()
            }
            Error::Internal(what) => {
                eprintln!("api: {what}");
                internal()
            }
        },
    }
}

fn request_id(request: &Request) -> String {
    let given = request
        .headers()
        .get("x-request-id")
        .and_then(|value| value.to_str().ok())
        .filter(|id| {
            (1..=64).contains(&id.len())
                && id
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
        });
    given.map_or_else(routes::new_request_id, str::to_owned)
}

async fn handle(State(api): State<Arc<Api>>, request: Request) -> Response {
    let id = request_id(&request);
    let mut answer = match tokio::time::timeout(TIME_LIMIT, serve(&api, request)).await {
        Ok(answer) => answer,
        Err(_) => detail(StatusCode::SERVICE_UNAVAILABLE, "Service Unavailable"),
    };
    // Python's answer to a fault of its own leaves the middleware that adds the header.
    if answer.status() != StatusCode::INTERNAL_SERVER_ERROR
        && let Ok(value) = HeaderValue::from_str(&id)
    {
        answer.headers_mut().insert("x-request-id", value);
    }
    answer
}

/// Whether a body is read as JSON; anything else reaches the validation as a string.
fn is_json(content_type: &str) -> bool {
    let media = content_type.split(';').next().unwrap_or_default().trim();
    let Some((main, sub)) = media.split_once('/') else {
        return false;
    };
    main.eq_ignore_ascii_case("application")
        && (sub.eq_ignore_ascii_case("json") || sub.to_ascii_lowercase().ends_with("+json"))
}

fn read_body(bytes: &[u8], content_type: Option<&str>) -> Result<Option<Value>, Response> {
    if bytes.is_empty() {
        return Ok(None);
    }
    if !content_type.is_some_and(is_json) {
        return match std::str::from_utf8(bytes) {
            Ok(text) => Ok(Some(Value::Str(text.to_owned()))),
            Err(_) => Err(internal()),
        };
    }
    match json::parse(bytes) {
        Ok(value) => Ok(Some(value)),
        Err(Failure::Unreadable) => Err(detail(
            StatusCode::BAD_REQUEST,
            "There was an error parsing the body",
        )),
        Err(Failure::Invalid(error, position)) => {
            let item = Json::object([
                ("type", Json::text("json_invalid")),
                (
                    "loc",
                    Json::List(vec![Json::text("body"), Json::Int(position as i64)]),
                ),
                ("msg", Json::text("JSON decode error")),
                ("input", Json::Object(Vec::new())),
                ("ctx", Json::object([("error", Json::text(error))])),
            ]);
            Err(json_response(
                StatusCode::UNPROCESSABLE_ENTITY,
                &Json::object([("detail", Json::List(vec![item]))]),
            ))
        }
    }
}

async fn serve(api: &Api, request: Request) -> Response {
    let (parts, body) = request.into_parts();
    let path = routes::decode(parts.uri.path());
    let (route, params) = match routes::find(&parts.method, &path) {
        routes::Found::Route(route, params) => (route, params),
        routes::Found::WrongMethod(allowed) => {
            let mut answer = detail(StatusCode::METHOD_NOT_ALLOWED, "Method Not Allowed");
            // Starlette answers HEAD beside GET for its own document route.
            let allowed = if path == "/openapi.json" {
                "GET, HEAD"
            } else {
                allowed.as_str()
            };
            if let Ok(value) = HeaderValue::from_str(allowed) {
                answer.headers_mut().insert(header::ALLOW, value);
            }
            return answer;
        }
        routes::Found::Redirect(target) => {
            let host = parts
                .headers
                .get(header::HOST)
                .and_then(|value| value.to_str().ok())
                .unwrap_or_default();
            let query = parts
                .uri
                .query()
                .map(|q| format!("?{q}"))
                .unwrap_or_default();
            let mut answer = response(StatusCode::TEMPORARY_REDIRECT, None, Vec::new());
            let location = format!("http://{host}{target}{query}");
            if let Ok(value) = HeaderValue::from_str(&location) {
                answer.headers_mut().insert(header::LOCATION, value);
            }
            return answer;
        }
        routes::Found::Nothing => return detail(StatusCode::NOT_FOUND, "Not Found"),
    };

    let Ok(bytes) = to_bytes(body, BODY_LIMIT).await else {
        return detail(StatusCode::PAYLOAD_TOO_LARGE, "Payload Too Large");
    };
    if route == routes::Route::OpenApi {
        return openapi::document(&api.version);
    }
    if route == routes::Route::Healthz {
        return json_response(
            StatusCode::OK,
            &Json::object([
                ("status", Json::text("ok")),
                ("version", Json::text(api.version.clone())),
            ]),
        );
    }
    let content_type = parts
        .headers
        .get(header::CONTENT_TYPE)
        .and_then(|value| value.to_str().ok());
    let body = if route.takes_body() {
        match read_body(&bytes, content_type) {
            Ok(body) => body,
            Err(answer) => return answer,
        }
    } else {
        None
    };
    let authorization = parts
        .headers
        .get(header::AUTHORIZATION)
        .map(|value| String::from_utf8_lossy(value.as_bytes()).into_owned());

    let query = routes::parse_query(parts.uri.query().unwrap_or_default());
    let mut writing = parts.method != Method::GET;
    loop {
        let attempt = attempt(
            api,
            route,
            writing,
            authorization.as_deref(),
            &params,
            &query,
            body.as_ref(),
        )
        .await;
        match attempt {
            Ok(reply) => {
                return match reply.body {
                    Some(body) => json_response(reply.status, &body),
                    None => response(reply.status, None, Vec::new()),
                };
            }
            // A read that had to write (the token's last use) and lost the lock.
            Err(Refusal::Domain(Error::Db(thermoctl_db::Error::Busy))) if !writing => {
                writing = true;
            }
            Err(refusal) => return refused(refusal),
        }
    }
}

async fn token(
    tx: &mut Tx<'_>,
    authorization: Option<&str>,
) -> Result<(ApiToken, Principal), Refusal> {
    bearer::rest(tx, authorization)
        .await
        .map_err(|error| match error {
            thermoctl_auth::error::Error::InvalidToken(text) => {
                Refusal::Status(StatusCode::UNAUTHORIZED, text.to_owned())
            }
            other => Refusal::Domain(other.into()),
        })
}

/// One transaction: committed if the request succeeds, dropped with everything it wrote if not.
async fn attempt(
    api: &Api,
    route: routes::Route,
    writing: bool,
    authorization: Option<&str>,
    path: &[String],
    query: &[(String, String)],
    body: Option<&Value>,
) -> Result<Reply, Refusal> {
    // Held over the whole transaction, so that the second start sees the first one's row.
    let _one_probe = match route {
        routes::Route::StartProbe => Some(api.probe_start.lock().await),
        _ => None,
    };
    let mut tx = if writing {
        api.db.begin_for_writing().await?
    } else {
        api.db.begin().await?
    };
    let (token, principal) = token(&mut tx, authorization).await?;
    let call = Call {
        principal,
        token,
        path: path.to_vec(),
        query: query.to_vec(),
        body: body.cloned(),
    };
    let reply = routes::run(api, &mut tx, route, &call).await?;
    tx.commit().await?;
    Ok(reply)
}
