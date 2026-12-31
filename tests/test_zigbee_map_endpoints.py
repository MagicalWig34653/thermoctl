"""`/ui-api/zigbee-map`: Rechte, Zustand per echtem MQTT-Durchlauf, Drosselung, Zuordnung.

Die Karten sind nachgebildet (siehe `tests/fixtures/zigbee_networkmap/README.md`).
"""

# ruff: noqa: E501

from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.helpers import create_device, create_settings, create_zone, role, source
from thermoctl.app import _process_mqtt_message
from thermoctl.auth.csrf import CSRF_HEADER, csrf_token
from thermoctl.config import get_settings
from thermoctl.db.models.device import ZoneDevice
from thermoctl.db.models.operations import AuditEvent
from thermoctl.domain import zigbee_map as zm
from thermoctl.domain.credentials.sessions import COOKIE_NAME
from thermoctl.integrations.mqtt.client import MqttClient

FIXTURES = Path(__file__).parent / "fixtures" / "zigbee_networkmap"
Als = Callable[[list[tuple[str, int | None]]], TestClient]
READ: list[tuple[str, int | None]] = [("device.read", None)]
MANAGE: list[tuple[str, int | None]] = [("device.read", None), ("device.manage", None)]
RESPONSE_TOPIC = "zigbee2mqtt/bridge/response/networkmap"
REQUEST_TOPIC = "zigbee2mqtt/bridge/request/networkmap"


class Spy:
    """Veröffentlichender Client, der nur mitschreibt."""

    def __init__(self, result: bool = True) -> None:
        self.calls: list[tuple[str, str, bool]] = []
        self.result = result

    async def publishing(
        self, topic: str, payload: str, *, switches: bool, retained: bool = False
    ) -> bool:
        self.calls.append((topic, payload, switches))
        return self.result


def _csrf(client: TestClient) -> dict[str, str]:
    cookie = client.cookies.get(COOKIE_NAME)
    assert cookie is not None
    return {CSRF_HEADER: csrf_token(cookie, get_settings().secret_key.get_secret_value())}


def _post(client: TestClient) -> Any:
    return client.post("/ui-api/zigbee-map/refresh", headers=_csrf(client))


def _app(client: TestClient) -> FastAPI:
    app = client.app
    assert isinstance(app, FastAPI)
    return app


@pytest.fixture
def spy(client: TestClient) -> Spy:
    app = _app(client)
    spy = Spy()
    app.state.publisher = spy
    app.state.zigbee_map = zm.ZigbeeMapState()
    return spy


@pytest.fixture(autouse=True)
def _base(session: Session) -> None:
    create_settings(session)
    source(session, "web")


async def _deliver(client: TestClient, name: str) -> None:
    app = _app(client)
    await _process_mqtt_message(
        app, get_settings(), RESPONSE_TOPIC, (FIXTURES / name).read_bytes()
    )


# -- Rechte ---------------------------------------------------------------------------


def test_without_session_is_401(client: TestClient) -> None:
    assert client.get("/ui-api/zigbee-map").status_code == 401
    assert client.post("/ui-api/zigbee-map/refresh").status_code == 401


def test_get_without_device_read_is_403(client_als: Als, spy: Spy) -> None:
    client = client_als([("zone.read", None)])
    assert client.get("/ui-api/zigbee-map").status_code == 403


def test_get_with_zone_only_device_read_is_403(client_als: Als, session: Session, spy: Spy) -> None:
    zone = create_zone(session, "Küche")
    client = client_als([("device.read", zone.id)])
    assert client.get("/ui-api/zigbee-map").status_code == 403


def test_refresh_without_device_manage_is_403_and_publishes_nothing(
    client_als: Als, spy: Spy
) -> None:
    client = client_als(READ)
    assert _post(client).status_code == 403
    assert spy.calls == []


def test_refresh_with_plant_manage_but_only_zone_read_is_403_and_publishes_nothing(
    client_als: Als, session: Session, spy: Spy
) -> None:
    """Gegenlesen Befund 1: Die POST-Antwort trägt die ganze Karte samt Raumnamen; wer sie per
    GET nicht lesen darf, darf sie auch nicht über den Abruf zurückbekommen."""
    zone = create_zone(session, "Küche")
    client = client_als([("device.manage", None), ("device.read", zone.id)])
    assert client.get("/ui-api/zigbee-map").status_code == 403
    assert _post(client).status_code == 403
    assert spy.calls == []


def test_tenant_profile_does_not_block_the_rights(tenant_client: Als, spy: Spy) -> None:
    client = tenant_client(MANAGE)
    assert client.get("/ui-api/zigbee-map").status_code == 200
    assert _post(client).status_code == 202


def test_tenant_profile_without_rights_is_forbidden(tenant_client: Als, spy: Spy) -> None:
    client = tenant_client([])
    assert client.get("/ui-api/zigbee-map").status_code == 403
    assert _post(client).status_code == 403


def test_refresh_without_csrf_is_403_stale(client_als: Als, spy: Spy) -> None:
    client = client_als(MANAGE)
    response = client.post("/ui-api/zigbee-map/refresh", headers={CSRF_HEADER: "falsch"})
    assert response.status_code == 403 and response.json()["stale"] is True
    assert spy.calls == []


# -- Zustand ------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_state_walks_none_requested_ok_through_the_real_handler(
    client_als: Als, spy: Spy
) -> None:
    client = client_als(MANAGE)
    first = client.get("/ui-api/zigbee-map")
    assert first.status_code == 200
    assert first.headers["cache-control"] == "no-store"
    body = first.json()
    assert body["state"] == "none" and body["nodes"] == [] and body["links"] == []
    assert body["taken_at"] is None and body["requested_at"] is None
    assert body["next_request_at"] is None and body["error"] is None
    assert body["error_source"] is None and body["error_code"] is None
    assert body["min_interval_s"] == 300
    assert body["summary"] == {"nodes": 0, "routers": 0, "end_devices": 0, "links": 0, "weak_links": 0, "weak_nodes": 0}

    requested = _post(client)
    assert requested.status_code == 202
    assert requested.headers["cache-control"] == "no-store"
    assert requested.json()["state"] == "requested"
    assert requested.json()["requested_at"].endswith("Z")
    assert requested.json()["next_request_at"].endswith("Z")
    assert client.get("/ui-api/zigbee-map").json()["state"] == "requested"

    await _deliver(client, "healthy.json")
    done = client.get("/ui-api/zigbee-map").json()
    assert done["state"] == "ok" and done["error"] is None
    assert done["taken_at"].endswith("Z")
    assert done["summary"]["nodes"] == 7 and done["summary"]["links"] == 7
    assert len(done["nodes"]) == 7 and len(done["links"]) == 7
    node = next(n for n in done["nodes"] if n["name"] == "Küche Heizung")
    assert set(node) == {
        "id", "name", "kind", "network_address", "manufacturer", "model", "last_seen",
        "depth", "best_lqi", "weak", "hint", "device_id", "rooms",
    }
    assert node["kind"] == "end_device" and node["network_address"] == 200
    assert node["last_seen"].endswith("Z")
    link = done["links"][0]
    assert set(link) == {"source", "target", "lqi", "lqi_forward", "lqi_reverse", "quality", "depth"}


@pytest.mark.anyio
async def test_error_answer_keeps_the_older_map(client_als: Als, spy: Spy) -> None:
    client = client_als(MANAGE)
    await _deliver(client, "healthy.json")
    await _deliver(client, "error.json")
    body = client.get("/ui-api/zigbee-map").json()
    assert body["state"] == "error" and "Coordinator busy" in body["error"]
    assert body["error_source"] == "zigbee2mqtt" and body["error_code"] is None
    assert len(body["nodes"]) == 7


@pytest.mark.anyio
async def test_map_answer_is_not_sent_into_the_measurements(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, spy: Spy
) -> None:
    ingest = MagicMock()
    monkeypatch.setattr("thermoctl.app.process_message", ingest)
    await _deliver(client, "healthy.json")
    ingest.assert_not_called()
    assert _app(client).state.zigbee_map.status() == "ok"


@pytest.mark.anyio
async def test_broken_payload_is_logged_and_destroys_nothing(client: TestClient, spy: Spy) -> None:
    await _deliver(client, "healthy.json")
    app = _app(client)
    await _process_mqtt_message(app, get_settings(), RESPONSE_TOPIC, b"\xff{kaputt")
    await _process_mqtt_message(app, get_settings(), RESPONSE_TOPIC, b'{"status":"ok"}')
    assert app.state.zigbee_map.status() == "ok"
    assert app.state.zigbee_map.snapshot.summary.nodes == 7


@pytest.mark.anyio
async def test_defective_fixture_goes_through_the_handler(client_als: Als, spy: Spy) -> None:
    client = client_als(READ)
    await _deliver(client, "broken.json")
    body = client.get("/ui-api/zigbee-map").json()
    assert body["state"] == "ok" and body["summary"]["nodes"] == 4 and body["summary"]["links"] == 2


# -- Anfrage und Drosselung --------------------------------------------------------------


def test_request_is_a_plain_message_never_a_switching_command(client_als: Als, spy: Spy) -> None:
    client = client_als(MANAGE)
    assert _post(client).status_code == 202
    assert spy.calls == [(REQUEST_TOPIC, '{"type":"raw","routes":false}', False)]


@pytest.mark.anyio
async def test_dry_run_client_sends_the_request_and_never_arms(
    client: TestClient, client_als: Als, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Prüffrage: Kann die Anfrage ein Schaltbefehl sein? Der echte Client im Trockenlauf
    (`switching_allowed=False`) lässt sie durch; ein Schaltbefehl würde dort abgewiesen."""
    published = AsyncMock()
    fake = MagicMock(publish=published)
    real = MqttClient(get_settings(), AsyncMock(), switching_allowed=False)
    real._client = fake  # noqa: SLF001
    app = _app(client)
    app.state.publisher = real
    app.state.zigbee_map = zm.ZigbeeMapState()
    client = client_als(MANAGE)
    assert _post(client).status_code == 202
    published.assert_awaited_once_with(REQUEST_TOPIC, '{"type":"raw","routes":false}', retain=False)
    # Gegenprobe: derselbe Client weist einen Schaltbefehl ab.
    assert await real.publishing("zigbee2mqtt/x/set", "{}", switches=True) is False
    published.assert_awaited_once()


def test_second_refresh_is_throttled_with_429_and_retry_after(client_als: Als, spy: Spy) -> None:
    client = client_als(MANAGE)
    assert _post(client).status_code == 202
    again = _post(client)
    assert again.status_code == 429
    detail = again.json()["detail"]
    assert detail["code"] == "zigbee_map_throttled" and detail["message"]
    assert 0 < detail["retry_after_s"] <= 300
    assert again.headers["retry-after"] == str(detail["retry_after_s"])
    assert len(spy.calls) == 1


def test_refresh_is_possible_again_after_the_interval(client: TestClient, client_als: Als, spy: Spy) -> None:
    clock = _Clock()
    app = _app(client)
    app.state.zigbee_map = zm.ZigbeeMapState(clock=clock)
    client = client_als(MANAGE)
    assert _post(client).status_code == 202
    clock.advance(299)
    assert _post(client).status_code == 429
    clock.advance(1)
    assert _post(client).status_code == 202
    assert len(spy.calls) == 2


class _Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 2, 5, 0, 0)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def test_refresh_without_publisher_is_503(client: TestClient, client_als: Als) -> None:
    app = _app(client)
    app.state.publisher = None
    app.state.zigbee_map = zm.ZigbeeMapState()
    client = client_als(MANAGE)
    response = _post(client)
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "zigbee_map_unavailable"
    assert client.get("/ui-api/zigbee-map").json()["state"] == "none"


def test_failed_publish_is_503_and_does_not_start_the_throttle(client_als: Als, spy: Spy) -> None:
    spy.result = False
    client = client_als(MANAGE)
    response = _post(client)
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "zigbee_map_unavailable"
    spy.result = True
    assert _post(client).status_code == 202


def test_publish_exception_does_not_start_the_throttle(client_als: Als, spy: Spy) -> None:
    """Wirft das Veröffentlichen, bleibt keine Sperre zurück: Der nächste Versuch geht durch."""

    async def boom(*args: Any, **kwargs: Any) -> bool:
        raise ConnectionError("Broker weg")

    spy.publishing = boom  # type: ignore[method-assign]
    client = client_als(MANAGE)
    with pytest.raises(ConnectionError):
        _post(client)
    del spy.publishing  # zurück zur Klassenmethode
    assert _post(client).status_code == 202


def test_mqtt_enabled_reflects_the_setting(
    client_als: Als, spy: Spy, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = client_als(READ)
    assert client.get("/ui-api/zigbee-map").json()["mqtt_enabled"] is False
    monkeypatch.setenv("THERMOCTL_MQTT_ENABLED", "true")
    get_settings.cache_clear()
    try:
        assert client.get("/ui-api/zigbee-map").json()["mqtt_enabled"] is True
    finally:
        get_settings.cache_clear()


# -- Audit ----------------------------------------------------------------------------------


def test_refresh_writes_an_audit_event_without_payload(
    client_als: Als, session: Session, spy: Spy
) -> None:
    client = client_als(MANAGE)
    assert _post(client).status_code == 202
    session.expire_all()
    event = session.scalars(select(AuditEvent).where(AuditEvent.action == "zigbee_map.requested")).one()
    assert event.object_type == "zigbee_map" and event.actor_user_id is not None
    assert "raw" not in (event.summary or "") and event.detail is None
    _post(client)  # gedrosselt: kein zweites Ereignis
    session.expire_all()
    assert session.query(AuditEvent).filter(AuditEvent.action == "zigbee_map.requested").count() == 1


def test_failed_publish_leaves_no_audit_event(client_als: Als, session: Session, spy: Spy) -> None:
    spy.result = False
    _post(client_als(MANAGE))
    session.expire_all()
    assert session.query(AuditEvent).filter(AuditEvent.action == "zigbee_map.requested").count() == 0


# -- Zuordnung zu thermoctl-Geräten und Räumen ---------------------------------------------


@pytest.mark.anyio
async def test_nodes_are_matched_to_devices_and_rooms(
    client_als: Als, session: Session, spy: Spy
) -> None:
    role(session, "actuator")
    kitchen, living = create_zone(session, "Küche"), create_zone(session, "Wohnen")
    by_name = create_device(session, "Küche Heizung")  # external_id == friendlyName
    by_ieee = create_device(session, "0x00124b0000000005")  # external_id == ieee
    for zone, device in ((kitchen, by_name), (kitchen, by_ieee), (living, by_ieee)):
        session.add(
            ZoneDevice(zone_id=zone.id, device_id=device.id, device_role_id=role(session, "actuator").id)
        )
    session.flush()
    client = client_als(MANAGE)
    await _deliver(client, "healthy.json")
    nodes = {n["id"]: n for n in client.get("/ui-api/zigbee-map").json()["nodes"]}
    assert nodes["0x00124b0000000004"]["device_id"] == by_name.id
    assert nodes["0x00124b0000000004"]["rooms"] == ["Küche"]
    assert nodes["0x00124b0000000005"]["device_id"] == by_ieee.id
    assert nodes["0x00124b0000000005"]["rooms"] == ["Küche", "Wohnen"]
    unknown = nodes["0x00124b0000000006"]
    assert unknown["device_id"] is None and unknown["rooms"] == []


@pytest.mark.anyio
async def test_device_of_another_integration_with_the_same_external_id_is_not_matched(
    client_als: Als, session: Session, spy: Spy
) -> None:
    """Befund 4: Nur Zigbee2MQTT-Geräte werden zugeordnet; eine Meross-`external_id`, die
    zufällig dem friendlyName oder der IEEE-Adresse gleicht, liefert weder Gerät noch Raum."""
    kitchen = create_zone(session, "Küche")
    foreign_name = create_device(session, "Küche Heizung", code="meross")
    foreign_ieee = create_device(session, "0x00124b0000000005", code="meross")
    for device in (foreign_name, foreign_ieee):
        session.add(
            ZoneDevice(zone_id=kitchen.id, device_id=device.id, device_role_id=role(session, "actuator").id)
        )
    session.flush()
    client = client_als(MANAGE)
    await _deliver(client, "healthy.json")
    nodes = {n["id"]: n for n in client.get("/ui-api/zigbee-map").json()["nodes"]}
    for ident in ("0x00124b0000000004", "0x00124b0000000005"):
        assert nodes[ident]["device_id"] is None and nodes[ident]["rooms"] == []


@pytest.mark.anyio
async def test_get_reports_request_timed_out_while_state_stays_ok(
    client: TestClient, client_als: Als, spy: Spy
) -> None:
    clock = _Clock()
    _app(client).state.zigbee_map = zm.ZigbeeMapState(clock=clock)
    client = client_als(MANAGE)
    assert client.get("/ui-api/zigbee-map").json()["request_timed_out"] is False
    await _deliver(client, "healthy.json")
    clock.advance(1)
    assert _post(client).status_code == 202
    body = client.get("/ui-api/zigbee-map").json()
    assert body["state"] == "requested" and body["request_timed_out"] is False
    clock.advance(180)
    body = client.get("/ui-api/zigbee-map").json()
    assert body["state"] == "ok" and body["request_timed_out"] is True


@pytest.mark.anyio
async def test_oversized_answer_through_the_handler_sets_error_and_keeps_the_map(
    client_als: Als, spy: Spy
) -> None:
    client = client_als(READ)
    await _deliver(client, "healthy.json")
    app = _app(client)
    huge = b" " * (zm.MAX_PAYLOAD_BYTES + 1)
    await _process_mqtt_message(app, get_settings(), RESPONSE_TOPIC, huge)
    body = client.get("/ui-api/zigbee-map").json()
    assert body["state"] == "error" and body["error"] == "Antwort zu groß"
    assert body["error_source"] == "thermoctl"  # eigener Fehler, keine Meldung von Zigbee2MQTT
    assert body["error_code"] == "response_too_large"  # die Oberfläche prüft den Code, nicht den Text
    assert body["summary"]["nodes"] == 7


@pytest.mark.anyio
async def test_empty_map_has_no_matches(client_als: Als, spy: Spy) -> None:
    client = client_als(READ)
    await _process_mqtt_message(
        _app(client), get_settings(), RESPONSE_TOPIC, b'{"status":"ok","data":{"value":{"nodes":[],"links":[]}}}'
    )
    body = client.get("/ui-api/zigbee-map").json()
    assert body["state"] == "ok" and body["nodes"] == []
