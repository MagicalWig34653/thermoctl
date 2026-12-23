//! Meross, forecast and notification adapters against what Python did with the same inputs
//! (`cases/meross.py`). `DEVICES_CASES=<file> cargo test -- --include-ignored` for a large run.

use std::sync::Mutex;

use jiff::Timestamp;
use serde_json::{Value, json};
use thermoctl_devices::forecast::parse_hourly;
use thermoctl_devices::http::HttpError;
use thermoctl_devices::meross::session::{Account, SessionCache};
use thermoctl_devices::meross::switch::Connection;
use thermoctl_devices::meross::{
    CloudSession, Failure, Headers, JsonTransport, MerossError, envelope, switches,
};
use thermoctl_devices::notification::{self, Notice};
use thermoctl_devices::pyjson::Json;
use thermoctl_devices::secret::Secret;

#[derive(Default)]
struct Cloud {
    script: (String, String),
    calls: Mutex<Vec<Value>>,
}

fn devices() -> Value {
    json!([
        {"uuid": "u1", "devName": "Bad", "deviceType": "mss710", "onlineStatus": 1,
         "channels": [{}, {}]},
        {"uuid": "u2", "devName": "Hub", "deviceType": "MSH300", "onlineStatus": 2},
        {"uuid": "", "devName": "no id"}, {"uuid": "u3"}, "junk", {"uuid": 5, "devName": "x"},
        {"uuid": "u4", "devName": "Ü", "deviceType": null, "onlineStatus": true, "channels": 3},
        {"uuid": "u5", "devName": "y", "deviceType": " Mss425 ", "onlineStatus": 1.0,
         "channels": []},
    ])
}

impl JsonTransport for Cloud {
    async fn post_json(
        &self,
        url: String,
        _body: String,
        headers: Headers,
    ) -> Result<Value, Failure> {
        let login = url.ends_with("/v1/Auth/signIn");
        let token = headers
            .iter()
            .find(|h| h.0 == "Authorization")
            .map(|h| &h.1);
        self.calls.lock().unwrap().push(json!([url, token]));
        let kind = if login {
            &self.script.0
        } else {
            &self.script.1
        };
        match kind.as_str() {
            "network" => return Err(Failure::Network(HttpError::Status(500))),
            "unreadable" => return Err(Failure::Unreadable),
            "not_object" => {
                return Err(Failure::Cloud(MerossError {
                    message: "Meross-Antwort ist kein Objekt".to_owned(),
                    api_status: None,
                }));
            }
            _ => {}
        }
        if let Some(rest) = kind.strip_prefix("reject") {
            return Ok(match rest.trim_start_matches(':') {
                "none" => json!({"info": "nö"}),
                "" => json!({"apiStatus": 1022}),
                status => json!({"apiStatus": status.parse::<i64>().unwrap(), "info": "Grund"}),
            });
        }
        if !login {
            let data = match kind.as_str() {
                "devices" => devices(),
                "empty" => json!([]),
                _ => json!({}),
            };
            return Ok(json!({"apiStatus": 0, "data": data}));
        }
        let mut data =
            json!({"token": "tok", "key": "k", "userid": 4711, "mqttDomain": "broker.invalid"});
        match kind.as_str() {
            "no_data" => data = Value::Null,
            "no_key" => {
                data.as_object_mut().unwrap().remove("key");
                data["userid"] = json!("");
            }
            "no_broker" => {
                data.as_object_mut().unwrap().remove("mqttDomain");
            }
            _ => {}
        }
        let status = if kind == "status_float" {
            json!(0.0)
        } else {
            json!(0)
        };
        Ok(json!({"apiStatus": status, "data": data}))
    }
}

fn account(number: u64) -> Account {
    let (email, password) = [
        (Some("a@example.invalid"), Some("one")),
        (Some("b@example.invalid"), Some("two")),
        (None, Some("one")),
        (Some("a@example.invalid"), None),
    ][usize::try_from(number).unwrap()];
    Account {
        api_base: "https://cloud.invalid/".to_owned(),
        email: email.map(str::to_owned),
        password: password.map(Secret::new),
    }
}

fn state(cache: &SessionCache) -> Value {
    json!({
        "connected": cache.connection.is_some(),
        "http": cache.http_session.as_ref().map(|s| s.token.expose()),
        "expires_at": cache.expires_at,
        "invalid": cache.invalid,
        "retry_after": cache.retry_after,
        "next_backoff": cache.next_backoff.as_secs(),
        "rejection": cache.last_rejection.as_deref().map(|r| {
            if r.starts_with("HTTP status") { "network" } else { r }
        }),
        "attempt": cache.last_attempt.map(|(at, outcome)| json!([at, outcome.code()])),
    })
}

fn string(value: &Value) -> &str {
    value.as_str().unwrap()
}

fn ordered(value: &Value) -> Json {
    match value {
        Value::Null => Json::Null,
        Value::Bool(b) => Json::Bool(*b),
        Value::Number(n) => Json::Int(n.as_i64().unwrap()),
        Value::String(s) => Json::text(s),
        Value::Array(a) => Json::List(a.iter().map(ordered).collect()),
        Value::Object(o) => Json::Object(o.iter().map(|(k, v)| (k.clone(), ordered(v))).collect()),
    }
}

/// The fields of the sample payloads in the order Python wrote them.
fn fields(value: &Value, names: &[&str]) -> Json {
    Json::Object(
        names
            .iter()
            .map(|name| ((*name).to_owned(), ordered(&value[*name])))
            .collect(),
    )
}

async fn compare(path: &str) {
    let found: Value = serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap();
    for case in found["wire"].as_array().unwrap() {
        let payload = &case["payload"];
        let mut built = fields(payload, &["email", "n", "x"]);
        if let Json::Object(top) = &mut built {
            top[2].1 = fields(&payload["x"], &["y", "z", "b"]);
        }
        let sealed = envelope(
            &built,
            string(&case["nonce"]),
            case["timestamp"].as_i64().unwrap(),
        );
        assert_eq!(sealed.dumps(), string(&case["envelope"]));
        let session = CloudSession {
            token: Secret::new("t"),
            key: Secret::new(string(&case["key"])),
            user_id: string(&case["user_id"]).to_owned(),
            mqtt_domain: "broker.invalid".to_owned(),
        };
        let mut connection = Connection::build(&session).unwrap();
        connection.app_id = "0".repeat(32);
        assert_eq!(connection.password().expose(), string(&case["password"]));
        assert_eq!(connection.answer_topic(), string(&case["answer_topic"]));
        let command = Json::object([(
            "togglex",
            fields(&case["command"]["togglex"], &["channel", "onoff"]),
        )]);
        let message = connection.message(
            string(&case["namespace"]),
            "SET",
            command,
            string(&case["message_id"]),
            case["seconds"].as_i64().unwrap(),
        );
        assert_eq!(message, string(&case["message"]));
    }
    let mut steps = 0;
    for (number, script) in found["sessions"].as_array().unwrap().iter().enumerate() {
        let mut cache = SessionCache::default();
        let mut cloud = Cloud::default();
        for (index, step) in script.as_array().unwrap().iter().enumerate() {
            cloud.script = (
                string(&step["script"][0]).to_owned(),
                string(&step["script"][1]).to_owned(),
            );
            cloud.calls.lock().unwrap().clear();
            let account = account(step["account"].as_u64().unwrap());
            let now: Timestamp = string(&step["now"]).parse().unwrap();
            let result =
                match string(&step["operation"]) {
                    "ensure" => match cache.ensure(&account, &cloud, now).await {
                        Ok(connection) => json!(connection.is_some()),
                        Err(_) => json!("raised"),
                    },
                    "fetch" => json!(cache.fetch_devices(&account, &cloud, now).await.map(
                        |list| {
                            list.iter()
                                .map(|d| {
                                    json!([
                                        d.uuid,
                                        d.name,
                                        d.model,
                                        d.online,
                                        d.channels,
                                        switches(&d.model)
                                    ])
                                })
                                .collect::<Vec<_>>()
                        }
                    )),
                    _ => {
                        cache.invalidate();
                        Value::Null
                    }
                };
            let at = format!("script {number} step {index} {step}");
            assert_eq!(result, step["result"], "{at}");
            assert_eq!(
                Value::Array(cloud.calls.lock().unwrap().clone()),
                step["calls"],
                "{at}"
            );
            assert_eq!(state(&cache), step["state"], "{at}");
            steps += 1;
        }
    }
    for case in found["weather"].as_array().unwrap() {
        let parsed = parse_hourly(&case["response"]).ok().map(|points| {
            points
                .iter()
                .map(|p| json!([p.time, p.direct_radiation_w_m2.map(|d| d.to_string())]))
                .collect::<Vec<_>>()
        });
        assert_eq!(json!(parsed), case["parsed"], "{case}");
    }
    for case in found["notices"].as_array().unwrap() {
        let [key, severity, title, text] =
            [0, 1, 2, 3].map(|i| string(&case["notice"][i]).to_owned());
        let notice = Notice {
            key,
            severity,
            title,
            text,
        };
        assert_eq!(notification::body(&notice), string(&case["body"]));
    }
    let reasons = [
        HttpError::Status(302),
        HttpError::Status(401),
        HttpError::Timeout,
        HttpError::Unreachable,
    ]
    .map(|e| notification::reason(&e));
    assert_eq!(json!(reasons), found["reasons"]);
    println!(
        "compared {} cases of each kind, {steps} session steps",
        found["wire"].as_array().unwrap().len()
    );
}

#[tokio::test]
async fn recorded_sample() {
    compare(concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/tests/recorded/meross.json"
    ))
    .await;
}

#[tokio::test]
#[ignore = "needs DEVICES_CASES"]
async fn large_run() {
    compare(&std::env::var("DEVICES_CASES").unwrap()).await;
}
