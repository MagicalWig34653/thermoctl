"""Local update confirmation, scoped to one running web and control process."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from time import monotonic
from typing import Literal
from uuid import uuid4

from aiomqtt import MqttError
from sqlalchemy import Engine
from sqlalchemy.exc import DatabaseError, OperationalError

from thermoctl.db.schema_state import database_heads, migration_head
from thermoctl.integrations.mqtt.client import MqttClient
from thermoctl.integrations.mqtt.zigbee2mqtt import health_request_topic

log = logging.getLogger(__name__)

_DATABASE_POLL_SECONDS = 1.0
_DATABASE_MAX_AGE_SECONDS = 3.0
_COORDINATOR_POLL_SECONDS = 10.0
_COORDINATOR_MAX_AGE_SECONDS = 25.0
Status = Literal["unhealthy", "observing", "healthy"]


class GatewayHealth:
    def __init__(self, window_seconds: int, *, require_coordinator: bool) -> None:
        self.clients: list[MqttClient] = []
        self.coordinator: tuple[MqttClient, str] | None = None
        self._require_coordinator = require_coordinator
        self._coordinator_online = False
        self._coordinator_expires = 0.0
        self._transaction: str | None = None
        self._window_seconds = window_seconds
        self._good_since: float | None = None
        self._cycles = 0
        self._cycle_expires = 0.0
        self._database_expires = 0.0
        self._integrity = False

    def cycle_completed(self, interval: int) -> None:
        now = monotonic()
        # Check the old deadline before extending it: a cycle can recover
        # between two watchdog queries, but must not hide a missed deadline.
        self._sample(now)
        self._cycles = min(self._cycles + 1, 2)
        # The loop sleeps one interval *after* each completed pass. Allow
        # one further interval for the next pass to finish.
        self._cycle_expires = now + 2 * interval
        self._sample(now)

    def cycle_failed(self) -> None:
        self._cycle_expires = 0.0
        self._good_since = None

    def coordinator_changed(self, online: bool) -> None:
        self._coordinator_online = online
        if not online:
            self._coordinator_expires = 0.0
            self._transaction = None
        self._sample(monotonic())

    def coordinator_response(self, payload: bytes) -> None:
        if self._transaction is None or len(payload) > 4096:
            return
        try:
            response = json.loads(payload)
        except ValueError:
            return
        if not isinstance(response, dict) or response.get("transaction") != self._transaction:
            return
        self._transaction = None
        data = response.get("data")
        healthy = (
            response.get("status") == "ok" and isinstance(data, dict)
            and data.get("healthy") is True
        )
        now = monotonic()
        self._sample(now)
        self._coordinator_expires = now + _COORDINATOR_MAX_AGE_SECONDS if healthy else 0.0
        self._sample(now)

    def broker_disconnected(self, *, carries_coordinator: bool) -> None:
        if carries_coordinator:
            # Require a fresh bridge state on this MQTT session.
            self.coordinator_changed(False)
        self._good_since = None

    def _sample(self, now: float) -> tuple[Status, dict[str, bool]]:
        checks = {
            "database": now < self._database_expires,
            "integrity": self._integrity,
            "cycles": self._cycles >= 2 and now < self._cycle_expires,
            "broker": all(client.connected for client in self.clients),
            "coordinator": not self._require_coordinator or (
                self._coordinator_online and now < self._coordinator_expires
            ),
        }
        if not all(checks.values()):
            self._good_since = None
            return "unhealthy", checks
        if self._good_since is None:
            self._good_since = now
        if now - self._good_since < self._window_seconds:
            return "observing", checks
        return "healthy", checks

    async def _watch_database(self, engine: Engine, head: str | None) -> None:
        while True:
            started = monotonic()
            heads = await asyncio.to_thread(database_heads, engine)
            at_head = head is not None and heads == (head,)
            now = monotonic()
            # A hung check expires even when the previous check succeeded. A
            # slow result may never renew coverage for time since it began.
            self._sample(now)
            self._database_expires = started + _DATABASE_MAX_AGE_SECONDS if at_head else 0.0
            self._sample(now)
            await asyncio.sleep(_DATABASE_POLL_SECONDS)

    async def _check_integrity(self, engine: Engine) -> None:
        """`PRAGMA quick_check` once at the start of a trial boot (Probestart).

        A damaged file is never confirmed: the watchdog falls back and restores the
        Datenpunkt (docs/konzept-gateway-updates.md). Only SQLite; InnoDB checks
        its pages itself.
        """
        if engine.dialect.name != "sqlite":
            self._integrity = True
            return
        retried = False
        while True:
            try:
                result = await asyncio.to_thread(_quick_check, engine)
                break
            except OperationalError:
                # Locked or busy says nothing about the file: ask again.
                if not retried:
                    log.warning("SQLite-quick_check nicht ausführbar, neuer Versuch", exc_info=True)
                retried = True
                await asyncio.sleep(_DATABASE_POLL_SECONDS)
            except DatabaseError as error:
                result = [str(error.orig)]
                break
        self._integrity = result == ["ok"]
        if self._integrity:
            log.info("SQLite-quick_check ohne Befund")
        else:
            log.error("SQLite-quick_check meldet eine Beschädigung: %s", "; ".join(result[:5]))
        self._sample(monotonic())

    async def _watch_coordinator(self, client: MqttClient, base: str) -> None:
        topic = health_request_topic(base)
        while True:
            if client.connected and self._coordinator_online:
                # A retained online state may outlive Zigbee2MQTT after a broker
                # crash. Only a response to this process's fresh request counts.
                self._transaction = uuid4().hex
                with suppress(MqttError):
                    await client.publishing(
                        topic, json.dumps({"transaction": self._transaction}), switches=False
                    )
            await asyncio.sleep(_COORDINATOR_POLL_SECONDS)

    def _send(self, _reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        status, checks = self._sample(monotonic())
        # One small, fixed-shape response per connection, independent of input.
        writer.write(json.dumps({"status": status, "checks": checks}).encode() + b"\n")
        writer.close()

    @asynccontextmanager
    async def listen(self, port: int, engine: Engine) -> AsyncIterator[None]:
        head = migration_head()
        try:
            server = await asyncio.start_server(self._send, host="127.0.0.1", port=port)
        except OSError:
            # Optional confirmation for an updater: without it the update is not
            # confirmed, but heating control must still start.
            log.exception("Lokaler Prüfanschluss auf Port %s konnte nicht geöffnet werden", port)
            yield
            return
        async with server:
            tasks = [
                asyncio.create_task(self._watch_database(engine, head)),
                asyncio.create_task(self._check_integrity(engine)),
            ]
            if self.coordinator is not None:
                tasks.append(asyncio.create_task(self._watch_coordinator(*self.coordinator)))
            try:
                yield
            finally:
                for task in tasks:
                    task.cancel()
                for task in tasks:
                    with suppress(asyncio.CancelledError):
                        await task


def _quick_check(engine: Engine) -> list[str]:
    with engine.connect() as connection:
        return list(connection.exec_driver_sql("PRAGMA quick_check").scalars())
