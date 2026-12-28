"""A separate MQTT transport for the selected external Zigbee2MQTT devices."""

import asyncio
import json
import shutil
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import aiomqtt
import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from tests.helpers import (
    capability,
    create_all_command_outcomes,
    create_device,
    create_settings,
    integration,
)
from tests.test_actuator_switches import MerossTransportStub, _actuator_zone, _decision
from tests.test_migrations import _alembic
from tests.test_publishing import NOW, _zone_with_self_regulating_valve
from thermoctl.app import _lifespan, _process_mqtt_message, _shadow_loop_needed, create_app
from thermoctl.config import LOCAL_ZIGBEE_ID_ESCAPE, Settings, get_settings
from thermoctl.db.base import Base, utcnow
from thermoctl.db.models.device import (
    Device,
    DeviceCapabilityLink,
    DeviceProperty,
    ZoneDevice,
    ZoneTemperatureSource,
)
from thermoctl.db.models.lookup import ACTOR_SOURCES, ActorSource
from thermoctl.db.models.measurement import Measurement
from thermoctl.db.models.zone import Zone
from thermoctl.domain.interfaces import overview
from thermoctl.domain.plant_settings import arm
from thermoctl.integrations.mqtt.client import MqttClient
from thermoctl.integrations.mqtt.zigbee2mqtt import namespaced_device_id
from thermoctl.services.ingest import zone_room_temperature
from thermoctl.services.publishing import PublicationState, cycle


@pytest.fixture
def external_settings(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("THERMOCTL_Z2M_EXTERNAL_HOST", "external.example.invalid")
    monkeypatch.setenv("THERMOCTL_Z2M_EXTERNAL_PORT", "8883")
    monkeypatch.setenv("THERMOCTL_Z2M_EXTERNAL_TLS", "true")
    monkeypatch.setenv("THERMOCTL_Z2M_EXTERNAL_BASE_TOPIC", "/test/zigbee/")
    monkeypatch.setenv("THERMOCTL_Z2M_EXTERNAL_USERNAME", "sensor")
    monkeypatch.setenv("THERMOCTL_Z2M_EXTERNAL_PASSWORD", "test-secret")
    monkeypatch.setenv("THERMOCTL_Z2M_EXTERNAL_DEVICES", '["Thermometer","Ventil"]')
    return Settings(
        _env_file=None, database_url=settings.database_url, secret_key=settings.secret_key
    )


def test_external_config(external_settings: Settings) -> None:
    assert _shadow_loop_needed(external_settings)
    assert not external_settings.mqtt_enabled
    assert external_settings.z2m_external_port == 8883
    assert external_settings.z2m_external_tls
    assert external_settings.z2m_external_base_topic == "test/zigbee"
    assert external_settings.z2m_external_password is not None
    assert "test-secret" not in repr(external_settings)
    assert not external_settings.z2m_external_allow_switching


@pytest.mark.parametrize("connected,bridge,state", [
    (False, True, "missing"),
    (True, None, "configured"),
    (True, False, "missing"),
    (True, True, "running"),
])
def test_external_connection_status(
    session: Session,
    external_settings: Settings,
    connected: bool,
    bridge: bool | None,
    state: str,
) -> None:
    items = overview(session, external_settings, bridge, external_connected=connected)
    item = next(item for item in items if item.key == "mqtt")
    assert item.state == state
    assert "external.example.invalid" in repr(item)
    assert "test-secret" not in repr(item)


@pytest.mark.anyio
async def test_external_ingest_limits_device_list_and_state(
    session: Session, external_settings: Settings
) -> None:
    integration(session)
    session.flush()
    app = SimpleNamespace(state=SimpleNamespace(session_factory=lambda: Session(
        session.connection(), join_transaction_mode="create_savepoint",
    )))
    await _process_mqtt_message(
        app, external_settings, "test/zigbee/bridge/devices",
        b'[{"friendly_name":"Thermometer","type":"EndDevice"},'
        b'{"friendly_name":"Lampe","type":"Router"}]',
        external=True,
    )
    await _process_mqtt_message(
        app, external_settings, "test/zigbee/Ventil", b'{"temperature":21}',
        external=True,
    )
    await _process_mqtt_message(
        app, external_settings, "test/zigbee/Lampe", b'{"temperature":45}',
        external=True,
    )
    await _process_mqtt_message(
        app, external_settings, "zigbee2mqtt/Intern", b'{"temperature":45}',
    )
    assert set(session.scalars(select(Device.display_name))) == {
        "Thermometer (extern)", "Ventil (extern)",
    }


@pytest.mark.anyio
async def test_the_external_transport_cannot_publish_outside_the_allowlist(
    external_settings: Settings,
) -> None:
    client = MqttClient(external_settings, AsyncMock(), switching_allowed=True, external=True)
    wire = AsyncMock()
    client._client = wire
    prefix = external_settings.external_zigbee_device_prefix()
    target = namespaced_device_id(prefix, "Ventil")
    allowed_topic = f"test/zigbee/{target}/set"
    assert not await client.publishing(allowed_topic, "{}", switches=True)
    external_settings.z2m_external_allow_switching = True
    client = MqttClient(external_settings, AsyncMock(), switching_allowed=True, external=True)
    client._client = wire
    assert not await client.publishing("test/zigbee/Ventil/set", "{}", switches=True)
    assert not await client.publishing(
        f"test/zigbee/{namespaced_device_id(prefix, 'Lampe')}/set", "{}", switches=True,
    )
    assert not await client.publishing(allowed_topic, "{}", switches=False)
    assert not await client.publishing("thermoctl/availability", "{}", switches=False)
    assert not await client.publishing(allowed_topic, "{}", switches=True, retained=True)
    local = MqttClient(external_settings, AsyncMock(), switching_allowed=True)
    local._client = wire
    assert not await local.publishing(f"zigbee2mqtt/{target}/set", "{}", switches=True)
    wire.publish.assert_not_awaited()
    assert await client.publishing(allowed_topic, "{}", switches=True)
    delivery = {"qos": 1, "retain": False, "timeout": 5.0}
    wire.publish.assert_awaited_once_with("test/zigbee/Ventil/set", "{}", **delivery)

    assert await local.publishing(
        f"zigbee2mqtt/{LOCAL_ZIGBEE_ID_ESCAPE}{target}/set", "{}", switches=True,
    )
    wire.publish.assert_awaited_with(f"zigbee2mqtt/{target}/set", "{}", **delivery)


@pytest.mark.parametrize(("field", "value"), [
    ("host", "mqtt://benutzer@broker"),
    ("host", "broker:1883"),
    ("base_topic", "#"),
    ("base_topic", "/"),
    ("devices", ["sensor/eins"]),
    ("devices", ["+"]),
    ("devices", ["bridge"]),
    ("devices", [""]),
    ("port", 65536),
])
def test_external_config_rejects_ambiguous_values(
    settings: Settings, field: str, value: object
) -> None:
    with pytest.raises(ValidationError, match=f"z2m_external_{field}"):
        Settings(
            _env_file=None, database_url=settings.database_url, secret_key=settings.secret_key,
            **{f"z2m_external_{field}": value},
        )


@asynccontextmanager
async def _broker(port: int = 0) -> AsyncIterator[int]:
    directory = Path(__file__).resolve().parents[1] / "matter-bridge"
    node = shutil.which("node")
    if node is None or not (directory / "node_modules" / "aedes").is_dir():
        pytest.skip("MQTT-Broker benötigt Node und npm ci in matter-bridge")
    process = await asyncio.create_subprocess_exec(
        node, str(directory / "integration" / "test-broker.mjs"), str(port),
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        assert process.stdout is not None
        address = await asyncio.wait_for(process.stdout.readline(), 10)
        yield int(address)
    finally:
        if process.returncode is None:
            process.terminate()
        await asyncio.wait_for(process.wait(), 10)


async def _until(check: Callable[[], bool]) -> None:
    async with asyncio.timeout(10):
        while not check():
            await asyncio.sleep(0.02)


@pytest.mark.anyio
@pytest.mark.parametrize("with_primary", [False, True])
async def test_external_broker_end_to_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, with_primary: bool,
) -> None:
    """Independent authenticated sockets, device selection, routing and reconnection."""
    monkeypatch.setenv("THERMOCTL_DATABASE_URL", f"sqlite:///{tmp_path / 'external.db'}")
    monkeypatch.setenv("THERMOCTL_Z2M_EXTERNAL_HOST", "127.0.0.1")
    monkeypatch.setenv("THERMOCTL_Z2M_EXTERNAL_USERNAME", "zigbee-test")
    monkeypatch.setenv("THERMOCTL_Z2M_EXTERNAL_PASSWORD", "test-only")
    monkeypatch.setenv("THERMOCTL_Z2M_EXTERNAL_CLIENT_ID", "externer-test-client")
    monkeypatch.setenv("THERMOCTL_Z2M_EXTERNAL_BASE_TOPIC", "wohnung/zigbee")
    monkeypatch.setenv("THERMOCTL_Z2M_EXTERNAL_DEVICES", '["Thermometer","Raum-ventil"]')
    monkeypatch.setenv("THERMOCTL_Z2M_EXTERNAL_ALLOW_SWITCHING", "true")
    monkeypatch.setenv("THERMOCTL_LOOP_MONITOR_ENABLED", "false")
    if with_primary:
        monkeypatch.setenv("THERMOCTL_MQTT_ENABLED", "true")
        monkeypatch.setenv("THERMOCTL_MQTT_HOST", "127.0.0.1")
        monkeypatch.setenv("THERMOCTL_MQTT_USERNAME", "zigbee-test")
        monkeypatch.setenv("THERMOCTL_MQTT_PASSWORD", "test-only")

    async with _broker() as primary_port, AsyncExitStack() as stack:
        external_port = await stack.enter_async_context(_broker())
        monkeypatch.setenv("THERMOCTL_MQTT_PORT", str(primary_port))
        monkeypatch.setenv("THERMOCTL_Z2M_EXTERNAL_PORT", str(external_port))
        get_settings.cache_clear()
        app = create_app()
        try:
            Base.metadata.create_all(app.state.engine)
            with Session(app.state.engine) as session:
                for code, label in ACTOR_SOURCES:
                    session.add(ActorSource(code=code, label=label))
                integration(session)
                capability(session, "temperature")
                create_settings(session)
                zone = _zone_with_self_regulating_valve(session, "Raum")
                local_valve = session.scalars(select(Device)).one()
                prefix = get_settings().external_zigbee_device_prefix()
                valve_address = namespaced_device_id(prefix, "Raum-ventil")
                local_valve.external_id = valve_address
                arm(session, True, reason="lokaler Test", user_id=None)
                session.commit()
                zone_id = zone.id
            async with _lifespan(app):
                external = app.state.external_zigbee
                primary = app.state.publisher
                assert (primary is not None) == with_primary
                assert external._newer_client().identifier == "externer-test-client"
                await _until(lambda: external.connected)
                async with (
                    aiomqtt.Client(
                        "127.0.0.1", external_port, username="zigbee-test", password="test-only",
                    ) as zigbee,
                    aiomqtt.Client(
                        "127.0.0.1", primary_port, username="zigbee-test", password="test-only",
                    ) as ha,
                ):
                    await zigbee.subscribe("wohnung/zigbee/+/set")
                    await zigbee.subscribe("thermoctl/#")
                    await ha.subscribe("wohnung/zigbee/+/set")
                    await ha.subscribe("thermoctl/availability")
                    await zigbee.publish("wohnung/zigbee/bridge/state", '"online"', qos=1)
                    await zigbee.publish(
                        "wohnung/zigbee/bridge/devices",
                        '[{"friendly_name":"Thermometer"},{"friendly_name":"Raum-ventil"},'
                        '{"friendly_name":"Lampe"}]',
                        qos=1,
                    )
                    await zigbee.publish("wohnung/zigbee/Lampe", '{"temperature":99}', qos=1)
                    await ha.publish("zigbee2mqtt/Intern", '{"temperature":99}', qos=1)
                    await zigbee.publish("wohnung/zigbee/Thermometer", '{"temperature":21}', qos=1)

                    def imported() -> bool:
                        with Session(app.state.engine) as session:
                            return session.scalar(select(Measurement.id).limit(1)) is not None

                    await _until(imported)
                    assert app.state.bridge_reachable is True
                    now = utcnow()
                    publication_state = PublicationState()
                    with Session(app.state.engine) as session:
                        devices = {
                            (d.external_id, d.is_external_zigbee): d
                            for d in session.scalars(select(Device))
                        }
                        sensor_address = namespaced_device_id(prefix, "Thermometer")
                        assert set(devices) == {
                            (valve_address, False), (sensor_address, True), (valve_address, True),
                        }
                        sensor_id = devices[sensor_address, True].id
                        valve_id = devices[valve_address, True].id
                        local_valve_id = devices[valve_address, False].id
                        # A matching raw address does not qualify as external.
                        await cycle(
                            session, None, PublicationState(), "thermoctl", NOW,
                            zigbee_client=external,
                        )
                        with pytest.raises(TimeoutError):
                            async with asyncio.timeout(0.15):
                                await anext(zigbee.messages)
                        # Assign the imported devices explicitly, like the operator does.
                        session.add(ZoneTemperatureSource(
                            zone_id=zone_id, device_id=sensor_id, sort_order=0,
                        ))
                        for model in (ZoneDevice, DeviceProperty, DeviceCapabilityLink):
                            row = session.scalars(
                                select(model).where(model.device_id == local_valve_id)
                            ).one()
                            row.device_id = valve_id
                        session.commit()
                        assert zone_room_temperature(
                            session, session.get(Zone, zone_id), now, 300,
                        ).mean == Decimal("21")
                        if primary is not None:
                            await _until(lambda: primary.connected)
                        await cycle(
                            session, primary, publication_state, "thermoctl", NOW,
                            zigbee_client=external,
                        )
                    async with asyncio.timeout(5):
                        message = await anext(zigbee.messages)
                        assert str(message.topic) == "wohnung/zigbee/Raum-ventil/set"
                        assert json.loads(message.payload)["occupied_heating_setpoint"] == 21
                        assert not message.retain
                        if with_primary:
                            message = await anext(ha.messages)
                            assert str(message.topic) == "thermoctl/availability"
                    with pytest.raises(TimeoutError):
                        async with asyncio.timeout(0.15):
                            await anext(ha.messages)
                    with pytest.raises(TimeoutError):
                        async with asyncio.timeout(0.15):
                            await anext(zigbee.messages)

                await stack.aclose()
                await _until(lambda: not external.connected)
                assert app.state.bridge_reachable is None
                if primary is not None:
                    assert primary.connected
                with Session(app.state.engine) as session:
                    assert zone_room_temperature(
                        session, session.get(Zone, zone_id), now + timedelta(hours=1), 300,
                    ).mean is None

                async with _broker(external_port):
                    await _until(lambda: external.connected)
                    assert app.state.bridge_reachable is None
                    async with aiomqtt.Client(
                        "127.0.0.1", external_port, username="zigbee-test", password="test-only",
                    ) as observer:
                        await observer.subscribe("wohnung/zigbee/Raum-ventil/set")
                        with Session(app.state.engine) as session:
                            await cycle(
                                session, primary, publication_state, "thermoctl", NOW,
                                zigbee_client=external,
                            )
                        async with asyncio.timeout(1):
                            message = await anext(observer.messages)
                        assert json.loads(message.payload)["occupied_heating_setpoint"] == 21
        finally:
            app.state.engine.dispose()
            get_settings.cache_clear()


def test_external_password_can_come_from_a_mounted_secret(
    settings: Settings, session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = tmp_path / "mqtt-password"
    secret.write_text("test-only\n")
    monkeypatch.setenv("THERMOCTL_Z2M_EXTERNAL_HOST", "::1")
    monkeypatch.setenv("THERMOCTL_Z2M_EXTERNAL_PASSWORD_FILE", str(secret))
    settings = Settings(
        _env_file=None, database_url=settings.database_url, secret_key=settings.secret_key,
    )
    client = MqttClient(settings, AsyncMock(), external=True)
    with patch("thermoctl.integrations.mqtt.client.aiomqtt.Client") as wire:
        client._newer_client()
        assert wire.call_args.kwargs["identifier"] == "thermoctl-z2m"
        assert wire.call_args.kwargs["password"] == "test-only"
    item = next(item for item in overview(session, settings, None) if item.key == "mqtt")
    assert any(detail.value == "mqtt://[::1]:1883" for detail in item.details)
    assert any(detail.value == "hinterlegt" for detail in item.details)


def test_external_tls_uses_the_configured_ca(
    external_settings: Settings, monkeypatch: pytest.MonkeyPatch,
) -> None:
    external_settings.z2m_external_ca_cert = "external-test-ca.crt"
    transport = Mock()
    monkeypatch.setattr("thermoctl.integrations.mqtt.client.ssl.create_default_context", transport)
    assert MqttClient(external_settings, AsyncMock(), external=True)._tls_context() is (
        transport.return_value
    )
    transport.assert_called_once_with(cafile="external-test-ca.crt")


@pytest.mark.anyio
async def test_external_readings_never_reuse_the_local_device(
    session: Session, external_settings: Settings,
) -> None:
    local = create_device(session, "Thermometer")
    external_settings.z2m_external_devices = ("Thermometer", "thermometer")
    capability(session, "temperature")
    app = SimpleNamespace(state=SimpleNamespace(session_factory=lambda: Session(
        session.connection(), join_transaction_mode="create_savepoint",
    )))
    await _process_mqtt_message(
        app, external_settings, "test/zigbee/Thermometer", b'{"temperature":26}',
        external=True,
    )
    await _process_mqtt_message(
        app, external_settings, "test/zigbee/thermometer", b'{"temperature":21}',
        external=True,
    )
    device_ids = set(session.scalars(select(Measurement.device_id)))
    assert local.id not in device_ids
    assert len(device_ids) == 2
    assert {session.get(Device, device_id).display_name for device_id in device_ids} == {
        "Thermometer (extern)", "thermometer (extern)",
    }


def test_external_base_cannot_overlap_the_primary_command_prefix(settings: Settings) -> None:
    with pytest.raises(ValidationError, match="THERMOCTL_MQTT_PREFIX"):
        Settings(
            _env_file=None, database_url=settings.database_url, secret_key=settings.secret_key,
            mqtt_enabled=True, z2m_external_host="localhost",
            z2m_external_base_topic="thermoctl/zones/1/command",
        )


@pytest.mark.anyio
async def test_external_only_does_not_activate_meross(
    session: Session, external_settings: Settings,
) -> None:
    create_settings(session)
    create_all_command_outcomes(session)
    zone, _ = _actuator_zone(session, "meross", integration_code="meross")
    _decision(session, zone, heating=True)
    arm(session, True, reason="lokaler Test", user_id=None)
    session.flush()
    external = MqttClient(external_settings, AsyncMock(), switching_allowed=True, external=True)
    meross = MerossTransportStub()
    await cycle(
        session, None, PublicationState(), "thermoctl", NOW,
        zigbee_client=external, meross_transport=meross, meross_switching_allowed=True,
    )
    assert meross.calls == []


@pytest.mark.anyio
@pytest.mark.parametrize("with_external", [False, True])
async def test_primary_publish_failure_does_not_interrupt_external_publication(
    session: Session, external_settings: Settings, monkeypatch: pytest.MonkeyPatch,
    with_external: bool,
) -> None:
    primary = SimpleNamespace(publishing=AsyncMock(side_effect=aiomqtt.MqttError("Test")))
    external = MqttClient(external_settings, AsyncMock(), external=True)
    mock = AsyncMock(return_value=0)
    monkeypatch.setattr("thermoctl.services.publishing._send_controller_channels", mock)
    if with_external:
        await cycle(session, primary, PublicationState(), "thermoctl", NOW, zigbee_client=external)
        mock.assert_awaited_once()
    else:
        with pytest.raises(aiomqtt.MqttError):
            await cycle(session, primary, PublicationState(), "thermoctl", NOW)
        mock.assert_not_awaited()


@pytest.mark.anyio
async def test_external_import_does_not_adopt_an_existing_reserved_local_address(
    session: Session, external_settings: Settings,
) -> None:
    prefix = external_settings.external_zigbee_device_prefix()
    address = namespaced_device_id(prefix, "Thermometer")
    local = Device(
        integration_id=integration(session).id, external_id=address,
        display_name="Lokaler Fühler",
    )
    session.add(local)
    capability(session, "temperature")
    session.flush()
    app = SimpleNamespace(state=SimpleNamespace(session_factory=lambda: Session(
        session.connection(), join_transaction_mode="create_savepoint",
    )))

    await _process_mqtt_message(
        app, external_settings, "test/zigbee/Thermometer", b'{"temperature":26}',
        external=True,
    )

    reading = session.scalars(select(Measurement)).one()
    assert reading.device_id != local.id
    assert len(list(session.scalars(select(Device).where(Device.external_id == address)))) == 2


@pytest.mark.migration
def test_existing_device_keeps_its_origin_after_schema_upgrade(
    migrations_database_url: str,
) -> None:
    previous = "2d9bf13ae586"
    up = _alembic(migrations_database_url, "upgrade", "head")
    assert up.returncode == 0, up.stderr
    down = _alembic(migrations_database_url, "downgrade", previous)
    assert down.returncode == 0, down.stderr
    engine = create_engine(migrations_database_url)
    try:
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO device (integration_id, external_id, display_name, is_enabled) "
                "SELECT id, 'origin-migration-test', 'Local', true "
                "FROM integration WHERE code = 'zigbee2mqtt'"
            ))
        upgrade = _alembic(migrations_database_url, "upgrade", "head")
        assert upgrade.returncode == 0, upgrade.stderr
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO device (integration_id, external_id, display_name, "
                "is_enabled, is_external_zigbee) "
                "SELECT id, 'origin-migration-test', 'External', true, true "
                "FROM integration WHERE code = 'zigbee2mqtt'"
            ))
        denied = _alembic(migrations_database_url, "downgrade", previous)
        assert denied.returncode != 0
        assert "Downgrade mit externen Zigbee-Geräten gesperrt" in denied.stderr
        with engine.begin() as conn:
            origins = conn.execute(text(
                "SELECT display_name, is_external_zigbee FROM device "
                "WHERE external_id = 'origin-migration-test'"
            ))
            assert {name: bool(external) for name, external in origins} == {
                "Local": False, "External": True,
            }
            conn.execute(text("DELETE FROM device WHERE external_id = 'origin-migration-test'"))
    finally:
        engine.dispose()
