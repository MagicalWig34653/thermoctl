"""Zigbee-Netzkarte bei externer Zigbee2MQTT-Quelle (Karte 1E9E3185).

Mit `THERMOCTL_Z2M_EXTERNAL_HOST` liegt Zigbee2MQTT auf einem anderen Broker. Die Anfrage
muss dann über den externen Client an dessen Basis-Topic gehen, die Antwort dort abonniert
sein, und die Raumzuordnung gilt den externen (namensraumgetrennten) Geräten.
"""

# ruff: noqa: E501

from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.helpers import create_device, create_settings, create_zone, role, source
from thermoctl.app import _process_mqtt_message
from thermoctl.auth.csrf import CSRF_HEADER, csrf_token
from thermoctl.config import Settings, get_settings
from thermoctl.db.models.device import Device, ZoneDevice
from thermoctl.domain import zigbee_map as zm
from thermoctl.domain.credentials.sessions import COOKIE_NAME
from thermoctl.integrations.mqtt.client import MqttClient
from thermoctl.integrations.mqtt.zigbee2mqtt import namespaced_device_id

FIXTURES = Path(__file__).parent / "fixtures" / "zigbee_networkmap"
Als = Callable[[list[tuple[str, int | None]]], TestClient]
MANAGE: list[tuple[str, int | None]] = [("device.read", None), ("device.manage", None)]
EXTERNAL_RESPONSE = "test/zigbee/bridge/response/networkmap"
EXTERNAL_REQUEST = "test/zigbee/bridge/request/networkmap"


@pytest.fixture
def external_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("THERMOCTL_Z2M_EXTERNAL_HOST", "external.example.invalid")
    monkeypatch.setenv("THERMOCTL_Z2M_EXTERNAL_BASE_TOPIC", "/test/zigbee/")
    monkeypatch.setenv("THERMOCTL_Z2M_EXTERNAL_DEVICES", '["Thermometer"]')
    get_settings.cache_clear()


class Spy:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, bool]] = []

    async def publishing(
        self, topic: str, payload: str, *, switches: bool, retained: bool = False
    ) -> bool:
        self.calls.append((topic, payload, switches))
        return True


@pytest.fixture(autouse=True)
def _base(session: Session) -> None:
    create_settings(session)
    source(session, "web")


def _app(client: TestClient) -> FastAPI:
    app = client.app
    assert isinstance(app, FastAPI)
    return app


def _post(client: TestClient) -> Any:
    cookie = client.cookies.get(COOKIE_NAME)
    assert cookie is not None
    headers = {CSRF_HEADER: csrf_token(cookie, get_settings().secret_key.get_secret_value())}
    return client.post("/ui-api/zigbee-map/refresh", headers=headers)


def test_external_client_subscribes_to_the_network_map_answer(
    external_env: None, settings: Settings
) -> None:
    client = MqttClient(get_settings(), AsyncMock(), switching_allowed=True, external=True)
    assert EXTERNAL_RESPONSE in client._subscriptions()


@pytest.mark.anyio
async def test_external_client_sends_only_the_map_request_without_switching_rights(
    external_env: None,
) -> None:
    client = MqttClient(get_settings(), AsyncMock(), switching_allowed=False, external=True)
    wire = AsyncMock()
    client._client = wire
    assert await client.publishing(EXTERNAL_REQUEST, "{}", switches=False)
    wire.publish.assert_awaited_once_with(EXTERNAL_REQUEST, "{}", retain=False)
    # Weder ein Schaltbefehl noch ein anderes Topic noch ein behaltener Eintrag geht hindurch.
    assert not await client.publishing(EXTERNAL_REQUEST, "{}", switches=True)
    assert not await client.publishing(EXTERNAL_REQUEST, "{}", switches=False, retained=True)
    assert not await client.publishing("test/zigbee/bridge/request/restart", "{}", switches=False)
    assert wire.publish.await_count == 1


def test_refresh_goes_through_the_external_client_to_the_external_base_topic(
    external_env: None, client_als: Als
) -> None:
    client = client_als(MANAGE)
    app = _app(client)
    primary, external = Spy(), Spy()
    app.state.publisher, app.state.external_zigbee = primary, external
    app.state.zigbee_map = zm.ZigbeeMapState()
    assert _post(client).status_code == 202
    assert primary.calls == []
    assert [(topic, switches) for topic, _, switches in external.calls] == [(EXTERNAL_REQUEST, False)]


def test_refresh_with_external_source_but_no_external_connection_is_503(
    external_env: None, client_als: Als
) -> None:
    client = client_als(MANAGE)
    app = _app(client)
    primary = Spy()
    app.state.publisher, app.state.external_zigbee = primary, None
    app.state.zigbee_map = zm.ZigbeeMapState()
    response = _post(client)
    assert response.status_code == 503
    assert primary.calls == []  # niemals ersatzweise an den primären Broker


@pytest.mark.anyio
async def test_answer_from_the_external_broker_is_accepted_and_the_primary_one_ignored(
    external_env: None, client_als: Als
) -> None:
    client = client_als(MANAGE)
    app = _app(client)
    app.state.zigbee_map = zm.ZigbeeMapState()
    body = (FIXTURES / "healthy.json").read_bytes()
    await _process_mqtt_message(app, get_settings(), "zigbee2mqtt/bridge/response/networkmap", body)
    assert client.get("/ui-api/zigbee-map").json()["state"] == "none"
    await _process_mqtt_message(app, get_settings(), EXTERNAL_RESPONSE, body, external=True)
    assert client.get("/ui-api/zigbee-map").json()["state"] == "ok"


@pytest.mark.anyio
async def test_rooms_are_matched_to_the_external_devices_not_to_local_namesakes(
    external_env: None, client_als: Als, session: Session
) -> None:
    role(session, "actuator")
    kitchen = create_zone(session, "Küche")
    prefix = get_settings().external_zigbee_device_prefix()
    friendly = "Küche Heizung"  # Name in der healthy.json-Karte (siehe Fixture)
    external = Device(
        integration_id=create_device(session, "Hilfsgeraet").integration_id,
        external_id=namespaced_device_id(prefix, friendly),
        display_name=f"{friendly} (extern)",  # kurz: der Hash-Name passt nicht in die Spalte
        is_external_zigbee=True,
    )
    session.add(external)
    session.flush()
    local = create_device(session, friendly)  # gleichnamiges lokales Gerät
    wohnen = create_zone(session, "Wohnen")
    for zone, device in ((kitchen, external), (wohnen, local)):
        session.add(ZoneDevice(zone_id=zone.id, device_id=device.id, device_role_id=role(session, "actuator").id))
    session.flush()
    client = client_als(MANAGE)
    app = _app(client)
    app.state.zigbee_map = zm.ZigbeeMapState()
    await _process_mqtt_message(
        app, get_settings(), EXTERNAL_RESPONSE, (FIXTURES / "healthy.json").read_bytes(), external=True
    )
    nodes = {n["name"]: n for n in client.get("/ui-api/zigbee-map").json()["nodes"]}
    assert nodes[friendly]["device_id"] == external.id
    assert nodes[friendly]["rooms"] == ["Küche"]


def test_second_external_refresh_is_throttled_and_sends_nothing(
    external_env: None, client_als: Als
) -> None:
    client = client_als(MANAGE)
    app = _app(client)
    external = Spy()
    app.state.external_zigbee = external
    app.state.zigbee_map = zm.ZigbeeMapState()
    assert _post(client).status_code == 202
    second = _post(client)
    assert second.status_code == 429
    assert len(external.calls) == 1


def test_external_connection_that_refuses_the_request_is_503_and_starts_no_throttle(
    external_env: None, client_als: Als
) -> None:
    client = client_als(MANAGE)
    app = _app(client)
    # Echter externer Client ohne Verbindung: `publishing` liefert False.
    app.state.external_zigbee = MqttClient(
        get_settings(), AsyncMock(), switching_allowed=False, external=True
    )
    app.state.zigbee_map = zm.ZigbeeMapState()
    assert _post(client).status_code == 503
    assert zm.zigbee_map_state(app).retry_after_s() == 0


@pytest.mark.anyio
async def test_only_a_local_namesake_gets_no_room_from_an_external_map(
    external_env: None, client_als: Als, session: Session
) -> None:
    role(session, "actuator")
    local = create_device(session, "Küche Heizung")
    session.add(
        ZoneDevice(
            zone_id=create_zone(session, "Wohnen").id,
            device_id=local.id,
            device_role_id=role(session, "actuator").id,
        )
    )
    session.flush()
    client = client_als(MANAGE)
    app = _app(client)
    app.state.zigbee_map = zm.ZigbeeMapState()
    await _process_mqtt_message(
        app, get_settings(), EXTERNAL_RESPONSE, (FIXTURES / "healthy.json").read_bytes(), external=True
    )
    node = next(n for n in client.get("/ui-api/zigbee-map").json()["nodes"] if n["name"] == "Küche Heizung")
    assert node["device_id"] is None and node["rooms"] == []


@pytest.mark.anyio
async def test_stale_external_device_is_not_matched_without_external_source(
    client_als: Als, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("THERMOCTL_Z2M_EXTERNAL_HOST", raising=False)
    get_settings.cache_clear()
    role(session, "actuator")
    stale = create_device(session, "Küche Heizung")
    stale.is_external_zigbee = True  # Altlast einer entfernten externen Quelle
    session.add(
        ZoneDevice(
            zone_id=create_zone(session, "Küche").id,
            device_id=stale.id,
            device_role_id=role(session, "actuator").id,
        )
    )
    session.flush()
    client = client_als(MANAGE)
    app = _app(client)
    app.state.zigbee_map = zm.ZigbeeMapState()
    await _process_mqtt_message(
        app, get_settings(), "zigbee2mqtt/bridge/response/networkmap", (FIXTURES / "healthy.json").read_bytes()
    )
    node = next(n for n in client.get("/ui-api/zigbee-map").json()["nodes"] if n["name"] == "Küche Heizung")
    assert node["device_id"] is None


def test_external_source_counts_as_mqtt_enabled_even_without_the_primary_broker(
    external_env: None, client_als: Als, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("THERMOCTL_MQTT_ENABLED", "false")
    get_settings.cache_clear()
    client = client_als(MANAGE)
    assert client.get("/ui-api/zigbee-map").json()["mqtt_enabled"] is True


def test_without_any_zigbee_source_the_map_reports_mqtt_off(
    client_als: Als, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("THERMOCTL_MQTT_ENABLED", "false")
    monkeypatch.delenv("THERMOCTL_Z2M_EXTERNAL_HOST", raising=False)
    get_settings.cache_clear()
    client = client_als(MANAGE)
    assert client.get("/ui-api/zigbee-map").json()["mqtt_enabled"] is False


# -- Quelle der Karte im Kopf der Seite (Abnahme Runde 3, Punkt C) -------------------------------


def test_map_names_the_external_source_by_host_without_credentials(
    external_env: None, client_als: Als, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("THERMOCTL_Z2M_EXTERNAL_USERNAME", "geheimer-nutzer")
    monkeypatch.setenv("THERMOCTL_Z2M_EXTERNAL_PASSWORD", "geheimes-kennwort")
    get_settings.cache_clear()
    response = client_als(MANAGE).get("/ui-api/zigbee-map")
    assert response.json()["source"] == {"kind": "external", "host": "external.example.invalid"}
    assert "geheim" not in response.text


def test_map_names_the_local_source_without_a_host(
    client_als: Als, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("THERMOCTL_MQTT_ENABLED", "true")
    monkeypatch.setenv("THERMOCTL_MQTT_HOST", "broker.example.invalid")
    monkeypatch.delenv("THERMOCTL_Z2M_EXTERNAL_HOST", raising=False)
    get_settings.cache_clear()
    response = client_als(MANAGE).get("/ui-api/zigbee-map")
    assert response.json()["source"] == {"kind": "local", "host": None}
    assert "broker.example.invalid" not in response.text


def test_map_source_follows_the_configuration() -> None:
    external = Settings.model_construct(z2m_external_host="z2m.example.invalid")
    assert zm.map_source(external) == zm.MapSource("external", "z2m.example.invalid")
    assert zm.map_source(Settings.model_construct(z2m_external_host=None)) == zm.MapSource(
        "local", None
    )
