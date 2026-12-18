"""Detached Meross device reconciliation, started from the shadow loop
(`services/shadow_loop.py`) -- moved out of `app.py` unchanged (Entflechten L5)."""

import asyncio
import logging
from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session, sessionmaker

from thermoctl.config import Settings, get_settings
from thermoctl.db.background import run_sql
from thermoctl.db.engine import session_scope
from thermoctl.domain.device_survey import MEROSS_RECONCILE_INTERVAL_SECONDS
from thermoctl.domain.meross_account import with_account
from thermoctl.services.meross_discovery import fetch_devices as fetch_meross_devices
from thermoctl.services.meross_discovery import save_devices as save_meross_devices
from thermoctl.services.meross_session import MerossSessionCache

if TYPE_CHECKING:
    from fastapi import FastAPI

log = logging.getLogger(__name__)

# Strong references to the running reconciliation tasks, for the same reason as the
# notice tasks in `services/shadow_loop.py`: asyncio itself only holds weak references.
_running_meross_refreshes: set[asyncio.Task[None]] = set()

# How often the Meross device list is reconciled. A socket is rarely added, and every
# pass is a sign-in to somebody else's cloud -- hourly is enough, and it happens once at
# startup anyway. The number itself lives in `domain/device_survey.py`, because the
# device page derives its Meross silence threshold from the same interval -- one
# constant instead of two that could drift apart.
MEROSS_REFRESH_S = float(MEROSS_RECONCILE_INTERVAL_SECONDS)


def effective_settings(factory: sessionmaker[Session], settings: Settings) -> Settings:
    """Die Einstellungen mit dem Meross-Konto, das gilt (Oberfläche vor Umgebung)."""
    with session_scope(factory) as session:
        return with_account(session, settings)


def _start_meross_refresh(app: FastAPI, now: datetime) -> None:
    """Starts a Meross reconciliation detached from the shadow cycle.

    Sign-in and the device list are two HTTP calls to somebody else's cloud, each with
    a 20 second timeout (`integrations/meross.py`, `urlopen(..., timeout=20)`). Calling
    `_refresh_meross` from inside the cycle's own `session_scope` and awaiting it there
    -- as an earlier version did -- kept that transaction open for as long as the cloud
    took to answer or time out, and delayed publication, retention, the commit itself,
    and the next cycle behind it. The reconciliation needs none of that: it opens its
    own session, exactly like the notice dispatch below does, and the cycle does not
    wait for it.
    """
    task = asyncio.create_task(_run_detached_meross_refresh(app, now))
    _running_meross_refreshes.add(task)
    task.add_done_callback(_running_meross_refreshes.discard)
    detached = getattr(app.state, "detached_database_tasks", None)
    if detached is not None:
        detached.add(task)
        task.add_done_callback(detached.discard)


async def _run_detached_meross_refresh(app: FastAPI, now: datetime) -> None:
    transport = getattr(app.state, "meross_transport", None)
    if transport is None:  # pragma: no cover - always set in the lifespan
        return
    # The same cache the shadow cycle's own sign-in uses (`meross_cache` below,
    # `services/meross_session.py`) -- so a rejection either side hits backs off the
    # other too. `getattr`, not a direct attribute read: this also runs in tests that
    # assemble an app without running through the full lifespan.
    meross_cache = getattr(app.state, "meross_session_cache", None) or MerossSessionCache()
    settings = await run_sql(
        partial(effective_settings, app.state.session_factory, get_settings())
    )
    devices = await fetch_meross_devices(settings, transport, meross_cache, now)
    if devices is None:
        return
    def save() -> int:
        with session_scope(app.state.session_factory) as session:
            return save_meross_devices(session, devices, now)

    new_devices = await run_sql(save)
    log.info(
        "Meross-Geräte abgeglichen",
        extra={"gefunden": len(devices), "neu": new_devices},
    )
