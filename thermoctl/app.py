import asyncio
import contextlib
import json
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import datetime
from functools import partial
from urllib.parse import urlencode

from fastapi import FastAPI, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.exc import DataError, DBAPIError, IntegrityError, OperationalError
from sqlalchemy.orm import Session, sessionmaker
from starlette.datastructures import MutableHeaders, QueryParams
from starlette.middleware.gzip import GZipMiddleware
from starlette.routing import Mount, Route
from starlette.types import Message, Receive, Scope, Send

import thermoctl
from thermoctl.api.routes import router as api_router
from thermoctl.auth.csrf import CSRF_COOKIE_NAME
from thermoctl.auth.dependencies import CONCURRENT_CHANGE, NotLoggedIn, StalePage
from thermoctl.config import Settings, get_settings
from thermoctl.db.background import database_worker, run_database, run_sql
from thermoctl.db.base import utcnow
from thermoctl.db.engine import (
    create_engine_from_settings,
    restart_for_writing,
    session_factory,
    session_scope,
)
from thermoctl.db.models.credential import SetupToken
from thermoctl.db.models.zone import Zone
from thermoctl.db.schema_state import SchemaMismatch, check_schema
from thermoctl.domain import change_log
from thermoctl.domain.administration import is_collision
from thermoctl.domain.authz import Forbidden
from thermoctl.domain.credentials.sessions import COOKIE_NAME
from thermoctl.domain.fault_notice import (
    FaultNotice,
    bridge_notice,
    notice_enabled,
)
from thermoctl.domain.metering import MeterReading
from thermoctl.domain.modes import DomainError, update_setpoints
from thermoctl.domain.remote_control import (
    RemoteControlError,
    boost,
    refuse_if_locked,
    set_setpoint,
    set_temporary_setpoint,
)
from thermoctl.domain.setting_row import read_setting
from thermoctl.domain.zigbee_map import ZigbeeMapState, zigbee_map_state
from thermoctl.domain.zone_settings import (
    ParameterOutOfRange,
    UnknownParameter,
    set_parameter,
)
from thermoctl.domain.zones import UnknownOperatingMode, set_operating_mode
from thermoctl.integrations.actuators import MqttPublisher, control_armed_at_startup
from thermoctl.integrations.forecast import ForecastCache
from thermoctl.integrations.meross import UrllibJsonTransport
from thermoctl.integrations.mqtt import meter_radio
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
    health_response_topic,
    trim,
)
from thermoctl.integrations.notification import deliver
from thermoctl.logging import configure_logging, request_id_var
from thermoctl.observability import log_request, loggable_path, monitor_loop_lag
from thermoctl.services import cluster, metering
from thermoctl.services.fault_dispatch import (
    audit_notice,
)
from thermoctl.services.gateway_health import GatewayHealth
from thermoctl.services.ingest import process_message, reporting_device_id
from thermoctl.services.meross_refresh import effective_settings
from thermoctl.services.meross_session import MerossSessionCache
from thermoctl.services.publishing import (
    PublicationState,
    _send_zone_state,
    send_display_values_on_report,
)
from thermoctl.services.shadow_loop import _shadow_loop, _shadow_loop_needed
from thermoctl.services.zigbee_snapshot import scan_for_fleet, write_fleet_snapshot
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
from thermoctl.web.ui_api_meters import router as ui_api_meters_router
from thermoctl.web.ui_api_operations import router as ui_api_operations_router
from thermoctl.web.ui_api_reports import router as ui_api_reports_router
from thermoctl.web.ui_api_rooms import router as ui_api_rooms_router
from thermoctl.web.ui_api_schedule import router as ui_api_schedule_router
from thermoctl.web.ui_api_zones import router as ui_api_zones_router
from thermoctl.web.urls import cookie_path, prefixed, safe_return_to

log = logging.getLogger(__name__)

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
        # a no-op if nothing is running: `cancel_override` then changes and logs
        # nothing rather than raising, and a button press that finds nothing
        # to cancel is not a rejected command.
        change_log.cancel_override(session, change_log.Actor(None, None, "system"), zone)
    elif command.kind == "mode" and command.mode_id and command.temperature is not None:
        # Auch das Rad je Modus gehört zur Sperre: in Aus und Notbetrieb schreibt von außen
        # keine Temperatur (`adjustment_lock`).
        refuse_if_locked(session, zone)
        update_setpoints(
            session, zone, {command.mode_id: command.temperature},
            user_id=None, source="system",
        )
    elif command.kind == "parameter" and command.parameter and command.number is not None:
        set_parameter(
            session, zone, command.parameter, command.number, user_id=None, source="system"
        )


async def _handle_command(
    app: FastAPI, settings: Settings, topic: str, payload: bytes, *, retry: bool = False
) -> None:
    """One command in its own session -- executed, then its zone's state reported back."""
    await run_database(lambda: _command_transaction(
        app.state.session_factory, getattr(app.state, "publisher", None), settings, topic, payload,
        retry=retry,
    ))


async def _command_transaction(
    factory: sessionmaker[Session], publisher: MqttClient | None,
    settings: Settings, topic: str, payload: bytes, *, retry: bool,
) -> None:
    with session_scope(factory) as session:
        if retry:
            # SQLite: take the write lock before reading, or the second attempt can be
            # overtaken the same way as the first.
            restart_for_writing(session)
        zone = _execute_command(session, topic, payload, settings)
        # Commit before reporting: a collision surfaces at the latest here, so nothing is
        # ever published that did not happen, and the retry's write lock is not held
        # across the publishing.
        session.commit()
        # Respond immediately, still in the same session. The climate card in Home
        # Assistant is not optimistic: it waits for the state and shows the old one
        # until then. If it only arrived on the next control cycle, the mode just
        # chosen would jump back for a minute -- to the user it looked as if the
        # operating mode could not be changed.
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
            try:
                await _send_zone_state(
                    session, publisher, zone, settings.mqtt_prefix, utcnow()
                )
            except OperationalError as exc:
                if not is_collision(exc):
                    raise
                # The command is committed: it must not be repeated just because its
                # answer could not be read. The next control cycle reports the state.
                session.rollback()
                log.warning("Zustand nach Befehl nicht gemeldet", extra={"topic": topic})


async def _process_mqtt_message(
    app: FastAPI, settings: Settings, topic: str, payload: bytes, *, external: bool = False,
    retained: bool = False,
) -> None:
    """Handler for the MQTT client: each message in its own session.

    A dedicated session per message instead of a shared one -- a broken payload (the
    MQTT client already catches exceptions) must not leave a half-finished transaction
    for the next message.
    """
    received_at: datetime = utcnow()

    # Our own command topics first: they live under our own prefix and have nothing to
    # do with the Zigbee2MQTT parsing.
    if not external and ist_command(topic, settings.mqtt_prefix):
        if retained:
            # The broker repeats a stored message on every connection. As a command it would
            # undo whatever was set in the meantime.
            log.warning(
                "Gespeicherter Befehl nicht ausgeführt; Befehle ohne retain-Flag senden",
                extra={"topic": topic},
            )
            return
        try:
            await _handle_command(app, settings, topic, payload)
        except (OperationalError, IntegrityError) as exc:
            if not is_collision(exc):
                raise
            # The database was busy with someone else (another command, the control loop,
            # a second instance) and the transaction is gone. Nothing of this attempt is
            # left; a second one in a fresh session. Once -- a second failure is real.
            log.info(
                "Befehl kollidierte mit einem gleichzeitigen -- zweiter Versuch",
                extra={"topic": topic},
            )
            await _handle_command(app, settings, topic, payload, retry=True)
        return

    if not external and settings.z2m_external_host is not None:
        return
    base = settings.z2m_external_base_topic if external else settings.mqtt_base_topic
    health: GatewayHealth | None = getattr(app.state, "gateway_health", None)
    if health is not None and topic == health_response_topic(base):
        health.coordinator_response(payload)
        return
    trimmed = trim(topic, base)
    if trimmed.kind == MessageKind.NETZKARTE:
        # The answer to our own network-map request: not a device message, so it never
        # goes through `process_message` into the measurements. A broken payload leaves
        # the state as it was.
        state = zigbee_map_state(app)
        previous_snapshot = state.snapshot
        if not state.accept(payload):
            log.warning(
                "Zigbee-Netzkarte: Antwort unbrauchbar, verworfen",
                extra={"topic": topic, "bytes": len(payload)},
            )
        elif settings.fleet_zigbee_snapshot is not None and state.snapshot is not previous_snapshot:
            try:
                write_fleet_snapshot(settings.fleet_zigbee_snapshot, state)
            except OSError:
                log.warning("Anonyme Zigbee-Netzkarte konnte nicht für Fleet gespeichert werden.")
        return
    notice: FaultNotice | None = None
    if trimmed.kind == MessageKind.BRIDGE_STATE:
        reachable = bridge_reachable(payload)
        if reachable is not None:
            notice = bridge_notice(app.state.bridge_reachable, reachable)
            app.state.bridge_reachable = reachable
            if reachable:
                app.state.bridge_down_since = None
            elif getattr(app.state, "bridge_down_since", None) is None:
                app.state.bridge_down_since = received_at
            if health is not None:
                health.coordinator_changed(reachable)
    notify = await run_sql(
        _ingest_transaction, app.state.session_factory, topic, payload, base=base,
        received_at=received_at, notice=notice,
        device_names=settings.z2m_external_devices if external else None,
        device_prefix=settings.external_zigbee_device_prefix() if external else "",
        retained=retained,
    )
    if (
        trimmed.kind == MessageKind.DEVICE_STATE
        and trimmed.device_name is not None
        and not external
    ):
        await _send_display_values(app, trimmed.device_name, base, received_at)
    if notice is not None and notify:
        await deliver(app.state.session_factory, settings, notice)


def _ingest_transaction(
    factory: sessionmaker[Session], topic: str, payload: bytes, *,
    base: str, received_at: datetime, notice: FaultNotice | None,
    device_names: tuple[str, ...] | None, device_prefix: str, retained: bool,
) -> bool:
    with session_scope(factory) as session:
        process_message(
            session, topic, payload, base=base, received_at=received_at,
            device_names=device_names, device_prefix=device_prefix, retained=retained,
        )
        if notice is None:
            return False
        setting_row = read_setting(session)
        audit_notice(session, notice, setting_row)
        return setting_row is None or notice_enabled(notice.kind, setting_row)


async def _process_meter_message(
    app: FastAPI, topic: str, payload: bytes, retained: bool
) -> None:
    """Handler for the water meter radio. A retained message is the broker's copy of an
    earlier one and never counts as a fresh reception."""
    inbox: metering.MeterInbox = app.state.meter_inbox
    try:
        event = app.state.meter_radio.read(topic, payload, None if retained else utcnow())
        if isinstance(event, meter_radio.ReceiverStatus):
            inbox.set_receiver(meter_radio.SOURCE, event.online, utcnow())
        elif isinstance(event, meter_radio.MeterGone):
            inbox.forget(meter_radio.SOURCE, event.external_id)
        elif event is not None:
            await run_sql(_meter_transaction, app.state.session_factory, inbox, event)
    except Exception as exc:
        # Topic, message text and traceback could carry the meter number or the counter.
        # Losing one message is harmless: the counter is cumulative.
        log.error(
            "Meter message could not be processed", extra={"error": type(exc).__name__}
        )


def _meter_transaction(
    factory: sessionmaker[Session], inbox: metering.MeterInbox, reading: MeterReading
) -> None:
    with session_scope(factory) as session:
        metering.take_in(session, inbox, reading)


async def _send_display_values(app: FastAPI, name: str, base: str, now: datetime) -> None:
    """Ein Gerät hat sich gemeldet, ist also wach: offene Anzeigewerte jetzt senden.

    Für Batteriegeräte mit Anzeige (SONOFF SNZB-02UL); die Regeln stehen in
    `send_display_values_on_report`. Nur am eigenen Zigbee2MQTT: ein externes nimmt von
    thermoctl nur Schaltbefehle an (`MqttClient.publishing`). Nur die führende Instanz
    sendet, wie im Regeltakt.
    """
    publisher = getattr(app.state, "publisher", None)
    state: PublicationState | None = getattr(app.state, "publication_state", None)
    if publisher is None or state is None:
        return
    factory = app.state.session_factory
    await run_database(lambda: _display_transaction(factory, publisher, state, name, base, now))


async def _display_transaction(
    factory: sessionmaker[Session], publisher: MqttPublisher, state: PublicationState,
    name: str, base: str, now: datetime,
) -> None:
    with session_scope(factory) as session:
        device_id = reporting_device_id(session, name)
        if device_id is None or not cluster.is_leader(session, holder=cluster.instance_id()):
            return
        await send_display_values_on_report(session, publisher, state, base, device_id, now)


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

    # Each MQTT connection is opt-in. Building a test app must not open sockets.
    settings = get_settings()
    local_zigbee = settings.z2m_external_host is None
    require_local_coordinator = (
        local_zigbee and settings.mqtt_enabled and settings.gateway_health_require_local_zigbee
    )
    health = (
        GatewayHealth(
            settings.gateway_health_window_seconds,
            require_coordinator=not local_zigbee or require_local_coordinator,
        )
        if settings.gateway_health_port is not None else None
    )
    app.state.gateway_health = health
    app.state.bridge_reachable = None
    app.state.bridge_down_since = None
    app.state.publisher = None
    app.state.external_zigbee = None
    app.state.publication_state = PublicationState()
    app.state.meter_radio = meter_radio.MeterRadio()
    # Cleared, not replaced: the MCP tools hold this very object.
    app.state.meter_inbox.clear()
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
    async with database_worker(), _background_lifespan(
        app, settings, health, local_zigbee, require_local_coordinator
    ):
        yield


@asynccontextmanager
async def _background_lifespan(
    app: FastAPI, settings: Settings, health: GatewayHealth | None,
    local_zigbee: bool, require_local_coordinator: bool,
) -> AsyncIterator[None]:
    background_tasks: list[asyncio.Task[None]] = []
    app.state.detached_database_tasks = set()
    if settings.mqtt_enabled:
        def primary_disconnected() -> None:
            if health is not None:
                health.broker_disconnected(carries_coordinator=local_zigbee)

        client = MqttClient(
            settings,
            partial(_process_mqtt_message, app, settings),
            switching_allowed=app.state.sending_allowed,
            extra_subscriptions=command_subscriptions(settings.mqtt_prefix),
            on_disconnect=primary_disconnected if health is not None else None,
            check_coordinator=health is not None and require_local_coordinator,
            meter_handler=partial(_process_meter_message, app),
        )
        app.state.publisher = client
        if health is not None:
            health.clients.append(client)
            if require_local_coordinator:
                health.coordinator = (client, settings.mqtt_base_topic)
        background_tasks.append(asyncio.create_task(client.run()))
    if settings.z2m_external_host is not None:
        def reset_bridge_reachability() -> None:
            app.state.bridge_reachable = None
            app.state.bridge_down_since = None
            if health is not None:
                health.broker_disconnected(carries_coordinator=True)

        external_zigbee = MqttClient(
            settings,
            partial(_process_mqtt_message, app, settings, external=True),
            switching_allowed=app.state.sending_allowed,
            external=True,
            on_disconnect=reset_bridge_reachability,
            check_coordinator=health is not None,
        )
        app.state.external_zigbee = external_zigbee
        if health is not None:
            health.clients.append(external_zigbee)
            health.coordinator = (external_zigbee, settings.z2m_external_base_topic)
        background_tasks.append(asyncio.create_task(external_zigbee.run()))
    if settings.fleet_zigbee_snapshot is not None and (
        settings.mqtt_enabled or settings.z2m_external_host is not None
    ):
        background_tasks.append(asyncio.create_task(scan_for_fleet(app, settings)))
    # Mit dem Konto aus der Oberfläche: Auch allein danach muss die Schleife laufen.
    loop_needed = _shadow_loop_needed(
        await run_sql(partial(effective_settings, app.state.session_factory, settings))
    )
    app.state.shadow_loop_running = loop_needed
    if loop_needed:
        background_tasks.append(asyncio.create_task(_shadow_loop(app)))
    if settings.loop_monitor_enabled:
        background_tasks.append(asyncio.create_task(monitor_loop_lag(app.state.engine)))

    try:
        async with contextlib.AsyncExitStack() as stack:
            if app.state.mcp_http_app is not None:
                mcp_app = app.state.mcp_http_app
                await stack.enter_async_context(mcp_app.router.lifespan_context(mcp_app))
            if health is not None and settings.gateway_health_port is not None:
                await stack.enter_async_context(
                    health.listen(settings.gateway_health_port, app.state.engine)
                )
            yield
    finally:
        # Stop new control and ingest work, then drain detached jobs before
        # releasing the claim and closing the database worker.
        for task in background_tasks:
            task.cancel()
        for task in background_tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        detached = tuple(app.state.detached_database_tasks)
        for task in detached:
            task.cancel()
        await asyncio.gather(*detached, return_exceptions=True)
        if loop_needed:
            # A graceful shutdown releases the claim immediately instead of
            # leaving a standby to sit out the full takeover timeout for no
            # reason -- the departing instance already knows it is leaving,
            # which a crash never gets the chance to say. Only meaningful for
            # an instance whose shadow loop actually ran in the first place;
            # nothing here for one that never competed for the claim at all.
            await run_sql(_release_leadership, app.state.session_factory)


def _release_leadership(factory: sessionmaker[Session]) -> None:
    with session_scope(factory) as session:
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
    # Before the MCP app: its tools share the discovered meters with the receiver.
    app.state.meter_inbox = metering.MeterInbox()
    app.state.mcp_http_app = None
    if settings.mcp_mode == "path":
        try:
            from thermoctl.mcp.http_app import create_mcp_asgi_app

            mcp_app = create_mcp_asgi_app(
                settings, app.state.session_factory, app.state.meter_inbox
            )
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
    app.include_router(ui_api_meters_router)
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

    @app.exception_handler(RequestValidationError)
    async def invalid_request_handler(request: Request, exc: RequestValidationError) -> Response:
        """FastAPI's answer, also where the refused value is no JSON number (NaN, 1e400)."""
        errors = json.dumps(jsonable_encoder(exc.errors()))
        return JSONResponse(
            status_code=422, content={"detail": json.loads(errors, parse_constant=str)}
        )

    @app.exception_handler(OverflowError)
    @app.exception_handler(DataError)
    async def number_out_of_range_handler(request: Request, exc: Exception) -> Response:
        """A number no column (or no date) can hold: refused input, and nothing was stored."""
        log.warning("Zahl außerhalb des Bereichs abgelehnt", extra={"fehler": type(exc).__name__})
        return JSONResponse(
            status_code=422,
            content={
                "detail": "Eine Zahl liegt außerhalb des gültigen Bereichs.",
                "code": "validation",
            },
        )

    @app.exception_handler(OperationalError)
    @app.exception_handler(IntegrityError)
    async def collision_handler(request: Request, exc: DBAPIError) -> Response:
        """The loser of a concurrent change, wherever no route answers it more precisely."""
        if not is_collision(exc):
            raise exc
        return JSONResponse(
            status_code=409, content={"detail": CONCURRENT_CHANGE, "code": "concurrent_change"}
        )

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
