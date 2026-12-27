"""Ein MQTT-Befehl wirkt auch dann, wenn die Datenbank in dem Moment belegt ist (Karte 1D0465F8).

Von Ende zu Ende: echter mosquitto, echter `MqttClient`, echter Befehlsweg, echte Datenbank und
eine **echte** Sperre -- keine nachgebaute Ausnahme:

* SQLite: eine zweite Verbindung schreibt fest, nachdem der Befehl gelesen und bevor er
  geschrieben hat -> „database is locked“ (SQLITE_BUSY_SNAPSHOT);
* MariaDB: eine zweite, schwerere Transaktion verklemmt sich mit dem Befehl -> 1213.

Der Befehl wird einmal wiederholt und wirkt. Ohne Docker (mosquitto) wird übersprungen; die
MariaDB-Fassung braucht `THERMOCTL_TEST_DATABASE_URL` auf MariaDB.
"""

import asyncio
import shutil
import sqlite3
import subprocess
import threading
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import aiomqtt
import pytest
from sqlalchemy import Engine, delete, event, select, text
from sqlalchemy.orm import Session

from tests.test_remote_control_race import _committed_zone, _remove_committed_data
from thermoctl.app import _process_mqtt_message
from thermoctl.config import get_settings
from thermoctl.db.base import Base
from thermoctl.db.engine import create_engine_from_settings, session_factory
from thermoctl.db.models.lookup import ActorSource
from thermoctl.db.models.override import ZoneOverride
from thermoctl.integrations.mqtt.client import MqttClient
from thermoctl.integrations.mqtt.commands import command_subscriptions

PREFIX = "kollision"
WRITES = ("INSERT", "UPDATE", "DELETE")


@pytest.fixture(scope="module")
def broker_port() -> Iterator[int]:
    docker = shutil.which("docker")
    if docker is None or subprocess.run([docker, "info"], capture_output=True).returncode:  # noqa: S603
        pytest.skip("mosquitto braucht Docker")
    name = f"thermoctl-kollision-{uuid4().hex[:8]}"
    script = (
        "printf 'listener 1883\\nallow_anonymous true\\n' > /tmp/c && exec mosquitto -c /tmp/c"  # noqa: S108
    )
    subprocess.run(  # noqa: S603 - feste Argumente
        [docker, "run", "-d", "--name", name, "-p", "127.0.0.1::1883",
         "--entrypoint", "sh", "eclipse-mosquitto:2", "-ec", script],
        check=True, capture_output=True,
    )
    try:
        for _ in range(600):
            logs = subprocess.run([docker, "logs", name], capture_output=True, text=True)  # noqa: S603
            if " running" in logs.stdout + logs.stderr:
                break
            subprocess.run(["/bin/sleep", "0.2"], check=True)  # noqa: S603
        yield int(subprocess.run(  # noqa: S603
            [docker, "port", name, "1883/tcp"], capture_output=True, text=True, check=True,
        ).stdout.split(":")[-1])
    finally:
        subprocess.run([docker, "rm", "-f", name], capture_output=True)  # noqa: S603


async def _send_temporary_setpoint(engine: Engine, port: int, zone_id: int) -> None:
    """Schickt den Befehl über den Broker und wartet auf die Antwort von thermoctl."""
    settings = get_settings().model_copy(
        update={
            "mqtt_enabled": True, "mqtt_host": "127.0.0.1", "mqtt_port": port,
            "mqtt_prefix": PREFIX, "mqtt_username": None, "mqtt_password": None,
            "mqtt_tls": False,
        }
    )
    app = SimpleNamespace(
        state=SimpleNamespace(session_factory=session_factory(engine), publisher=None)
    )
    handled = asyncio.Event()
    errors: list[Exception] = []

    async def handle(topic: str, payload: bytes, **_: object) -> None:
        try:
            await _process_mqtt_message(app, settings, topic, payload)  # type: ignore[arg-type]
        except Exception as exc:
            errors.append(exc)
        finally:
            handled.set()

    client = MqttClient(
        settings, handle, switching_allowed=False,
        extra_subscriptions=command_subscriptions(PREFIX),
    )
    app.state.publisher = client
    running = asyncio.create_task(client.run())
    try:
        async with aiomqtt.Client("127.0.0.1", port) as sender:
            await sender.subscribe(f"{PREFIX}/zones/{zone_id}/state/setpoint", qos=1)
            # Der Befehl ist nicht retained: senden, bis thermoctl abonniert hat.
            async with asyncio.timeout(30):
                while not client.connected:
                    await asyncio.sleep(0.05)
                await asyncio.sleep(0.5)
                await sender.publish(
                    f"{PREFIX}/zones/{zone_id}/command/temporary_setpoint", b"23.5", qos=1
                )
                await handled.wait()
                assert errors == []
                answer = await anext(aiter(sender.messages))
                assert Decimal(answer.payload.decode()) == Decimal("23.5")
    finally:
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)


def _overrides(engine: Engine, zone_id: int) -> list[Decimal]:
    with Session(engine) as after:
        return list(after.scalars(
            select(ZoneOverride.temperature_c).where(ZoneOverride.zone_id == zone_id)
        ))


@pytest.mark.anyio
async def test_a_command_still_takes_effect_when_sqlite_says_database_is_locked(
    tmp_path: Path, broker_port: int,
) -> None:
    path = tmp_path / "kollision.db"
    settings = get_settings().model_copy(update={"database_url": f"sqlite:///{path}"})
    engine = create_engine_from_settings(settings)
    refused: list[str] = []
    overtaking: list[str] = []
    armed: list[bool] = []

    def overtake(conn, cursor, statement, *_: object) -> None:  # type: ignore[no-untyped-def]
        if statement.startswith("BEGIN"):
            armed[:] = [True]
        elif armed and statement.startswith(WRITES):
            armed.clear()
            # Eine andere Verbindung will festschreiben, nachdem der Befehl schon gelesen hat
            # -- bei jedem Versuch.
            other = sqlite3.connect(path, timeout=0)
            try:
                with other:
                    other.execute("UPDATE actor_source SET label = label || ' '")
                overtaking.append("durch")
            except sqlite3.OperationalError:
                overtaking.append("abgeprallt")
            finally:
                other.close()

    try:
        Base.metadata.create_all(engine)
        with Session(engine) as setup:
            setup.add(ActorSource(code="web", label="web"))
            setup.commit()
        zone_id = _committed_zone(engine)
        event.listen(engine, "before_cursor_execute", overtake)
        event.listen(engine, "handle_error", lambda c: refused.append(str(c.original_exception)))

        await _send_temporary_setpoint(engine, broker_port, zone_id)

        assert refused == ["database is locked"]
        # Der zweite Versuch hält die Schreibsperre schon beim Lesen: nicht mehr überholbar.
        assert overtaking == ["durch", "abgeprallt"]
        assert _overrides(engine, zone_id) == [Decimal("23.5")]
    finally:
        engine.dispose()


@pytest.mark.anyio
async def test_a_command_still_takes_effect_after_a_mariadb_deadlock(
    engine: Engine, broker_port: int,
) -> None:
    if engine.dialect.name not in ("mysql", "mariadb"):
        pytest.skip("braucht MariaDB (THERMOCTL_TEST_DATABASE_URL): SQLite kennt keinen 1213")
    zone_id = _committed_zone(engine)
    command_engine = create_engine_from_settings(get_settings().model_copy(
        update={"database_url": engine.url.render_as_string(hide_password=False)}
    ))
    refused: list[int] = []
    zone_locked = threading.Event()
    other_holds_source = threading.Event()
    other_failures: list[BaseException] = []

    def other_transaction() -> None:
        try:
            with engine.connect() as other, other.begin() as transaction:
                # Schwerer als der Befehl, damit InnoDB ihn als Opfer wählt.
                for number in range(50):
                    other.execute(
                        text("INSERT INTO actor_source (code, label) VALUES (:c, :c)"),
                        {"c": f"last{number}"},
                    )
                other.execute(text("SELECT id FROM actor_source WHERE code='system' FOR UPDATE"))
                other_holds_source.set()
                assert zone_locked.wait(30)
                # Wartet auf den Befehl, der gleich auf `actor_source` wartet: Verklemmung.
                other.execute(
                    text("SELECT id FROM zone WHERE id=:z FOR UPDATE"), {"z": zone_id}
                )
                transaction.rollback()
        except BaseException as exc:  # im Testthread sichtbar machen
            other_failures.append(exc)

    def lock_seen(conn, cursor, statement, *_: object) -> None:  # type: ignore[no-untyped-def]
        if not zone_locked.is_set() and "FOR UPDATE" in statement and "FROM zone" in statement:
            zone_locked.set()
            # Die andere Seite soll zuerst warten; ohne ihre Sperranfrage keine Verklemmung.
            with engine.connect() as observer:
                for _ in range(300):
                    if observer.execute(
                        text("SELECT COUNT(*) FROM information_schema.innodb_trx "
                             "WHERE trx_state = 'LOCK WAIT'")
                    ).scalar_one():
                        return
                    threading.Event().wait(0.05)

    other = threading.Thread(target=other_transaction)
    try:
        event.listen(command_engine, "after_cursor_execute", lock_seen)
        event.listen(
            command_engine, "handle_error",
            lambda c: refused.append(c.original_exception.args[0]),
        )
        other.start()
        assert other_holds_source.wait(30)

        await _send_temporary_setpoint(command_engine, broker_port, zone_id)

        other.join(30)
        assert other_failures == []
        assert refused == [1213]
        assert _overrides(engine, zone_id) == [Decimal("23.5")]
    finally:
        zone_locked.set()
        other.join(30)
        command_engine.dispose()
        with Session(engine) as cleanup:
            cleanup.execute(delete(ActorSource).where(ActorSource.code.like("last%")))
            cleanup.commit()
        _remove_committed_data(engine)
