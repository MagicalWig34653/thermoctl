"""Claim leadership, run the control cycle, publish and dispatch fault notices."""

import asyncio
import logging
from datetime import datetime, timedelta
from decimal import Decimal
from functools import partial
from typing import TYPE_CHECKING, Any

from sqlalchemy.orm import Session, sessionmaker

from thermoctl.config import Settings, get_settings, meross_credentials_configured
from thermoctl.db.background import run_database, run_sql
from thermoctl.db.base import utcnow
from thermoctl.db.engine import session_scope
from thermoctl.db.models.operations import Setting
from thermoctl.domain.fault_notice import (
    EMERGENCY_NOTICE_KEY_PREFIX,
    NOTICE_KIND_COMMAND_FAILURE,
    NOTICE_KIND_WINDOW_ALARM,
    FaultNotice,
)
from thermoctl.domain.setting_row import read_setting
from thermoctl.domain.solar_setback import HourlyForecast
from thermoctl.integrations.forecast import ForecastCache
from thermoctl.integrations.meross_mqtt import MerossCommandTransport
from thermoctl.integrations.mqtt.client import MqttClient
from thermoctl.integrations.notification import deliver
from thermoctl.services import cluster
from thermoctl.services.fault_dispatch import (
    EmergencyDispatch,
    _deliver_emergency_notice,
    _emergency_in_flight,
    _emergency_notices,
    _sensor_notices,
    _sensor_states,
    _stuck_notices,
    _stuck_states,
    _window_alarm_notices,
)
from thermoctl.services.gateway_health import GatewayHealth
from thermoctl.services.ingest import advance_zone_state
from thermoctl.services.meross_refresh import (
    MEROSS_REFRESH_S,
    _start_meross_refresh,
    effective_settings,
)
from thermoctl.services.meross_session import MerossSessionCache, account_of, ensure_transport
from thermoctl.services.notice_routing import notice_deliverable
from thermoctl.services.publishing import cycle as publication_cycle
from thermoctl.services.publishing import (
    send_fault_notice,
    send_window_alarm_notice,
)
from thermoctl.services.retention import (
    delete_expired_oauth,
    delete_old_actuator_decisions,
    delete_old_changes,
    delete_old_device_commands,
    delete_old_measurements,
    delete_old_meter_days,
    delete_old_meter_readings,
    delete_old_sensor_failure_source_comparisons,
    delete_old_shadow_decisions,
    trim_device_commands_to_size,
)
from thermoctl.services.shadow_run import cycle

if TYPE_CHECKING:
    from fastapi import FastAPI

log = logging.getLogger(__name__)

# Default value while setup is not yet complete and the `setting` row is
# therefore still missing -- the same value as the column default of
# `setting.shadow_interval_seconds`.
_SHADOW_INTERVAL_DEFAULT_S = 60


# Strong references to the running dispatch tasks. Without them the garbage collector
# could collect a task before it finishes -- asyncio itself only holds weak references.
_running_notices: set[asyncio.Task[Any]] = set()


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
    location = await run_sql(_forecast_location, session_factory)
    if location is None:
        return None
    cache: ForecastCache | None = getattr(app.state, "forecast_cache", None)
    if cache is None:
        # Only reachable when the lifespan never ran (the shadow loop invoked
        # directly against a bare `SimpleNamespace`, as some tests do) -- in normal
        # operation `_lifespan` always sets this up, whether or not MQTT is enabled.
        return None
    return await cache.get(*location, now)


def _forecast_location(factory: sessionmaker[Session]) -> tuple[Decimal, Decimal] | None:
    with session_scope(factory) as session:
        settings = read_setting(session)
        if settings is None or not settings.solar_forecast_enabled:
            return None
        latitude, longitude = settings.solar_forecast_latitude, settings.solar_forecast_longitude
        if latitude is None or longitude is None:
            return None
        return latitude, longitude


async def _shadow_interval_s(session_factory: sessionmaker[Session]) -> int:
    return await run_sql(_read_shadow_interval, session_factory)


def _read_shadow_interval(session_factory: sessionmaker[Session]) -> int:
    with session_scope(session_factory) as session:
        settings = read_setting(session)
        return (
            settings.shadow_interval_seconds
            if settings is not None
            else _SHADOW_INTERVAL_DEFAULT_S
        )


def _claim_leadership(factory: sessionmaker[Session], holder: str) -> bool:
    with session_scope(factory) as session:
        timeout_seconds = cluster.takeover_timeout_seconds(read_setting(session))
        return cluster.try_become_leader(session, holder=holder, timeout_seconds=timeout_seconds)


def _notice_enabled(
    factory: sessionmaker[Session], notice: FaultNotice, setting: Setting | None
) -> bool:
    try:
        with session_scope(factory) as session:
            return notice_deliverable(session, notice, setting)
    except Exception:
        # A failed lookup must not swallow a fault notice.
        log.exception(
            "Zonen-Schalter der Meldung nicht lesbar -- sie wird zugestellt",
            extra={"schluessel": notice.key},
        )
        return True


def _track_notice(app: FastAPI, task: asyncio.Task[Any]) -> None:
    _running_notices.add(task)
    task.add_done_callback(_running_notices.discard)
    detached: set[asyncio.Task[Any]] | None = getattr(app.state, "detached_database_tasks", None)
    if detached is not None:
        detached.add(task)
        task.add_done_callback(detached.discard)


def _shadow_loop_needed(settings: Settings) -> bool:
    """Run for configured integrations and for a gateway proving regulation."""
    return (
        settings.gateway_health_port is not None
        or settings.mqtt_enabled
        or settings.z2m_external_host is not None
        or meross_credentials_configured(settings)
    )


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
    factory = app.state.session_factory
    service_loop = asyncio.get_running_loop()
    started = utcnow()
    next_retention = started + timedelta(days=1)
    # Right on the first pass: whoever has just entered credentials should see their
    # sockets without waiting an hour.
    next_meross = started
    # Ein in der Oberfläche geändertes Konto wird sofort abgeglichen, nicht erst in
    # einer Stunde.
    meross_account: tuple[str, str | None, str | None] | None = None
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
        was_leader = await run_sql(_claim_leadership, factory, holder)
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

    health: GatewayHealth | None = getattr(app.state, "gateway_health", None)
    zone_failed = False

    def on_zone_failure() -> None:
        nonlocal zone_failed
        zone_failed = True

    async def run_cycle(
        now: datetime,
        forecast: list[HourlyForecast] | None,
        publisher: MqttClient | None,
        zigbee_publisher: MqttClient | None,
        meross_transport: MerossCommandTransport | None,
        meross_cache: MerossSessionCache | None,
    ) -> tuple[list[tuple[FaultNotice, bool]], dict[str, EmergencyDispatch]]:
        nonlocal next_retention
        command_notices: list[FaultNotice] = []
        with session_scope(factory) as session:
            setting_row = read_setting(session)
            before = _sensor_states(session)
            stuck_before = _stuck_states(session)
            advance_zone_state(session, now)
            notices = _sensor_notices(session, before, setting_row)
            notices += _stuck_notices(session, stuck_before, setting_row)
            notices += _window_alarm_notices(session, setting_row)
            if health is None:
                cycle(session, now, forecast)
            else:
                cycle(session, now, forecast, on_zone_failure=on_zone_failure)
                if zone_failed:
                    service_loop.call_soon_threadsafe(health.cycle_failed)
            # Runs *after* `cycle()`: that is where `shadow_run.py` creates,
            # continues and closes `sensor_failure_episode` rows for this
            # cycle -- reading `notification_state` beforehand could miss an
            # episode that starts or ends in this very cycle.
            emergency_dispatches = {
                dispatch.notice.key: dispatch
                for dispatch in _emergency_notices(session, now, setting_row)
            }
            notices += [dispatch.notice for dispatch in emergency_dispatches.values()]
            if publisher is not None or zigbee_publisher is not None:
                await publication_cycle(
                    session,
                    publisher,
                    app.state.publication_state,
                    get_settings().mqtt_prefix,
                    now,
                    notices=command_notices,
                    zigbee_client=zigbee_publisher,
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
                delete_old_meter_readings(session, now)
                delete_old_meter_days(session, now)
                next_retention = now + timedelta(days=1)
        # Open a fresh transaction for each per-zone notification gate,
        # after committing the cycle's own writes.
        return [
            (notice, _notice_enabled(factory, notice, setting_row))
            for notice in notices + command_notices
        ], emergency_dispatches

    while True:
        zone_failed = False
        try:
            interval = await _shadow_interval_s(app.state.session_factory)
            await asyncio.sleep(interval)
            now = utcnow()
            became_leader = await run_sql(_claim_leadership, factory, holder)
            if became_leader != was_leader:
                log.info(
                    "Verbund: aktive Rolle übernommen"
                    if became_leader
                    else "Verbund: aktive Rolle verloren -- jetzt in Bereitschaft",
                    extra={"instanz": holder},
                )
                was_leader = became_leader
            if not became_leader:
                if health is not None:
                    health.cycle_failed()
                continue
            forecast = await _solar_forecast(app, factory, now)
            # Signing in (if due) happens here, before any transaction opens -- the
            # same reason `forecast` above is fetched out here rather than inside
            # `session_scope`. See `services/meross_session.py`.
            meross_transport = None
            # `getattr` twice over: the loop also runs in tests that assemble an app
            # without running through the full lifespan, where neither attribute
            # exists at all.
            meross_http = getattr(app.state, "meross_transport", None)
            meross_cache = getattr(app.state, "meross_session_cache", None)
            publisher = getattr(app.state, "publisher", None)
            meross_settings = await run_sql(
                partial(effective_settings, factory, get_settings())
            )
            if meross_account not in (None, account_of(meross_settings)):
                next_meross = now
            meross_account = account_of(meross_settings)
            zigbee_publisher = getattr(app.state, "external_zigbee", None)
            if publisher is not None and meross_http is not None:
                meross_transport = await ensure_transport(
                    meross_settings, meross_http, meross_cache or MerossSessionCache(), now
                )
            notices_and_flags, emergency_dispatches = await run_database(
                partial(
                    run_cycle,
                    now, forecast, publisher, zigbee_publisher, meross_transport, meross_cache
                )
            )
            if now >= next_meross:
                next_meross = now + timedelta(seconds=MEROSS_REFRESH_S)
                _start_meross_refresh(app, now)
            # Dispatch runs alongside, not in step with the cycle. `deliver` waits up
            # to ten seconds for a webhook; with several sensors failing at once that
            # would add up and delay the next control cycle. Once subproject 4
            # actually starts switching, the cycle timing stops being a side concern.
            # `deliver` catches its own errors; the task is deliberately not awaited,
            # but kept referenced so it does not disappear via garbage collection.
            # The gates only control webhooks and logs. Home Assistant gets
            # its state independently, and an emergency episode always moves on.
            for notice, enabled in notices_and_flags:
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
                    _track_notice(app, task)
                elif enabled:
                    send_task = asyncio.create_task(
                        deliver(app.state.session_factory, get_settings(), notice)
                    )
                    _track_notice(app, send_task)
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
                    _track_notice(app, mqtt_task)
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
                    _track_notice(app, mqtt_task)
        except Exception:
            if health is not None:
                health.cycle_failed()
            log.exception("Schattenzyklus fehlgeschlagen -- nächster Versuch folgt")
        else:
            if health is not None and not zone_failed:
                health.cycle_completed(interval)
