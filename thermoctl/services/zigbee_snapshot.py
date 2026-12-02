"""Publish an anonymous snapshot locally for the registered Fleet gateway agent."""

import asyncio
import json
import logging
from datetime import UTC
from pathlib import Path
from tempfile import NamedTemporaryFile

from fastapi import FastAPI

from thermoctl.config import Settings
from thermoctl.domain.zigbee_map import REQUEST_PAYLOAD, ZigbeeMapState, zigbee_map_state
from thermoctl.integrations.mqtt.zigbee2mqtt import request_topic

log = logging.getLogger(__name__)
SCAN_INTERVAL_S = 3600
RECONNECT_CHECK_S = 10


def write_fleet_snapshot(path: Path, state: ZigbeeMapState) -> None:
    snapshot, taken_at = state.snapshot, state.taken_at
    if snapshot is None or taken_at is None:
        return
    indices = {n.id: i for i, n in enumerate(snapshot.nodes)}
    if taken_at.tzinfo is None:
        taken_at = taken_at.replace(tzinfo=UTC)
    body = {
        "taken_at": taken_at.isoformat(),
        "nodes": [{"role": n.kind, "depth": n.depth, "lqi": n.best_lqi} for n in snapshot.nodes],
        "links": [
            {"source": indices[link.source], "target": indices[link.target], "lqi": link.lqi}
            for link in snapshot.links
        ],
    }
    # The agent mounts the directory read-only and runs as a different user.
    # This file contains only fields already projected for the Fleet protocol.
    with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump(body, file, separators=(",", ":"))
            file.close()
            temporary.chmod(0o644)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


async def request_map(app: FastAPI, settings: Settings) -> bool:
    """Ask the configured broker, sharing the request cooldown with the web UI."""
    state = zigbee_map_state(app)
    if state.retry_after_s():
        return False
    external = settings.z2m_external_host is not None
    publisher = getattr(app.state, "external_zigbee" if external else "publisher", None)
    if publisher is None:
        return False
    base = settings.z2m_external_base_topic if external else settings.mqtt_base_topic
    previous = state.mark_requested()
    sent = False
    try:
        sent = bool(
            await publisher.publishing(request_topic(base), REQUEST_PAYLOAD, switches=False)
        )
        return sent
    finally:
        if not sent:
            state.restore_request(previous)


async def scan_for_fleet(app: FastAPI, settings: Settings) -> None:
    """Collect at most hourly on an explicitly configured gateway."""
    while True:
        try:
            sent = await request_map(app, settings)
        except Exception:
            # A broker error during publish (`request_map` already took the request back,
            # so it does not throttle) must not end the hourly scan for the process lifetime.
            log.warning("Zigbee-Netzkarte für Fleet konnte nicht angefragt werden.", exc_info=True)
            sent = False
        await asyncio.sleep(SCAN_INTERVAL_S if sent else RECONNECT_CHECK_S)
