//! The Zigbee network map (`domain/zigbee_map.py`): parsing Zigbee2MQTT's answer and the state
//! of one request. No clock and no network of its own.

use std::collections::{BTreeMap, BTreeSet, VecDeque};

use jiff::{SignedDuration, Timestamp};
use serde::Serialize;
use serde_json::{Map, Value};

pub const WEAK_BELOW: i64 = 60;
pub const GOOD_FROM: i64 = 130;
pub const MIN_INTERVAL_S: i64 = 300;
pub const REQUEST_WINDOW_S: i64 = 180;
pub const REPEATER_HINT: &str = "Repeater nötig?";
// Beyond these the whole answer is discarded: a cut map would look complete.
pub const MAX_PAYLOAD_BYTES: usize = 1024 * 1024;
pub const MAX_NODES: usize = 500;
pub const MAX_LINKS: usize = 5000;
const MAX_TEXT_LENGTH: usize = 191;
pub const TOO_LARGE_MESSAGE: &str = "Antwort zu groß";
pub const TOO_LARGE_CODE: &str = "response_too_large";
pub const REQUEST_PAYLOAD: &str = r#"{"type":"raw","routes":false}"#;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Kind {
    Coordinator,
    Router,
    EndDevice,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Quality {
    Good,
    Fair,
    Weak,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Status {
    None,
    Requested,
    Ok,
    Error,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum ErrorSource {
    Zigbee2mqtt,
    Thermoctl,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Node {
    pub id: String,
    pub name: String,
    pub kind: Kind,
    pub network_address: Option<i64>,
    pub manufacturer: Option<String>,
    pub model: Option<String>,
    pub last_seen: Option<Timestamp>,
    pub depth: Option<i64>,
    pub best_lqi: Option<i64>,
    pub weak: bool,
    pub hint: Option<&'static str>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Link {
    pub source: String,
    pub target: String,
    pub lqi: i64,
    pub lqi_forward: Option<i64>,
    pub lqi_reverse: Option<i64>,
    pub quality: Quality,
    pub depth: Option<i64>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct Summary {
    pub nodes: usize,
    pub routers: usize,
    pub end_devices: usize,
    pub links: usize,
    pub weak_links: usize,
    pub weak_nodes: usize,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct NetworkMap {
    pub nodes: Vec<Node>,
    pub links: Vec<Link>,
    pub summary: Summary,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct MapError {
    pub message: Option<String>,
    pub source: ErrorSource,
    pub code: Option<&'static str>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Response {
    Map(NetworkMap),
    Error(MapError),
}

pub fn quality_of(lqi: i64) -> Quality {
    match lqi {
        _ if lqi < WEAK_BELOW => Quality::Weak,
        _ if lqi < GOOD_FROM => Quality::Fair,
        _ => Quality::Good,
    }
}

fn is_weak(kind: Kind, best: Option<i64>) -> bool {
    kind != Kind::Coordinator && best.is_none_or(|lqi| lqi < WEAK_BELOW)
}

fn text(value: Option<&Value>) -> Option<String> {
    // Python's `str.strip` also takes the four separator controls.
    let trimmed = value?
        .as_str()?
        .trim_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c));
    (!trimmed.is_empty()).then(|| trimmed.chars().take(MAX_TEXT_LENGTH).collect())
}

/// An integer or a float without a fraction; booleans are none.
fn integer(value: Option<&Value>) -> Option<i64> {
    let number = value?.as_number()?;
    number.as_i64().or_else(|| {
        let float = number.as_f64()?;
        (float.fract() == 0.0 && float.abs() < 9e18).then_some(float as i64)
    })
}

fn lqi(raw: &Map<String, Value>) -> Option<i64> {
    ["linkquality", "lqi"]
        .iter()
        .filter_map(|key| integer(raw.get(*key)))
        .find(|value| (0..=255).contains(value))
}

fn endpoint(raw: &Map<String, Value>, side: &str) -> Option<String> {
    let nested = raw.get(side).and_then(Value::as_object);
    nested
        .and_then(|n| text(n.get("ieeeAddr")))
        .or_else(|| text(raw.get(&format!("{side}IeeeAddr"))))
}

fn last_seen(value: Option<&Value>) -> Option<Timestamp> {
    let moment = Timestamp::from_millisecond(integer(value)?).ok()?;
    // Python's datetime covers the years 1 to 9999; jiff ends about a day earlier, which
    // drops the time for such a value instead.
    let year = moment.to_zoned(jiff::tz::TimeZone::UTC).year();
    (1..=9999).contains(&year).then_some(moment)
}

fn too_large() -> Response {
    Response::Error(MapError {
        message: Some(TOO_LARGE_MESSAGE.to_owned()),
        source: ErrorSource::Thermoctl,
        code: Some(TOO_LARGE_CODE),
    })
}

/// `None`: unusable.
pub fn parse_response(payload: &[u8]) -> Option<Response> {
    if payload.len() > MAX_PAYLOAD_BYTES {
        return Some(too_large());
    }
    let data: Value = serde_json::from_slice(payload).ok()?;
    let data = data.as_object()?;
    if data.get("status").and_then(Value::as_str) == Some("error") {
        return Some(Response::Error(MapError {
            message: text(data.get("error")),
            source: ErrorSource::Zigbee2mqtt,
            code: None,
        }));
    }
    let value = data.get("data")?.as_object()?.get("value")?.as_object()?;
    let nodes = value.get("nodes")?.as_array()?;
    let links = value
        .get("links")
        .and_then(Value::as_array)
        .map_or(&[][..], Vec::as_slice);
    if nodes.len() > MAX_NODES || links.len() > MAX_LINKS {
        return Some(too_large());
    }
    Some(Response::Map(evaluate(nodes, links)))
}

struct Head<'a> {
    id: String,
    name: String,
    kind: Kind,
    raw: &'a Map<String, Value>,
}

struct Pair {
    a: usize,
    b: usize,
    forward: Option<i64>,
    reverse: Option<i64>,
}

fn evaluate(raw_nodes: &[Value], raw_links: &[Value]) -> NetworkMap {
    let mut heads: Vec<Head<'_>> = Vec::new();
    let mut index: BTreeMap<String, usize> = BTreeMap::new();
    for raw in raw_nodes.iter().filter_map(Value::as_object) {
        let Some(id) = text(raw.get("ieeeAddr")) else {
            continue;
        };
        if index.contains_key(&id) {
            continue;
        }
        let kind = match raw.get("type").and_then(Value::as_str) {
            Some("Coordinator") => Kind::Coordinator,
            Some("Router") => Kind::Router,
            _ => Kind::EndDevice,
        };
        let name = text(raw.get("friendlyName")).unwrap_or_else(|| id.clone());
        index.insert(id.clone(), heads.len());
        heads.push(Head {
            id,
            name,
            kind,
            raw,
        });
    }

    // Undirected pairs in the order of their first link, oriented as that one.
    let mut pairs: Vec<Pair> = Vec::new();
    let mut by_ends: BTreeMap<(usize, usize), usize> = BTreeMap::new();
    for raw in raw_links.iter().filter_map(Value::as_object) {
        let ends = (endpoint(raw, "source"), endpoint(raw, "target"), lqi(raw));
        let (Some(a), Some(b), Some(quality)) = ends else {
            continue;
        };
        let (Some(&a), Some(&b)) = (index.get(&a), index.get(&b)) else {
            continue;
        };
        if a == b {
            continue;
        }
        let at = *by_ends.entry((a.min(b), a.max(b))).or_insert_with(|| {
            pairs.push(Pair {
                a,
                b,
                forward: None,
                reverse: None,
            });
            pairs.len() - 1
        });
        let pair = &mut pairs[at];
        let slot = if pair.a == a {
            &mut pair.forward
        } else {
            &mut pair.reverse
        };
        *slot = Some(slot.map_or(quality, |old| old.min(quality)));
    }

    let mut neighbours = vec![BTreeSet::new(); heads.len()];
    for pair in &pairs {
        neighbours[pair.a].insert(pair.b);
        neighbours[pair.b].insert(pair.a);
    }
    let mut depth: Vec<Option<i64>> = heads
        .iter()
        .map(|h| (h.kind == Kind::Coordinator).then_some(0))
        .collect();
    let mut queue: VecDeque<usize> = (0..heads.len()).filter(|i| depth[*i].is_some()).collect();
    while let Some(current) = queue.pop_front() {
        let next = depth[current].map(|d| d + 1);
        for &other in &neighbours[current] {
            if depth[other].is_none() {
                depth[other] = next;
                queue.push_back(other);
            }
        }
    }

    let mut best: Vec<Option<i64>> = vec![None; heads.len()];
    let links: Vec<Link> = pairs
        .iter()
        .filter_map(|pair| {
            let quality = pair.forward.into_iter().chain(pair.reverse).min()?;
            for end in [pair.a, pair.b] {
                best[end] = Some(best[end].unwrap_or(0).max(quality));
            }
            Some(Link {
                source: heads[pair.a].id.clone(),
                target: heads[pair.b].id.clone(),
                lqi: quality,
                lqi_forward: pair.forward,
                lqi_reverse: pair.reverse,
                quality: quality_of(quality),
                depth: depth[pair.a].zip(depth[pair.b]).map(|(a, b)| a.max(b)),
            })
        })
        .collect();

    let nodes: Vec<Node> = heads
        .iter()
        .enumerate()
        .map(|(i, head)| Node {
            id: head.id.clone(),
            name: head.name.clone(),
            kind: head.kind,
            network_address: integer(head.raw.get("networkAddress")),
            manufacturer: text(head.raw.get("manufacturerName")),
            model: text(head.raw.get("modelID")),
            last_seen: last_seen(head.raw.get("lastSeen")),
            depth: depth[i],
            best_lqi: best[i],
            // Without a path to the coordinator a device is weak whatever its quality.
            weak: is_weak(head.kind, best[i])
                || (head.kind != Kind::Coordinator && depth[i].is_none()),
            hint: (best[i].is_some() && is_weak(head.kind, best[i])).then_some(REPEATER_HINT),
        })
        .collect();
    let summary = Summary {
        nodes: nodes.len(),
        routers: nodes.iter().filter(|n| n.kind == Kind::Router).count(),
        end_devices: nodes.iter().filter(|n| n.kind == Kind::EndDevice).count(),
        links: links.len(),
        weak_links: links.iter().filter(|l| l.quality == Quality::Weak).count(),
        weak_nodes: nodes.iter().filter(|n| n.weak).count(),
    };
    NetworkMap {
        nodes,
        links,
        summary,
    }
}

/// The last valid map, the pending request and the last error of one process.
#[derive(Debug, Default)]
pub struct MapState {
    pub snapshot: Option<NetworkMap>,
    pub taken_at: Option<Timestamp>,
    pub requested_at: Option<Timestamp>,
    pub error: Option<MapError>,
    error_at: Option<Timestamp>,
}

impl MapState {
    /// Starts the throttle; returns the previous request time for `restore_request`.
    pub fn mark_requested(&mut self, now: Timestamp) -> Option<Timestamp> {
        self.requested_at.replace(now)
    }

    /// Takes a request back that could not be sent.
    pub fn restore_request(&mut self, previous: Option<Timestamp>) {
        self.requested_at = previous;
    }

    /// `false` (state untouched) if the answer is unusable.
    pub fn accept(&mut self, payload: &[u8], now: Timestamp) -> bool {
        match parse_response(payload) {
            Some(Response::Map(map)) => {
                self.snapshot = Some(map);
                self.taken_at = Some(now);
                self.error = None;
                self.error_at = None;
                true
            }
            Some(Response::Error(error)) => {
                self.error = Some(error);
                self.error_at = Some(now);
                true
            }
            None => false,
        }
    }

    pub fn next_request_at(&self) -> Option<Timestamp> {
        self.requested_at.map(|at| {
            at.saturating_add(SignedDuration::from_secs(MIN_INTERVAL_S))
                .unwrap_or(at)
        })
    }

    pub fn retry_after_s(&self, now: Timestamp) -> i64 {
        let Some(due) = self.next_request_at() else {
            return 0;
        };
        let remaining = due.duration_since(now);
        let whole = remaining.as_secs() + i64::from(remaining.subsec_nanos() > 0);
        whole.max(0)
    }

    fn unanswered(&self, asked: Timestamp) -> bool {
        self.taken_at
            .max(self.error_at)
            .is_none_or(|answered| answered < asked)
    }

    fn overdue(asked: Timestamp, now: Timestamp) -> bool {
        now.duration_since(asked) >= SignedDuration::from_secs(REQUEST_WINDOW_S)
    }

    pub fn request_timed_out(&self, now: Timestamp) -> bool {
        self.requested_at
            .is_some_and(|asked| self.unanswered(asked) && Self::overdue(asked, now))
    }

    pub fn status(&self, now: Timestamp) -> Status {
        if self
            .requested_at
            .is_some_and(|asked| !Self::overdue(asked, now) && self.unanswered(asked))
        {
            Status::Requested
        } else if self.error.is_some() {
            Status::Error
        } else if self.snapshot.is_some() {
            Status::Ok
        } else {
            Status::None
        }
    }
}
