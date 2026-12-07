"""Gateway confirmation over a real local socket, MQTT and migrated database."""

import asyncio
import json
import logging
import socket
import sqlite3
import threading
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager, closing, suppress
from datetime import datetime
from pathlib import Path
from typing import Any

import aiomqtt
import httpx2
import pytest
from sqlalchemy import Engine, event, text, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

import thermoctl
from tests.helpers import create_settings, create_user, create_zone, create_zone_state
from tests.test_external_zigbee import _broker, _until
from tests.test_migrations import _alembic
from thermoctl.app import create_app
from thermoctl.config import Settings, get_settings
from thermoctl.db.engine import create_engine_from_settings
from thermoctl.db.models.operations import ClusterClaim
from thermoctl.services import gateway_health, shadow_loop, shadow_run
from thermoctl.services.gateway_health import GatewayHealth


@asynccontextmanager
async def _zigbee_responses(
    client: aiomqtt.Client, allowed: asyncio.Event, oversized: asyncio.Event,
) -> AsyncIterator[None]:
    request = "zigbee2mqtt/bridge/request/health_check"
    response = "zigbee2mqtt/bridge/response/health_check"
    await client.subscribe(request)

    async def respond() -> None:
        async for message in client.messages:
            if str(message.topic) == request and allowed.is_set():
                transaction = json.loads(bytes(message.payload))["transaction"]
                # Otherwise a valid answer to the open request; only its size differs.
                await client.publish(response, json.dumps({
                    "transaction": transaction, "status": "ok", "data": {"healthy": True},
                    "padding": "x" * (4096 if oversized.is_set() else 0),
                }), qos=1)

    task = asyncio.create_task(respond())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError, aiomqtt.MqttError):
            await task


async def _status(port: int) -> dict[str, Any]:
    async with asyncio.timeout(2):
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        try:
            return json.loads(await reader.readline())
        finally:
            writer.close()
            await writer.wait_closed()


async def _wait_for_status(port: int, status: str) -> dict[str, Any]:
    async with asyncio.timeout(8):
        while True:
            result = await _status(port)
            if result["status"] == status:
                return result
            await asyncio.sleep(0.02)


async def _wait_for_cycles(port: int, expected: bool) -> dict[str, Any]:
    async with asyncio.timeout(8):
        while True:
            result = await _status(port)
            if result["checks"]["cycles"] is expected:
                return result
            await asyncio.sleep(0.02)


@pytest.mark.anyio
@pytest.mark.migration
@pytest.mark.parametrize(
    "scenario", [
        "standalone", "cycle_stale", "zone_failure", "standby", "cycle_failure",
        "db", "db_hang", "broker", "coordinator", "external", "mqtt_only", "port_busy",
    ],
)
async def test_gateway_confirmation(
    migrations_database_url: str, monkeypatch: pytest.MonkeyPatch, scenario: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    reset = _alembic(migrations_database_url, "downgrade", "base")
    assert reset.returncode == 0, reset.stderr
    upgrade = _alembic(migrations_database_url, "upgrade", "head")
    assert upgrade.returncode == 0, upgrade.stderr

    with closing(socket.create_server(("127.0.0.1", 0))) as sock:
        port = sock.getsockname()[1]
    monkeypatch.setenv("THERMOCTL_DATABASE_URL", migrations_database_url)
    monkeypatch.setenv("THERMOCTL_GATEWAY_HEALTH_PORT", str(port))
    monkeypatch.setenv("THERMOCTL_GATEWAY_HEALTH_WINDOW_SECONDS", "1")
    monkeypatch.setenv("THERMOCTL_MATTER_BRIDGE", "on")
    monkeypatch.setenv("THERMOCTL_LOOP_MONITOR_ENABLED", "false")
    needs_primary = scenario in {"broker", "coordinator", "external", "mqtt_only"}
    responses = asyncio.Event()
    responses.set()
    oversized = asyncio.Event()
    if scenario == "coordinator":
        oversized.set()
    monkeypatch.setattr(gateway_health, "_COORDINATOR_POLL_SECONDS", 0.15)
    monkeypatch.setattr(gateway_health, "_COORDINATOR_MAX_AGE_SECONDS", 0.8)
    proceed = asyncio.Event()
    proceed.set()

    async def interval(_factory: object) -> float:
        await proceed.wait()
        return 0.4

    monkeypatch.setattr(shadow_loop, "_shadow_interval_s", interval)
    async with AsyncExitStack() as stack:
        broker_stack = await stack.enter_async_context(AsyncExitStack())
        if needs_primary:
            broker_port = await broker_stack.enter_async_context(_broker())
            monkeypatch.setenv("THERMOCTL_MQTT_ENABLED", "true")
            monkeypatch.setenv("THERMOCTL_MQTT_HOST", "127.0.0.1")
            monkeypatch.setenv("THERMOCTL_MQTT_PORT", str(broker_port))
            monkeypatch.setenv("THERMOCTL_MQTT_USERNAME", "zigbee-test")
            monkeypatch.setenv("THERMOCTL_MQTT_PASSWORD", "test-only")
        if scenario == "external":
            external_port = await stack.enter_async_context(_broker())
            monkeypatch.setenv("THERMOCTL_Z2M_EXTERNAL_HOST", "127.0.0.1")
            monkeypatch.setenv("THERMOCTL_Z2M_EXTERNAL_PORT", str(external_port))
            monkeypatch.setenv("THERMOCTL_Z2M_EXTERNAL_USERNAME", "zigbee-test")
            monkeypatch.setenv("THERMOCTL_Z2M_EXTERNAL_PASSWORD", "test-only")
        if scenario == "mqtt_only":
            monkeypatch.setenv("THERMOCTL_GATEWAY_HEALTH_REQUIRE_LOCAL_ZIGBEE", "false")
        get_settings.cache_clear()
        stack.callback(get_settings.cache_clear)
        app = create_app()
        engine = app.state.engine
        stack.callback(engine.dispose)
        notice_started = asyncio.Event()
        notice_cancelled = asyncio.Event()

        async def hold_notice(*_args: object) -> None:
            notice_started.set()
            try:
                await asyncio.Future()
            finally:
                notice_cancelled.set()

        if scenario == "standalone":
            monkeypatch.setattr(shadow_loop, "deliver", hold_notice)
        with Session(engine) as session:
            create_settings(session)
            create_user(session, "prüfer")
            zone = create_zone(session, "Wohnraum")
            if scenario == "standalone":
                # Losing this zone's measurement source starts a real detached
                # notice in the first cycle.
                create_zone_state(session, zone)
            zone_id = zone.id
            session.commit()
        if scenario == "coordinator":
            async with aiomqtt.Client(
                "127.0.0.1", broker_port, username="zigbee-test", password="test-only",
            ) as cached_source:
                await cached_source.publish(
                    "zigbee2mqtt/bridge/state", '"online"', qos=1, retain=True,
                )
        if scenario == "port_busy":
            blocker = socket.create_server(("127.0.0.1", port))
            stack.callback(blocker.close)
            # create_app() replaces the root handlers, so caplog has to attach here.
            health_log = logging.getLogger(gateway_health.__name__)
            health_log.addHandler(caplog.handler)
            stack.callback(health_log.removeHandler, caplog.handler)
        await stack.enter_async_context(app.router.lifespan_context(app))
        if scenario == "port_busy":
            # The confirmation is optional: its port must never stop the control loop.
            def decided() -> bool:
                with Session(engine) as session:
                    return session.execute(text(
                        "SELECT COUNT(*) FROM shadow_decision WHERE zone_id = :zone_id"
                    ), {"zone_id": zone_id}).scalar_one() >= 2

            await _until(decided)
            assert "Prüfanschluss" in caplog.text
            return

        assert (await _status(port))["status"] == "unhealthy"
        if needs_primary:
            await _until(lambda: app.state.publisher.connected)
        if scenario in {"broker", "coordinator", "external"}:
            assert not (await _status(port))["checks"]["coordinator"]
            if scenario == "external":
                await _until(lambda: app.state.external_zigbee.connected)
            zigbee = await stack.enter_async_context(aiomqtt.Client(
                "127.0.0.1", external_port if scenario == "external" else broker_port,
                username="zigbee-test", password="test-only",
            ))
            await stack.enter_async_context(_zigbee_responses(zigbee, responses, oversized))
            if scenario == "coordinator":
                # The broker remembers the old online state without a running source.
                await _until(lambda: app.state.bridge_reachable is True)
                await asyncio.sleep(0.25)
                await zigbee.publish("zigbee2mqtt/bridge/response/health_check", "not-json", qos=1)
                await zigbee.publish("zigbee2mqtt/bridge/response/health_check", json.dumps({
                    "transaction": "from-before-start", "status": "ok", "data": {"healthy": True},
                }), qos=1, retain=True)
                await asyncio.sleep(1.7)
                state = await _status(port)
                assert state["checks"]["cycles"]
                assert not state["checks"]["coordinator"]
                oversized.clear()
            else:
                await zigbee.publish("zigbee2mqtt/bridge/state", '"online"', qos=1)

        if scenario == "standby":
            # This case tests loss of regulation, independent of the update
            # confirmation window and the separate database-health poll.
            await _wait_for_cycles(port, True)
        else:
            await _wait_for_status(port, status="observing")
            await _wait_for_status(port, status="healthy")
        if scenario == "standalone":
            await asyncio.wait_for(notice_started.wait(), timeout=5)
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app, client=("192.0.2.1", 1234)),
                base_url="http://thermoctl",
            ) as client:
                loop = asyncio.get_running_loop()
                sql_started, sql_resumed = asyncio.Event(), asyncio.Event()
                resume_sql = threading.Event()
                resumed_by_request: list[bool] = []

                def pause_cycle_insert(
                    _connection: object, _cursor: object, sql: str, *_args: object,
                ) -> None:
                    if not resumed_by_request and sql.startswith("INSERT INTO shadow_decision"):
                        loop.call_soon_threadsafe(sql_started.set)
                        resumed_by_request.append(resume_sql.wait(timeout=5))
                        loop.call_soon_threadsafe(sql_resumed.set)

                event.listen(engine, "before_cursor_execute", pause_cycle_insert)
                try:
                    async with asyncio.timeout(5):
                        await sql_started.wait()
                        liveness = await client.get("/healthz")
                        assert liveness.json() == {"status": "ok", "version": thermoctl.__version__}
                finally:
                    resume_sql.set()
                    await asyncio.wait_for(sql_resumed.wait(), timeout=6)
                    event.remove(engine, "before_cursor_execute", pause_cycle_insert)
                assert resumed_by_request == [True]
                private = await client.get(
                    "/gateway-health", headers={"X-Forwarded-For": "127.0.0.1"},
                )
                assert private.status_code == 404
        elif scenario == "cycle_stale":
            proceed.clear()
            unhealthy = await _wait_for_status(port, status="unhealthy")
            assert not unhealthy["checks"]["cycles"]
            proceed.set()
            await _wait_for_status(port, status="observing")
            await _wait_for_status(port, status="healthy")
        elif scenario == "standby":
            # Mimic a competing instance with a single write. A prior read
            # would give SQLite a snapshot that the running worker can stale
            # before the write, unlike the real write-first claim path.
            with engine.begin() as connection:
                takeover = connection.execute(
                    update(ClusterClaim)
                    .where(ClusterClaim.id == 1)
                    .values(holder_id="other-instance", expires_at=datetime(2099, 1, 1))
                )
                assert takeover.rowcount == 1
            assert (await _wait_for_cycles(port, False))["status"] == "unhealthy"
        elif scenario in {"cycle_failure", "zone_failure"}:
            def failed(*_args: object, **_kwargs: object) -> None:
                raise RuntimeError("controlled cycle failure")

            # Exercise the guard outside the transaction and the per-zone
            # savepoint, whose failure is caught by the actual control cycle.
            with monkeypatch.context() as fault:
                if scenario == "zone_failure":
                    fault.setattr(shadow_run, "_process_zone", failed)
                else:
                    fault.setattr(shadow_loop, "advance_zone_state", failed)
                unhealthy = await _wait_for_status(port, status="unhealthy")
                assert not unhealthy["checks"]["cycles"]
            await _wait_for_status(port, status="observing")
            with Session(engine) as session:
                assert session.execute(text(
                    "SELECT COUNT(*) FROM shadow_decision WHERE zone_id = :zone_id"
                ), {"zone_id": zone_id}).scalar_one() >= 2
        elif scenario == "db":
            with engine.connect() as connection:
                revision = connection.scalar(text("SELECT version_num FROM alembic_version"))
            with engine.begin() as connection:
                connection.execute(text("UPDATE alembic_version SET version_num = 'old'"))
            unhealthy = await _wait_for_status(port, status="unhealthy")
            assert not unhealthy["checks"]["database"]
            with engine.begin() as connection:
                connection.execute(
                    text("UPDATE alembic_version SET version_num = :revision"),
                    {"revision": revision},
                )
            await _wait_for_status(port, status="observing")
        elif scenario == "db_hang":
            release = threading.Event()
            real_heads = gateway_health.database_heads

            def hanging(bind: Engine) -> tuple[str, ...]:
                release.wait(30)
                return real_heads(bind)

            # A check that never returns must not keep the last good result alive.
            monkeypatch.setattr(gateway_health, "database_heads", hanging)
            try:
                unhealthy = await _wait_for_status(port, status="unhealthy")
                assert not unhealthy["checks"]["database"]
                assert unhealthy["checks"]["cycles"]
            finally:
                release.set()
            await _wait_for_status(port, status="observing")
        elif scenario in {"broker", "external"}:
            await broker_stack.aclose()
            unhealthy = await _wait_for_status(port, status="unhealthy")
            assert not unhealthy["checks"]["broker"]
        elif scenario == "coordinator":
            await zigbee.publish("zigbee2mqtt/bridge/state", '"offline"', qos=1)
            await _until(lambda: app.state.bridge_reachable is False)
            # Even without a health query during the outage, the fresh online
            # message must not preserve the previous observation window.
            await zigbee.publish("zigbee2mqtt/bridge/state", '"online"', qos=1)
            await _until(lambda: app.state.bridge_reachable is True)
            await _wait_for_status(port, status="observing")
            await _wait_for_status(port, status="healthy")
            responses.clear()
            unhealthy = await _wait_for_status(port, status="unhealthy")
            assert not unhealthy["checks"]["coordinator"]

    with pytest.raises(ConnectionRefusedError):
        await _status(port)

    if scenario == "standalone":
        assert notice_cancelled.is_set()
        # A new lifespan on the same app must wait for new cycles and a new window.
        get_settings.cache_clear()
        async with app.router.lifespan_context(app):
            state = await _status(port)
            assert not state["checks"]["cycles"]
            await _wait_for_status(port, status="observing")


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["intact", "busy", "check_violation", "not_a_database"])
async def test_gateway_quick_check_blocks_confirmation_of_a_damaged_database(
    tmp_path: Path, case: str, caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`PRAGMA quick_check` once at the start of a trial boot (Probestart): a
    damaged SQLite file must never be confirmed. The watchdog then falls back,
    and the damage is a case for restoring the Datenpunkt."""
    database = tmp_path / "thermoctl.sqlite"
    if case == "not_a_database":
        database.write_bytes(b"kein SQLite" * 512)
    else:
        with closing(sqlite3.connect(database)) as conn, conn:
            conn.execute("CREATE TABLE m (id INTEGER CHECK (id > 0))")
            conn.execute("INSERT INTO m VALUES (1)")
            if case == "check_violation":
                conn.execute("PRAGMA ignore_check_constraints=ON")
                conn.execute("INSERT INTO m VALUES (-1)")
    if case == "busy":
        # A locked database says nothing about damage: asked again, then intact.
        real_check = gateway_health._quick_check
        calls: list[None] = []

        def busy_once(engine: Engine) -> list[str]:
            calls.append(None)
            if len(calls) == 1:
                raise OperationalError("PRAGMA quick_check", {}, sqlite3.OperationalError("locked"))
            return real_check(engine)

        monkeypatch.setattr(gateway_health, "_quick_check", busy_once)
        monkeypatch.setattr(gateway_health, "_DATABASE_POLL_SECONDS", 0.05)
    engine = create_engine_from_settings(Settings(database_url=f"sqlite:///{database}"))
    with closing(socket.create_server(("127.0.0.1", 0))) as sock:
        port = sock.getsockname()[1]
    health = GatewayHealth(1, require_coordinator=False)
    try:
        with caplog.at_level(logging.INFO, logger=gateway_health.__name__):
            async with health.listen(port, engine):
                await _until(lambda: "ohne Befund" in caplog.text or "Beschädigung" in caplog.text)
                state = await _status(port)
    finally:
        engine.dispose()
    intact = case in {"intact", "busy"}
    assert state["checks"]["integrity"] is intact
    if not intact:
        assert state["status"] == "unhealthy"
        assert {"check_violation": "CHECK constraint failed", "not_a_database": "not a database"}[
            case
        ] in caplog.text
    if case == "busy":
        assert len(calls) == 2
        assert caplog.text.count("nicht ausführbar") == 1


@pytest.mark.anyio
async def test_gateway_quick_check_is_sqlite_only() -> None:
    """MariaDB has no quick_check here (InnoDB checks its pages itself): the check
    must pass without touching the server, or a MariaDB gateway is never confirmed."""
    from sqlalchemy import create_engine

    health = GatewayHealth(1, require_coordinator=False)
    # No server behind it: any connection attempt would raise.
    await health._check_integrity(create_engine("mysql+pymysql://nobody@127.0.0.1:9/none"))
    assert health._sample(0.0)[1]["integrity"] is True
