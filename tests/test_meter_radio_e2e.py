"""A water meter reports over a real Mosquitto and thermoctl stores the value (A47DD70E).

The broker runs with the shipped gateway ACL, the running application subscribes with its
own account, and a stand-in for the radio board publishes as the firmware does: retained,
QoS 1, with a last will. All numbers and values are invented.
"""

import asyncio
import logging
import shutil
import subprocess
from collections.abc import Callable, Iterator
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import aiomqtt
import httpx2
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.helpers import create_settings, create_zone
from tests.meter_fixtures import token
from tests.test_meter_radio import config, values
from thermoctl.app import _lifespan, create_app
from thermoctl.config import get_settings
from thermoctl.db.base import Base, utcnow
from thermoctl.db.models.lookup import ACTOR_SOURCES, ActorSource
from thermoctl.db.models.metering import Meter, MeterDay, MeterPoint, MeterReadingRow
from thermoctl.services import metering

ACL = Path(__file__).resolve().parents[1] / "docs" / "gateway-mosquitto.acl"
ADOPTED, FOUND = "0A1B2C3D", "FFFF0001"
NEWCOMER = "FFFF0002"
D = Decimal


@pytest.fixture(scope="module")
def broker() -> Iterator[int]:
    docker = shutil.which("docker")
    if docker is None or subprocess.run([docker, "info"], capture_output=True).returncode:  # noqa: S603
        pytest.skip("mosquitto braucht Docker")
    name = f"thermoctl-meter-{uuid4().hex[:8]}"
    acl = ACL.read_bytes()
    users = (
        "mosquitto_passwd -b -c /tmp/p thermoctl test-only && "
        "mosquitto_passwd -b /tmp/p zaehlerfunk test-only"
    )
    script = (
        f"umask 077; cat > /tmp/acl; {users} && printf '%s\\n' 'listener 1883' "  # noqa: S108
        "'allow_anonymous false' 'password_file /tmp/p' 'acl_file /tmp/acl' > /tmp/c && "
        "chown mosquitto:mosquitto /tmp/p /tmp/acl && chmod 644 /tmp/c && "
        "exec mosquitto -c /tmp/c"
    )
    process = subprocess.Popen(  # noqa: S603 - fixed arguments
        [docker, "run", "--rm", "-i", "--name", name, "-p", "127.0.0.1::1883",
         "--entrypoint", "sh", "eclipse-mosquitto:2", "-ec", script],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        assert process.stdin is not None
        process.stdin.write(acl)
        process.stdin.close()
        for _ in range(600):
            logs = subprocess.run(  # noqa: S603
                [docker, "logs", name], capture_output=True, text=True,
            )
            if " running" in logs.stdout + logs.stderr:
                break
            assert process.poll() is None, "mosquitto ist nicht gestartet"
            subprocess.run(["/bin/sleep", "0.2"], check=True)  # noqa: S603
        port = subprocess.run(  # noqa: S603
            [docker, "port", name, "1883/tcp"], capture_output=True, text=True, check=True,
        ).stdout.split(":")[-1]
        yield int(port)
    finally:
        subprocess.run([docker, "rm", "-fv", name], capture_output=True)  # noqa: S603
        process.wait(timeout=30)


async def _until(check: Callable[[], bool]) -> None:
    async with asyncio.timeout(15):
        while not check():
            await asyncio.sleep(0.02)


@pytest.mark.anyio
async def test_a_meter_value_arrives_and_is_stored(
    broker: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("THERMOCTL_DATABASE_URL", f"sqlite:///{tmp_path / 'meters.db'}")
    monkeypatch.setenv("THERMOCTL_MQTT_ENABLED", "true")
    monkeypatch.setenv("THERMOCTL_MQTT_HOST", "127.0.0.1")
    monkeypatch.setenv("THERMOCTL_MQTT_PORT", str(broker))
    monkeypatch.setenv("THERMOCTL_MQTT_USERNAME", "thermoctl")
    monkeypatch.setenv("THERMOCTL_MQTT_PASSWORD", "test-only")
    monkeypatch.setenv("THERMOCTL_LOOP_MONITOR_ENABLED", "false")
    get_settings.cache_clear()
    app = create_app()
    started = utcnow()
    try:
        Base.metadata.create_all(app.state.engine)
        with Session(app.state.engine) as session:
            for code, label in ACTOR_SOURCES:
                session.add(ActorSource(code=code, label=label))
            create_settings(session)
            metering.adopt_meter(
                session, name="Cold water", kind="cold_water", source="mqtt",
                external_id=ADOPTED, start_value=D("125"), at=started - timedelta(hours=1),
            )
            session.commit()

        def rows() -> list[tuple[Decimal, bool]]:
            with Session(app.state.engine) as session:
                return [
                    (row.value, row.received_at >= started.replace(microsecond=0))
                    for row in session.scalars(select(MeterReadingRow))
                ]

        def last() -> tuple[Decimal, object]:
            with Session(app.state.engine) as session:
                meter = session.scalars(select(Meter)).one()
                return meter.last_value, meter.last_at

        async with aiomqtt.Client(
            "127.0.0.1", broker, username="zaehlerfunk", password="test-only",
            will=aiomqtt.Will("zaehlerfunk/status", b"offline", qos=1, retain=True),
        ) as board:

            async def send(message: tuple[str, bytes]) -> None:
                await board.publish(*message, qos=1, retain=True)

            # Everything the board sent before thermoctl started is redelivered as retained.
            await send(("zaehlerfunk/status", b"online"))
            for number in (ADOPTED, FOUND):
                await send(config(number))
                await send(values(number, total="125.300"))
            before = last()

            with caplog.at_level(logging.DEBUG, logger="thermoctl"):
                async with _lifespan(app):
                    inbox = app.state.meter_inbox
                    await _until(lambda: bool(inbox.discovered()))
                    await _until(lambda: inbox.receiver("mqtt") is not None)
                    # A retained value is not a fresh reception: nothing is stored.
                    assert rows() == []
                    assert last() == before
                    (found,) = inbox.discovered()
                    assert (found.external_id, found.received_at) == (FOUND, None)

                    # After a new connection the board announces its meters again and
                    # repeats the last value without the retain flag: age unknown.
                    await send(config(ADOPTED))
                    await send(values(ADOPTED, total="125.300"))
                    # Messages keep their order: once these are there, the two above are.
                    await send(values(FOUND, total="9.4"))
                    await send(values(FOUND, total="9.5"))
                    await _until(lambda: inbox.discovered()[0].received_at is not None)
                    assert rows() == []
                    assert last() == before

                    await send(values(ADOPTED, total="125.678"))
                    await _until(lambda: bool(rows()))

                    assert rows() == [(D("125.678"), True)]
                    with Session(app.state.engine) as session:
                        booked = session.scalars(select(MeterDay.consumption)).all()
                        assert sum(booked) == D("0.678")
                        assert len(session.scalars(select(Meter)).all()) == 1
                        assert len(session.scalars(select(MeterPoint)).all()) == 1
                stored = last()

                # After a restart the broker redelivers the last value: nothing changes.
                async with _lifespan(app):
                    inbox = app.state.meter_inbox
                    await _until(lambda: len(inbox.discovered()) == 1)
                    assert last() == stored
                    assert rows() == [(D("125.678"), True)]
                    # The announcements were redelivered too: the first live value may be
                    # a repeated one, the one after it counts.
                    await send(values(ADOPTED, total="125.700"))
                    # Messages keep their order: once this one is there, the one above is.
                    await send(values(FOUND, total="9.6"))
                    await _until(lambda: inbox.discovered()[0].value == D("9.6"))
                    assert last() == stored

                    await send(values(ADOPTED, total="125.900"))
                    await _until(lambda: last()[0] == D("125.900"))

        for secret in (ADOPTED, FOUND, "125.678"):
            assert secret not in caplog.text
    finally:
        app.state.engine.dispose()
        get_settings.cache_clear()


@pytest.mark.anyio
async def test_a_found_meter_is_adopted_and_read_over_rest_and_mcp(
    broker: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The whole way of card 0E1BC613: the board reports, a manager adopts over REST, a
    resident reads over REST and MCP, each with their own right."""
    for name, value in {
        "DATABASE_URL": f"sqlite:///{tmp_path / 'meters.db'}",
        "MQTT_ENABLED": "true", "MQTT_HOST": "127.0.0.1", "MQTT_PORT": str(broker),
        "MQTT_USERNAME": "thermoctl", "MQTT_PASSWORD": "test-only",
        "LOOP_MONITOR_ENABLED": "false",
        "MCP_MODE": "path", "PUBLIC_URL": "https://thermo.example.invalid",
    }.items():
        monkeypatch.setenv(f"THERMOCTL_{name}", value)
    get_settings.cache_clear()
    app = create_app()
    try:
        Base.metadata.create_all(app.state.engine)
        with Session(app.state.engine) as session:
            for code, label in ACTOR_SOURCES:
                session.add(ActorSource(code=code, label=label))
            create_settings(session)
            bath = create_zone(session, "bath").id
            keys = {
                name: {"Authorization": f"Bearer {token(session, name, *rights)}"}
                for name, rights in {
                    "manager": [("meter.manage", None)],
                    "resident": [("meter.read", bath)],
                }.items()
            }
            session.commit()

        async with aiomqtt.Client(
            "127.0.0.1", broker, username="zaehlerfunk", password="test-only"
        ) as board:

            async def send(message: tuple[str, bytes]) -> None:
                await board.publish(*message, qos=1, retain=True)

            await send(("zaehlerfunk/status", b"online"))
            await send(config(NEWCOMER))
            await send(values(NEWCOMER, total="125.300"))

            async with _lifespan(app), httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app),
                base_url="https://thermo.example.invalid",
            ) as http:

                async def tool(who: str, name: str, **arguments: object) -> dict:
                    response = await http.post("/mcp/", headers=keys[who] | {
                        "Accept": "application/json, text/event-stream",
                        "MCP-Protocol-Version": "2025-06-18",
                    }, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                             "params": {"name": name, "arguments": arguments}})
                    assert response.status_code == 200, response.text
                    return response.json()["result"]

                await _until(lambda: NEWCOMER in str(app.state.meter_inbox.discovered()))
                listed = await http.get("/api/v1/meters/discovered", headers=keys["manager"])
                [entry] = [e for e in listed.json() if e["meter_number"] == NEWCOMER]
                assert NEWCOMER in str(await tool("manager", "list_discovered_meters"))
                adopted = await http.post(
                    "/api/v1/meter-points", headers=keys["manager"],
                    json={"discovered_id": entry["id"], "name": "Cold water bath",
                          "zone_id": bath},
                )
                assert adopted.status_code == 201, adopted.text
                point = f"/api/v1/meter-points/{adopted.json()['id']}"

                # The first live value after the announcement may be a repetition.
                await send(values(NEWCOMER, total="125.400"))

                async def read() -> dict:
                    response = await http.get(point, headers=keys["resident"])
                    # SQLite may answer "changed meanwhile" while the value is being booked.
                    assert response.status_code in (200, 409), response.text
                    return response.json()

                async with asyncio.timeout(15):
                    while (await read()).get("reading") != "125.678":
                        # Repeated, so that the order of the two deliveries does not matter.
                        await send(values(NEWCOMER, total="125.678"))
                        await asyncio.sleep(0.2)
                month = (await http.get(
                    f"{point}/consumption?period=month", headers=keys["resident"]
                )).json()
                assert month["total"] == "0.378"
                over_mcp = await tool(
                    "resident", "read_consumption",
                    point_id=adopted.json()["id"], period="month",
                )
                assert '"0.378"' in over_mcp["content"][0]["text"]

                # The manager sees the meter, never its consumption.
                seen = await http.get(point, headers=keys["manager"])
                assert seen.json()["meter_number"] == NEWCOMER
                assert seen.json()["reading"] is None and "125.6" not in seen.text
                refused = await http.get(f"{point}/consumption", headers=keys["manager"])
                assert refused.status_code == 403
                denied = await tool(
                    "manager", "read_consumption", point_id=adopted.json()["id"]
                )
                assert denied["isError"] is True
                assert "meter.read" in denied["content"][0]["text"]
    finally:
        app.state.engine.dispose()
        get_settings.cache_clear()
