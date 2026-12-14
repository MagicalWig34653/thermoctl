"""Ende zu Ende über einen echten MQTT-Broker: Umbenennen in Zigbee2MQTT (Karte AFB93230)."""

import asyncio
import json
from pathlib import Path

import aiomqtt
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.helpers import capability, create_settings, create_zone, integration, role
from tests.test_external_zigbee import _broker, _until
from thermoctl.app import _lifespan, create_app
from thermoctl.config import get_settings
from thermoctl.db.base import Base
from thermoctl.db.models.device import ControllerChannel, Device, ZoneDevice
from thermoctl.db.models.lookup import ChannelKind

_EXPOSES = [
    {"type": "numeric", "property": "temperature", "access": 1},
    {
        "type": "enum", "property": "remote_sensors_state", "access": 3,
        "values": ["enable", "disable"],
    },
    {"type": "numeric", "property": "remote_temperature", "access": 3, "unit": "°C"},
]


def _devices(*entries: tuple[str, str]) -> str:
    return json.dumps([
        {"friendly_name": name, "ieee_address": ieee, "definition": {"exposes": _EXPOSES}}
        for name, ieee in entries
    ])


@pytest.mark.anyio
async def test_commands_follow_a_rename(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("THERMOCTL_DATABASE_URL", f"sqlite:///{tmp_path / 'rename.db'}")
    monkeypatch.setenv("THERMOCTL_MQTT_ENABLED", "true")
    monkeypatch.setenv("THERMOCTL_MQTT_HOST", "127.0.0.1")
    monkeypatch.setenv("THERMOCTL_MQTT_USERNAME", "zigbee-test")
    monkeypatch.setenv("THERMOCTL_MQTT_PASSWORD", "test-only")
    monkeypatch.setenv("THERMOCTL_LOOP_MONITOR_ENABLED", "false")
    async with _broker() as port:
        monkeypatch.setenv("THERMOCTL_MQTT_PORT", str(port))
        get_settings.cache_clear()
        app = create_app()
        try:
            Base.metadata.create_all(app.state.engine)
            with Session(app.state.engine) as session:
                integration(session)
                capability(session, "temperature")
                create_settings(session)
                session.add(ChannelKind(code="sensor_temperature", label="x"))
                session.commit()

            def device(external_id: str) -> Device | None:
                with Session(app.state.engine) as session:
                    return session.scalar(
                        select(Device).where(Device.external_id == external_id)
                    )

            async with _lifespan(app), aiomqtt.Client(
                "127.0.0.1", port, username="zigbee-test", password="test-only",
            ) as z2m:
                await z2m.subscribe("zigbee2mqtt/+/set")
                await _until(lambda: app.state.publisher.connected)
                await z2m.publish(
                    "zigbee2mqtt/bridge/devices",
                    _devices(("Display", "0x01"), ("Fuehler", "0x02")), qos=1,
                )
                await _until(lambda: device("Fuehler") is not None)
                with Session(app.state.engine) as session:
                    ids = {d.external_id: d.id for d in session.scalars(select(Device))}
                    zone = create_zone(session, "Bad")
                    session.add(ZoneDevice(
                        zone_id=zone.id, device_id=ids["Display"],
                        device_role_id=role(session, "controller").id,
                    ))
                    session.add(ControllerChannel(
                        device_id=ids["Display"], property_name="remote_temperature",
                        direction="write", source_device_id=ids["Fuehler"],
                        kind_id=session.scalars(select(ChannelKind.id)).one(),
                    ))
                    session.commit()
                await z2m.publish("zigbee2mqtt/Fuehler", '{"temperature": 21.5}', qos=1)

                await z2m.publish(
                    "zigbee2mqtt/bridge/devices",
                    _devices(("Bad Display", "0x01"), ("Fuehler", "0x02")), qos=1,
                )
                await _until(lambda: device("Bad Display") is not None)
                await z2m.publish("zigbee2mqtt/Bad Display", '{"temperature": 19}', qos=1)

                async with asyncio.timeout(10):
                    message = await anext(z2m.messages)
                assert str(message.topic) == "zigbee2mqtt/Bad Display/set"
                assert list(json.loads(message.payload).items()) == [
                    ("remote_sensors_state", "enable"), ("remote_temperature", 21.5),
                ]
                renamed = device("Bad Display")
                assert renamed is not None and renamed.id == ids["Display"]
        finally:
            app.state.engine.dispose()
            get_settings.cache_clear()
