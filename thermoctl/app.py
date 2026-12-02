import asyncio
import contextlib
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlencode

from fastapi import FastAPI, Request, Response
from fastapi.exception_handlers import http_exception_handler
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker
from starlette.datastructures import MutableHeaders, QueryParams
from starlette.middleware.gzip import GZipMiddleware
from starlette.routing import Mount, Route
from starlette.types import Message, Receive, Scope, Send

import thermoctl
from thermoctl import audit
from thermoctl.api.routes import router as api_router
from thermoctl.auth.csrf import CSRF_COOKIE_NAME
from thermoctl.auth.dependencies import NotLoggedIn, StalePage
from thermoctl.auth.sessions import COOKIE_NAME
from thermoctl.config import Settings, get_settings
from thermoctl.db.base import utcnow
from thermoctl.db.engine import create_engine_from_settings, session_factory, session_scope
from thermoctl.db.models.credential import SetupToken
from thermoctl.db.models.lookup import SensorStatus
from thermoctl.db.models.operations import Setting
from thermoctl.db.models.sensor_failure import SensorFailureEpisode
from thermoctl.db.models.state import ZoneState
from thermoctl.db.models.zone import Zone
from thermoctl.db.schema_state import SchemaMismatch, check_schema
from thermoctl.domain import emergency_operation
from thermoctl.domain.authz import Forbidden
from thermoctl.domain.device_survey import MEROSS_RECONCILE_INTERVAL_SECONDS
from thermoctl.domain.fault_notice import (
    EMERGENCY_NOTICE_KEY_PREFIX,
    NOTICE_KIND_COMMAND_FAILURE,
    NOTICE_KIND_WINDOW_ALARM,
    FaultNotice,
    bridge_notice,
    emergency_entered_notice,
    emergency_resolved_notice,
    notice_enabled,
    sensor_notice,
    stuck_sensor_notice,
    window_alarm_notice,
)
from thermoctl.domain.modes import DomainError, update_setpoints
from thermoctl.domain.remote_control import (
    RemoteControlError,
    boost,
    set_setpoint,
    set_temporary_setpoint,
)
from thermoctl.domain.schedule import cancel_override, frost_protection_temperature
from thermoctl.domain.solar_setback import HourlyForecast
from thermoctl.domain.zigbee_map import ZigbeeMapState, zigbee_map_state
from thermoctl.domain.zone_settings import (
    ParameterOutOfRange,
    UnknownParameter,
    set_parameter,
)
from thermoctl.domain.zones import UnknownOperatingMode, set_operating_mode
from thermoctl.integrations.actuators import control_armed_at_startup
from thermoctl.integrations.forecast import ForecastCache
from thermoctl.integrations.meross import UrllibJsonTransport, credentials_configured
from thermoctl.integrations.mqtt.client import MqttClient
from thermoctl.integrations.mqtt.commands import (
    Command,
    CommandError,
    command_subscriptions,
    ist_command,
    split_topic,
)
from thermoctl.integrations.mqtt.zigbee2mqtt import (
    MessageKind,
    bridge_reachable,
    trim,
)
from thermoctl.integrations.notification import deliver
from thermoctl.logging import configure_logging, request_id_var
from thermoctl.observability import log_request, loggable_path, monitor_loop_lag
from thermoctl.services import cluster
from thermoctl.services.emergency_state import entered_notice_text, zone_emergency_view
from thermoctl.services.ingest import advance_zone_state, process_message
from thermoctl.services.meross_discovery import fetch_devices as fetch_meross_devices
from thermoctl.services.meross_discovery import save_devices as save_meross_devices
from thermoctl.services.meross_session import MerossSessionCache, ensure_transport
from thermoctl.services.notice_routing import notice_deliverable, notification_audit_action_for
from thermoctl.services.publishing import (
    PublicationState,
    _send_zone_state,
    send_fault_notice,
    send_window_alarm_notice,
)
from thermoctl.services.publishing import cycle as publication_cycle
from thermoctl.services.retention import (
    delete_expired_oauth,
    delete_old_actuator_decisions,
    delete_old_changes,
    delete_old_device_commands,
    delete_old_measurements,
    delete_old_sensor_failure_source_comparisons,
    delete_old_shadow_decisions,
    trim_device_commands_to_size,
)
from thermoctl.services.shadow_run import cycle
from thermoctl.setup import SETUP_TOKEN_LIFETIME, create_setup_token, setup_needed
from thermoctl.web import STATIC_DIR, templates
from thermoctl.web.assets import ASSET_VERSION
from thermoctl.web.kiosk_api import router as kiosk_api_router
from thermoctl.web.kiosk_views import router as kiosk_router
from thermoctl.web.legacy_redirects import router as legacy_redirects_router
from thermoctl.web.oauth_views import router as oauth_consent_router
from thermoctl.web.passkey_views import router as passkey_router
from thermoctl.web.spa_views import router as spa_router
from thermoctl.web.ui_api import router as ui_api_router
from thermoctl.web.ui_api_access import router as ui_api_access_router
from thermoctl.web.ui_api_auth import router as ui_api_auth_router
from thermoctl.web.ui_api_dashboard import router as ui_api_dashboard_router
from thermoctl.web.ui_api_dashboard_admin import router as ui_api_dashboard_admin_router
from thermoctl.web.ui_api_devices import router as ui_api_devices_router
from thermoctl.web.ui_api_map_layout import router as ui_api_map_layout_router
from thermoctl.web.ui_api_operations import router as ui_api_operations_router
from thermoctl.web.ui_api_reports import router as ui_api_reports_router
from thermoctl.web.ui_api_rooms import router as ui_api_rooms_router
from thermoctl.web.ui_api_schedule import router as ui_api_schedule_router
from thermoctl.web.ui_api_zones import router as ui_api_zones_router
from thermoctl.web.urls import cookie_path, prefixed, safe_return_to

log = logging.getLogger(__name__)

# Default value while setup is not yet complete and the `setting` row is
# therefore still missing -- the same value as the column default of
# `setting.shadow_interval_seconds`.
_SHADOW_INTERVAL_DEFAULT_S = 60


def _audit(session: Session, notice: FaultNotice, setting_row: Setting | None) -> None:
    audit.record(
        session,
        source="system",
        action=notification_audit_action_for(session, notice, setting_row),
        object_type="fault",
        object_id=notice.key,
        summary=notice.title,
        detail=notice.text,
    )


# Strong references to the running dispatch tasks. Without them the garbage collector
# could collect a task before it finishes -- asyncio itself only holds weak references.
_running_notices: set[asyncio.Task[Any]] = set()

# Same reason, for the detached Meross reconciliation started from the shadow loop
# below (`_start_meross_refresh`).
_running_meross_refreshes: set[asyncio.Task[None]] = set()


def _sensor_states(session: Session) -> dict[int, str]:
    return {
        zone_id: code
        for zone_id, code in session.execute(
            select(ZoneState.zone_id, SensorStatus.code).join(
                SensorStatus, SensorStatus.id == ZoneState.sensor_status_id
            )
        )
    }


def _sensor_notices(
    session: Session, before: dict[int, str], setting_row: Setting | None
) -> list[FaultNotice]:
    after = _sensor_states(session)
    notices: list[FaultNotice] = []
    for zone in session.scalars(select(Zone).order_by(Zone.id)):
        # Auftrag 8b: a zone with Notbetrieb enabled gets its sensor-fault
        # lifecycle reported exclusively through `_emergency_notices` below --
        # that notice carries the actual strategy (Ersatzquelle/Notbetrieb,
        # which actuators) this generic one cannot. Without this check both
        # would fire for the same root cause (the wall probe going stale is
        # exactly what also drives `emergency_operation`'s state machine),
        # which is the "keine Doppelmeldung" requirement from the plan.
        # Deliberately keyed off `sensor_failure_enabled`, not off whether an
        # episode happens to be open right now: the *entry* into an episode
        # must also be suppressed here, not just its later cycles, and this
        # flag is already known before the first cycle of a new episode runs.
        if zone.sensor_failure_enabled:
            continue
        status = after.get(zone.id)
        if status is None:  # pragma: no cover
            # `advance_zone_state` creates a row for every existing zone. Only a row
            # deleted or corrupted concurrently could be missing here.
            continue
        notice = sensor_notice(
            f"sensor:{zone.id}",
            zone.name,
            before.get(zone.id),
            status,
            frost_protection_temperature(session, zone),
        )
        if notice is not None:
            _audit(session, notice, setting_row)
            notices.append(notice)
    return notices


@dataclass(frozen=True)
class EmergencyDispatch:
    """One Notbetrieb notice together with what has to happen to its episode once
    the send attempt is over (`_deliver_emergency_notice`)."""

    notice: FaultNotice
    episode_id: int
    #: The state the episode moves to once the notice counts as handled.
    final_state: str
    #: `True` for the one repeated attempt after a crash or a failed first send.
    is_retry: bool


#: Intermediate state (committed *before* the send) -> final state (set after it).
_EMERGENCY_FINAL_STATE = {
    "melden_laeuft": "gemeldet",
    "entwarnung_laeuft": "entwarnung_gesendet",
}

# Episodes whose send task of this process is still running. Without it, a slow
# webhook (up to ten seconds) could still be in flight when the next cycle finds
# the episode in its intermediate state and starts the "retry" in parallel.
_emergency_in_flight: set[int] = set()


def _emergency_notices(
    session: Session, now: datetime, setting_row: Setting | None
) -> list[EmergencyDispatch]:
    """The Notbetrieb counterpart of `_sensor_notices` above (plan Auftrag 8:
    "eine Störungsmeldung beim Eintritt ... und eine Entwarnung bei echter
    Rückkehr").

    Driven entirely by `sensor_failure_episode.notification_state`
    (`offen` -> `melden_laeuft` -> `gemeldet` -> `entwarnung_laeuft` ->
    `entwarnung_gesendet`), not by a before/after comparison like the other
    `_*_notices` functions in this module: an episode's own row already *is* the
    "has this been reported yet" state, and it survives a process restart -- the
    whole reason that column exists (plan Auftrag 7a item 4).

    Three steps instead of two, so that a crash cannot lose a notice. The
    intermediate state (`melden_laeuft` / `entwarnung_laeuft`) is committed in the
    same transaction as this read, **before** the notice is handed to the dispatch
    loop; `_deliver_emergency_notice` sets the final state once the send attempt is
    over. An episode found *in* an intermediate state (the process died between the
    commit and the send, or the first send failed) is sent **one more time** --
    `is_retry` -- and then moves to its final state whatever the outcome of that
    second attempt, so a dead webhook can never turn into a flood. Better a
    duplicate than a missing notice; never a third attempt.

    A retry is not audited again (the first attempt wrote the entry), and an
    episode whose send task of this very process is still running is skipped
    (`_emergency_in_flight`).

    `REASON_DEAKTIVIERT` episodes are closed here without ever calling
    `emergency_resolved_notice` -- advancing straight to
    `entwarnung_gesendet` all the same, so a later deactivation-reactivation
    cycle can never produce a late, wrong "all clear" for the original fault.
    """
    dispatches: list[EmergencyDispatch] = []

    pending = session.scalars(
        select(SensorFailureEpisode)
        .where(SensorFailureEpisode.notification_state.in_(_EMERGENCY_FINAL_STATE))
        .order_by(SensorFailureEpisode.id)
    ).all()
    for episode in pending:
        if episode.id in _emergency_in_flight:
            continue
        if episode.notification_state == "melden_laeuft":
            notice = _entered_notice(session, episode, now, setting_row)
        else:
            notice = emergency_resolved_notice(episode.id, episode.zone_name)
        dispatches.append(
            EmergencyDispatch(
                notice,
                episode.id,
                _EMERGENCY_FINAL_STATE[episode.notification_state],
                is_retry=True,
            )
        )

    opened = session.scalars(
        select(SensorFailureEpisode)
        .where(SensorFailureEpisode.notification_state == "offen")
        .order_by(SensorFailureEpisode.id)
    ).all()
    for episode in opened:
        notice = _entered_notice(session, episode, now, setting_row)
        episode.notification_state = "melden_laeuft"
        _audit(session, notice, setting_row)
        dispatches.append(EmergencyDispatch(notice, episode.id, "gemeldet", is_retry=False))

    resolved = session.scalars(
        select(SensorFailureEpisode)
        .where(
            SensorFailureEpisode.notification_state == "gemeldet",
            SensorFailureEpisode.ended_at.is_not(None),
        )
        .order_by(SensorFailureEpisode.id)
    ).all()
    for episode in resolved:
        if episode.ended_reason_code == emergency_operation.REASON_DEAKTIVIERT:
            episode.notification_state = "entwarnung_gesendet"
            continue
        notice = emergency_resolved_notice(episode.id, episode.zone_name)
        episode.notification_state = "entwarnung_laeuft"
        _audit(session, notice, setting_row)
        dispatches.append(
            EmergencyDispatch(notice, episode.id, "entwarnung_gesendet", is_retry=False)
        )
    return dispatches


def _entered_notice(
    session: Session,
    episode: SensorFailureEpisode,
    now: datetime,
    setting_row: Setting | None,
) -> FaultNotice:
    zone = session.get(Zone, episode.zone_id) if episode.zone_id is not None else None
    if zone is not None:
        view = zone_emergency_view(session, zone, now, setting_row)
        text = entered_notice_text(view)
    else:  # pragma: no cover -- zone rows are not deleted in normal operation
        text = "Kein Temperaturwert verfügbar. Die Heizung läuft im Notbetrieb."
    return emergency_entered_notice(episode.id, episode.zone_name, text)


async def _deliver_emergency_notice(
    factory: sessionmaker[Session],
    settings: Settings,
    dispatch: EmergencyDispatch,
    *,
    send: bool,
) -> None:
    """Sends one Notbetrieb notice and then, and only then, moves its episode on.

    `send=False` is a notice that is switched off (`notice_deliverable`: its kind
    plant-wide, or the zone's own switch): nothing
    goes out, the episode moves on all the same -- as it always did, there is no
    retry loop for a notice that is off on purpose.

    A failed attempt (`deliver` answering `False`, or raising) leaves the episode in
    its intermediate state, so the next cycle repeats the send once. A failed
    *retry* is logged and the episode moves to its final state anyway -- see
    `_emergency_notices`. The webhook failure itself is, as before, already logged
    and recorded in `setting.notify_last_*` by `deliver`.
    """
    try:
        delivered = True
        if send:
            try:
                delivered = await deliver(factory, settings, dispatch.notice) is not False
            except Exception:
                log.exception(
                    "Notbetrieb-Meldung konnte nicht versendet werden",
                    extra={"schluessel": dispatch.notice.key},
                )
                delivered = False
        if not delivered and not dispatch.is_retry:
            log.warning(
                "Notbetrieb-Meldung nicht zugestellt -- ein weiterer Versuch folgt",
                extra={"schluessel": dispatch.notice.key},
            )
            return
        if not delivered:
            log.error(
                "Notbetrieb-Meldung auch beim zweiten Versuch nicht zugestellt -- "
                "es folgt kein weiterer",
                extra={"schluessel": dispatch.notice.key},
            )
        with session_scope(factory) as session:
            episode = session.get(SensorFailureEpisode, dispatch.episode_id)
            if (
                episode is not None
                and _EMERGENCY_FINAL_STATE.get(episode.notification_state) == dispatch.final_state
            ):
                episode.notification_state = dispatch.final_state
    finally:
        _emergency_in_flight.discard(dispatch.episode_id)


def _stuck_states(session: Session) -> dict[int, bool]:
    return {
        zone_id: stuck
        for zone_id, stuck in session.execute(
            select(ZoneState.zone_id, ZoneState.sensor_stuck)
        )
    }


def _stuck_notices(
    session: Session, before: dict[int, bool], setting_row: Setting | None
) -> list[FaultNotice]:
    """The stuck-reading counterpart of `_sensor_notices` above -- same "before this
    cycle's `advance_zone_state`, after it" shape, its own state (`sensor_stuck`
    instead of `sensor_status`), and the same `sensor:<zone id>` key: the two can
    never both fire for the same zone in the same cycle (see `stuck_sensor_notice`'s
    docstring), so sharing the key never overwrites one notice with the other.
    """
    after = _stuck_states(session)
    notices: list[FaultNotice] = []
    for zone in session.scalars(select(Zone).order_by(Zone.id)):
        stuck = after.get(zone.id)
        if stuck is None:  # pragma: no cover
            # Same reasoning as `_sensor_notices`: only a concurrently deleted row
            # would be missing here.
            continue
        notice = stuck_sensor_notice(f"sensor:{zone.id}", zone.name, before.get(zone.id), stuck)
        if notice is not None:
            _audit(session, notice, setting_row)
            notices.append(notice)
    return notices


def _window_alarm_states(session: Session) -> dict[int, bool | None]:
    return {
        zone_id: alarm
        for zone_id, alarm in session.execute(
            select(ZoneState.zone_id, ZoneState.window_alarm)
        )
    }


def _window_alarm_notices(
    session: Session, before: dict[int, bool | None], setting_row: Setting | None
) -> list[FaultNotice]:
    """The window-forgotten counterpart of `_sensor_notices`/`_stuck_notices` above.

    Its own key prefix (`fenster:<zone id>`, not `sensor:<zone id>`): unlike
    `sensor_stuck`, this condition can hold at the same time as a perfectly good
    sensor reading, so it cannot share the entity `send_fault_notice` keys by
    `sensor:<zone id>` -- see `send_window_alarm_notice` in `services/publishing.py`.

    `zone.id not in after` (rather than `after.get(zone.id) is None`, which
    `_stuck_notices` above can use) matters here specifically: `window_alarm` is a
    tri-state column, and a legitimately unknown value (`None`) must be looked up
    and passed through to `window_alarm_notice`, not mistaken for a missing row.
    """
    after = _window_alarm_states(session)
    notices: list[FaultNotice] = []
    for zone in session.scalars(select(Zone).order_by(Zone.id)):
        if zone.id not in after:  # pragma: no cover
            # Same reasoning as `_sensor_notices`: only a concurrently deleted row
            # would be missing here.
            continue
        notice = window_alarm_notice(
            f"fenster:{zone.id}", zone.name, before.get(zone.id), after[zone.id]
        )
        if notice is not None:
            _audit(session, notice, setting_row)
            notices.append(notice)
    return notices


async def _solar_forecast(
    app: FastAPI, session_factory: sessionmaker[Session], now: datetime
) -> list[HourlyForecast] | None:
    """The hourly forecast for the configured location, or `None`.

    `None` covers three different reasons, and they are meant to collapse into the
    same outcome (CLAUDE.md: a failed source must not disturb control -- the safe
    direction is simply no setback): the feature is switched off, no location is
    configured (`solar_forecast_latitude`/`_longitude` unset -- there is no sensible
    default location, principle 1), or `ForecastCache.get()` could not reach the
    source this cycle.
    """
    with session_scope(session_factory) as session:
        settings_row = session.get(Setting, 1)
        if settings_row is None or not settings_row.solar_forecast_enabled:
            return None
        latitude = settings_row.solar_forecast_latitude
        longitude = settings_row.solar_forecast_longitude
    if latitude is None or longitude is None:
        return None
    cache: ForecastCache | None = getattr(app.state, "forecast_cache", None)
    if cache is None:
        # Only reachable when the lifespan never ran (the shadow loop invoked
        # directly against a bare `SimpleNamespace`, as some tests do) -- in normal
        # operation `_lifespan` always sets this up, whether or not MQTT is enabled.
        return None
    return await cache.get(latitude, longitude, now)


async def _shadow_interval_s(session_factory: sessionmaker[Session]) -> int:
    with session_scope(session_factory) as session:
        settings = session.get(Setting, 1)
        return (
            settings.shadow_interval_seconds
            if settings is not None
            else _SHADOW_INTERVAL_DEFAULT_S
        )


# How often the Meross device list is reconciled. A socket is rarely added, and every
# pass is a sign-in to somebody else's cloud -- hourly is enough, and it happens once at
# startup anyway. The number itself lives in `domain/device_survey.py`, because the
# device page derives its Meross silence threshold from the same interval -- one
# constant instead of two that could drift apart.
MEROSS_REFRESH_S = float(MEROSS_RECONCILE_INTERVAL_SECONDS)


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


async def _run_detached_meross_refresh(app: FastAPI, now: datetime) -> None:
    transport = getattr(app.state, "meross_transport", None)
    if transport is None:  # pragma: no cover - always set in the lifespan
        return
    # The same cache the shadow cycle's own sign-in uses (`meross_cache` below,
    # `services/meross_session.py`) -- so a rejection either side hits backs off the
    # other too. `getattr`, not a direct attribute read: this also runs in tests that
    # assemble an app without running through the full lifespan.
    meross_cache = getattr(app.state, "meross_session_cache", None) or MerossSessionCache()
    devices = await fetch_meross_devices(get_settings(), transport, meross_cache, now)
    if devices is None:
        return
    with session_scope(app.state.session_factory) as session:
        new_devices = save_meross_devices(session, devices, now)
    log.info(
        "Meross-Geräte abgeglichen",
        extra={"gefunden": len(devices), "neu": new_devices},
    )


def _shadow_loop_needed(settings: Settings) -> bool:
    """Whether the shadow loop has anything to do at all.

    Not simply `settings.mqtt_enabled`: the loop also carries the Meross
    reconciliation (finding 3 of the cross review), and the Meross cloud is not the
    local Zigbee2MQTT broker -- an installation with Meross credentials set and
    `THERMOCTL_MQTT_ENABLED=false` still needs its startup and hourly reconciliation.
    Everything else the loop does (sensor state, solar forecast, the dry-run decisions,
    retention) is already independent of MQTT; publication is the one part that needs
    a broker, and it already guards itself with `getattr(app.state, "publisher",
    None)` -- `publisher` stays `None` when `mqtt_enabled` is off, so that branch
    simply never runs.
    """
    return settings.mqtt_enabled or credentials_configured(settings)


async def _shadow_loop(app: FastAPI) -> None:
    """Waits out the configured interval, then one cycle -- forever, until cancelled.

    An exception does not end the loop -- neither in the cycle itself nor while reading
    the interval: log it, keep going. The next attempt follows the next interval; a
    service that stalls because of a single broken zone or a setup that is not yet
    complete (the `setting` row is then still missing) is worse than one that tries
    again. Cancellation (`asyncio.CancelledError`, on shutdown) is explicitly exempt
    from this: it does not inherit from `Exception` and passes through uncaught,
    otherwise the loop could never be stopped.

    **In an Aktiv-Bereitschafts-Verbund, this is also where standby differs from
    active.** Every pass, on both instances alike, first attempts to become (or
    remain) the leader (`services/cluster.py::try_become_leader`) -- an atomic
    database update, never a local decision. Only the instance that succeeds
    runs the rest of this pass at all: no sensor-state advance, no shadow
    decisions, no publication, no Meross reconciliation on a standby. That is
    deliberately more than "don't switch anything" -- a standby's shadow
    decisions would be exactly the kind of state subproject 4 compares the old
    system against, and a standby computing its own would silently double that
    log with decisions nobody armed the plant to act on.
    """
    started = utcnow()
    next_retention = started + timedelta(days=1)
    # Right on the first pass: whoever has just entered credentials should see their
    # sockets without waiting an hour.
    next_meross = started
    holder = cluster.instance_id()
    # Claims leadership before the loop's first sleep, not after it. Without this, a
    # freshly started instance reports itself in Bereitschaft (the room overview's
    # `cluster_standby` in `web/ui_api_rooms.py`) for a full interval even when nothing
    # stands in its way -- a
    # cleanly stopped predecessor already released the claim (`cluster.release`),
    # which makes it immediately claimable no matter who asks. This only helps that
    # one case, deliberately not more: a crashed and restarted instance is a
    # *different* `holder` unless `THERMOCTL_INSTANCE_ID` is set to a stable value
    # (`cluster.instance_id()`'s own docstring -- left unset, a fresh random identity
    # is drawn on every process start), so without that variable a crash-restart
    # still only takes over once the stale claim's `expires_at` has actually passed,
    # exactly as it did before this change; this fix does not shorten that wait.
    # Only the claim moves earlier; the cadence below ("sleep, then one pass") is
    # unchanged -- the first actual cycle (sensor advance, shadow decisions,
    # publication) still waits out the first interval, as it always has.
    # `was_leader` starts holding this claim's real outcome (or the loop's original
    # `False` default if the attempt below fails -- see the `except` clause) so the
    # loop's own transition log further down still fires exactly once per change,
    # not once more for a "transition" that already happened here.
    was_leader = False
    try:
        with session_scope(app.state.session_factory) as session:
            timeout_seconds = cluster.takeover_timeout_seconds(session.get(Setting, 1))
            was_leader = cluster.try_become_leader(
                session, holder=holder, timeout_seconds=timeout_seconds
            )
        if was_leader:
            log.info("Verbund: aktive Rolle übernommen", extra={"instanz": holder})
    except Exception:
        # Deliberately caught here too, not just inside the `while` loop below --
        # this runs before that loop's own `try/except Exception` and would
        # otherwise end the whole task without another attempt on a database hiccup at startup
        # (not yet reachable, connection reset, a migration still running). A
        # cancelled task's `CancelledError` only gets suppressed, never logged, by
        # the `finally` block in `_lifespan` that awaits it on shutdown -- so an
        # unguarded failure here would stop regulation until restart; depending on
        # task/shutdown handling, the exception might only surface much later.
        # `was_leader`
        # stays at its safe default (`False`); the loop below tries again on its
        # own first pass, same as it always has.
        log.exception(
            "Anspruch auf die aktive Rolle vor dem ersten Schattenzyklus "
            "fehlgeschlagen -- nächster Versuch mit dem ersten Durchlauf"
        )
    while True:
        try:
            interval = await _shadow_interval_s(app.state.session_factory)
            await asyncio.sleep(interval)
            now = utcnow()
            with session_scope(app.state.session_factory) as session:
                timeout_seconds = cluster.takeover_timeout_seconds(session.get(Setting, 1))
                became_leader = cluster.try_become_leader(
                    session, holder=holder, timeout_seconds=timeout_seconds
                )
            if became_leader != was_leader:
                log.info(
                    "Verbund: aktive Rolle übernommen"
                    if became_leader
                    else "Verbund: aktive Rolle verloren -- jetzt in Bereitschaft",
                    extra={"instanz": holder},
                )
                was_leader = became_leader
            if not became_leader:
                continue
            notices: list[FaultNotice]
            command_notices: list[FaultNotice] = []
            emergency_dispatches: dict[str, EmergencyDispatch] = {}
            setting_row: Setting | None = None
            forecast = await _solar_forecast(app, app.state.session_factory, now)
            # Signing in (if due) happens here, before any transaction opens -- the
            # same reason `forecast` above is fetched out here rather than inside
            # `session_scope`. See `services/meross_session.py`.
            meross_transport = None
            # `getattr` twice over: the loop also runs in tests that assemble an app
            # without running through the full lifespan, where neither attribute
            # exists at all.
            meross_http = getattr(app.state, "meross_transport", None)
            meross_cache = getattr(app.state, "meross_session_cache", None)
            if getattr(app.state, "publisher", None) is not None and meross_http is not None:
                meross_transport = await ensure_transport(
                    get_settings(), meross_http, meross_cache or MerossSessionCache(), now
                )
            with session_scope(app.state.session_factory) as session:
                setting_row = session.get(Setting, 1)
                before = _sensor_states(session)
                stuck_before = _stuck_states(session)
                window_alarm_before = _window_alarm_states(session)
                advance_zone_state(session, now)
                notices = _sensor_notices(session, before, setting_row)
                notices += _stuck_notices(session, stuck_before, setting_row)
                notices += _window_alarm_notices(session, window_alarm_before, setting_row)
                cycle(session, now, forecast)
                # Runs *after* `cycle()`: that is where `shadow_run.py` creates,
                # continues and closes `sensor_failure_episode` rows for this
                # cycle -- reading `notification_state` beforehand could miss an
                # episode that starts or ends in this very cycle.
                emergency_dispatches = {
                    dispatch.notice.key: dispatch
                    for dispatch in _emergency_notices(session, now, setting_row)
                }
                notices += [dispatch.notice for dispatch in emergency_dispatches.values()]
                # `getattr`: the loop also runs in tests that assemble an app without
                # running through the full lifespan.
                if getattr(app.state, "publisher", None) is not None:
                    await publication_cycle(
                        session,
                        app.state.publisher,
                        app.state.publication_state,
                        get_settings().mqtt_prefix,
                        now,
                        notices=command_notices,
                        meross_transport=meross_transport,
                        # Without this, a failed Meross command never marks the
                        # cached session bad (`services/meross_session.py::
                        # invalidate`) -- the dead connection then sits in the
                        # cache as "valid" for up to `SESSION_TTL` (six hours),
                        # and every cycle in between reuses it and keeps
                        # failing. Cross-review finding B: this parameter was
                        # defined on `publication_cycle` but never actually
                        # passed here.
                        meross_session_cache=meross_cache,
                        # The Meross path's own frozen, start-of-process bolt --
                        # see `MerossSwitch`'s docstring. Reuses the exact value
                        # already frozen for `MqttClient` above: both answer the
                        # same question (was the plant armed when this process
                        # started). `getattr`, like the others here: the loop
                        # also runs in tests that assemble an app without
                        # running through the full lifespan.
                        meross_switching_allowed=getattr(
                            app.state, "sending_allowed", False
                        ),
                    )
                if now >= next_retention:
                    delete_old_measurements(session, now)
                    delete_old_shadow_decisions(session, now)
                    delete_old_device_commands(session, now)
                    trim_device_commands_to_size(session)
                    delete_old_sensor_failure_source_comparisons(session, now)
                    delete_old_actuator_decisions(session, now)
                    delete_expired_oauth(session)
                    delete_old_changes(session, now)
                    next_retention = now + timedelta(days=1)
            if now >= next_meross:
                next_meross = now + timedelta(seconds=MEROSS_REFRESH_S)
                _start_meross_refresh(app, now)
            # Dispatch runs alongside, not in step with the cycle. `deliver` waits up
            # to ten seconds for a webhook; with several sensors failing at once that
            # would add up and delay the next control cycle. Once subproject 4
            # actually starts switching, the cycle timing stops being a side concern.
            # `deliver` catches its own errors; the task is deliberately not awaited,
            # but kept referenced so it does not disappear via garbage collection.
            for notice in notices + command_notices:
                # The gate applies only to this generic path (log + webhook). Home
                # Assistant, dispatched right below unconditionally, has its own
                # visibility into the plant and is deliberately not coupled to this
                # switch -- see `services/publishing.py`'s module docstring.
                # `setting_row` is `None` before setup finishes (the `setting` row
                # does not exist yet); fail open in that case rather than silently
                # dropping a notice nobody has had the chance to configure yet.
                # The zone's own switch (`zone.fault_notifications_enabled`, resolved
                # per notice in `services/notice_routing.py`) comes on top of the
                # plant-wide one and gates exactly the same thing: this delivery.
                # An emergency episode moves on either way (below), and Home
                # Assistant is not asked at all.
                try:
                    with session_scope(app.state.session_factory) as gate_session:
                        enabled = notice_deliverable(gate_session, notice, setting_row)
                except Exception:
                    # Fail-open: a lookup that breaks must never swallow a fault
                    # notice (nor abort the notices still to go out this cycle).
                    log.exception(
                        "Zonen-Schalter der Meldung nicht lesbar -- sie wird zugestellt",
                        extra={"schluessel": notice.key},
                    )
                    enabled = True
                emergency = emergency_dispatches.get(notice.key)
                if emergency is not None:
                    # The episode moves to its final state only after the send
                    # attempt (`_deliver_emergency_notice`), switched on or off.
                    _emergency_in_flight.add(emergency.episode_id)
                    task = asyncio.create_task(
                        _deliver_emergency_notice(
                            app.state.session_factory,
                            get_settings(),
                            emergency,
                            send=enabled,
                        )
                    )
                    _running_notices.add(task)
                    task.add_done_callback(_running_notices.discard)
                elif enabled:
                    send_task = asyncio.create_task(
                        deliver(app.state.session_factory, get_settings(), notice)
                    )
                    _running_notices.add(send_task)
                    send_task.add_done_callback(_running_notices.discard)
                publisher = getattr(app.state, "publisher", None)
                # `send_fault_notice` publishes to a per-zone Home Assistant entity
                # keyed by `sensor:<zone id>` -- there is no such entity for a
                # command-failure notice (device-scoped, not zone-scoped), and none
                # is added here; that is future work, not this one. A window alarm
                # has its own, separately keyed entity (`fenster:<zone id>`) and
                # therefore its own dispatch function -- see
                # `services/publishing.py::send_window_alarm_notice`.
                if publisher is not None and notice.kind == NOTICE_KIND_WINDOW_ALARM:
                    mqtt_task = asyncio.create_task(
                        send_window_alarm_notice(
                            publisher, notice, get_settings().mqtt_prefix
                        )
                    )
                    _running_notices.add(mqtt_task)
                    mqtt_task.add_done_callback(_running_notices.discard)
                elif (
                    publisher is not None
                    and notice.kind != NOTICE_KIND_COMMAND_FAILURE
                    # Auftrag 8b: an emergency notice is keyed per episode
                    # (`notbetrieb:<episode id>`), not per zone -- there is no
                    # stable Home Assistant entity for it to publish to, and
                    # `send_fault_notice` below only parses `sensor:<zone id>`
                    # keys. See `domain.fault_notice.EMERGENCY_NOTICE_KEY_PREFIX`.
                    and not notice.key.startswith(EMERGENCY_NOTICE_KEY_PREFIX)
                ):
                    mqtt_task = asyncio.create_task(
                        send_fault_notice(
                            publisher, notice, get_settings().mqtt_prefix
                        )
                    )
                    _running_notices.add(mqtt_task)
                    mqtt_task.add_done_callback(_running_notices.discard)
        except Exception:
            log.exception("Schattenzyklus fehlgeschlagen -- nächster Versuch folgt")


def _execute_command(
    session: Session, topic: str, payload: bytes, settings: Settings
) -> Zone | None:
    """Executes a command sent from outside -- through the domain, like every adapter.

    Home Assistant gets a thermostat per zone, a boost button, and a dial per mode and
    control parameter; whoever turns one there ends up here. The limits and the audit
    entries come from the domain, so a command from outside is allowed exactly as much
    as a click in the interface -- and not a bit more.

    A command has no logged-in user. It runs under the source `system`, because nobody
    logged in for it, and that is meant to show up in the log that way too.

    Returns the zone the command was addressed to -- the caller reports its state back
    immediately, instead of waiting for the next control cycle. That also holds for a
    command the domain **refused**: the state then goes out unchanged, so a device
    that just sent a rejected value (the Matter bridge's wheel) falls back to the real
    one instead of staying on what it sent. Only a command that is unusable or aimed at
    an unknown zone returns `None` -- there is no zone to report.
    """
    try:
        command = split_topic(topic, payload, settings.mqtt_prefix)
    except CommandError as exc:
        log.warning("Unbrauchbarer Befehl verworfen: %s", exc, extra={"topic": topic})
        return None

    zone = session.get(Zone, command.zone_id)
    if zone is None:
        log.warning("Befehl für unbekannte Zone verworfen", extra={"topic": topic})
        return None

    try:
        _apply(session, zone, command)
    except (
        DomainError,
        UnknownOperatingMode,
        RemoteControlError,
        UnknownParameter,
        ParameterOutOfRange,
    ) as exc:
        # A rejected input is not a fault of the service. But it must not disappear
        # silently either: whoever sets 99 degrees in Home Assistant should find the
        # reason in the log.
        log.warning("Befehl abgelehnt: %s", exc, extra={"topic": topic, "zone_id": zone.id})
        # No `return None`: the correct response to a rejected command is the unchanged
        # state, and the caller sends it for every zone this function returns.
    return zone


def _apply(session: Session, zone: Zone, command: Command) -> None:
    """What a parsed command does. Kept separate so error handling stays in one place."""
    now = utcnow()
    if command.kind == "operating_mode" and command.operating_mode is not None:
        set_operating_mode(session, zone, command.operating_mode, actor_id=None, source="system")
    elif command.kind == "setpoint" and command.temperature is not None:
        set_setpoint(session, zone, command.temperature, now, source="system")
    elif command.kind == "temporary_setpoint" and command.temperature is not None:
        set_temporary_setpoint(session, zone, command.temperature, now, source="system")
    elif command.kind == "boost":
        boost(session, zone, now, source="system")
    elif command.kind == "cancel_override":
        # No permission check to line up with here -- the same trust boundary as
        # every other command topic (docs/mqtt.md, "Den Broker absichern"). Silently
        # a no-op if nothing is running: `cancel_override` already returns `None`
        # in that case rather than raising, and a button press that finds nothing
        # to cancel is not a rejected command.
        cancel_override(session, zone)
    elif command.kind == "mode" and command.mode_id and command.temperature is not None:
        update_setpoints(
            session, zone, {command.mode_id: command.temperature},
            user_id=None, source="system",
        )
    elif command.kind == "parameter" and command.parameter and command.number is not None:
        set_parameter(
            session, zone, command.parameter, command.number, user_id=None, source="system"
        )


_RECORD_CHANGED = 1020  # MariaDB/MySQL: "Record has changed since last read in table ..."


def _is_stale_snapshot(exc: OperationalError) -> bool:
    return exc.orig is not None and exc.orig.args[:1] == (_RECORD_CHANGED,)


async def _handle_command(
    app: FastAPI, settings: Settings, topic: str, payload: bytes
) -> None:
    """One command in its own session -- executed, then its zone's state reported back."""
    with session_scope(app.state.session_factory) as session:
        zone = _execute_command(session, topic, payload, settings)
        # Respond immediately, still in the same session. The climate card in Home
        # Assistant is not optimistic: it waits for the state and shows the old one
        # until then. If it only arrived on the next control cycle, the mode just
        # chosen would jump back for a minute -- to the user it looked as if the
        # operating mode could not be changed.
        publisher = getattr(app.state, "publisher", None)
        # In an Aktiv-Bereitschafts-Verbund both instances receive the same
        # inbound command (each subscribes under its own MQTT client id --
        # docs/self-hosting.md) and both are free to apply it: a command like
        # "set operating mode X" is a configuration write, not a switch, and
        # idempotent besides -- applying it on both sides leaves the same
        # database row either way, at the cost of one duplicate audit entry.
        # Confirming it back to Home Assistant is different: it is a publish,
        # and two instances describing the same retained state topic is
        # exactly the situation this whole feature exists to avoid (see
        # `services/cluster.py`, and `docs/self-hosting.md`'s section on the
        # cluster for the reasoning written out). Only the instance currently
        # leading answers here; a standby leaves the confirmation to whichever
        # instance is leading once it next publishes -- the leader's own next
        # cycle if it is still up, or this same instance's first cycle after
        # a takeover.
        if (
            zone is not None
            and publisher is not None
            and cluster.is_leader(session, holder=cluster.instance_id())
        ):
            # A fresh moment, not `received_at`: an override the command just
            # created starts at the clock reading inside `_apply`, a few
            # milliseconds *after* `received_at`, and `resolved_setpoint` only counts
            # an override that has started. Reporting at `received_at` sent the old
            # setpoint and `override_active: false` right after a successful command
            # (the defect `create_override`'s docstring describes), and the bridge
            # fell back to the old value until the next control cycle.
            await _send_zone_state(
                session, publisher, zone, settings.mqtt_prefix, utcnow()
            )


async def _process_mqtt_message(
    app: FastAPI, settings: Settings, topic: str, payload: bytes
) -> None:
    """Handler for the MQTT client: each message in its own session.

    A dedicated session per message instead of a shared one -- a broken payload (the
    MQTT client already catches exceptions) must not leave a half-finished transaction
    for the next message.
    """
    received_at: datetime = utcnow()

    # Our own command topics first: they live under our own prefix and have nothing to
    # do with the Zigbee2MQTT parsing.
    if ist_command(topic, settings.mqtt_prefix):
        try:
            await _handle_command(app, settings, topic, payload)
        except OperationalError as exc:
            if not _is_stale_snapshot(exc):
                raise
            # Two instances (or two commands) met on the same zone: MariaDB with
            # snapshot isolation refuses a locking read of a row the other session has
            # committed since this transaction's snapshot (1020) and ends the transaction.
            # Nothing of this attempt is left; a second one in a fresh session starts
            # after the other's commit and sees it. Once -- a second failure is real.
            log.info(
                "Befehl kollidierte mit einem gleichzeitigen -- zweiter Versuch",
                extra={"topic": topic},
            )
            await _handle_command(app, settings, topic, payload)
        return

    trimmed = trim(topic, settings.mqtt_base_topic)
    if trimmed.kind == MessageKind.NETZKARTE:
        # The answer to our own network-map request: not a device message, so it never
        # goes through `process_message` into the measurements. A broken payload leaves
        # the state as it was.
        if not zigbee_map_state(app).accept(payload):
            log.warning(
                "Zigbee-Netzkarte: Antwort unbrauchbar, verworfen",
                extra={"topic": topic, "bytes": len(payload)},
            )
        return
    notice: FaultNotice | None = None
    if trimmed.kind == MessageKind.BRIDGE_STATE:
        reachable = bridge_reachable(payload)
        if reachable is not None:
            notice = bridge_notice(app.state.bridge_reachable, reachable)
            app.state.bridge_reachable = reachable
    setting_row: Setting | None = None
    with session_scope(app.state.session_factory) as session:
        process_message(
            session,
            topic,
            payload,
            base=settings.mqtt_base_topic,
            received_at=received_at,
        )
        if notice is not None:
            setting_row = session.get(Setting, 1)
            _audit(session, notice, setting_row)
    if notice is not None and (
        setting_row is None or notice_enabled(notice.kind, setting_row)
    ):
        await deliver(app.state.session_factory, settings, notice)


def _unused_setup_token_exists(session: Session) -> bool:
    """Whether a setup token is still pending and still usable.

    Prevents every restart from generating and logging another token while one is
    already valid. An *expired* one does not count: it can no longer set anything up,
    so a restart should issue a fresh one instead of leaving the operator with a token
    that silently stopped working.
    """
    return (
        session.scalar(
            select(SetupToken.id)
            .where(
                SetupToken.consumed_at.is_(None),
                SetupToken.created_at > utcnow() - SETUP_TOKEN_LIFETIME,
            )
            .limit(1)
        )
        is not None
    )


# At most 64 characters, letters, digits, hyphen, and underscore only. Anything
# else -- in particular line breaks, which could fake additional lines in the
# text format of the log, or arbitrarily long values that bloat every log line
# -- counts as implausible.
_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Runs on actual startup of the service (not merely on building the FastAPI
    instance via `create_app()`) -- in particular not for a `TestClient` used
    without a `with` block, as the test suite does.
    """
    # Before any query: a missing or outdated schema should come out as one
    # sentence naming the next command, not as a traceback from deep inside
    # SQLAlchemy.
    try:
        check_schema(app.state.engine)
    except SchemaMismatch as errors:
        log.error("%s", errors)
        raise

    with session_scope(app.state.session_factory) as session:
        if setup_needed(session) and not _unused_setup_token_exists(session):
            plaintext = create_setup_token(session)
            # The only place in the whole project where a secret intentionally
            # appears in the log (exception noted in thermoctl/logging.py). The log
            # is the only channel through which the operator gets this one-time
            # token -- without it, in the unfavorable case, whoever finds the setup
            # page first on the network wins. Deliberately interpolated into the
            # message text instead of an `extra=` field: only the message text
            # escapes the redaction in logging.py, an extra field with "token" in
            # its name would be redacted there.
            log.info(
                "Einrichtung erforderlich. Einmal-Token (gültig %d Minuten): %s",
                int(SETUP_TOKEN_LIFETIME.total_seconds() // 60),
                plaintext,
            )

    # The MQTT client runs only with `mqtt_enabled` -- the test suite builds the
    # application constantly (every `TestClient`), and doing so must not trigger a
    # network connection. The shadow loop is broader than MQTT, though (see below).
    settings = get_settings()
    app.state.bridge_reachable = None
    app.state.publisher = None
    app.state.publication_state = PublicationState()
    app.state.zigbee_map = ZigbeeMapState()
    # No network call happens here -- `ForecastCache` fetches lazily, on the first
    # cycle that finds the feature configured. Set up unconditionally (unlike the
    # MQTT client below) so a later `settings.solar_forecast_enabled` flip takes
    # effect on the very next shadow cycle, without a restart.
    app.state.forecast_cache = ForecastCache()
    app.state.meross_transport = UrllibJsonTransport()
    # Signed-in Meross session, kept and refreshed outside every database transaction
    # -- see `services/meross_session.py`. One cache for the whole process, mirroring
    # `publication_state` above: both describe state this *run* has built up, empty
    # again after a restart.
    app.state.meross_session_cache = MerossSessionCache()
    # The **first** bolt, set when the client is built. It comes from the database, as
    # the comment in `MqttClient` has specified since subproject 2 -- and it is read
    # once here, not on every send. Whoever arms the plant while it is running
    # therefore has to restart the service once before anything is actually sent; the
    # operations page says so too. The second bolt (`setting.control_armed`, checked on
    # every send) takes effect immediately, on the other hand -- in the safe direction.
    #
    # Deliberately `control_armed_at_startup`, not `switching_allowed`: at this point
    # in the lifespan the shadow loop has not run its first pass yet, so this process
    # has never claimed cluster leadership -- `switching_allowed`'s leadership check
    # would read `False` here on every single startup, on any clustered installation,
    # and freeze this bolt shut for the rest of the process regardless of which
    # instance actually leads once the loop starts. See `control_armed_at_startup`'s
    # docstring for why that split does not loosen anything: leadership is still
    # enforced at runtime, on every send, by `switching_allowed` itself.
    with session_scope(app.state.session_factory) as session:
        app.state.sending_allowed = control_armed_at_startup(session)
    background_tasks: list[asyncio.Task[None]] = []
    if settings.mqtt_enabled:
        client = MqttClient(
            settings,
            lambda topic, payload: _process_mqtt_message(app, settings, topic, payload),
            switching_allowed=app.state.sending_allowed,
            extra_subscriptions=command_subscriptions(settings.mqtt_prefix),
        )
        app.state.publisher = client
        background_tasks.append(asyncio.create_task(client.run()))
    if _shadow_loop_needed(settings):
        background_tasks.append(asyncio.create_task(_shadow_loop(app)))
    if settings.loop_monitor_enabled:
        background_tasks.append(asyncio.create_task(monitor_loop_lag(app.state.engine)))

    try:
        async with contextlib.AsyncExitStack() as stack:
            if app.state.mcp_http_app is not None:
                mcp_app = app.state.mcp_http_app
                await stack.enter_async_context(mcp_app.router.lifespan_context(mcp_app))
            yield
    finally:
        # Cancel and wait, not just cancel: otherwise a task that is currently stuck
        # in an ongoing database operation could prevent the process from exiting --
        # every restart of the container would become a test of patience.
        for task in background_tasks:
            task.cancel()
        for task in background_tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        if _shadow_loop_needed(settings):
            # A graceful shutdown releases the claim immediately instead of
            # leaving a standby to sit out the full takeover timeout for no
            # reason -- the departing instance already knows it is leaving,
            # which a crash never gets the chance to say. Only meaningful for
            # an instance whose shadow loop actually ran in the first place;
            # nothing here for one that never competed for the claim at all.
            with session_scope(app.state.session_factory) as session:
                cluster.release(session, holder=cluster.instance_id())


# The header Home Assistant Core's own Ingress proxy sets on every request it
# forwards -- unconditionally, for both plain HTTP and the websocket upgrade path
# alike (`homeassistant/components/hassio/ingress.py::_init_header`, called from
# both of that file's request handlers). Its value is built there as
# `f"/api/hassio_ingress/{token}"`, from the same per-add-on token the Supervisor
# also exposes as `ingress_entry` (`supervisor/apps/app.py::ingress_entry`) -- the
# very value `docker/thermoctl_ingress.py` fetches at start-up and stores as
# `THERMOCTL_ROOT_PATH`. The two are therefore expected to agree byte for byte
# whenever a request has genuinely come through Ingress; see `_ingress_header_prefix`
# below for what happens when they don't (or the header is missing outright).
_INGRESS_PATH_HEADER = "X-Ingress-Path"


def _ingress_header_prefix(request: Request, configured: str) -> str:
    """The prefix that applies to *this* request -- `configured`, or `""`.

    `configured` (`Settings.root_path`) is trustworthy: it was learned directly from
    the Supervisor at start-up, never from a request. The `X-Ingress-Path` header on
    an individual request is not -- it is exactly as trustworthy as any other header,
    supplied by whoever is talking to the socket. Under real Ingress that is Home
    Assistant Core (see the comment on `_INGRESS_PATH_HEADER` above); under this
    task's whole reason for existing -- a reverse proxy or the local network pointed
    directly at the exposed port -- it is anybody. Applying the header
    unconditionally would turn every request into an open redirect: point the header
    anywhere, and every link, redirect and cookie this process renders follows it.

    The one comparison that closes that hole without also breaking Ingress: honour
    the header only when it reproduces `configured` **exactly**. Deliberately a bare
    `==` on two `str` -- no `.strip()`, no case-folding, no trailing-slash
    tolerance on either side. `configured` never carries a trailing slash
    (`Settings._normalise_root_path` strips it), so a header value that does is
    already a mismatch, correctly. Do not "helpfully" loosen this comparison --
    every loosening is a value Ingress itself would never send that would newly be
    accepted, which is exactly the hole this function exists to keep closed.

    An **unconfigured** instance (`configured == ""`) does not even read the header:
    nothing here is safe to compare it against, and a request must never be able to
    manufacture a prefix that was never configured at all -- so this returns `""`
    immediately, before the header is consulted.

    A request that came genuinely through Ingress but arrives here **without** the
    header (the header got stripped somewhere, or a Home Assistant version predating
    it) is treated the same as a direct request: no prefix. The header is set
    unconditionally by Home Assistant Core on every request it proxies (see above),
    so this path is not expected to be reached in practice. Between the two ways to
    fail here, this is the deliberately chosen one: every rendered link, redirect and
    static asset now points at a bare path Ingress itself still won't forward to
    (Ingress keeps stripping its prefix before forwarding), so the failure is
    immediately visible as broken navigation -- not a silently mis-scoped cookie or a
    link that quietly steers to the wrong place. The alternative (fail open, apply
    the prefix whenever `configured` is non-empty regardless of the header) is what
    this whole change replaces, and reintroducing it here would silently make every
    direct request behave as if it came through Ingress again.
    """
    if not configured:
        return ""
    return configured if request.headers.get(_INGRESS_PATH_HEADER) == configured else ""


# Addresses under which the service is only reachable from the same machine. Anything
# else means: someone on the network can reach it.
_NUR_OERTLICH = frozenset({"127.0.0.1", "::1", "localhost"})


def _warn_if_reachable_unprotected(settings: Settings) -> None:
    """Warns when the service hangs on the network and session cookies go unencrypted.

    `secure_cookies` defaults to false because otherwise initial setup over `http://`
    would fail -- and whoever then does not switch it sends their login in plaintext
    over Wi-Fi. The service cannot enforce this (behind a reverse proxy it only sees
    HTTP), but it can say so. A warning that appears once in the log at startup is the
    only place this gets noticed before something happens.
    """
    if settings.secure_cookies or settings.bind_host in _NUR_OERTLICH:
        return
    log.warning(
        "Der Dienst ist im Netz erreichbar, aber THERMOCTL_SECURE_COOKIES ist aus. "
        "Sitzungscookies gehen dann auch unverschlüsselt hinaus. Hinter TLS gehört "
        "THERMOCTL_SECURE_COOKIES=true; ohne TLS gehört die Bindung auf 127.0.0.1.",
        extra={"bind": f"{settings.bind_host}:{settings.bind_port}"},
    )


# The one directory served as-is: the built Svelte app, the Swagger UI and the favicon
# (static/HERKUNFT.md).
_static_files = StaticFiles(directory=str(STATIC_DIR))
# Compressed on the way out: the built app is mostly JavaScript and CSS (a 270 kB script is
# roughly 80 kB gzipped). Only this static mount, not the JSON interfaces -- those carry
# per-user data and gain little. `GZipMiddleware` skips what is already encoded and anything
# below the threshold.
_static_gzip = GZipMiddleware(_static_files, minimum_size=1024, compresslevel=6)

# Vite names every built file after its content (`assets/App-CVd1vxkW.js`) and references the
# others relative to it, without the `?v=` of the hand-written assets. Such a name can never
# point at different bytes, so it may be cached for good; the pattern is deliberate (a file in
# that directory *without* a hash would not qualify).
_HASHED_APP_ASSET = re.compile(r"^/app/assets/[^/]+-[A-Za-z0-9_-]{8}\.(?:js|css)$")


async def _serve_static(scope: Scope, receive: Receive, send: Send) -> None:
    """Serves everything under `/static/` -- deliberately not `app.mount("/static", ...)`.

    Starlette's `Mount` computes the child scope it hands to the mounted app as
    `scope["root_path"] + matched_prefix` (`starlette/routing.py::Mount.matches`),
    unconditionally -- correct only when the configured `root_path` really is a
    literal prefix of the incoming `scope["path"]`. That holds for a proxy that
    forwards the *full* external path and merely also tells the app about the
    prefix, which is not what happens here: under Home Assistant's Ingress (and
    under the ASGI spec's own definition of `root_path`, which `thermoctl.config
    .Settings.root_path` and the per-request value `resolve_root_path` below
    computes both follow), the proxy *strips* its prefix before forwarding, so
    `path` never contains it.
    `StaticFiles.get_path()` then computes an accumulated `root_path` that doesn't
    match `path` either, returns the wrong relative path, and every static asset
    404s -- caught during this task's own browser tests, which is the only place an
    actual asset fetch (not just an `href` in HTML) gets exercised end to end.
    Every plain `@router.get(...)` route is unaffected -- FastAPI's own routing only
    ever compares `root_path` against `path` once at the top level, and simply
    doesn't strip anything when there is no literal match, exactly as intended.
    This wrapper does the one `/static` prefix strip itself, using the literal path
    rather than the `root_path` arithmetic, and resets `root_path` to empty before
    handing off -- `StaticFiles` needs it for nothing else.
    """
    request_scope = dict(scope)
    request_scope["path"] = scope["path"].removeprefix("/static") or "/"
    request_scope["root_path"] = ""
    async def send_cached(message: Message) -> None:
        if message["type"] == "http.response.start" and message["status"] in (200, 304):
            query = QueryParams(scope.get("query_string", b""))
            headers = MutableHeaders(scope=message)
            # Old/unversioned URLs must revalidate; only the current asset set
            # gets a long lifetime. Apply to 304 responses as well.
            headers["Cache-Control"] = (
                "public, max-age=31536000, immutable"
                if query.get("v") == ASSET_VERSION
                or _HASHED_APP_ASSET.match(request_scope["path"])
                else "no-cache"
            )
        await send(message)

    await _static_gzip(request_scope, receive, send_cached)


def create_app() -> FastAPI:
    settings = get_settings()
    if settings.mcp_mode != "off":
        settings.validate_mcp_http()
    configure_logging(settings)
    log.info(
        "thermoctl startet",
        extra={
            "database": settings.sanitized_database_url(),
            "bind": f"{settings.bind_host}:{settings.bind_port}",
            "secure_cookies": settings.secure_cookies,
        },
    )
    _warn_if_reachable_unprotected(settings)
    # `docs_url=None` disables the bundled interface; we serve it ourselves below,
    # because FastAPI's version pulls its files from a CDN. That would violate what
    # holds for the other third-party libraries (see static/HERKUNFT.md) twice over: on
    # a home network without internet access the page would stay blank, and every call
    # would tell a third party when someone opens the heating control.
    #
    # `redoc_url=None` with no replacement: ReDoc also pulls from a CDN, and a second
    # read view of the same description is not worth the extra bundled weight. `/docs`
    # covers both.
    app = FastAPI(
        title="thermoctl",
        version=thermoctl.__version__,
        lifespan=_lifespan,
        docs_url=None,
        redoc_url=None,
        # Deliberately **not** `root_path=settings.root_path` (an earlier version of
        # this did exactly that): FastAPI's own `__call__` applies its `root_path`
        # constructor argument to `scope["root_path"]` unconditionally, for every
        # request the process receives -- Ingress or not. That is correct only as
        # long as Ingress is the *only* way in; the moment the same container is also
        # reachable directly (this task's whole reason for existing -- the add-on's
        # port exposed to the operator's own reverse proxy), a direct request would
        # carry the Ingress prefix in every rendered link too, none of which the
        # direct path actually serves. The prefix is instead resolved per request by
        # the `resolve_root_path` middleware below, which sets `scope["root_path"]`
        # itself before anything else sees it.
        license_info={
            "name": "AGPL-3.0-only",
            "url": "https://www.gnu.org/licenses/agpl-3.0.html",
        },
    )
    # The engine is stored alongside so callers can close it. Without this, every
    # created application leaves behind an open database connection -- in production
    # until the process ends, in tests again on every setup.
    app.state.engine = create_engine_from_settings(settings)
    app.state.session_factory = session_factory(app.state.engine)
    # Process start (naive UTC, like every database timestamp); read-only, only used to
    # tell "still determining the role" from a real standby in the UI.
    app.state.process_started_at = utcnow()
    app.state.mcp_http_app = None
    if settings.mcp_mode == "path":
        try:
            from thermoctl.mcp.http_app import create_mcp_asgi_app

            mcp_app = create_mcp_asgi_app(settings, app.state.session_factory)
        except RuntimeError as exc:
            if "Das optionale MCP-Paket fehlt" not in str(exc):
                raise
            log.warning(
                "MCP über HTTP nicht verfügbar: %s",
                exc,
                extra={"event": "mcp.http.unavailable"},
            )
        else:
            app.state.mcp_http_app = mcp_app
            from thermoctl.mcp.oauth_routes import build_root_wellknown_routes

            app.router.routes.extend(build_root_wellknown_routes(settings))

            class ExactMcpPath:
                async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
                    child_scope = dict(scope)
                    child_scope["path"] = "/"
                    child_scope["root_path"] = ""
                    await mcp_app(child_scope, receive, send)

            app.router.routes.append(Route(settings.mcp_path, ExactMcpPath()))
            app.router.routes.append(Mount(settings.mcp_path, app=mcp_app))
    # Zuerst: Die GET-Seiten der alten Oberfläche leiten auf `/app/` um und müssen vor den
    # alten Routern greifen (siehe `thermoctl/web/legacy_redirects.py`).
    app.include_router(legacy_redirects_router)
    app.include_router(oauth_consent_router)
    app.include_router(spa_router)
    app.include_router(ui_api_router)
    app.include_router(ui_api_auth_router)
    app.include_router(ui_api_rooms_router)
    app.include_router(ui_api_reports_router)
    app.include_router(ui_api_schedule_router)
    app.include_router(ui_api_dashboard_router)
    app.include_router(ui_api_dashboard_admin_router)
    app.include_router(ui_api_devices_router)
    app.include_router(ui_api_access_router)
    app.include_router(ui_api_operations_router)
    app.include_router(ui_api_zones_router)
    app.include_router(ui_api_map_layout_router)
    # Eigener Principal (Kiosk-Cookie), eigene CSRF-Semantik -- bewusst nicht unter /ui-api.
    app.include_router(kiosk_api_router)
    app.include_router(kiosk_router)
    app.include_router(passkey_router)
    app.include_router(api_router)
    app.router.routes.append(
        Mount("/static", app=_serve_static, name="static")
    )

    @app.exception_handler(StalePage)
    async def stale_page_handler(request: Request, exc: StalePage) -> Response:
        """Answers a request whose page is older than the session behind it.

        On a recovery path (`/ui-api/login`, `/ui-api/logout`) the session and CSRF
        cookies are cleared: the person wanted to leave or to come back in, and an
        outdated token must not be what stops them. Reported from use -- a tab left
        open could neither log out nor log in again, and the only escape was deleting
        exactly the right cookie by hand.

        Everywhere else the request stays refused, but a browser (the OAuth consent
        page) gets a page saying so instead of `{"detail": "..."}`.
        Nothing about the check itself is relaxed: a forged request still carries no
        valid token and still changes nothing.

        What this does concede: someone else's page can now log a signed-in visitor
        out (the cleared cookies). That is the usual trade for not stranding people,
        it takes over no account, and it is written down here rather than left to be
        discovered.
        """
        # The Svelte app reads JSON errors; a page or redirect would be lost.
        if request.url.path.startswith("/ui-api/"):
            stale = JSONResponse(
                {"detail": "Ungültiges CSRF-Token", "stale": True}, status_code=403
            )
            if exc.recovery:
                # Clear the dead session so the next login or logout attempt of the app
                # is not blocked again.
                stale.delete_cookie(COOKIE_NAME, path=cookie_path(request))
                stale.delete_cookie(CSRF_COOKIE_NAME, path=cookie_path(request))
            return stale
        if "text/html" not in request.headers.get("accept", ""):
            return JSONResponse(status_code=403, content={"detail": str(exc)})
        return templates.TemplateResponse(
            request,
            "stale_page.html",
            {"path": prefixed(request, request.url.path)},
            status_code=403,
        )

    @app.exception_handler(NotLoggedIn)
    async def not_logged_in_handler(request: Request, exc: NotLoggedIn) -> Response:
        """A browser without a session is sent to the login form, and back afterwards.

        Everything that is not a person in front of a browser keeps the plain 401:
        REST and MCP (clients that read the status), and any request that does not ask
        for HTML (`/ui-api` answers with JSON; the Svelte app decides where to go).

        The way back (`return_to`) is only set for a page the person asked for with a
        GET; a form that was posted with an expired session has nothing sensible to
        return to. Validity of the target is `safe_return_to`'s business, the same
        function the login applies again when it reads the value.
        """
        # `request.url.path` carries no deployment prefix (the proxy strips it, see
        # `resolve_root_path`), and `/api/` and `/mcp` authenticate with bearer tokens and
        # never raise `NotLoggedIn`.
        path = request.url.path
        # `/ui-api` is called by script (fetch sends `Accept: */*` or JSON, but the
        # answer must be JSON regardless): the Svelte app decides where to go itself.
        if path.startswith("/ui-api/") or "text/html" not in request.headers.get("accept", ""):
            return await http_exception_handler(request, exc)

        target: str | None = None
        if request.method in ("GET", "HEAD"):
            target = path + (f"?{request.url.query}" if request.url.query else "")
        return_to = safe_return_to(target)
        # The login is the Svelte app's page; `/login` itself only forwards there.
        login = prefixed(request, "/app/login")
        if return_to is not None:
            login = f"{login}?{urlencode({'return_to': return_to})}"
        redirect = RedirectResponse(login, status_code=303)
        # The answer depends on cookie and `Accept`; nothing in between may keep it.
        redirect.headers["Cache-Control"] = "no-store"
        return redirect

    @app.exception_handler(Forbidden)
    async def forbidden_handler(request: Request, exc: Forbidden) -> Response:
        # Uniform translation of a denied permission into 403 -- a route that does
        # not do this itself (and forgets to in the future) should still not respond
        # with 500. Requirement from the final review of subproject 1.
        return JSONResponse(status_code=403, content={"detail": str(exc)})

    @app.middleware("http")
    async def request_timing(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """Misst jede Anfrage (Feld `dauer_ms`); Pfad nur als Routenvorlage, ohne Token."""
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            log_request(
                method=request.method,
                path=loggable_path(request),
                status=status,
                started=started,
                engine=getattr(request.app.state, "engine", None),
            )

    @app.middleware("http")
    async def request_id(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        supplied = request.headers.get("X-Request-ID")
        # An implausible supplied identifier is no reason to reject an otherwise
        # valid request -- it is simply replaced by a freshly generated one, as if
        # none had been supplied.
        identifier = (
            supplied
            if supplied is not None and _REQUEST_ID_PATTERN.fullmatch(supplied)
            else uuid.uuid4().hex
        )
        marker = request_id_var.set(identifier)
        try:
            response = await call_next(request)
        finally:
            request_id_var.reset(marker)
        response.headers["X-Request-ID"] = identifier
        return response

    @app.middleware("http")
    async def response_hardening(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """Central security headers for the Svelte app's surfaces, not per route.

        `/ui-api` and `/kiosk-api` answer with per-user data: `no-store` keeps it out of
        shared caches (a route that set its own `Cache-Control` keeps it). `nosniff` also
        covers `/app` and `/static`. No `frame-ancestors` / `X-Frame-Options` on `/app`:
        Home Assistant's Ingress embeds it in an iframe (docs/self-hosting.md).
        """
        response = await call_next(request)
        path = request.scope["path"]
        api = path.startswith(("/ui-api/", "/kiosk-api/"))
        if api:
            response.headers.setdefault("Cache-Control", "no-store")
        if api or path == "/app" or path.startswith(("/app/", "/static/")):
            response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.middleware("http")
    async def resolve_root_path(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """Sets `scope["root_path"]` for *this* request -- see `_ingress_header_prefix`.

        Added last among this function's `@app.middleware("http")` registrations on
        purpose: Starlette applies middleware in the reverse order it was added
        (`Starlette.add_middleware` inserts at the front of its list, and
        `build_middleware_stack` then wraps in reverse, so the most recently added
        middleware ends up outermost) -- the last one added is therefore the first to
        see every request. Nothing downstream (`thermoctl.web.urls.prefixed`/
        `cookie_path`, the `url_prefix` template global, FastAPI's own
        `Request.url_for`) must ever read `root_path` before this has run.

        Mutates `request.scope` in place rather than building a new scope: the same
        `dict` object is threaded through every layer of the ASGI call for this
        request, including the `Request` objects the router and the route handler
        construct further down -- this is the same mechanism `request_id` above
        relies on (via a context variable rather than scope, but the same "mutate
        before `call_next`, downstream code sees it" pattern) and the standard way an
        ASGI middleware hands information to what runs after it.
        """
        request.scope["root_path"] = _ingress_header_prefix(request, settings.root_path)
        response = await call_next(request)
        if response.headers.get("content-type", "").startswith("text/html"):
            response.headers["X-Thermoctl-Assets"] = ASSET_VERSION
        return response

    @app.get("/docs", include_in_schema=False)
    async def swagger_ui(request: Request) -> HTMLResponse:
        """The OpenAPI interface, served entirely from our own directory.

        Deliberately without a login: the description reveals which routes exist, but
        not a single value and no secret -- and the same thing is in `docs/api.md` in
        the public repository anyway once published. Nothing here can be tried out
        without a token; every call goes through the same check as anywhere else.
        """
        return get_swagger_ui_html(
            openapi_url=prefixed(request, "/openapi.json"),
            title="thermoctl — REST-Schnittstelle",
            swagger_js_url=prefixed(
                request, f"/static/vendor/swagger-ui/swagger-ui-bundle.js?v={ASSET_VERSION}"
            ),
            swagger_css_url=prefixed(
                request, f"/static/vendor/swagger-ui/swagger-ui.css?v={ASSET_VERSION}"
            ),
            swagger_favicon_url=prefixed(request, f"/static/favicon.svg?v={ASSET_VERSION}"),
        )

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "version": thermoctl.__version__}

    return app
