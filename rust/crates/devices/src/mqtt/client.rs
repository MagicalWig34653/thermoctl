//! One connection to a broker, kept up forever.

use std::io;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex, PoisonError};
use std::time::Duration;

use socket2::{SockRef, Socket};
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt};
use tokio::net::TcpStream;
use tokio::sync::{mpsc, oneshot};
use tokio::time::{Instant, sleep, timeout, timeout_at};
use tokio_rustls::TlsConnector;
use tokio_rustls::rustls::pki_types::pem::PemObject;
use tokio_rustls::rustls::pki_types::{CertificateDer, ServerName};
use tokio_rustls::rustls::{self, RootCertStore};

use super::packet::{self, AckKind, Packet};
use crate::identity::{EXTERNAL_ID_ROOT, LOCAL_ID_ESCAPE, namespaced_device_id};
use crate::secret::Secret;
use crate::topics;

#[derive(Debug, Clone, Default)]
pub struct Tls {
    /// Only this authority is trusted; `None` trusts those of the system.
    pub ca_cert: Option<PathBuf>,
}

/// What makes a client the one of the external Zigbee2MQTT: it reads the listed devices and
/// writes to them only if switching is allowed there.
#[derive(Debug, Clone)]
pub struct External {
    pub devices: Vec<String>,
    pub allow_switching: bool,
    /// `external_id` prefix of its devices.
    pub device_prefix: String,
}

#[derive(Debug, Clone)]
pub struct ClientConfig {
    pub host: String,
    pub port: u16,
    pub client_id: String,
    pub username: Option<String>,
    pub password: Option<Secret>,
    pub tls: Option<Tls>,
    /// Base topic of the Zigbee2MQTT behind this broker.
    pub base: String,
    pub external: Option<External>,
    /// Primary only: the Zigbee devices are behind the external broker.
    pub has_external: bool,
    /// Primary only: our own command topics.
    pub extra_subscriptions: Vec<String>,
    pub check_coordinator: bool,
    /// The bolt of the dry run, frozen when the process started. `false` refuses every
    /// message that moves something.
    pub switching_allowed: bool,
}

impl ClientConfig {
    pub fn subscriptions(&self) -> Vec<String> {
        let base = &self.base;
        let health = self
            .check_coordinator
            .then(|| topics::health_response_topic(base));
        if let Some(external) = &self.external {
            let fixed = [
                "bridge/devices",
                "bridge/state",
                "bridge/response/networkmap",
            ];
            let mut result: Vec<String> = fixed.iter().map(|t| format!("{base}/{t}")).collect();
            result.extend(health);
            result.extend(external.devices.iter().map(|name| format!("{base}/{name}")));
            result.extend(
                external
                    .devices
                    .iter()
                    .map(|name| format!("{base}/{name}/availability")),
            );
            return result;
        }
        if self.has_external {
            return self.extra_subscriptions.clone();
        }
        let mut result = topics::subscriptions(base);
        result.extend(self.extra_subscriptions.clone());
        result.extend(health);
        result
    }
}

/// The topic a publication goes to on the wire, or `None` if it must not leave.
pub fn gate(config: &ClientConfig, topic: &str, switches: bool, retained: bool) -> Option<String> {
    let wire = if let Some(external) = &config.external {
        let base = &config.base;
        let read = topic == topics::network_map_request_topic(base)
            || (config.check_coordinator && topic == topics::health_request_topic(base));
        if read {
            // These reads need neither switching rights nor a listed device.
            if switches || retained {
                return None;
            }
            topic.to_owned()
        } else {
            if !external.allow_switching || !switches || retained {
                return None;
            }
            let name = external.devices.iter().find(|name| {
                let id = namespaced_device_id(&external.device_prefix, name);
                topic == format!("{base}/{id}/set")
            })?;
            format!("{base}/{name}/set")
        }
    } else {
        let base = format!("{}/", config.base.trim_end_matches('/'));
        match topic.strip_prefix(&base) {
            Some(rest) if rest.starts_with(LOCAL_ID_ESCAPE) => {
                format!("{base}{}", &rest[LOCAL_ID_ESCAPE.len()..])
            }
            // Old room assignments may remain when the external source is removed.
            Some(rest) if rest.starts_with(EXTERNAL_ID_ROOT) => return None,
            _ => topic.to_owned(),
        }
    };
    (!switches || config.switching_allowed).then_some(wire)
}

/// Waiting between attempts: doubling to a minute, back to a second after a connection that
/// held.
#[derive(Debug, Clone)]
pub struct Backoff {
    interval: Duration,
    short_lived: u32,
    timing: Timing,
}

#[derive(Debug, Clone, Copy)]
pub struct Timing {
    pub first: Duration,
    pub longest: Duration,
    /// A connection counts as having held from this duration on. Not "a message arrived": a
    /// retained one arrives at every connect, also for a client that is thrown out at once.
    pub stable_after: Duration,
    pub keep_alive: Duration,
    pub connect_timeout: Duration,
    /// The most a publication may take, from the call to the end of the write (aiomqtt: 10 s).
    pub publish_timeout: Duration,
}

impl Default for Timing {
    fn default() -> Self {
        Self {
            first: Duration::from_secs(1),
            longest: Duration::from_secs(60),
            stable_after: Duration::from_secs(30),
            // A dead connection is noticed within a control cycle (as in Python).
            keep_alive: Duration::from_secs(20),
            connect_timeout: Duration::from_secs(30),
            publish_timeout: Duration::from_secs(10),
        }
    }
}

/// After this many short connections in a row the likely cause is worth naming once.
const NAME_THE_CAUSE_AFTER: u32 = 3;

impl Backoff {
    pub fn new(timing: Timing) -> Self {
        Self {
            interval: timing.first,
            short_lived: 0,
            timing,
        }
    }

    /// The wait after a connection that held for `held`, and whether to name the cause now.
    pub fn after(&mut self, held: Duration) -> (Duration, bool) {
        if held >= self.timing.stable_after {
            self.interval = self.timing.first;
            self.short_lived = 0;
        } else {
            self.short_lived = self.short_lived.saturating_add(1);
        }
        let wait = self.interval;
        self.interval = (wait * 2).min(self.timing.longest);
        (wait, self.short_lived == NAME_THE_CAUSE_AFTER)
    }
}

/// A received message.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Message {
    pub topic: String,
    pub payload: Vec<u8>,
    /// Stored by the broker, which sends it again on every connection.
    pub retain: bool,
}

/// What happens on the connection, for the process to log.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Event {
    Connected,
    /// The broker refused this subscription; nothing will arrive on it.
    Refused {
        topic: String,
    },
    Lost {
        error: String,
        wait: Duration,
        /// Several connections in a row did not hold: most often two clients with one id.
        likely_same_client_id: bool,
    },
}

/// Received messages waiting for the handler before reading pauses.
const INBOX: usize = 1024;

struct Outgoing {
    bytes: Vec<u8>,
    /// Who waits for a publication; `None` for the packets of the protocol itself.
    caller: Option<Caller>,
}

struct Caller {
    written: oneshot::Sender<bool>,
    deadline: Instant,
}

#[derive(Default)]
struct Shared {
    sender: Mutex<Option<mpsc::Sender<Outgoing>>>,
    generation: AtomicU64,
}

impl Shared {
    fn sender(&self) -> Option<mpsc::Sender<Outgoing>> {
        // Holding the lock cannot panic; a poisoned value is still the right one.
        self.sender
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .clone()
    }

    fn set(&self, sender: Option<mpsc::Sender<Outgoing>>) {
        *self.sender.lock().unwrap_or_else(PoisonError::into_inner) = sender;
    }
}

/// Publishes over a running [`MqttClient`]; cheap to clone.
#[derive(Clone)]
pub struct Handle {
    config: Arc<ClientConfig>,
    shared: Arc<Shared>,
    limit: Duration,
}

impl Handle {
    pub fn connected(&self) -> bool {
        self.shared.sender().is_some()
    }

    /// Counts the connections made.
    pub fn generation(&self) -> u64 {
        self.shared.generation.load(Ordering::SeqCst)
    }

    /// Sends with quality of service 0. `switches` says what the message does: a valve command
    /// moves something, a state message does not. `false`: refused, not connected or not written
    /// within [`Timing::publish_timeout`]. A message that was not reported as sent, or whose
    /// caller stopped waiting, never leaves later.
    pub async fn publish(
        &self,
        topic: &str,
        payload: &str,
        switches: bool,
        retained: bool,
    ) -> bool {
        let Some(topic) = gate(&self.config, topic, switches, retained) else {
            return false;
        };
        let Ok(bytes) = packet::publish(&topic, payload.as_bytes(), 0, retained, 0) else {
            return false;
        };
        let Some(sender) = self.shared.sender() else {
            return false;
        };
        let (written, done) = oneshot::channel();
        let deadline = Instant::now() + self.limit;
        let caller = Some(Caller { written, deadline });
        let sending = async {
            sender.send(Outgoing { bytes, caller }).await.is_ok() && done.await.unwrap_or(false)
        };
        timeout_at(deadline, sending).await.unwrap_or(false)
    }
}

trait Stream: AsyncRead + AsyncWrite + Unpin + Send {}
impl<T: AsyncRead + AsyncWrite + Unpin + Send> Stream for T {}

fn invalid(error: impl std::fmt::Display) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, error.to_string())
}

fn tls_config(tls: &Tls) -> io::Result<rustls::ClientConfig> {
    let mut roots = RootCertStore::empty();
    match &tls.ca_cert {
        Some(path) => {
            for certificate in CertificateDer::pem_file_iter(path).map_err(invalid)? {
                roots.add(certificate.map_err(invalid)?).map_err(invalid)?;
            }
        }
        None => {
            roots.add_parsable_certificates(rustls_native_certs::load_native_certs().certs);
        }
    }
    if roots.is_empty() {
        return Err(invalid("no certificate authority to trust"));
    }
    // `ring` builds without cmake; a broker at home needs no post-quantum key exchange.
    #[allow(deprecated)]
    let provider = Arc::new(rustls::crypto::ring::default_provider());
    Ok(rustls::ClientConfig::builder_with_provider(provider)
        .with_safe_default_protocol_versions()
        .map_err(invalid)?
        .with_root_certificates(roots)
        .with_no_client_auth())
}

/// Reads whole packets; safe to abandon between calls.
pub(crate) struct Reader<R> {
    stream: R,
    buffer: Vec<u8>,
}

impl<R: AsyncRead + Unpin> Reader<R> {
    pub(crate) async fn next(&mut self) -> io::Result<Packet> {
        loop {
            if let Some((packet, used)) = packet::decode(&self.buffer).map_err(invalid)? {
                self.buffer.drain(..used);
                return Ok(packet);
            }
            self.buffer.reserve(4096);
            if self.stream.read_buf(&mut self.buffer).await? == 0 {
                return Err(io::ErrorKind::UnexpectedEof.into());
            }
        }
    }
}

pub(crate) struct Connection {
    pub(crate) reader: Reader<tokio::io::ReadHalf<Box<dyn StreamBox>>>,
    pub(crate) write: tokio::io::WriteHalf<Box<dyn StreamBox>>,
    /// The socket below TLS, to say how it is closed.
    socket: Socket,
}

pub(crate) trait StreamBox: AsyncRead + AsyncWrite + Unpin + Send {}
impl<T: Stream> StreamBox for T {}

/// TCP, TLS and the MQTT handshake.
pub(crate) async fn open(config: &ClientConfig, keep_alive: Duration) -> io::Result<Connection> {
    let tcp = TcpStream::connect((config.host.as_str(), config.port)).await?;
    let socket = SockRef::from(&tcp).try_clone()?;
    let stream: Box<dyn StreamBox> = match &config.tls {
        None => Box::new(tcp),
        Some(tls) => {
            let name = ServerName::try_from(config.host.clone()).map_err(invalid)?;
            let connector = TlsConnector::from(Arc::new(tls_config(tls)?));
            Box::new(connector.connect(name, tcp).await?)
        }
    };
    let (read, mut write) = tokio::io::split(stream);
    let mut reader = Reader {
        stream: read,
        buffer: Vec::new(),
    };
    let password = config.password.as_ref().map(Secret::expose);
    let hello = packet::connect(
        &config.client_id,
        config.username.as_deref(),
        password,
        keep_alive.as_secs().try_into().unwrap_or(u16::MAX),
    )
    .map_err(invalid)?;
    write.write_all(&hello).await?;
    write.flush().await?;
    match reader.next().await? {
        Packet::ConnAck { code: 0 } => Ok(Connection {
            reader,
            write,
            socket,
        }),
        Packet::ConnAck { code } => Err(io::Error::new(
            io::ErrorKind::PermissionDenied,
            format!("the broker refused the connection with code {code}"),
        )),
        _ => Err(invalid("no CONNACK")),
    }
}

async fn write_within(
    stream: &mut (impl AsyncWrite + Unpin),
    bytes: &[u8],
    deadline: Instant,
) -> io::Result<()> {
    let writing = async {
        stream.write_all(bytes).await?;
        stream.flush().await
    };
    timeout_at(deadline, writing)
        .await
        .unwrap_or_else(|_| Err(io::Error::new(io::ErrorKind::TimedOut, "write timed out")))
}

/// Ends with the first write that does not finish: part of a packet may be on the wire, and the
/// queue goes away with the session, so nothing in it is sent later.
async fn write_loop(
    mut stream: impl AsyncWrite + Unpin,
    mut queue: mpsc::Receiver<Outgoing>,
    ping_every: Duration,
    limit: Duration,
) -> io::Result<()> {
    let mut ping = tokio::time::interval(ping_every);
    ping.tick().await;
    loop {
        tokio::select! {
            next = queue.recv() => {
                let Some(Outgoing { bytes, caller }) = next else {
                    return Ok(());
                };
                let Some(Caller { mut written, deadline }) = caller else {
                    write_within(&mut stream, &bytes, Instant::now() + limit).await?;
                    continue;
                };
                if written.is_closed() || Instant::now() >= deadline {
                    continue;
                }
                let result = tokio::select! {
                    biased;
                    result = write_within(&mut stream, &bytes, deadline) => result,
                    () = written.closed() => Err(io::Error::new(
                        io::ErrorKind::TimedOut,
                        "a publication was given up while being written",
                    )),
                };
                let _ = written.send(result.is_ok());
                result?;
            }
            _ = ping.tick() => {
                write_within(&mut stream, &packet::PING_REQUEST, Instant::now() + limit).await?;
            }
        }
    }
}

pub struct MqttClient {
    config: Arc<ClientConfig>,
    shared: Arc<Shared>,
    timing: Timing,
}

impl MqttClient {
    pub fn new(config: ClientConfig, timing: Timing) -> Self {
        Self {
            config: Arc::new(config),
            shared: Arc::default(),
            timing,
        }
    }

    pub fn handle(&self) -> Handle {
        Handle {
            config: self.config.clone(),
            shared: self.shared.clone(),
            limit: self.timing.publish_timeout,
        }
    }

    /// Receives and reconnects until the future is dropped. `handler` gets the messages one
    /// after the other and may publish; a lost connection does not interrupt it. `events` must
    /// not block.
    pub async fn run(&self, mut handler: impl AsyncFnMut(Message), mut events: impl FnMut(Event)) {
        let (inbox, mut messages) = mpsc::channel(INBOX);
        let handling = async {
            while let Some(message) = messages.recv().await {
                handler(message).await;
            }
        };
        let connecting = async {
            let mut backoff = Backoff::new(self.timing);
            loop {
                let mut connected_at = None;
                let error = self.session(&mut connected_at, &inbox, &mut events).await;
                self.shared.set(None);
                let held = connected_at.map_or(Duration::ZERO, |at: Instant| at.elapsed());
                let (wait, likely_same_client_id) = backoff.after(held);
                events(Event::Lost {
                    error: error.to_string(),
                    wait,
                    likely_same_client_id,
                });
                sleep(wait).await;
            }
        };
        tokio::join!(handling, connecting);
    }

    async fn session(
        &self,
        connected_at: &mut Option<Instant>,
        inbox: &mpsc::Sender<Message>,
        events: &mut impl FnMut(Event),
    ) -> io::Error {
        let keep_alive = self.timing.keep_alive;
        let connecting = open(&self.config, keep_alive);
        let Connection {
            mut reader,
            write,
            socket,
        } = match timeout(self.timing.connect_timeout, connecting).await {
            Ok(Ok(connection)) => connection,
            Ok(Err(error)) => return error,
            Err(_) => return io::ErrorKind::TimedOut.into(),
        };
        *connected_at = Some(Instant::now());
        let (sender, queue) = mpsc::channel(32);
        let writer = write_loop(write, queue, keep_alive, self.timing.publish_timeout);
        let reading = async {
            // Acknowledgements and subscriptions use the same queue as publications.
            let send = async |bytes: Vec<u8>| -> io::Result<()> {
                sender
                    .send(Outgoing {
                        bytes,
                        caller: None,
                    })
                    .await
                    .map_err(|_| io::Error::from(io::ErrorKind::BrokenPipe))
            };
            for (id, topic) in (1u16..=u16::MAX).zip(self.config.subscriptions()) {
                send(packet::subscribe(id, &topic, 0).map_err(invalid)?).await?;
            }
            self.shared.set(Some(sender.clone()));
            self.shared.generation.fetch_add(1, Ordering::SeqCst);
            events(Event::Connected);
            // A broker that sends but does not read never answers a ping.
            let mut answered = Instant::now();
            loop {
                // A silent line is dead: the broker answers every ping.
                let next = timeout(keep_alive * 2, reader.next())
                    .await
                    .map_err(|_| io::Error::from(io::ErrorKind::TimedOut))??;
                match next {
                    Packet::Publish {
                        topic,
                        payload,
                        qos,
                        id,
                        retain,
                    } => {
                        match qos {
                            1 => send(packet::acknowledge(AckKind::PubAck, id)).await?,
                            2 => send(packet::acknowledge(AckKind::PubRec, id)).await?,
                            _ => {}
                        }
                        let waiting = Instant::now();
                        // The receiver lives as long as this future.
                        let _ = inbox
                            .send(Message {
                                topic,
                                payload,
                                retain,
                            })
                            .await;
                        // A full inbox is our own delay, not the broker's.
                        answered += waiting.elapsed();
                    }
                    Packet::PubRel { id } => {
                        send(packet::acknowledge(AckKind::PubComp, id)).await?;
                    }
                    Packet::SubAck { id, codes } if codes.iter().any(|code| *code >= 0x80) => {
                        // The ids are the positions of the subscriptions, from 1.
                        let topics = self.config.subscriptions();
                        let position = usize::from(id).checked_sub(1);
                        if let Some(topic) = position.and_then(|n| topics.into_iter().nth(n)) {
                            events(Event::Refused { topic });
                        }
                    }
                    Packet::PingResp => answered = Instant::now(),
                    _ => {}
                }
                if answered.elapsed() > keep_alive * 2 {
                    return Err(io::Error::new(io::ErrorKind::TimedOut, "no ping answer"));
                }
            }
        };
        let result: io::Result<()> = tokio::select! {
            result = writer => result,
            result = reading => result,
        };
        // Reset instead of an orderly close: what the kernel still holds for a broker that
        // does not read must not reach it later.
        let _ = socket.set_linger(Some(Duration::ZERO));
        result
            .err()
            .unwrap_or_else(|| io::ErrorKind::BrokenPipe.into())
    }
}

#[cfg(test)]
mod tests {
    use std::pin::Pin;
    use std::task::{Context, Poll};

    use super::*;

    struct Broken;

    impl AsyncWrite for Broken {
        fn poll_write(
            self: Pin<&mut Self>,
            _: &mut Context<'_>,
            _: &[u8],
        ) -> Poll<io::Result<usize>> {
            Poll::Ready(Err(io::ErrorKind::ConnectionReset.into()))
        }

        fn poll_flush(self: Pin<&mut Self>, _: &mut Context<'_>) -> Poll<io::Result<()>> {
            Poll::Ready(Ok(()))
        }

        fn poll_shutdown(self: Pin<&mut Self>, _: &mut Context<'_>) -> Poll<io::Result<()>> {
            Poll::Ready(Ok(()))
        }
    }

    #[tokio::test]
    async fn a_failed_write_is_not_reported_as_sent_and_ends_the_loop() {
        let (sender, queue) = mpsc::channel(1);
        let (written, done) = oneshot::channel();
        let deadline = Instant::now() + Duration::from_secs(5);
        let caller = Some(Caller { written, deadline });
        let bytes = vec![0];
        assert!(sender.send(Outgoing { bytes, caller }).await.is_ok());
        let limit = Duration::from_secs(5);
        let ended = write_loop(Broken, queue, limit, limit).await;
        assert_eq!(ended.unwrap_err().kind(), io::ErrorKind::ConnectionReset);
        assert_eq!(done.await, Ok(false));
    }
}
