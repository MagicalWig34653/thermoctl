//! The client against a scripted broker on localhost (`tests/test_mqtt_client.py`).

use std::sync::{Arc, Mutex};
use std::time::Duration;

use thermoctl_devices::identity::{external_device_prefix, namespaced_device_id};
use thermoctl_devices::mqtt::packet;
use thermoctl_devices::mqtt::{
    Backoff, ClientConfig, Event, External, Message, MqttClient, PairingError, Timing, Tls, gate,
    permit_join,
};
use thermoctl_devices::secret::Secret;
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt};
use tokio::net::TcpListener;
use tokio::sync::mpsc;
use tokio::time::{sleep, timeout};

const WAIT: Duration = Duration::from_secs(5);

fn config(port: u16) -> ClientConfig {
    ClientConfig {
        host: "127.0.0.1".to_owned(),
        port,
        client_id: "thermoctl".to_owned(),
        username: None,
        password: None,
        tls: None,
        base: "zigbee2mqtt".to_owned(),
        external: None,
        has_external: false,
        extra_subscriptions: vec!["thermoctl/zone/+/set/+".to_owned()],
        check_coordinator: false,
        switching_allowed: false,
    }
}

fn timing() -> Timing {
    Timing {
        first: Duration::from_millis(20),
        longest: Duration::from_millis(80),
        ..Timing::default()
    }
}

/// The broker's end of one connection.
struct Peer<S> {
    stream: S,
    buffer: Vec<u8>,
}

impl<S: AsyncRead + AsyncWrite + Unpin> Peer<S> {
    fn new(stream: S) -> Self {
        Self {
            stream,
            buffer: Vec::new(),
        }
    }

    /// The first byte and the body of the next packet of the client.
    async fn raw(&mut self) -> (u8, Vec<u8>) {
        loop {
            if self.buffer.len() >= 2 {
                let mut length = 0;
                let mut header = 1;
                while let Some(byte) = self.buffer.get(header) {
                    length |= usize::from(byte & 0x7f) << (7 * (header - 1));
                    header += 1;
                    if byte & 0x80 == 0 {
                        if self.buffer.len() >= header + length {
                            let first = self.buffer[0];
                            let body = self.buffer[header..header + length].to_vec();
                            self.buffer.drain(..header + length);
                            return (first, body);
                        }
                        break;
                    }
                }
            }
            let read = timeout(WAIT, self.stream.read_buf(&mut self.buffer))
                .await
                .expect("the client is silent")
                .unwrap();
            assert!(read > 0, "the client closed the connection");
        }
    }

    async fn send(&mut self, bytes: &[u8]) {
        self.stream.write_all(bytes).await.unwrap();
        self.stream.flush().await.unwrap();
    }

    /// Accepts the CONNECT and reads `subscriptions` subscriptions.
    async fn handshake(&mut self, subscriptions: usize) -> (Vec<u8>, Vec<String>) {
        let (first, connect) = self.raw().await;
        assert_eq!(first, 0x10);
        self.send(&[0x20, 2, 0, 0]).await;
        let mut topics = Vec::new();
        for _ in 0..subscriptions {
            let (first, body) = self.raw().await;
            assert_eq!(first, 0x82);
            topics.push(text(&body[2..]).0);
        }
        (connect, topics)
    }

    /// The next publication: topic, payload, first byte.
    async fn publication(&mut self) -> (String, String, u8) {
        let (first, body) = self.raw().await;
        assert_eq!(first >> 4, 3, "no publication");
        let (topic, mut rest) = text(&body);
        if first & 6 != 0 {
            rest = &rest[2..];
        }
        (topic, String::from_utf8(rest.to_vec()).unwrap(), first)
    }
}

fn text(body: &[u8]) -> (String, &[u8]) {
    let length = usize::from(u16::from_be_bytes([body[0], body[1]]));
    let (text, rest) = body[2..].split_at(length);
    (String::from_utf8(text.to_vec()).unwrap(), rest)
}

async fn listen() -> (TcpListener, u16) {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let port = listener.local_addr().unwrap().port();
    (listener, port)
}

async fn until(mut condition: impl FnMut() -> bool) {
    timeout(WAIT, async {
        while !condition() {
            sleep(Duration::from_millis(5)).await;
        }
    })
    .await
    .expect("never happened");
}

#[tokio::test]
async fn subscribes_delivers_publishes_and_reconnects_without_a_backlog() {
    let (listener, port) = listen().await;
    let mut settings = config(port);
    settings.username = Some("someone".to_owned());
    settings.password = Some(Secret::new("example-password"));
    assert!(!format!("{settings:?}").contains("example-password"));
    let client = MqttClient::new(settings, timing());
    let handle = client.handle();
    let (received, mut messages) = mpsc::unbounded_channel();
    let publisher = handle.clone();
    let events = Arc::new(Mutex::new(Vec::new()));
    let log = events.clone();

    let run = client.run(
        async move |message: Message| {
            // A handler answers over the same connection.
            assert!(
                publisher
                    .publish("thermoctl/state", "seen", false, true)
                    .await
            );
            received.send(message).unwrap();
        },
        move |event| log.lock().unwrap().push(format!("{event:?}")),
    );
    let broker = async {
        let mut peer = Peer::new(listener.accept().await.unwrap().0);
        let (connect, topics) = peer.handshake(6).await;
        // Protocol 3.1.1, clean session with user and password, 20 s keep alive.
        assert_eq!(&connect[..10], b"\0\x04MQTT\x04\xc2\0\x14");
        assert_eq!(text(&connect[10..]).0, "thermoctl");
        assert_eq!(
            topics,
            [
                "zigbee2mqtt/bridge/devices",
                "zigbee2mqtt/bridge/state",
                "zigbee2mqtt/+",
                "zigbee2mqtt/+/availability",
                "zigbee2mqtt/bridge/response/networkmap",
                "thermoctl/zone/+/set/+",
            ]
            .map(str::to_owned)
        );
        // Retained, with quality of service 1: acknowledged and delivered.
        peer.send(&packet::publish("zigbee2mqtt/bridge/state", b"online", 1, true, 7).unwrap())
            .await;
        assert_eq!(peer.raw().await, (0x40, vec![0, 7]));
        assert_eq!(
            peer.publication().await,
            ("thermoctl/state".to_owned(), "seen".to_owned(), 0x31)
        );
        let first = messages.recv().await.unwrap();
        assert_eq!(
            (first.payload.as_slice(), first.retain),
            (&b"online"[..], true)
        );
        assert_eq!(handle.generation(), 1);

        drop(peer);
        until(|| !handle.connected()).await;
        assert!(!handle.publish("thermoctl/lost", "x", false, false).await);

        let mut peer = Peer::new(listener.accept().await.unwrap().0);
        peer.handshake(6).await;
        until(|| handle.connected()).await;
        assert_eq!(handle.generation(), 2);
        // Dry run: a switching message is refused although the connection stands.
        assert!(
            !handle
                .publish("zigbee2mqtt/valve/set", "ON", true, false)
                .await
        );
        assert!(handle.publish("thermoctl/new", "y", false, false).await);
        // Nothing of the outage is delivered late.
        assert_eq!(peer.publication().await.0, "thermoctl/new");
    };
    tokio::select! {
        () = run => unreachable!(),
        () = broker => {}
    }
    let events = events.lock().unwrap();
    assert!(events.iter().any(|e| e.starts_with("Lost")));
    assert!(!events.iter().any(|e| e.contains("example-password")));
}

#[tokio::test]
async fn a_refused_login_is_retried_and_named_without_the_password() {
    let (listener, port) = listen().await;
    let mut settings = config(port);
    settings.username = Some("someone".to_owned());
    settings.password = Some(Secret::new("example-password"));
    let client = MqttClient::new(settings, timing());
    let events = Arc::new(Mutex::new(Vec::new()));
    let log = events.clone();
    let run = client.run(
        async |_| {},
        move |e| log.lock().unwrap().push(format!("{e:?}")),
    );
    let broker = async {
        for _ in 0..4 {
            let mut peer = Peer::new(listener.accept().await.unwrap().0);
            peer.raw().await;
            peer.send(&[0x20, 2, 0, 5]).await;
        }
    };
    tokio::select! {
        () = run => unreachable!(),
        () = broker => {}
    }
    let events = events.lock().unwrap();
    assert!(
        events[0].contains("code 5") && events[0].contains("20ms"),
        "{events:?}"
    );
    assert!(
        events[1].contains("40ms") && events[2].contains("80ms"),
        "{events:?}"
    );
    assert!(events[2].contains("likely_same_client_id: true"));
    assert!(!events.iter().any(|e| e.contains("example-password")));
}

#[tokio::test]
async fn an_idle_connection_is_pinged_and_a_silent_broker_given_up() {
    let (listener, port) = listen().await;
    let fast = Timing {
        keep_alive: Duration::from_secs(1),
        ..timing()
    };
    let client = MqttClient::new(config(port), fast);
    let handle = client.handle();
    let run = client.run(async |_| {}, |_| {});
    let broker = async {
        let mut peer = Peer::new(listener.accept().await.unwrap().0);
        peer.handshake(6).await;
        assert_eq!(peer.raw().await, (0xc0, vec![]));
        // No answer: the client gives the line up.
        until(|| !handle.connected()).await;
    };
    tokio::select! {
        () = run => unreachable!(),
        () = broker => {}
    }
}

#[test]
fn the_wait_doubles_to_a_minute_and_falls_back_after_a_connection_that_held() {
    let mut backoff = Backoff::new(Timing::default());
    let waits: Vec<u64> = (0..8)
        .map(|_| backoff.after(Duration::from_secs(1)).0.as_secs())
        .collect();
    assert_eq!(waits, [1, 2, 4, 8, 16, 32, 60, 60]);
    assert_eq!(backoff.after(Duration::from_secs(30)).0.as_secs(), 1);
    assert_eq!(backoff.after(Duration::from_secs(29)).0.as_secs(), 2);
    let mut backoff = Backoff::new(Timing::default());
    let named: Vec<bool> = (0..5).map(|_| backoff.after(Duration::ZERO).1).collect();
    assert_eq!(named, [false, false, true, false, false]);
}

#[test]
fn a_switching_message_needs_the_bolt_and_says_so_alone() {
    let mut settings = config(1);
    let topic = "zigbee2mqtt/valve/set";
    assert_eq!(gate(&settings, topic, true, false), None);
    assert_eq!(gate(&settings, topic, false, false).as_deref(), Some(topic));
    settings.switching_allowed = true;
    assert_eq!(gate(&settings, topic, true, false).as_deref(), Some(topic));
    // A reserved looking local name is unescaped; a left over external one is refused.
    assert_eq!(
        gate(
            &settings,
            "zigbee2mqtt/z2m-local/z2m-external/x/set",
            true,
            false
        )
        .as_deref(),
        Some("zigbee2mqtt/z2m-external/x/set")
    );
    assert_eq!(
        gate(&settings, "zigbee2mqtt/z2m-external/x/set", true, false),
        None
    );
}

fn external(allow_switching: bool, switching_allowed: bool) -> (ClientConfig, String) {
    let device_prefix = external_device_prefix("broker.invalid", 1883, "z2m");
    let topic = format!(
        "z2m/{}/set",
        namespaced_device_id(&device_prefix, "Relay 1")
    );
    let mut settings = config(1);
    settings.base = "z2m".to_owned();
    settings.check_coordinator = true;
    settings.switching_allowed = switching_allowed;
    settings.external = Some(External {
        devices: vec!["Relay 1".to_owned()],
        allow_switching,
        device_prefix,
    });
    (settings, topic)
}

#[test]
fn the_external_broker_takes_only_listed_switch_commands_and_two_reads() {
    let (open, topic) = external(true, true);
    assert_eq!(
        gate(&open, &topic, true, false).as_deref(),
        Some("z2m/Relay 1/set")
    );
    // Each condition alone.
    let (not_allowed, _) = external(false, true);
    assert_eq!(gate(&not_allowed, &topic, true, false), None);
    let (not_armed, _) = external(true, false);
    assert_eq!(gate(&not_armed, &topic, true, false), None);
    assert_eq!(gate(&open, "z2m/other/set", true, false), None);
    assert_eq!(gate(&open, "z2m/Relay 1/set", true, false), None);
    assert_eq!(gate(&open, &topic, false, false), None, "display value");
    assert_eq!(gate(&open, &topic, true, true), None, "retained");
    for read in [
        "z2m/bridge/request/networkmap",
        "z2m/bridge/request/health_check",
    ] {
        assert_eq!(gate(&not_armed, read, false, false).as_deref(), Some(read));
        assert_eq!(gate(&open, read, true, false), None);
        assert_eq!(gate(&open, read, false, true), None);
    }
    assert_eq!(
        open.subscriptions(),
        [
            "z2m/bridge/devices",
            "z2m/bridge/state",
            "z2m/bridge/response/networkmap",
            "z2m/bridge/response/health_check",
            "z2m/Relay 1",
            "z2m/Relay 1/availability",
        ]
    );
    let mut primary = config(1);
    primary.has_external = true;
    assert_eq!(primary.subscriptions(), ["thermoctl/zone/+/set/+"]);
}

#[tokio::test]
async fn tls_trusts_the_given_authority_and_no_other() {
    use tokio_rustls::TlsAcceptor;
    use tokio_rustls::rustls::ServerConfig;
    use tokio_rustls::rustls::pki_types::{PrivateKeyDer, PrivatePkcs8KeyDer};

    let certificate = rcgen::generate_simple_self_signed(vec!["127.0.0.1".to_owned()]).unwrap();
    let other = rcgen::generate_simple_self_signed(vec!["127.0.0.1".to_owned()]).unwrap();
    let directory = std::env::temp_dir().join(format!("tc-mqtt-tls-{}", std::process::id()));
    std::fs::create_dir_all(&directory).unwrap();
    std::fs::write(directory.join("ca.pem"), certificate.cert.pem()).unwrap();
    std::fs::write(directory.join("other.pem"), other.cert.pem()).unwrap();
    let key = PrivateKeyDer::Pkcs8(PrivatePkcs8KeyDer::from(
        certificate.signing_key.serialize_der(),
    ));
    #[allow(deprecated)]
    let provider = Arc::new(tokio_rustls::rustls::crypto::ring::default_provider());
    let server = ServerConfig::builder_with_provider(provider)
        .with_safe_default_protocol_versions()
        .unwrap()
        .with_no_client_auth()
        .with_single_cert(vec![certificate.cert.der().clone()], key)
        .unwrap();
    let acceptor = TlsAcceptor::from(Arc::new(server));

    for (authority, trusted) in [("ca.pem", true), ("other.pem", false)] {
        let (listener, port) = listen().await;
        let mut settings = config(port);
        settings.tls = Some(Tls {
            ca_cert: Some(directory.join(authority)),
        });
        let client = MqttClient::new(settings, timing());
        let handle = client.handle();
        let run = client.run(async |_| {}, |_| {});
        let broker = async {
            let (tcp, _) = listener.accept().await.unwrap();
            match acceptor.accept(tcp).await {
                Ok(stream) => {
                    assert!(trusted);
                    Peer::new(stream).handshake(6).await;
                    until(|| handle.connected()).await;
                }
                Err(_) => assert!(!trusted),
            }
        };
        tokio::select! {
            () = run => unreachable!(),
            () = broker => {}
        }
    }
}

fn limited() -> Timing {
    Timing {
        publish_timeout: Duration::from_secs(2),
        ..timing()
    }
}

/// Far more than the socket buffers of both ends hold, just within one packet.
fn huge() -> String {
    "x".repeat(15 * 1024 * 1024)
}

/// Polls once and then drops: a caller that was cancelled while waiting.
async fn give_up(publishing: impl Future<Output = bool>) {
    tokio::select! {
        biased;
        sent = publishing => panic!("answered at once: {sent}"),
        () = std::future::ready(()) => {}
    }
}

/// The next connection: nothing of an earlier one arrives on it.
async fn reconnects_without_backlog(
    listener: &TcpListener,
    handle: &thermoctl_devices::mqtt::Handle,
) {
    let accepted = timeout(WAIT, listener.accept()).await;
    let mut peer = Peer::new(accepted.expect("no new connection").unwrap().0);
    peer.handshake(6).await;
    until(|| handle.connected() && handle.generation() == 2).await;
    assert!(handle.publish("thermoctl/new", "y", false, false).await);
    assert_eq!(peer.publication().await.0, "thermoctl/new");
}

#[tokio::test]
async fn a_broker_that_stops_reading_costs_the_session_and_nothing_is_sent_later() {
    let (listener, port) = listen().await;
    let client = MqttClient::new(config(port), limited());
    let handle = client.handle();
    let run = client.run(async |_| {}, |_| {});
    let broker = async {
        let mut stuck = Peer::new(listener.accept().await.unwrap().0);
        stuck.handshake(6).await;
        until(|| handle.connected()).await;
        let payload = huge();
        let both = async {
            tokio::join!(
                handle.publish("thermoctl/big", &payload, false, false),
                handle.publish("thermoctl/queued", "ON", false, false),
            )
        };
        let sent = timeout(WAIT, both).await.expect("publish hangs");
        assert_eq!(sent, (false, false));
        reconnects_without_backlog(&listener, &handle).await;
        // What the old connection still held is thrown away, not delivered now.
        let mut rest = Vec::new();
        let end = timeout(WAIT, stuck.stream.read_to_end(&mut rest)).await;
        assert!(
            end.expect("still open").is_err(),
            "{} bytes and a clean end",
            rest.len()
        );
    };
    tokio::select! {
        () = run => unreachable!(),
        () = broker => {}
    }
}

#[tokio::test]
async fn a_cancelled_publish_is_not_sent() {
    let (listener, port) = listen().await;
    let client = MqttClient::new(config(port), limited());
    let handle = client.handle();
    let run = client.run(async |_| {}, |_| {});
    let broker = async {
        let mut peer = Peer::new(listener.accept().await.unwrap().0);
        peer.handshake(6).await;
        until(|| handle.connected()).await;
        // Queued, then given up before the writer had its turn.
        give_up(handle.publish("thermoctl/given_up", "ON", false, false)).await;
        assert!(handle.publish("thermoctl/next", "y", false, false).await);
        assert_eq!(peer.publication().await.0, "thermoctl/next");
    };
    tokio::select! {
        () = run => unreachable!(),
        () = broker => {}
    }
}

#[tokio::test]
async fn giving_up_on_a_half_written_message_ends_the_session() {
    let (listener, port) = listen().await;
    let slow = Timing {
        publish_timeout: Duration::from_secs(30),
        ..timing()
    };
    let client = MqttClient::new(config(port), slow);
    let handle = client.handle();
    let run = client.run(async |_| {}, |_| {});
    let broker = async {
        let mut stuck = Peer::new(listener.accept().await.unwrap().0);
        stuck.handshake(6).await;
        until(|| handle.connected()).await;
        let payload = huge();
        let given_up = handle.publish("thermoctl/big", &payload, false, false);
        assert!(timeout(Duration::from_millis(200), given_up).await.is_err());
        reconnects_without_backlog(&listener, &handle).await;
    };
    tokio::select! {
        () = run => unreachable!(),
        () = broker => {}
    }
}

#[tokio::test]
async fn publish_returns_although_the_client_is_not_being_run() {
    let (listener, port) = listen().await;
    let client = MqttClient::new(config(port), limited());
    let handle = client.handle();
    let run = client.run(async |_| {}, |_| {});
    tokio::pin!(run);
    let connect = async {
        let mut peer = Peer::new(listener.accept().await.unwrap().0);
        peer.handshake(6).await;
        until(|| handle.connected()).await;
        peer
    };
    let mut peer = tokio::select! {
        () = &mut run => unreachable!(),
        peer = connect => peer,
    };
    let unattended = handle.publish("thermoctl/late", "ON", false, false);
    let sent = timeout(WAIT, unattended).await;
    assert!(!sent.expect("publish hangs"));
    let after = async {
        assert!(handle.publish("thermoctl/next", "y", false, false).await);
        assert_eq!(peer.publication().await.0, "thermoctl/next");
    };
    tokio::select! {
        () = run => unreachable!(),
        () = after => {}
    }
}

#[tokio::test]
async fn a_publishing_handler_does_not_stop_the_reader_and_survives_the_session() {
    let (listener, port) = listen().await;
    let client = MqttClient::new(config(port), limited());
    let handle = client.handle();
    let publisher = handle.clone();
    let (done, mut results) = mpsc::unbounded_channel();
    let run = client.run(
        async move |_| {
            let sent = publisher
                .publish("thermoctl/big", &huge(), false, false)
                .await;
            done.send(sent).unwrap();
        },
        |_| {},
    );
    let broker = async {
        let mut peer = Peer::new(listener.accept().await.unwrap().0);
        peer.handshake(6).await;
        let message = packet::publish("zigbee2mqtt/a", b"1", 0, false, 0).unwrap();
        peer.send(&message).await;
        // The client still takes what we send while its handler waits for us to read.
        let flood = packet::publish("zigbee2mqtt/b", &vec![0; 1024], 0, false, 0).unwrap();
        timeout(Duration::from_millis(1500), async {
            for _ in 0..512 {
                peer.send(&flood).await;
            }
        })
        .await
        .expect("the client stopped reading");
        // The handler is told, not dropped with the connection.
        let sent = timeout(WAIT, results.recv()).await;
        assert_eq!(sent.expect("no answer"), Some(false));
        drop(peer);
    };
    tokio::select! {
        () = run => unreachable!(),
        () = broker => {}
    }
}

#[tokio::test]
async fn a_broker_that_sends_but_never_reads_is_given_up() {
    let (listener, port) = listen().await;
    let fast = Timing {
        keep_alive: Duration::from_secs(1),
        ..limited()
    };
    let client = MqttClient::new(config(port), fast);
    let handle = client.handle();
    let run = client.run(async |_| {}, |_| {});
    let broker = async {
        let mut peer = Peer::new(listener.accept().await.unwrap().0);
        peer.handshake(6).await;
        until(|| handle.connected()).await;
        // Never a PINGRESP, but never silent either.
        let message = packet::publish("zigbee2mqtt/a", b"1", 0, false, 0).unwrap();
        timeout(Duration::from_secs(5), async {
            while handle.connected() {
                let _ = peer.stream.write_all(&message).await;
                sleep(Duration::from_millis(100)).await;
            }
        })
        .await
        .expect("the client stays connected");
    };
    tokio::select! {
        () = run => unreachable!(),
        () = broker => {}
    }
}

/// Answers the pairing request with `answer(transaction)`.
async fn pairing(answer: impl Fn(&str) -> Option<Vec<String>>) -> Result<(), PairingError> {
    let (listener, port) = listen().await;
    let settings = config(port);
    let asking = permit_join(&settings, 120, "t1");
    let broker = async {
        let mut peer = Peer::new(listener.accept().await.unwrap().0);
        peer.handshake(1).await;
        let (topic, payload, first) = peer.publication().await;
        assert_eq!(topic, "zigbee2mqtt/bridge/request/permit_join");
        assert_eq!(payload, r#"{"time": 120, "transaction": "t1"}"#);
        assert_eq!(first, 0x32);
        if let Some(answers) = answer("t1") {
            for body in answers {
                let topic = "zigbee2mqtt/bridge/response/permit_join";
                peer.send(&packet::publish(topic, body.as_bytes(), 0, false, 0).unwrap())
                    .await;
            }
            sleep(Duration::from_millis(200)).await;
        }
    };
    tokio::join!(asking, broker).0
}

#[tokio::test]
async fn pairing_is_confirmed_rejected_or_unconfirmed() {
    let ok = |t: &str| {
        Some(vec![
            "not json".to_owned(),
            r#"{"status":"ok","transaction":"someone else","data":{"time":120}}"#.to_owned(),
            format!(r#"{{"status":"ok","transaction":"{t}","data":{{"time":120}}}}"#),
        ])
    };
    assert_eq!(pairing(ok).await, Ok(()));
    let refused = |t: &str| Some(vec![format!(r#"{{"status":"error","transaction":"{t}"}}"#)]);
    assert_eq!(pairing(refused).await, Err(PairingError::Rejected));
    assert_eq!(pairing(|_| None).await, Err(PairingError::Unconfirmed));
}

/// The client id the pairing connection announces.
async fn pairing_client_id(settings: &ClientConfig, listener: &TcpListener) -> String {
    let asking = permit_join(settings, 120, "t1");
    let broker = async {
        let mut peer = Peer::new(listener.accept().await.unwrap().0);
        let (connect, _) = peer.handshake(1).await;
        text(&connect[10..]).0
    };
    tokio::join!(asking, broker).1
}

/// A broker allows one connection per id: pairing must not throw the main client off.
#[tokio::test]
async fn pairing_connects_under_an_id_of_its_own() {
    let (listener, port) = listen().await;
    let settings = config(port);
    let first = pairing_client_id(&settings, &listener).await;
    let second = pairing_client_id(&settings, &listener).await;
    assert_ne!(first, settings.client_id);
    assert_ne!(first, second);
    // What every MQTT 3.1.1 broker has to accept.
    assert!(
        first.len() <= 23 && first.bytes().all(|b| b.is_ascii_alphanumeric()),
        "{first}"
    );
}

#[tokio::test]
async fn a_refused_subscription_is_named() {
    let (listener, port) = listen().await;
    let client = MqttClient::new(config(port), timing());
    let events = Arc::new(Mutex::new(Vec::new()));
    let log = events.clone();
    let run = client.run(
        async |_: Message| {},
        move |event| log.lock().unwrap().push(event),
    );
    let broker = async {
        let mut peer = Peer::new(listener.accept().await.unwrap().0);
        peer.handshake(6).await;
        peer.send(&[0x90, 3, 0, 1, 0]).await;
        peer.send(&[0x90, 3, 0, 2, 0x80]).await;
        until(|| events.lock().unwrap().len() > 1).await;
        assert_eq!(
            events.lock().unwrap()[1],
            Event::Refused {
                topic: "zigbee2mqtt/bridge/state".to_owned()
            }
        );
    };
    tokio::select! {
        () = run => unreachable!(),
        () = broker => {}
    }
}
