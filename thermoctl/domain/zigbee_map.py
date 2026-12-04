"""Zigbee network map: tolerant parsing of the Zigbee2MQTT answer and its evaluation.

Zigbee2MQTT answers `bridge/request/networkmap` (type `raw`) on
`bridge/response/networkmap`. Pure functions plus one in-memory state object
(`ZigbeeMapState`); no database, no MQTT. The mapping of nodes onto thermoctl devices and
rooms happens in the endpoint.

Zigbee2MQTT reports only `linkquality` (LQI, 0-255), no RSSI.

Contract of `GET /ui-api/zigbee-map` (state part): `state` is `none | requested | ok |
error`. After `REQUEST_WINDOW_S` without an answer a request no longer counts as
`requested`; with an old map `state` is then `ok` again. `request_timed_out` (bool) is true
exactly while `requested_at` is set, older than `REQUEST_WINDOW_S` and no answer (map or
error) arrived since -- so the UI can tell "old map, refresh failed" from "old map, fine".
`error_source` says who produced `error`: `zigbee2mqtt` (its raw text, `error` may be null when
it sent none) or `thermoctl` (thermoctl discarded the answer itself, e.g. `TOO_LARGE_MESSAGE`);
null without an error. The UI must not present thermoctl's own text as a Zigbee2MQTT message.
`error_code` is a stable machine code for thermoctl's own errors (`TOO_LARGE_CODE` for every size
limit), null otherwise; clients switch on it, never on the wording of `error`.
"""

import json
import logging
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from thermoctl.config import Settings
from thermoctl.db.base import utcnow

log = logging.getLogger(__name__)

WEAK_BELOW = 60
GOOD_FROM = 130
MIN_INTERVAL_S = 300
REQUEST_WINDOW_S = 180
REPEATER_HINT = "Repeater nötig?"
# Hard limits against a hostile or broken answer (anyone who may publish on the response
# topic can feed this process). Beyond them the WHOLE answer is discarded -- a cut map
# would look complete. A discarded answer becomes state `error`; the old map stays.
MAX_PAYLOAD_BYTES = 1024 * 1024  # 1 MiB; a real map of a large home is far below
MAX_NODES = 500  # Zigbee networks rarely exceed a few hundred devices
MAX_LINKS = 5000  # raw links, both directions counted
MAX_TEXT_LENGTH = 191  # friendlyName, manufacturer, model, IEEE address: longer is cut
TOO_LARGE_MESSAGE = "Antwort zu groß"
TOO_LARGE_CODE = "response_too_large"  # stable code for clients; the text may change
REQUEST_PAYLOAD = '{"type":"raw","routes":false}'

Kind = Literal["coordinator", "router", "end_device"]
Quality = Literal["good", "fair", "weak"]
Status = Literal["none", "requested", "ok", "error"]
ErrorSource = Literal["zigbee2mqtt", "thermoctl"]

_KINDS: dict[str, Kind] = {"Coordinator": "coordinator", "Router": "router"}


@dataclass(frozen=True)
class MapNode:
    id: str
    name: str
    kind: Kind
    network_address: int | None
    manufacturer: str | None
    model: str | None
    last_seen: datetime | None  # UTC, timezone-aware
    depth: int | None
    best_lqi: int | None
    weak: bool
    hint: str | None


@dataclass(frozen=True)
class MapLink:
    source: str
    target: str
    lqi: int
    lqi_forward: int | None
    lqi_reverse: int | None
    quality: Quality
    depth: int | None  # of the deeper end; None if either end is unreachable


@dataclass(frozen=True)
class Summary:
    nodes: int
    routers: int
    end_devices: int
    links: int
    weak_links: int
    weak_nodes: int


@dataclass(frozen=True)
class NetworkMap:
    nodes: tuple[MapNode, ...]
    links: tuple[MapLink, ...]
    summary: Summary


@dataclass(frozen=True)
class ZigbeeMapError:
    # Raw text of Zigbee2MQTT (None if it sent none) or thermoctl's own (`source="thermoctl"`).
    message: str | None
    source: ErrorSource = "zigbee2mqtt"
    code: str | None = None  # stable code of thermoctl's own errors, e.g. `TOO_LARGE_CODE`


@dataclass(frozen=True)
class MapSource:
    """Where the map comes from: the Zigbee2MQTT of this installation (primary broker) or an
    external one. Only the host name of an external broker, never port, user or password."""

    kind: Literal["local", "external"]
    host: str | None


def map_source(settings: Settings) -> MapSource:
    """The source `request_map` asks: an external Zigbee2MQTT replaces the local one."""
    if settings.z2m_external_host is not None:
        return MapSource("external", settings.z2m_external_host)
    return MapSource("local", None)


def quality_of(lqi: int) -> Quality:
    if lqi < WEAK_BELOW:
        return "weak"
    return "fair" if lqi < GOOD_FROM else "good"


def is_weak(kind: Kind, best_lqi: int | None) -> bool:
    return kind != "coordinator" and (best_lqi is None or best_lqi < WEAK_BELOW)


def hint_for(kind: Kind, best_lqi: int | None) -> str | None:
    return REPEATER_HINT if best_lqi is not None and is_weak(kind, best_lqi) else None


def _text(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()[:MAX_TEXT_LENGTH]


def _int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return value if isinstance(value, int) else None


def _lqi(raw: dict[str, Any]) -> int | None:
    for key in ("linkquality", "lqi"):
        value = _int(raw.get(key))
        if value is not None and 0 <= value <= 255:
            return value
    return None


def _endpoint(raw: dict[str, Any], side: str) -> str | None:
    nested = raw.get(side)
    if isinstance(nested, dict) and (found := _text(nested.get("ieeeAddr"))):
        return found
    return _text(raw.get(f"{side}IeeeAddr"))


def _last_seen(value: object) -> datetime | None:
    millis = _int(value)
    if millis is None:
        return None
    try:
        return datetime.fromtimestamp(millis / 1000, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None


def _too_large() -> ZigbeeMapError:
    """One of the size limits (`MAX_*`) is exceeded; thermoctl discards the whole answer."""
    return ZigbeeMapError(TOO_LARGE_MESSAGE, source="thermoctl", code=TOO_LARGE_CODE)


def parse_response(payload: bytes) -> NetworkMap | ZigbeeMapError | None:
    """Reads an answer; `None` if it is unusable (no valid JSON or no node list).

    Over a size limit (`MAX_*`) the answer is a `ZigbeeMapError`. Deeply nested JSON ends in
    `RecursionError` inside `json.loads` (bounded by the 1 MiB cap) and counts as unusable.
    """
    if len(payload) > MAX_PAYLOAD_BYTES:
        return _too_large()
    try:
        data = json.loads(payload)
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    if data.get("status") == "error":
        return ZigbeeMapError(_text(data.get("error")))
    value = data.get("data")
    value = value.get("value") if isinstance(value, dict) else None
    if not isinstance(value, dict) or not isinstance(value.get("nodes"), list):
        return None
    raw_links = value.get("links")
    if len(value["nodes"]) > MAX_NODES or (
        isinstance(raw_links, list) and len(raw_links) > MAX_LINKS
    ):
        return _too_large()
    return _evaluate(value["nodes"], raw_links if isinstance(raw_links, list) else [])


def _evaluate(raw_nodes: list[Any], raw_links: list[Any]) -> NetworkMap:
    heads: dict[str, tuple[str, Kind, dict[str, Any]]] = {}
    for raw in raw_nodes:
        if not isinstance(raw, dict) or (ident := _text(raw.get("ieeeAddr"))) is None:
            continue
        kind = _KINDS.get(str(raw.get("type")), "end_device")
        heads.setdefault(ident, (_text(raw.get("friendlyName")) or ident, kind, raw))

    # Undirected pairs: key -> [orientation (a, b), a->b, b->a]
    pairs: dict[frozenset[str], list[Any]] = {}
    for raw in raw_links:
        if not isinstance(raw, dict):
            continue
        a, b, lqi = _endpoint(raw, "source"), _endpoint(raw, "target"), _lqi(raw)
        if a is None or b is None or a == b or lqi is None or a not in heads or b not in heads:
            continue
        entry = pairs.setdefault(frozenset((a, b)), [(a, b), None, None])
        slot = 1 if entry[0] == (a, b) else 2
        entry[slot] = lqi if entry[slot] is None else min(entry[slot], lqi)

    neighbours: dict[str, set[str]] = {ident: set() for ident in heads}
    for a, b in (entry[0] for entry in pairs.values()):
        neighbours[a].add(b)
        neighbours[b].add(a)
    depth = _depths(heads, neighbours)

    best: dict[str, int] = {}
    links: list[MapLink] = []
    for (a, b), forward, reverse in pairs.values():
        lqi = min(v for v in (forward, reverse) if v is not None)
        for ident in (a, b):
            best[ident] = max(best.get(ident, 0), lqi)
        da, db = depth.get(a), depth.get(b)
        links.append(
            MapLink(a, b, lqi, forward, reverse, quality_of(lqi),
                    max(da, db) if da is not None and db is not None else None)
        )

    nodes = tuple(
        MapNode(
            id=ident, name=name, kind=kind,
            network_address=_int(raw.get("networkAddress")),
            manufacturer=_text(raw.get("manufacturerName")), model=_text(raw.get("modelID")),
            last_seen=_last_seen(raw.get("lastSeen")), depth=depth.get(ident),
            best_lqi=best.get(ident),
            # Ohne Pfad zum Koordinator ist ein Gerät schwach, egal welcher LQI (Legende, Fleet).
            weak=is_weak(kind, best.get(ident)) or (kind != "coordinator" and ident not in depth),
            hint=hint_for(kind, best.get(ident)),
        )
        for ident, (name, kind, raw) in heads.items()
    )
    summary = Summary(
        nodes=len(nodes),
        routers=sum(n.kind == "router" for n in nodes),
        end_devices=sum(n.kind == "end_device" for n in nodes),
        links=len(links),
        weak_links=sum(link.quality == "weak" for link in links),
        weak_nodes=sum(n.weak for n in nodes),
    )
    return NetworkMap(nodes, tuple(links), summary)


def _depths(
    heads: dict[str, tuple[str, Kind, dict[str, Any]]], neighbours: dict[str, set[str]]
) -> dict[str, int]:
    """Hops to the coordinator (breadth-first over the merged links)."""
    depth = {ident: 0 for ident, (_n, kind, _r) in heads.items() if kind == "coordinator"}
    queue = deque(depth)
    while queue:
        current = queue.popleft()
        for other in sorted(neighbours[current]):
            if other not in depth:
                depth[other] = depth[current] + 1
                queue.append(other)
    return depth


class ZigbeeMapState:
    """In-memory state of the map per process: last valid map, request, last error."""

    def __init__(self, clock: Callable[[], datetime] = utcnow) -> None:
        self._clock = clock
        self.snapshot: NetworkMap | None = None
        self.taken_at: datetime | None = None
        self.requested_at: datetime | None = None
        self.error: str | None = None
        self.error_source: ErrorSource | None = None  # set exactly while there is an error
        self.error_code: str | None = None
        self._error_at: datetime | None = None

    def mark_requested(self) -> datetime | None:
        """Starts the throttle; returns the previous request time for `restore_request`."""
        previous = self.requested_at
        self.requested_at = self._clock()
        return previous

    def restore_request(self, previous: datetime | None) -> None:
        """Takes a request back that could not be sent (so it does not throttle)."""
        self.requested_at = previous

    def accept(self, payload: bytes) -> bool:
        """Takes an answer over; `False` (state untouched) if it is unusable."""
        parsed = parse_response(payload)
        now = self._clock()
        if isinstance(parsed, NetworkMap):
            self.snapshot, self.taken_at = parsed, now
            self.error = self.error_source = self.error_code = self._error_at = None
            return True
        if isinstance(parsed, ZigbeeMapError):
            if parsed.source == "thermoctl":
                log.warning(
                    "Zigbee-Netzkarte: Antwort über den Grenzen, verworfen",
                    extra={"bytes": len(payload)},
                )
            self.error, self.error_source = parsed.message, parsed.source
            self.error_code, self._error_at = parsed.code, now
            return True
        return False

    @property
    def next_request_at(self) -> datetime | None:
        if self.requested_at is None:
            return None
        return self.requested_at + timedelta(seconds=MIN_INTERVAL_S)

    def retry_after_s(self) -> int:
        """Seconds until the next request is allowed (0 if allowed now)."""
        due = self.next_request_at
        if due is None:
            return 0
        remaining = (due - self._clock()).total_seconds()
        return max(0, int(-(-remaining // 1)))

    def _unanswered(self, asked: datetime) -> bool:
        """No answer (map or error) arrived since the request at `asked`."""
        answered = max((t for t in (self.taken_at, self._error_at) if t), default=None)
        return answered is None or answered < asked

    def request_timed_out(self) -> bool:
        """The last request got no answer within `REQUEST_WINDOW_S`.

        `status()` falls back to `ok` (old map) or `none` after the window; this flag is how
        the caller still learns that the refresh itself failed.
        """
        asked = self.requested_at
        if asked is None or not self._unanswered(asked):
            return False
        return (self._clock() - asked).total_seconds() >= REQUEST_WINDOW_S

    def status(self) -> Status:
        asked = self.requested_at
        if (
            asked is not None
            and (self._clock() - asked).total_seconds() < REQUEST_WINDOW_S
            and self._unanswered(asked)
        ):
            return "requested"
        if self.error_source is not None:
            return "error"
        return "ok" if self.snapshot is not None else "none"


def zigbee_map_state(app: Any) -> ZigbeeMapState:
    """The process-wide state on `app.state`; created on first use.

    `_lifespan` creates it at startup, but a `TestClient` used without a `with` block (the
    test suite) never runs the lifespan -- the endpoint must work there as well.
    """
    state = getattr(app.state, "zigbee_map", None)
    if not isinstance(state, ZigbeeMapState):
        state = app.state.zigbee_map = ZigbeeMapState()
    return state
