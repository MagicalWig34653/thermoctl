"""Local update confirmation, scoped to one running web and control process."""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from time import monotonic
from typing import Literal

from sqlalchemy import Engine

from thermoctl.db.schema_state import database_heads, migration_head
from thermoctl.integrations.mqtt.client import MqttClient

_DATABASE_POLL_SECONDS = 1.0
_DATABASE_MAX_AGE_SECONDS = 3.0
Status = Literal["unhealthy", "observing", "healthy"]


class GatewayHealth:
    def __init__(self, window_seconds: int, *, require_coordinator: bool) -> None:
        self.clients: list[MqttClient] = []
        self._require_coordinator = require_coordinator
        self._coordinator_online = False
        self._window_seconds = window_seconds
        self._good_since: float | None = None
        self._cycles = 0
        self._cycle_expires = 0.0
        self._database_expires = 0.0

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
        self._sample(monotonic())

    def broker_disconnected(self, *, carries_coordinator: bool) -> None:
        if carries_coordinator:
            # Require a fresh bridge state on this MQTT session.
            self._coordinator_online = False
        self._good_since = None

    def _sample(self, now: float) -> tuple[Status, dict[str, bool]]:
        checks = {
            "database": now < self._database_expires,
            "cycles": self._cycles >= 2 and now < self._cycle_expires,
            "broker": all(client.connected for client in self.clients),
            "coordinator": not self._require_coordinator or self._coordinator_online,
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

    def _send(self, _reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        status, checks = self._sample(monotonic())
        # One small, fixed-shape response per connection, independent of input.
        writer.write(json.dumps({"status": status, "checks": checks}).encode() + b"\n")
        writer.close()

    @asynccontextmanager
    async def listen(self, port: int, engine: Engine) -> AsyncIterator[None]:
        head = migration_head()
        server = await asyncio.start_server(self._send, host="127.0.0.1", port=port)
        async with server:
            database_watch = asyncio.create_task(self._watch_database(engine, head))
            try:
                yield
            finally:
                database_watch.cancel()
                with suppress(asyncio.CancelledError):
                    await database_watch
