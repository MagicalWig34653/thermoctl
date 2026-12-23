//! The HTTP and Meross adapters against scripted servers on localhost.

use std::time::Duration;

use jiff::Timestamp;
use serde_json::{Value, json};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};
use tokio_rustls::TlsAcceptor;
use tokio_rustls::rustls::ServerConfig;
use tokio_rustls::rustls::pki_types::{PrivateKeyDer, PrivatePkcs8KeyDer};
use tokio_rustls::server::TlsStream;

use thermoctl_control::solar::HourlyForecast;
use thermoctl_devices::forecast::{ForecastCache, parse_hourly};
use thermoctl_devices::http::HttpError;
use thermoctl_devices::meross::session::{Account, Outcome, SessionCache, StoredAccount};
use thermoctl_devices::meross::switch::{Connection, Route, TOGGLE_NAMESPACE, send};
use thermoctl_devices::meross::{CloudSession, Failure, HttpJsonTransport, md5_hex, sign_in};
use thermoctl_devices::mqtt::packet;
use thermoctl_devices::notification::{self, Webhook};
use thermoctl_devices::publish::actuator::MerossFault;
use thermoctl_devices::pyjson::Json;
use thermoctl_devices::secret::Secret;

/// One request: head and body.
async fn serve(listener: &TcpListener, answer: String) -> (String, String) {
    let (mut stream, _) = listener.accept().await.unwrap();
    let request = read_request(&mut stream).await;
    stream.write_all(answer.as_bytes()).await.unwrap();
    stream.shutdown().await.unwrap();
    request
}

async fn read_request(stream: &mut TcpStream) -> (String, String) {
    let mut buffer = Vec::new();
    loop {
        if let Some(end) = buffer.windows(4).position(|w| w == b"\r\n\r\n") {
            let head = String::from_utf8_lossy(&buffer[..end]).into_owned();
            let length: usize = head
                .lines()
                .filter_map(|l| {
                    l.to_ascii_lowercase()
                        .strip_prefix("content-length:")
                        .map(str::to_owned)
                })
                .find_map(|v| v.trim().parse().ok())
                .unwrap_or(0);
            if buffer.len() >= end + 4 + length {
                let body = String::from_utf8_lossy(&buffer[end + 4..]).into_owned();
                return (head, body);
            }
        }
        assert!(stream.read_buf(&mut buffer).await.unwrap() > 0);
    }
}

fn reply(status: &str, body: &str) -> String {
    format!(
        "HTTP/1.1 {status}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
        body.len()
    )
}

async fn listen() -> (TcpListener, String) {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let base = format!("http://127.0.0.1:{}", listener.local_addr().unwrap().port());
    (listener, base)
}

fn webhook(base: &str) -> Webhook {
    Webhook {
        url: Secret::new(format!("{base}/hook/example-path-token")),
        token: Some(Secret::new("example-token")),
    }
}

#[tokio::test]
async fn the_webhook_posts_once_with_the_token_and_follows_no_redirect() {
    let (listener, base) = listen().await;
    let hook = webhook(&base);
    assert!(!format!("{hook:?}").contains("example-"));
    let notice = notification::test_notice();
    let (sent, request) = tokio::join!(
        notification::post(&hook, &notice),
        serve(&listener, reply("204 No Content", ""))
    );
    assert_eq!(sent, Ok(204));
    let (head, body) = request;
    assert!(head.starts_with("POST /hook/example-path-token HTTP/1.1"));
    let head = head.to_ascii_lowercase();
    assert!(head.contains("authorization: bearer example-token"));
    assert!(head.contains("content-type: application/json"));
    assert_eq!(
        body,
        r#"{"schluessel": "test", "schwere": "test", "titel": "Testmeldung von thermoctl", "text": "Dies ist eine Testmeldung. Keine St\u00f6rung liegt vor."}"#
    );

    let moved =
        format!("HTTP/1.1 302 Found\r\nLocation: {base}/elsewhere\r\nContent-Length: 0\r\n\r\n");
    let (sent, _) = tokio::join!(notification::post(&hook, &notice), serve(&listener, moved));
    assert_eq!(sent, Err(HttpError::Status(302)));
    assert!(
        tokio::time::timeout(Duration::from_millis(200), listener.accept())
            .await
            .is_err(),
        "the redirect was followed"
    );
    let (sent, _) = tokio::join!(
        notification::post(&hook, &notice),
        serve(&listener, reply("401 Unauthorized", "example-token"))
    );
    let error = sent.unwrap_err();
    assert_eq!(error, HttpError::Status(401));
    assert!(!format!("{error} {error:?} {}", notification::reason(&error)).contains("example"));
    drop(listener);
    let gone = notification::post(&hook, &notice).await.unwrap_err();
    assert_eq!(gone, HttpError::Unreachable);
}

#[tokio::test]
async fn the_cloud_transport_posts_and_tells_outage_from_nonsense() {
    let (listener, base) = listen().await;
    let password = Secret::new("example-password");
    let slashed = format!("{base}/");
    let ok = r#"{"apiStatus":0,"data":{"token":"t","key":"k","userid":"1","mqttDomain":"d"}}"#;
    let (session, (head, body)) = tokio::join!(
        sign_in(&HttpJsonTransport, &slashed, "a@example.invalid", &password),
        serve(&listener, reply("200 OK", ok))
    );
    assert!(head.starts_with("POST /v1/Auth/signIn HTTP/1.1"));
    assert!(head.contains("MerossIOT/1.3.0"));
    assert!(!body.contains("example-password"));
    let session = session.unwrap();
    assert!(!format!("{session:?}").contains("\"t\""));

    for (answer, expected) in [
        (reply("500 Oops", ""), "HTTP status 500"),
        (reply("200 OK", "<html>"), "the answer is not JSON"),
        (reply("200 OK", "[1]"), "Meross-Antwort ist kein Objekt"),
    ] {
        let (result, _) = tokio::join!(
            sign_in(&HttpJsonTransport, &base, "a@example.invalid", &password),
            serve(&listener, answer)
        );
        let failure: Failure = result.unwrap_err();
        assert_eq!(failure.to_string(), expected);
        assert!(!format!("{failure:?}").contains("example-password"));
    }
}

fn hourly(value: i64) -> String {
    reply(
        "200 OK",
        &json!({"hourly": {"time": ["2026-01-01T12:00"], "direct_radiation": [value]}}).to_string(),
    )
}

fn seen(forecast: Option<Vec<HourlyForecast>>) -> String {
    format!("{forecast:?}")
}

#[tokio::test]
async fn the_forecast_is_cached_for_an_hour_and_per_place() {
    let (listener, base) = listen().await;
    let mut cache = ForecastCache::new(base);
    let (north, east) = ("52.5".parse().unwrap(), "13.4".parse().unwrap());
    let at = |s: i64| Timestamp::from_second(1_800_000_000 + s).unwrap();
    let (first, (head, _)) =
        tokio::join!(cache.get(north, east, at(0)), serve(&listener, hourly(1)));
    assert!(head.starts_with(
        "GET /?latitude=52.5&longitude=13.4\
         &hourly=cloud_cover%2Cshortwave_radiation%2Cdirect_radiation\
         &timezone=UTC&forecast_days=2 "
    ));
    assert_eq!(
        seen(cache.get(north, east, at(3599)).await),
        seen(first.clone())
    );
    let (failed, _) = tokio::join!(
        cache.get(north, east, at(3600)),
        serve(&listener, reply("503 Busy", ""))
    );
    assert!(failed.is_none());
    // The failure left the earlier result in place.
    assert_eq!(
        seen(cache.get(north, east, at(10)).await),
        seen(first.clone())
    );
    let (moved, _) = tokio::join!(cache.get(east, north, at(10)), serve(&listener, hourly(2)));
    assert_ne!(seen(moved), seen(first));
}

#[test]
fn every_forecast_column_has_to_be_readable() {
    for column in ["cloud_cover", "shortwave_radiation", "direct_radiation"] {
        let mut answer = json!({"hourly": {"time": ["2026-01-01T12:00"]}});
        answer["hourly"][column] = json!(["x"]);
        assert!(parse_hourly(&answer).is_err(), "{column}");
    }
}

#[test]
fn a_saved_account_wins_and_an_emptied_one_is_gone() {
    let environment = Account {
        api_base: "https://cloud.invalid".to_owned(),
        email: Some("a@example.invalid".to_owned()),
        password: Some(Secret::new("one")),
    };
    assert_eq!(
        environment.with_stored(&StoredAccount::default()),
        environment
    );
    let saved = environment.with_stored(&StoredAccount {
        api_base: Some("https://other.invalid".to_owned()),
        email: Some(String::new()),
        password: Some(Secret::new("")),
    });
    assert_eq!((saved.email, saved.password), (None, None));
    assert_eq!(saved.api_base, "https://other.invalid");
    let cache = SessionCache::default();
    assert_eq!(
        cache.attempt_for(&environment),
        None::<(Timestamp, Outcome)>
    );
}

struct Broker {
    listener: TcpListener,
    acceptor: TlsAcceptor,
}

fn connection_and_route(port: u16, name: &str) -> (Connection, Route, TlsAcceptor) {
    let certificate = rcgen::generate_simple_self_signed(vec!["127.0.0.1".to_owned()]).unwrap();
    let path = std::env::temp_dir().join(format!("tc-meross-{}-{name}.pem", std::process::id()));
    std::fs::write(&path, certificate.cert.pem()).unwrap();
    let key = PrivateKeyDer::Pkcs8(PrivatePkcs8KeyDer::from(
        certificate.signing_key.serialize_der(),
    ));
    #[allow(deprecated)]
    let provider = std::sync::Arc::new(tokio_rustls::rustls::crypto::ring::default_provider());
    let server = ServerConfig::builder_with_provider(provider)
        .with_safe_default_protocol_versions()
        .unwrap()
        .with_no_client_auth()
        .with_single_cert(vec![certificate.cert.der().clone()], key)
        .unwrap();
    let connection = Connection::build(&CloudSession {
        token: Secret::new("t"),
        key: Secret::new("example-key"),
        user_id: "4711".to_owned(),
        mqtt_domain: "127.0.0.1".to_owned(),
    })
    .unwrap();
    let route = Route {
        port,
        host: None,
        ca_cert: Some(path),
        answer_timeout: Duration::from_millis(700),
    };
    (
        connection,
        route,
        TlsAcceptor::from(std::sync::Arc::new(server)),
    )
}

async fn next(stream: &mut TlsStream<TcpStream>, buffer: &mut Vec<u8>) -> (u8, Vec<u8>) {
    loop {
        if buffer.len() >= 2 {
            let (mut length, mut header) = (0, 1);
            while let Some(byte) = buffer.get(header) {
                length |= usize::from(byte & 0x7f) << (7 * (header - 1));
                header += 1;
                if byte & 0x80 == 0 {
                    break;
                }
            }
            if buffer.len() >= header + length && buffer[header - 1] & 0x80 == 0 {
                let packet = (buffer[0], buffer[header..header + length].to_vec());
                buffer.drain(..header + length);
                return packet;
            }
        }
        assert!(stream.read_buf(buffer).await.unwrap() > 0);
    }
}

#[derive(Clone, Copy)]
enum Device {
    Answers,
    Forged,
    OtherNamespace,
    Silent,
    HangsUp,
    Refuses,
}

/// Runs one command against a broker behaving like `device`.
async fn switch(device: Device, name: &str) -> Result<Option<String>, MerossFault> {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let port = listener.local_addr().unwrap().port();
    let (connection, route, acceptor) = connection_and_route(port, name);
    let broker = Broker { listener, acceptor };
    let payload = Json::object([("togglex", Json::object([("onoff", Json::Int(1))]))]);
    let command = send(
        &connection,
        &route,
        "uuid-1",
        TOGGLE_NAMESPACE,
        "SET",
        payload,
    );
    let peer = async {
        let (tcp, _) = broker.listener.accept().await.unwrap();
        let mut stream = broker.acceptor.accept(tcp).await.unwrap();
        let mut buffer = Vec::new();
        next(&mut stream, &mut buffer).await;
        let code = u8::from(matches!(device, Device::Refuses)) * 5;
        stream.write_all(&[0x20, 2, 0, code]).await.unwrap();
        if matches!(device, Device::Refuses) {
            return stream;
        }
        let (first, body) = next(&mut stream, &mut buffer).await;
        assert_eq!(first, 0x82);
        let topic = String::from_utf8(body[4..body.len() - 1].to_vec()).unwrap();
        assert_eq!(topic, connection.answer_topic());
        stream.write_all(&[0x90, 3, 0, 1, 0]).await.unwrap();
        let (first, body) = next(&mut stream, &mut buffer).await;
        assert_eq!(first, 0x30);
        let length = usize::from(body[1]);
        assert_eq!(&body[2..2 + length], b"/appliance/uuid-1/subscribe");
        let message: Value = serde_json::from_slice(&body[2 + length..]).unwrap();
        let id = message["header"]["messageId"].as_str().unwrap().to_owned();
        let answer = |id: &str, namespace: &str, key: &str| {
            let text = json!({"header": {
                "messageId": id, "namespace": namespace, "method": "SETACK", "timestamp": 7,
                "sign": md5_hex(&format!("{id}{key}7")),
            }, "payload": {}})
            .to_string();
            packet::publish(&topic, text.as_bytes(), 0, false, 0).unwrap()
        };
        let frames = match device {
            Device::Answers => vec![
                answer("another", TOGGLE_NAMESPACE, "example-key"),
                answer(&id, TOGGLE_NAMESPACE, "example-key"),
            ],
            Device::Forged => vec![answer(&id, TOGGLE_NAMESPACE, "guessed")],
            Device::OtherNamespace => vec![answer(&id, "Appliance.Other", "example-key")],
            Device::Silent | Device::HangsUp | Device::Refuses => vec![],
        };
        for frame in frames {
            stream.write_all(&frame).await.unwrap();
        }
        stream.flush().await.unwrap();
        if matches!(device, Device::HangsUp) {
            stream.shutdown().await.unwrap();
        }
        stream
    };
    // The broker's end stays open until the command is over.
    let (result, _open) = tokio::join!(command, peer);
    result.map(|answer| answer.method)
}

#[tokio::test]
async fn a_socket_confirms_only_with_the_account_key_and_only_a_broken_line_faults_the_session() {
    assert_eq!(
        switch(Device::Answers, "ok").await,
        Ok(Some("SETACK".to_owned()))
    );
    for (device, name, session, words) in [
        (
            Device::Forged,
            "forged",
            false,
            "nicht mit dem Kontoschluessel signiert",
        ),
        (
            Device::OtherNamespace,
            "namespace",
            false,
            "anderen Namespace",
        ),
        (Device::Silent, "silent", false, "nicht geantwortet"),
        (Device::HangsUp, "hangup", true, ""),
        (Device::Refuses, "refused", true, "code 5"),
    ] {
        let fault = switch(device, name).await.unwrap_err();
        assert_eq!(fault.session, session, "{name}: {fault:?}");
        assert!(fault.message.contains(words), "{name}: {fault:?}");
        assert!(!format!("{fault:?}").contains("example-key"));
    }
}
