"""Zigbee-Netzkarte, reine Domäne: tolerantes Parsen, Zusammenfassen, Tiefe, Schwellen, Zustand.

Die Fixtures unter `tests/fixtures/zigbee_networkmap/` sind nach dem Format nachgebildet,
keine Aufzeichnung aus einer echten Anlage (siehe README dort).
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from thermoctl.domain import zigbee_map as zm
from thermoctl.integrations.mqtt.zigbee2mqtt import (
    MessageKind,
    TopicCut,
    request_topic,
    subscriptions,
    trim,
)

FIXTURES = Path(__file__).parent / "fixtures" / "zigbee_networkmap"


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def ieee(n: int) -> str:
    return f"0x00124b00000000{n:02x}"


# -- Topics -----------------------------------------------------------------------------


def test_response_topic_is_its_own_kind_and_subscribed() -> None:
    assert trim("zb/bridge/response/networkmap", "zb") == TopicCut(MessageKind.NETZKARTE, None)
    assert trim("a/b/bridge/response/networkmap", "a/b") == TopicCut(MessageKind.NETZKARTE, None)
    # Weder ein Gerät namens "bridge" noch eine andere Antwort wird zur Netzkarte.
    assert trim("zb/bridge/response/other", "zb").kind == MessageKind.UNBEKANNT
    assert trim("zb/bridge/request/networkmap", "zb").kind == MessageKind.UNBEKANNT
    assert "zb/bridge/response/networkmap" in subscriptions("zb/")
    assert len(subscriptions("zb")) == 5


def test_request_topic_follows_the_base() -> None:
    assert request_topic("zb/") == "zb/bridge/request/networkmap"
    assert request_topic("a/b") == "a/b/bridge/request/networkmap"


# -- Parsen und Zusammenfassen ---------------------------------------------------------------


def test_healthy_network_is_summarised() -> None:
    parsed = zm.parse_response(fixture("healthy.json"))
    assert isinstance(parsed, zm.NetworkMap)
    assert parsed.summary == zm.Summary(
        nodes=7, routers=2, end_devices=4, links=7, weak_links=0, weak_nodes=0
    )
    nodes = {n.id: n for n in parsed.nodes}
    assert nodes[ieee(1)].kind == "coordinator" and nodes[ieee(1)].depth == 0
    assert nodes[ieee(1)].last_seen is None  # Feld fehlt in der Fixture
    assert nodes[ieee(4)].name == "Küche Heizung"
    assert nodes[ieee(4)].kind == "end_device"
    assert nodes[ieee(4)].last_seen == datetime(2025, 12, 2, 1, 46, 44, tzinfo=UTC)
    assert nodes[ieee(4)].manufacturer == "Hersteller" and nodes[ieee(4)].model == "Modell4"
    assert {n.id: n.depth for n in parsed.nodes} == {
        ieee(1): 0, ieee(2): 1, ieee(3): 1, ieee(4): 2, ieee(5): 2, ieee(6): 2, ieee(7): 2,
    }
    assert {n.id: n.best_lqi for n in parsed.nodes} == {
        ieee(1): 175, ieee(2): 200, ieee(3): 140, ieee(4): 98, ieee(5): 200, ieee(6): 135,
        ieee(7): 150,
    }
    assert all(not n.weak and n.hint is None for n in parsed.nodes)


def test_both_directions_become_one_link_with_the_minimum() -> None:
    parsed = zm.parse_response(fixture("healthy.json"))
    assert isinstance(parsed, zm.NetworkMap)
    by_pair = {frozenset((link.source, link.target)): link for link in parsed.links}
    assert len(by_pair) == len(parsed.links) == 7
    both = by_pair[frozenset((ieee(1), ieee(2)))]
    # Erste gemeldete Richtung ist 2 -> 1 (180), Gegenrichtung 1 -> 2 (175).
    assert (both.source, both.target) == (ieee(2), ieee(1))
    assert (both.lqi, both.lqi_forward, both.lqi_reverse, both.quality) == (175, 180, 175, "good")
    single = by_pair[frozenset((ieee(3), ieee(1)))]
    assert (single.lqi, single.lqi_forward, single.lqi_reverse) == (140, 140, None)
    low = by_pair[frozenset((ieee(4), ieee(3)))]
    assert (low.lqi, low.lqi_forward, low.lqi_reverse, low.quality) == (98, 112, 98, "fair")
    assert by_pair[frozenset((ieee(3), ieee(2)))].quality == "fair"
    assert low.depth == 2  # tieferes Ende der Verbindung


def test_weak_end_device_and_orphan_are_flagged() -> None:
    parsed = zm.parse_response(fixture("weak_and_orphaned.json"))
    assert isinstance(parsed, zm.NetworkMap)
    assert parsed.summary == zm.Summary(
        nodes=5, routers=1, end_devices=3, links=3, weak_links=1, weak_nodes=2
    )
    nodes = {n.id: n for n in parsed.nodes}
    assert nodes[ieee(4)].best_lqi == 40 and nodes[ieee(4)].weak
    assert nodes[ieee(4)].hint == zm.REPEATER_HINT == "Repeater nötig?"
    orphan = nodes[ieee(5)]
    assert (orphan.best_lqi, orphan.depth, orphan.weak, orphan.hint) == (
        None, None, True, None,
    )
    assert not nodes[ieee(1)].weak and nodes[ieee(1)].hint is None
    assert not nodes[ieee(2)].weak and not nodes[ieee(3)].weak
    weak = [link for link in parsed.links if link.quality == "weak"]
    assert [(link.lqi, link.lqi_forward, link.lqi_reverse) for link in weak] == [(40, 40, 52)]


def test_error_response_is_recognised() -> None:
    parsed = zm.parse_response(fixture("error.json"))
    assert parsed == zm.ZigbeeMapError(
        "Failed to execute networkmap: Coordinator busy", source="zigbee2mqtt"
    )


def test_error_without_text_still_is_an_error_but_gets_no_invented_text() -> None:
    """Ohne Rohtext erfindet thermoctl keinen: Die Oberfläche zeigt sonst einen Satz von
    thermoctl als „Meldung von Zigbee2MQTT“ an."""
    parsed = zm.parse_response(b'{"status":"error","data":{}}')
    assert parsed == zm.ZigbeeMapError(None, source="zigbee2mqtt")
    state = zm.ZigbeeMapState(clock=Clock())
    assert state.accept(b'{"status":"error","data":{}}') is True
    assert state.status() == "error"
    assert state.error is None and state.error_source == "zigbee2mqtt"


def test_own_errors_name_thermoctl_as_source() -> None:
    """Grenzen überschritten: Den Fehler erzeugt thermoctl selbst, nicht Zigbee2MQTT."""
    too_big = zm.parse_response(b" " * (zm.MAX_PAYLOAD_BYTES + 1))
    assert too_big == zm.ZigbeeMapError(
        zm.TOO_LARGE_MESSAGE, source="thermoctl", code=zm.TOO_LARGE_CODE
    )
    assert zm.TOO_LARGE_CODE == "response_too_large"  # fester Code für die Oberfläche
    # Zahl der Knoten und Verbindungen: `test_node_count_limit`, `test_link_count_limit`.


def test_defective_fields_are_skipped_not_fatal() -> None:
    parsed = zm.parse_response(fixture("broken.json"))
    assert isinstance(parsed, zm.NetworkMap)
    nodes = {n.id: n for n in parsed.nodes}
    # Ohne Adresse und Nicht-Objekte entfallen; fehlender Name fällt auf die Adresse zurück.
    assert set(nodes) == {ieee(1), ieee(2), ieee(3), ieee(4)}
    assert nodes[ieee(3)].name == ieee(3) and nodes[ieee(3)].last_seen is None
    assert nodes[ieee(4)].kind == "end_device" and nodes[ieee(4)].weak
    # Brauchbar bleiben nur (2,1) und (3,2); die flache Schreibweise wird gelesen.
    rated = sorted((link.lqi, link.quality) for link in parsed.links)
    assert rated == [(75, "fair"), (130, "good")]
    assert nodes[ieee(3)].depth == 2


@pytest.mark.parametrize(
    "payload",
    [b"", b"\xff\xfe", b"nicht json", b"[]", b"null", b'"x"', b"{}", b'{"status":"ok"}',
     b'{"status":"ok","data":{"value":[]}}', b'{"status":"ok","data":{"value":{}}}',
     b'{"status":"ok","data":{"value":{"nodes":{},"links":3}}}'],
)
def test_unusable_payload_is_none(payload: bytes) -> None:
    parsed = zm.parse_response(payload)
    # Eine Antwort ohne Knotenliste ist unbrauchbar; eine leere Karte ist es nicht.
    assert parsed is None or (isinstance(parsed, zm.NetworkMap) and not parsed.nodes)
    assert not (isinstance(parsed, zm.NetworkMap) and parsed.nodes)


def test_empty_node_list_is_a_valid_empty_map() -> None:
    parsed = zm.parse_response(b'{"status":"ok","data":{"value":{"nodes":[],"links":[]}}}')
    assert isinstance(parsed, zm.NetworkMap) and parsed.summary.nodes == 0


def test_bool_and_out_of_range_lqi_are_not_numbers() -> None:
    nodes = [
        {"ieeeAddr": ieee(1), "type": "Coordinator"},
        {"ieeeAddr": ieee(2), "type": "Router"},
        {"ieeeAddr": ieee(3), "type": "Router"},
    ]
    links = [
        {"sourceIeeeAddr": ieee(2), "targetIeeeAddr": ieee(1), "linkquality": True},
        {"sourceIeeeAddr": ieee(3), "targetIeeeAddr": ieee(1), "linkquality": 300},
    ]
    payload = json.dumps(
        {"status": "ok", "data": {"value": {"nodes": nodes, "links": links}}}
    ).encode()
    parsed = zm.parse_response(payload)
    assert isinstance(parsed, zm.NetworkMap) and parsed.links == ()


# -- Schwellen --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("lqi", "quality"),
    [(0, "weak"), (59, "weak"), (60, "fair"), (129, "fair"), (130, "good"), (255, "good")],
)
def test_quality_thresholds_at_the_boundaries(lqi: int, quality: str) -> None:
    assert zm.quality_of(lqi) == quality


@pytest.mark.parametrize(("best", "weak"), [(None, True), (59, True), (60, False), (130, False)])
def test_node_weakness_boundary_and_hint(best: int | None, weak: bool) -> None:
    assert zm.is_weak("router", best) is weak
    hint = "Repeater nötig?" if weak and best is not None else None
    assert zm.hint_for("router", best) == hint
    assert zm.hint_for("end_device", best) == hint


def test_coordinator_is_never_weak() -> None:
    assert zm.is_weak("coordinator", None) is False
    assert zm.hint_for("coordinator", None) is None


def test_node_weak_when_best_link_is_the_boundary_59() -> None:
    nodes = [{"ieeeAddr": ieee(1), "type": "Coordinator"}, {"ieeeAddr": ieee(2), "type": "Router"}]
    links = [{"sourceIeeeAddr": ieee(2), "targetIeeeAddr": ieee(1), "linkquality": 59}]
    for lqi, weak in ((59, True), (60, False)):
        links[0]["linkquality"] = lqi
        body = {"status": "ok", "data": {"value": {"nodes": nodes, "links": links}}}
        parsed = zm.parse_response(json.dumps(body).encode())
        assert isinstance(parsed, zm.NetworkMap)
        assert {n.id: n.weak for n in parsed.nodes}[ieee(2)] is weak


def test_device_without_path_to_the_coordinator_is_weak_whatever_its_lqi() -> None:
    # Ein getrenntes Paar: nur untereinander verbunden (LQI 150), kein Weg zum Koordinator.
    # Die Legende sagt „kein Pfad zählt als schwach“; Fleet zählt es ebenso.
    nodes = [
        {"ieeeAddr": ieee(1), "type": "Coordinator"},
        {"ieeeAddr": ieee(2), "type": "Router"},
        {"ieeeAddr": ieee(3), "type": "Router"},
        {"ieeeAddr": ieee(4), "type": "EndDevice"},
    ]
    links = [
        {"sourceIeeeAddr": ieee(2), "targetIeeeAddr": ieee(1), "linkquality": 150},
        {"sourceIeeeAddr": ieee(4), "targetIeeeAddr": ieee(3), "linkquality": 150},
    ]
    body = {"status": "ok", "data": {"value": {"nodes": nodes, "links": links}}}
    parsed = zm.parse_response(json.dumps(body).encode())
    assert isinstance(parsed, zm.NetworkMap)
    by_id = {n.id: n for n in parsed.nodes}
    for ident in (ieee(3), ieee(4)):
        assert (by_id[ident].depth, by_id[ident].best_lqi, by_id[ident].weak) == (None, 150, True)
    assert not by_id[ieee(2)].weak and not by_id[ieee(1)].weak
    assert parsed.summary.weak_nodes == 2


# -- Zustand ------------------------------------------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 2, 5, 0, 0)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def test_state_walks_none_requested_ok() -> None:
    clock = Clock()
    state = zm.ZigbeeMapState(clock=clock)
    assert state.status() == "none" and state.snapshot is None
    assert state.retry_after_s() == 0
    state.mark_requested()
    assert state.status() == "requested"
    clock.advance(10)
    assert state.accept(fixture("healthy.json")) is True
    assert state.status() == "ok"
    assert state.taken_at == clock.now and state.error is None
    assert state.snapshot is not None and state.snapshot.summary.nodes == 7


def test_request_expires_after_180_seconds() -> None:
    clock = Clock()
    state = zm.ZigbeeMapState(clock=clock)
    state.mark_requested()
    clock.advance(179)
    assert state.status() == "requested"
    clock.advance(1)
    assert state.status() == "none"


def test_throttle_is_300_seconds() -> None:
    clock = Clock()
    state = zm.ZigbeeMapState(clock=clock)
    assert zm.MIN_INTERVAL_S == 300
    state.mark_requested()
    first = clock.now
    clock.advance(100)
    assert state.retry_after_s() == 200
    assert state.next_request_at == first + timedelta(seconds=300)
    clock.advance(199)
    assert state.retry_after_s() == 1
    clock.advance(1)
    assert state.retry_after_s() == 0


@pytest.mark.parametrize("then", ["error.json", "healthy.json"])
def test_error_code_of_a_size_error_is_reset_by_the_next_answer(then: str) -> None:
    """Der Code `response_too_large` gilt nur, solange der Größenfehler der letzte Stand ist: Eine
    folgende Fehlerantwort von Zigbee2MQTT oder eine gültige Karte setzt ihn zurück (sonst erklärte
    die Seite den Broker-Fehler als zu große Antwort)."""
    state = zm.ZigbeeMapState(clock=Clock())
    assert state.accept(b" " * (zm.MAX_PAYLOAD_BYTES + 1)) is True
    assert state.error_code == zm.TOO_LARGE_CODE
    assert state.accept(fixture(then)) is True
    assert state.error_code is None
    expected = ("zigbee2mqtt", "error") if then == "error.json" else (None, "ok")
    assert (state.error_source, state.status()) == expected


def test_error_keeps_the_older_valid_map() -> None:
    clock = Clock()
    state = zm.ZigbeeMapState(clock=clock)
    state.accept(fixture("healthy.json"))
    taken = state.taken_at
    clock.advance(400)
    state.mark_requested()
    clock.advance(5)
    assert state.accept(fixture("error.json")) is True
    assert state.status() == "error"
    assert state.error == "Failed to execute networkmap: Coordinator busy"
    assert state.error_source == "zigbee2mqtt" and state.error_code is None
    assert state.snapshot is not None and state.taken_at == taken
    clock.advance(400)
    state.mark_requested()
    state.accept(fixture("weak_and_orphaned.json"))
    assert state.status() == "ok" and state.error is None and state.error_source is None
    assert state.error_code is None


def test_broken_payload_destroys_nothing() -> None:
    clock = Clock()
    state = zm.ZigbeeMapState(clock=clock)
    state.accept(fixture("healthy.json"))
    before = (state.snapshot, state.taken_at, state.error)
    clock.advance(1)
    assert state.accept(b"kaputt{") is False
    assert (state.snapshot, state.taken_at, state.error) == before
    assert state.status() == "ok"


def test_response_without_request_is_still_taken() -> None:
    state = zm.ZigbeeMapState(clock=Clock())
    assert state.accept(fixture("healthy.json")) is True
    assert state.status() == "ok"


def test_unanswered_request_times_out_but_the_old_map_stays_ok() -> None:
    """Befund 5: `state` bleibt `ok`, `request_timed_out` verrät den ausgebliebenen Abruf."""
    clock = Clock()
    state = zm.ZigbeeMapState(clock=clock)
    assert state.request_timed_out() is False
    state.accept(fixture("healthy.json"))
    clock.advance(10)
    state.mark_requested()
    clock.advance(179)
    assert state.status() == "requested" and state.request_timed_out() is False
    clock.advance(1)
    assert state.status() == "ok" and state.request_timed_out() is True


def test_answer_after_the_request_clears_the_timeout() -> None:
    clock = Clock()
    state = zm.ZigbeeMapState(clock=clock)
    state.mark_requested()
    clock.advance(500)
    assert state.request_timed_out() is True and state.status() == "none"
    state.accept(fixture("healthy.json"))
    assert state.request_timed_out() is False
    state.mark_requested()
    clock.advance(200)
    state.restore_request(None)
    assert state.request_timed_out() is False


# -- Harte Grenzen (Befund 3) -------------------------------------------------------------


def _answer(nodes: list[object], links: list[object] | None = None) -> bytes:
    body = {"status": "ok", "data": {"value": {"nodes": nodes, "links": links or []}}}
    return json.dumps(body).encode()


def _node(n: int, **extra: object) -> dict[str, object]:
    return {"ieeeAddr": f"0x{n:016x}", "type": "EndDevice", **extra}


def test_oversized_payload_is_an_error_and_keeps_the_old_map(
    caplog: pytest.LogCaptureFixture,
) -> None:
    state = zm.ZigbeeMapState(clock=Clock())
    state.accept(fixture("healthy.json"))
    padding = b" " * (zm.MAX_PAYLOAD_BYTES + 1)
    assert state.accept(fixture("healthy.json") + padding) is True
    assert state.error == zm.TOO_LARGE_MESSAGE == "Antwort zu groß"
    assert state.error_source == "thermoctl"
    assert state.error_code == "response_too_large"
    assert state.status() == "error"
    assert state.snapshot is not None and state.snapshot.summary.nodes == 7
    assert "über den Grenzen" in caplog.text


def test_payload_exactly_at_the_size_limit_is_still_parsed() -> None:
    payload = fixture("healthy.json")
    payload += b" " * (zm.MAX_PAYLOAD_BYTES - len(payload))
    assert isinstance(zm.parse_response(payload), zm.NetworkMap)


def test_node_count_limit() -> None:
    ok = zm.parse_response(_answer([_node(n) for n in range(zm.MAX_NODES)]))
    assert isinstance(ok, zm.NetworkMap) and ok.summary.nodes == zm.MAX_NODES
    too_many = zm.parse_response(_answer([_node(n) for n in range(zm.MAX_NODES + 1)]))
    assert too_many == zm.ZigbeeMapError(
        zm.TOO_LARGE_MESSAGE, source="thermoctl", code=zm.TOO_LARGE_CODE
    )


def test_link_count_limit() -> None:
    nodes = [_node(1), _node(2)]
    link = {
        "sourceIeeeAddr": _node(1)["ieeeAddr"],
        "targetIeeeAddr": _node(2)["ieeeAddr"],
        "lqi": 100,
    }
    ok = zm.parse_response(_answer(nodes, [link] * zm.MAX_LINKS))
    assert isinstance(ok, zm.NetworkMap) and ok.summary.links == 1
    too_many = zm.parse_response(_answer(nodes, [link] * (zm.MAX_LINKS + 1)))
    assert too_many == zm.ZigbeeMapError(
        zm.TOO_LARGE_MESSAGE, source="thermoctl", code=zm.TOO_LARGE_CODE
    )


def test_long_strings_are_truncated_and_foreign_types_ignored() -> None:
    long = "ä" * 1000
    parsed = zm.parse_response(
        _answer([
            _node(1, friendlyName=long, manufacturerName=long, modelID=long),
            _node(2, friendlyName=["liste"], manufacturerName={"a": 1}, modelID=42),
        ])
    )
    assert isinstance(parsed, zm.NetworkMap)
    first, second = {n.id: n for n in parsed.nodes}.values()
    assert first.name == first.manufacturer == first.model == "ä" * zm.MAX_TEXT_LENGTH
    assert second.name == second.id and second.manufacturer is None and second.model is None


@pytest.mark.parametrize("opener", [b"[", b'{"a":'])
def test_deeply_nested_payload_is_unusable_not_a_crash(opener: bytes) -> None:
    payload = opener * 200_000
    assert len(payload) < zm.MAX_PAYLOAD_BYTES
    assert zm.parse_response(payload) is None
    state = zm.ZigbeeMapState(clock=Clock())
    assert state.accept(payload) is False and state.snapshot is None


def test_numbers_given_as_whole_floats_are_read_and_absurd_timestamps_are_dropped() -> None:
    parsed = zm.parse_response(
        _answer([
            _node(1, networkAddress=200.0, lastSeen=1_700_000_000_000.0),
            _node(2, networkAddress=200.5, lastSeen=10**30),
        ])
    )
    assert isinstance(parsed, zm.NetworkMap)
    first, second = parsed.nodes
    assert first.network_address == 200
    assert first.last_seen == datetime(2023, 11, 14, 22, 13, 20, tzinfo=UTC)
    assert second.network_address is None and second.last_seen is None


def test_state_is_created_on_first_use_when_the_lifespan_never_ran() -> None:
    from types import SimpleNamespace

    app = SimpleNamespace(state=SimpleNamespace())
    state = zm.zigbee_map_state(app)
    assert isinstance(state, zm.ZigbeeMapState) and zm.zigbee_map_state(app) is state
