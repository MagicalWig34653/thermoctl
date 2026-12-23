//! The messages of the local Matter bridge (`domain/matter_bridge.py`): one command line over a
//! Unix socket, one JSON line back. Pairing codes never appear in `Debug` or errors.

use std::fmt;
use std::io::{ErrorKind, Read, Write as _};
use std::os::fd::OwnedFd;
use std::os::unix::net::UnixStream;
use std::path::Path;
use std::time::{Duration, Instant};

use serde::Serialize;
use serde_json::{Map, Value};
use socket2::{Domain, SockAddr, Socket, Type};

use crate::secret::Secret;

pub const TIMEOUT: Duration = Duration::from_secs(2);
/// Removing fabrics and opening a window take longer than a status read.
pub const CHANGE_TIMEOUT: Duration = Duration::from_secs(20);
const MAX_ERROR_TEXT: usize = 500;
const MAX_REPLY: usize = 1024 * 1024;
const MAX_START_ERROR: u64 = 64 * 1024;

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Zone {
    pub id: i64,
    pub name: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Fabric {
    pub index: i64,
    pub label: String,
    pub vendor_id: i64,
    pub vendor_name: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Window {
    pub open: bool,
    pub kind: Option<String>,
    pub expires_at: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Pairing {
    pub qr: Secret,
    pub manual: Secret,
}

impl Pairing {
    /// `1234-567-8901`
    pub fn manual_code(&self) -> String {
        let digits = self.manual.expose();
        match (digits.get(..4), digits.get(4..7), digits.get(7..)) {
            (Some(a), Some(b), Some(c)) => format!("{a}-{b}-{c}"),
            _ => digits.to_owned(),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Entity {
    pub function: String,
    pub zone_id: Option<i64>,
    pub name: String,
}

/// The status line of the bridge, also the answer to a change.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Status {
    pub online: bool,
    pub mqtt_connected: bool,
    pub port: u16,
    pub zones: Vec<Zone>,
    pub commissioned: bool,
    pub fabrics: Vec<Fabric>,
    pub window: Window,
    pub pairing: Option<Pairing>,
    /// `None`: an older bridge does not report them.
    pub entities: Option<Vec<Entity>>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum BridgeError {
    /// Off, or the socket does not answer.
    Unreachable,
    /// The command went out; whether it ran is unknown.
    Timeout,
    /// The bridge refused, or answered something invalid.
    Command(String),
}

impl fmt::Display for BridgeError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Unreachable => f.write_str("matter bridge unreachable"),
            Self::Timeout => f.write_str("matter bridge did not answer in time"),
            Self::Command(code) => f.write_str(code),
        }
    }
}

impl std::error::Error for BridgeError {}

fn string(map: &Map<String, Value>, key: &str) -> Option<String> {
    map.get(key)?.as_str().map(str::to_owned)
}

/// Required, but may be `null`.
fn nullable(map: &Map<String, Value>, key: &str) -> Option<Option<String>> {
    match map.get(key)? {
        Value::Null => Some(None),
        Value::String(text) => Some(Some(text.clone())),
        _ => None,
    }
}

/// pydantic compares a `Literal` with `==`, so `1`, `1.0` and `true` are one value.
fn literal(map: &Map<String, Value>, key: &str, expected: u8) -> bool {
    match map.get(key) {
        Some(Value::Bool(value)) => u8::from(*value) == expected,
        Some(Value::Number(number)) => number.as_f64() == Some(f64::from(expected)),
        _ => false,
    }
}

fn integer(map: &Map<String, Value>, key: &str) -> Option<i64> {
    map.get(key)?.as_i64()
}

fn boolean(map: &Map<String, Value>, key: &str) -> Option<bool> {
    map.get(key)?.as_bool()
}

fn list<T>(
    map: &Map<String, Value>,
    key: &str,
    item: impl Fn(&Map<String, Value>) -> Option<T>,
) -> Option<Vec<T>> {
    map.get(key)?
        .as_array()?
        .iter()
        .map(|value| item(value.as_object()?))
        .collect()
}

/// `^[a-z][a-z_]{0,63}$`
fn is_code(text: &str) -> bool {
    text.len() <= 64
        && text.starts_with(|c: char| c.is_ascii_lowercase())
        && text.bytes().all(|b| b.is_ascii_lowercase() || b == b'_')
}

fn pairing(map: &Map<String, Value>) -> Option<Option<Pairing>> {
    let value = map.get("pairing")?;
    if value.is_null() {
        return Some(None);
    }
    let value = value.as_object()?;
    let qr = string(value, "qrPairingCode")?;
    let manual = string(value, "manualPairingCode")?;
    let valid = qr.starts_with("MT:")
        && qr.len() > 3
        && !qr.contains('\n')
        && manual.len() == 11
        && manual.bytes().all(|b| b.is_ascii_digit());
    valid.then(|| {
        Some(Pairing {
            qr: Secret::new(qr),
            manual: Secret::new(manual),
        })
    })
}

fn parse_status(map: &Map<String, Value>) -> Option<Status> {
    if !literal(map, "ok", 1) || !literal(map, "version", 1) {
        return None;
    }
    let port = u16::try_from(integer(map, "port")?)
        .ok()
        .filter(|p| *p >= 1)?;
    let window = map.get("window")?.as_object()?;
    let kind = nullable(window, "kind")?;
    if !matches!(kind.as_deref(), None | Some("initial" | "additional")) {
        return None;
    }
    let entities = match map.get("entities") {
        None | Some(Value::Null) => None,
        Some(_) => Some(list(map, "entities", |e| {
            let zone_id = match e.get("zoneId")? {
                Value::Null => None,
                value => Some(value.as_i64()?),
            };
            Some(Entity {
                function: string(e, "function").filter(|f| is_code(f))?,
                zone_id,
                name: string(e, "name")?,
            })
        })?),
    };
    Some(Status {
        online: boolean(map, "online")?,
        mqtt_connected: boolean(map, "mqttConnected")?,
        port,
        zones: list(map, "zones", |z| {
            Some(Zone {
                id: integer(z, "id")?,
                name: string(z, "name")?,
            })
        })?,
        commissioned: boolean(map, "commissioned")?,
        fabrics: list(map, "fabrics", |f| {
            Some(Fabric {
                index: integer(f, "index")?,
                label: string(f, "label")?,
                vendor_id: integer(f, "vendorId")?,
                vendor_name: nullable(f, "vendorName")?,
            })
        })?,
        window: Window {
            open: boolean(window, "open")?,
            kind,
            expires_at: nullable(window, "expiresAt")?,
        },
        pairing: pairing(map)?,
        entities,
    })
}

/// The answer to a command. An invalid line gives `failed_code`; nothing of it is repeated.
pub fn parse_reply(reply: &[u8], failed_code: &str) -> Result<Status, BridgeError> {
    let failed = || BridgeError::Command(failed_code.to_owned());
    let value: Value = serde_json::from_slice(reply).map_err(|_| failed())?;
    let map = value.as_object().ok_or_else(failed)?;
    if let Some(status) = parse_status(map) {
        return Ok(status);
    }
    let refused = literal(map, "ok", 0)
        .then(|| string(map, "error"))
        .flatten()
        .filter(|code| is_code(code));
    Err(refused.map_or_else(failed, BridgeError::Command))
}

/// Removes pairing data from diagnosis and audit texts.
pub fn redact_pairing(text: &str) -> String {
    let chars: Vec<char> = text.chars().collect();
    let digit = |i: usize| chars.get(i).is_some_and(|c| c.is_numeric());
    let digits = |from: usize, n: usize| (from..from + n).all(digit);
    let mut out = String::new();
    let mut i = 0;
    while i < chars.len() {
        // `MT:` and everything up to the next space.
        let prefix: String = chars[i..chars.len().min(i + 3)].iter().collect();
        if prefix.eq_ignore_ascii_case("mt:")
            && chars.get(i + 3).is_some_and(|c| !c.is_whitespace())
        {
            i += 3;
            while chars.get(i).is_some_and(|c| !c.is_whitespace()) {
                i += 1;
            }
            out.push_str("***");
            continue;
        }
        let gap = |at: usize| matches!(chars.get(at), Some('-' | ' '));
        if digits(i, 4) && gap(i + 4) && digits(i + 5, 3) && gap(i + 8) && digits(i + 9, 4) {
            i += 13;
            out.push_str("***");
            continue;
        }
        if digits(i, 8) {
            while digit(i) {
                i += 1;
            }
            out.push_str("***");
            continue;
        }
        out.push(chars[i]);
        i += 1;
    }
    out
}

/// The message of `last-error.json`, without pairing data.
pub fn start_error(directory: &Path) -> Option<String> {
    let file = std::fs::File::open(directory.join("last-error.json")).ok()?;
    let mut data = Vec::new();
    file.take(MAX_START_ERROR + 1).read_to_end(&mut data).ok()?;
    if data.len() as u64 > MAX_START_ERROR {
        return None;
    }
    let value: Value = serde_json::from_slice(&data).ok()?;
    let message = value.get("message")?.as_str()?;
    Some(
        redact_pairing(message)
            .chars()
            .take(MAX_ERROR_TEXT)
            .collect(),
    )
}

/// `MATTER_BRIDGE_MATTER_PORT`, if it names a port.
pub fn port_from(value: &str) -> Option<u16> {
    if value.is_empty() || !value.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    let digits = value.trim_start_matches('0');
    (digits.len() <= 5)
        .then(|| digits.parse().ok())
        .flatten()
        .filter(|p| *p >= 1)
}

/// A connect that does not wait: Linux would hold the caller while the queue of a hanging
/// bridge is full. A local socket is never "in progress", so any error is final.
fn connect(path: &Path) -> std::io::Result<UnixStream> {
    let socket = Socket::new(Domain::UNIX, Type::STREAM, None)?;
    socket.set_nonblocking(true)?;
    socket.connect(&SockAddr::unix(path)?)?;
    socket.set_nonblocking(false)?;
    Ok(UnixStream::from(OwnedFd::from(socket)))
}

fn read_line(path: &Path, command: &str, timeout: Duration) -> Result<Vec<u8>, ReadError> {
    let deadline = Instant::now() + timeout;
    let remaining = || {
        deadline
            .checked_duration_since(Instant::now())
            .filter(|d| !d.is_zero())
    };
    let mut stream = connect(path).map_err(|_| ReadError::Unreachable)?;
    let budget = remaining().ok_or(ReadError::Unreachable)?;
    stream
        .set_write_timeout(Some(budget.min(TIMEOUT)))
        .map_err(|_| ReadError::Unreachable)?;
    stream
        .write_all(format!("{command}\n").as_bytes())
        .map_err(|_| ReadError::Unreachable)?;
    let mut reply = Vec::new();
    let mut chunk = [0u8; 4096];
    loop {
        let budget = remaining().ok_or(ReadError::Timeout)?;
        // macOS refuses the option once the peer has closed; then `read` cannot block either.
        match stream.set_read_timeout(Some(budget)) {
            Err(e) if e.kind() != ErrorKind::InvalidInput => return Err(ReadError::Unreachable),
            _ => {}
        }
        let room = (MAX_REPLY + 1 - reply.len()).min(chunk.len());
        let read = match stream.read(&mut chunk[..room]) {
            Ok(read) => read,
            Err(e) if matches!(e.kind(), ErrorKind::WouldBlock | ErrorKind::TimedOut) => {
                return Err(ReadError::Timeout);
            }
            Err(e) if e.kind() == ErrorKind::Interrupted => continue,
            Err(_) => return Err(ReadError::Unreachable),
        };
        if read == 0 {
            break;
        }
        reply.extend_from_slice(&chunk[..read]);
        if reply.len() > MAX_REPLY {
            return Err(ReadError::Invalid);
        }
    }
    let one_line =
        reply.last() == Some(&b'\n') && reply.iter().filter(|b| **b == b'\n').count() == 1;
    one_line.then_some(reply).ok_or(ReadError::Invalid)
}

enum ReadError {
    Unreachable,
    Timeout,
    Invalid,
}

/// Sends one command to the control socket in `storage` and reads the answer.
pub fn command(
    storage: &Path,
    command: &str,
    failed_code: &str,
    timeout: Duration,
) -> Result<Status, BridgeError> {
    match read_line(&storage.join("control.sock"), command, timeout) {
        Ok(reply) => parse_reply(&reply, failed_code),
        Err(ReadError::Unreachable) => Err(BridgeError::Unreachable),
        Err(ReadError::Timeout) => Err(BridgeError::Timeout),
        Err(ReadError::Invalid) => Err(BridgeError::Command(failed_code.to_owned())),
    }
}
