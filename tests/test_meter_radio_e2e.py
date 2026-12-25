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
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.helpers import create_settings
from tests.test_meter_radio import config, values
from thermoctl.app import _lifespan, create_app
from thermoctl.config import get_settings
from thermoctl.db.base import Base, utcnow
from thermoctl.db.models.lookup import ACTOR_SOURCES, ActorSource
from thermoctl.db.models.metering import Meter, MeterDay, MeterPoint, MeterReadingRow
from thermoctl.services import metering

ACL = Path(__file__).resolve().parents[1] / "docs" / "gateway-mosquitto.acl"
ADOPTED, FOUND = "0A1B2C3D", "FFFF0001"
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
