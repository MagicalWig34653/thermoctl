"""The gateway export exposes only fresh, anonymous network topology."""

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from thermoctl.app import _process_mqtt_message, create_app
from thermoctl.config import Settings, get_settings
from thermoctl.domain.zigbee_map import ZigbeeMapState
from thermoctl.services.zigbee_snapshot import (
    RECONNECT_CHECK_S,
    SCAN_INTERVAL_S,
    scan_for_fleet,
    write_fleet_snapshot,
)

FIXTURES = Path(__file__).parent / "fixtures" / "zigbee_networkmap"


@pytest.mark.anyio
async def test_mqtt_map_exports_roles_depth_and_signal(
    tmp_path: Path,
    settings: Settings,
) -> None:
    path = tmp_path / "zigbee-topology.json"
    app = FastAPI()
    configured = settings.model_copy(update={"fleet_zigbee_snapshot": path})
    topic = f"{settings.mqtt_base_topic}/bridge/response/networkmap"
    await _process_mqtt_message(
        app, configured, topic, (FIXTURES / "schwach_und_verwaist.json").read_bytes()
    )
    report = json.loads(path.read_text())
    assert set(report) == {"taken_at", "nodes", "links"}
    assert datetime.fromisoformat(report["taken_at"]).tzinfo is UTC
    assert report["nodes"] == [
        {"role": "coordinator", "depth": 0, "lqi": 170},
        {"role": "router", "depth": 1, "lqi": 170},
        {"role": "end_device", "depth": 2, "lqi": 150},
        {"role": "end_device", "depth": 2, "lqi": 40},
        {"role": "end_device", "depth": None, "lqi": None},
    ]
    assert {tuple(link.values()) for link in report["links"]} == {
        (1, 0, 170),
        (2, 1, 150),
        (3, 1, 40),
    }
    await _process_mqtt_message(app, configured, topic, (FIXTURES / "fehler.json").read_bytes())
    assert json.loads(path.read_text()) == report


def test_empty_state_does_not_replace_snapshot(tmp_path: Path) -> None:
    path = tmp_path / "zigbee-topology.json"
    path.write_text("ältere Karte")
    write_fleet_snapshot(path, ZigbeeMapState())
    assert path.read_text() == "ältere Karte"


@pytest.mark.anyio
async def test_export_failure_leaves_local_map_available(
    tmp_path: Path,
    settings: Settings,
    caplog: pytest.LogCaptureFixture,
) -> None:
    path = tmp_path / "missing" / "zigbee-topology.json"
    app = FastAPI()
    configured = settings.model_copy(update={"fleet_zigbee_snapshot": path})
    await _process_mqtt_message(
        app,
        configured,
        f"{settings.mqtt_base_topic}/bridge/response/networkmap",
        (FIXTURES / "gesund.json").read_bytes(),
    )
    assert app.state.zigbee_map.status() == "ok"
    assert not path.exists()
    assert "konnte nicht für Fleet gespeichert werden" in caplog.text


@pytest.mark.anyio
async def test_scan_retries_when_disconnected_and_shares_cooldown(settings: Settings) -> None:
    app = FastAPI()
    app.state.publisher = AsyncMock()
    app.state.publisher.publishing.side_effect = [False, True]

    class Finished(Exception):
        pass

    delays = []

    async def next_tick(delay: int) -> None:
        delays.append(delay)
        if len(delays) == 3:
            raise Finished

    with patch("thermoctl.services.zigbee_snapshot.asyncio.sleep", new=next_tick):
        with pytest.raises(Finished):
            await scan_for_fleet(app, settings)
    assert app.state.publisher.publishing.await_count == 2  # third tick cooled down
    assert delays == [RECONNECT_CHECK_S, SCAN_INTERVAL_S, RECONNECT_CHECK_S]


@pytest.mark.anyio
async def test_scan_survives_publish_error_and_retries(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    """A broker hiccup during publish must not end the hourly scan for good."""
    app = FastAPI()
    app.state.publisher = AsyncMock()
    app.state.publisher.publishing.side_effect = [OSError("Verbindung verloren"), True]

    class Finished(Exception):
        pass

    delays = []

    async def next_tick(delay: int) -> None:
        delays.append(delay)
        if len(delays) == 2:
            raise Finished

    with patch("thermoctl.services.zigbee_snapshot.asyncio.sleep", new=next_tick):
        with pytest.raises(Finished):
            await scan_for_fleet(app, settings)
    # The failed request did not throttle: the very next tick asked again and succeeded.
    assert app.state.publisher.publishing.await_count == 2
    assert delays == [RECONNECT_CHECK_S, SCAN_INTERVAL_S]
    assert "Zigbee-Netzkarte für Fleet konnte nicht angefragt werden" in caplog.text


def test_opt_in_gateway_enables_scan(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    engine: Engine,
) -> None:
    assert engine.url.database is not None
    monkeypatch.setenv("THERMOCTL_FLEET_ZIGBEE_SNAPSHOT", str(tmp_path / "zigbee.json"))
    monkeypatch.setenv("THERMOCTL_MQTT_ENABLED", "true")
    get_settings.cache_clear()
    scan = AsyncMock()
    monkeypatch.setattr("thermoctl.app.scan_for_fleet", scan)
    monkeypatch.setattr("thermoctl.app.MqttClient.run", AsyncMock())
    app = create_app()
    try:
        with TestClient(app) as client:
            assert client.portal is not None
            client.portal.call(asyncio.sleep, 0)
            scan.assert_awaited_once()
    finally:
        app.state.engine.dispose()
        get_settings.cache_clear()


@pytest.mark.anyio
async def test_a_command_stored_by_the_broker_is_not_carried_out(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    # No session factory on the app: carrying the command out would fail here.
    await _process_mqtt_message(
        FastAPI(), settings, f"{settings.mqtt_prefix}/zones/1/command/boost", b"1", retained=True
    )
    assert "Gespeicherter Befehl nicht ausgeführt" in caplog.text
