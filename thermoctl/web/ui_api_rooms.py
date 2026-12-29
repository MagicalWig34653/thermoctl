"""Räume für die Svelte-Oberfläche: Lesemodell und Alltagsaktionen (`/ui-api/rooms`).

Dünner Adapter (Grundsatz 6): Zustand, aufgelöster Sollwert, Übersteuerung, Tagesverlauf
und Entscheidung kommen aus `web/shared/zone_status.py`, derselben Rechnung wie
zuvor die HTML-Startseite; geschrieben wird mit denselben Domänenfunktionen wie dort.
Hier steht keine Fachregel und nichts, was der Browser nachrechnen müsste:
Alter, Segmentgrenzen und Rechte kommen fertig.

Rechte werden in jedem Endpunkt neu geprüft. Eine Zone, die es nicht gibt, und eine,
die der Principal nicht mit `zone.read` sehen darf, antworten mit demselben 404 --
kein Hinweis auf Existenz. Erst danach kommt die Prüfung der Aktion (403).

Fehler sind immer `{"detail": ..., "code": ...}` (optional `"field"`). Temperaturen
sind Decimal-Strings, Zeitpunkte ISO-8601 mit Zeitzone (UTC).
"""

from collections.abc import Callable, Coroutine
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, Depends, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from thermoctl import audit
from thermoctl.auth.dependencies import csrf_protection, current_principal, get_session
from thermoctl.db.base import utcnow
from thermoctl.db.engine import restart_for_writing
from thermoctl.db.models.lookup import OperatingMode, SensorStatus
from thermoctl.db.models.operations import Setting
from thermoctl.db.models.override import ZoneOverride
from thermoctl.db.models.state import ShadowDecision, ZoneState
from thermoctl.db.models.zone import SetpointMode, Zone, ZoneSetpoint
from thermoctl.domain import change_log, pi_intervention, pi_view
from thermoctl.domain.administration import is_collision
from thermoctl.domain.authz import (
    Forbidden,
    ZoneScope,
    has_permission,
    require_scope,
    visible_zone,
    visible_zones,
)
from thermoctl.domain.emergency_display import resident_stage_label
from thermoctl.domain.fault import OK
from thermoctl.domain.modes import (
    FROST_ZERO_REFUSED,
    DomainError,
    is_frost_mode,
    setpoint_notice,
    step_setpoint,
    update_setpoints,
)
from thermoctl.domain.outdoor import outdoor_reading
from thermoctl.domain.principal import Principal
from thermoctl.domain.schedule import (
    OverrideAlreadyRunning,
    ScheduleError,
    current_or_upcoming_vacation,
    end_of_next_switch,
    jump_to_next_switch,
    next_switch,
    resolved_setpoint,
)
from thermoctl.domain.setting_row import read_setting
from thermoctl.domain.time import utc_iso
from thermoctl.domain.ui_profile import WebUiProfile
from thermoctl.domain.zone_settings import on_off_actuators_only
from thermoctl.domain.zones import UnknownOperatingMode, set_operating_mode
from thermoctl.services import cluster
from thermoctl.web.forms import FormError
from thermoctl.web.shared.control import PI_FALLBACK_LABELS
from thermoctl.web.shared.home_notice import home_notice
from thermoctl.web.shared.zone_status import MINUTES_PER_DAY, zone_status_context


class RoomApiError(Exception):
    """Ein erwarteter Fehlschlag, der als `{detail, code}` beim Aufrufer ankommt."""

    def __init__(
        self,
        status_code: int,
        detail: str,
        code: str,
        field: str | None = None,
        extra: dict[str, object] | None = None,
    ):
        super().__init__(detail)
        self.extra = extra
        self.status_code = status_code
        self.detail = detail
        self.code = code
        self.field = field


def validation_error(exc: DomainError | ScheduleError | FormError) -> RoomApiError:
    """A refusal of the domain layer as 422, naming the field it concerns."""
    return RoomApiError(422, exc.notice, "validation", exc.field)


def invalid_input(*, field: str, detail: str) -> RoomApiError:
    """422 for input the adapter itself rejects; keywords only, so the two cannot swap."""
    return RoomApiError(422, detail, "validation", field)


class _RoomsRoute(APIRoute):
    """Übersetzt `RoomApiError` und Schemafehler in den einheitlichen Fehlerkörper.

    Als Routenklasse und nicht als App-Handler: Die Übersetzung gilt damit genau für
    diesen Router, ohne die Fehlerform der übrigen Anwendung anzufassen. Die
    Transaktion ist beim Auslösen schon zurückgerollt (Ausnahme läuft durch
    `get_session`).
    """

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original = super().get_route_handler()

        async def handler(request: Request) -> Response:
            try:
                return await original(request)
            except RoomApiError as exc:
                content: dict[str, object] = {"detail": exc.detail, "code": exc.code}
                if exc.field is not None:
                    content["field"] = exc.field
                if exc.extra is not None:
                    content.update(exc.extra)
                return JSONResponse(content, status_code=exc.status_code)
            except RequestValidationError:
                return JSONResponse(
                    {"detail": "Die Eingabe ist ungültig.", "code": "validation"},
                    status_code=422,
                )

        return handler


router = APIRouter(
    prefix="/ui-api",
    dependencies=[Depends(csrf_protection)],
    include_in_schema=False,
    route_class=_RoomsRoute,
)


# -- Ausgabe ----------------------------------------------------------------------------


class NamedOut(BaseModel):
    code: str
    label: str


class SensorOut(BaseModel):
    status_code: str
    status_label: str
    stuck: bool
    #: Für die Regelung wirksame Fensterlage.
    window_open: bool | None
    #: Virtueller Fensterkontakt ab Erkennung, auch vor der Heizungsabschaltung.
    window_open_by_temperature: bool
    window_alarm: bool


class OutdoorOut(BaseModel):
    """Die anlagenweite Außentemperatur, nur lesend (Domäne `outdoor_reading`).

    `status` ist `ok`, `veraltet` oder `keine_quelle`; `temperature_c` ist nur bei `ok`
    eine Zahl, die man anzeigen darf -- ein veralteter Wert wird nie als Temperatur gezeigt.
    """

    status: str
    temperature_c: str | None
    measured_at: str | None


class SetpointOut(BaseModel):
    temperature_c: str
    reason: str
    mode_id: int | None
    mode_name: str | None


class OverrideOut(BaseModel):
    id: int
    temperature_c: str | None
    starts_at: str
    ends_at: str | None


class DecisionOut(BaseModel):
    """Die letzte Regelentscheidung -- eine Entscheidung, kein Schaltzustand."""

    would_heat: bool
    outcome_code: str
    reason: str
    decided_at: str
    planned_setpoint_c: str | None


class EmergencyOut(BaseModel):
    stage: str
    #: Stufe in Worten für Mitbewohner, dieselben wie im Kiosk.
    stage_label: str
    headline: str
    detail: str


class DaySegmentOut(BaseModel):
    start_minute: int
    end_minute: int
    mode_name: str
    temperature_c: str | None
    warmth: float


class ActionsOut(BaseModel):
    """Was dieser Principal an dieser Zone tatsächlich darf (Darstellung, kein Riegel)."""

    override: bool
    cancel_override: bool
    edit_setpoint_step: bool
    edit_mode_setpoints: bool
    jump_next: bool
    set_operating_mode: bool
    #: „I zurücksetzen“ / „I setzen“ (nur Anlagensicht, `zone.manage`, Raum mit PI-Regler).
    set_pi_integral: bool


class PiResetOut(BaseModel):
    at: str
    reason: str | None
    #: Lesbarer Grund (`web/shared/control.PI_FALLBACK_LABELS`); `null` ohne bekannten Grund.
    reason_label: str | None


class PiPendingOut(BaseModel):
    """Ein angeforderter Eingriff, den der nächste Regelzyklus übernimmt."""

    reason: str
    reason_label: str | None
    integral: str


class PiOut(BaseModel):
    """I-Anteil des PI-Reglers. `integral` (0..1) ist `null`, solange für den
    Raum noch kein Zustand gespeichert ist. `pending`: angeforderter Eingriff, der erst im
    nächsten Regelzyklus wirkt."""

    integral: str | None
    last_reset: PiResetOut | None
    pending: PiPendingOut | None = None


def pi_reset_out(at: str, reason: str | None) -> PiResetOut:
    label = None if reason is None else PI_FALLBACK_LABELS.get(reason)
    return PiResetOut(at=at, reason=reason, reason_label=label)


def _pi(
    session: Session, principal: Principal, zone: Zone, state: ZoneState | None
) -> PiOut | None:
    """Anlagentechnik: nicht in der Wohnungssicht, und nur für Räume mit PI-Regler."""
    if not pi_view.visible_to(principal) or not zone.pi_enabled:
        return None
    reset = pi_view.last_reset(session, zone.id)
    pending = pi_intervention.read_state(session, principal, zone).pending
    return PiOut(
        integral=decimal_text(state.pi_integral) if state is not None else None,
        last_reset=(
            pi_reset_out(cast("str", utc_iso(reset.at)), reset.reason)
            if reset is not None
            else None
        ),
        pending=(
            PiPendingOut(
                reason=pending.reason,
                reason_label=PI_FALLBACK_LABELS.get(pending.reason),
                integral=cast("str", decimal_text(pending.integral)),
            )
            if pending is not None
            else None
        ),
    )


class RoomOut(BaseModel):
    id: int
    name: str
    operating_mode: NamedOut
    temperature_c: str | None
    measured_at: str | None
    measured_age_seconds: int | None
    #: Der Messwert ist nicht mehr frisch (Zustand aus `domain.fault.sensor_state`, dieselbe
    #: Schwelle wie die Regelung). Für die Wohnungssicht: ein Effekt, keine Ursache.
    measurement_stale: bool
    sensor: SensorOut
    #: Ein gemeldeter virtueller Kontakt kann in EIN/AUS-Räumen nicht abschalten.
    virtual_window_heating_exempt: bool
    setpoint: SetpointOut
    override: OverrideOut | None
    decision: DecisionOut | None
    emergency: EmergencyOut | None
    plan_applies: bool
    day_track: list[DaySegmentOut]
    actions: ActionsOut
    #: `null` in der Wohnungssicht und bei Räumen ohne PI-Regler.
    pi: PiOut | None


class ActuationOut(BaseModel):
    """Gespeichert, versendet und Rolle getrennt (wie die drei Riegel der Startseite).

    `control_armed` ist die gespeicherte Freigabe, `sending_allowed` der beim Start
    gebaute MQTT-Riegel. `state` fasst beides in die drei Texte der Startseite.
    """

    control_armed: bool
    sending_allowed: bool
    cluster_standby: bool
    cluster_state: Literal["leading", "standby", "determining"] = "leading"
    determining_until: str | None = None
    state: Literal["dry_run", "armed_restart_missing", "live"]


class RoomRefOut(BaseModel):
    id: int
    name: str


class VacationStatusOut(BaseModel):
    """Urlaub laufend oder geplant (Domäne `current_or_upcoming_vacation`)."""

    starts_at: str
    ends_at: str
    setback_temperature_c: str
    running: bool


class PlantOut(BaseModel):
    """Dauerhafte Anlagenhinweise der Startseite -- nur die Anlagensicht (Alt: `start.html`).

    Nur Lesewerte: `bridge_reachable` ist der zuletzt vom Dienst geprüfte Stand
    (`null`: noch nie geprüft, also weder erreichbar noch ausgefallen), die Räume sind
    ausschließlich die, die der Principal mit `zone.read` sieht.
    """

    bridge_reachable: bool | None
    silent_sensor_rooms: list[RoomRefOut]
    stuck_sensor_rooms: list[RoomRefOut]
    window_alarm_rooms: list[RoomRefOut]
    vacation: VacationStatusOut | None
    #: Leerzustand „Erste Zone anlegen“ nur mit anlagenweitem `zone.manage` (wie die Alt-Seite).
    may_create_zone: bool


class HomeNoticeOut(BaseModel):
    """Der Effekt eines Problems für die Wohnung, nicht die Ursache (`home_notice`)."""

    kind: Literal["sensor", "notbetrieb", "window"]
    zone_name: str
    stage_label: str | None
    detail: str | None
    measured_age_seconds: int | None


class HomeOut(BaseModel):
    """Wohnungssicht: `calm` genau dann, wenn kein Hinweis anliegt (Alt: „Heizung läuft normal“)."""

    calm: bool
    notice: HomeNoticeOut | None


class RoomsOut(BaseModel):
    timezone: str
    poll_interval_seconds: int
    now_fraction: float
    actuation: ActuationOut
    #: `null` in der Wohnungssicht: Anlagentechnik gehört nicht dorthin.
    plant: PlantOut | None
    #: `null` in der Anlagensicht.
    home: HomeOut | None
    #: `null` in der Wohnungssicht (zeigt keine Anlagentechnik) und vor der Einrichtung.
    outdoor: OutdoorOut | None
    rooms: list[RoomOut]


class ModeSetpointOut(BaseModel):
    mode_id: int
    code: str
    name: str
    temperature_c: str | None
    is_current: bool
    # What is wrong with the stored value; and the refusal if 0 °C is not allowed here, so the
    # form can hold back the whole block before anything is sent. Both texts from the domain.
    notice: str | None
    zero_refused: str | None


class NextSwitchOut(BaseModel):
    at: str
    temperature_c: str
    reason: str
    mode_id: int | None
    mode_name: str | None


class VacationOut(BaseModel):
    starts_at: str
    ends_at: str
    setback_temperature_c: str
    running: bool


class RoomDetailOut(RoomOut):
    minimum_temperature_c: str
    maximum_temperature_c: str
    modes: list[ModeSetpointOut]
    operating_modes: list[NamedOut]
    next_switch: NextSwitchOut | None
    vacation: VacationOut | None


# -- Eingabe ----------------------------------------------------------------------------


class OverrideIn(BaseModel):
    temperature_c: str
    end: Literal["next_switch", "duration", "permanent"] = "permanent"
    duration_minutes: int | None = None


class ModeSetpointIn(BaseModel):
    temperature_c: str | None


class StepIn(BaseModel):
    mode_id: int
    direction: Literal["up", "down"]


class OperatingModeIn(BaseModel):
    code: str


class JumpNextIn(BaseModel):
    replace: bool = False


class PiIntegralIn(BaseModel):
    #: Bewusst ungeprüft hier: Wertebereich und Form prüft die Domäne (`pi_intervention`),
    #: für alle drei Schnittstellen gleich.
    value: Any = None


# -- Hilfen -----------------------------------------------------------------------------


def decimal_text(value: Decimal | None) -> str | None:
    """Zahl als Dezimalzeichenkette ohne Exponent, `None` bleibt `None`."""
    return format(value, "f") if value is not None else None


def visible_zone_or_404(session: Session, principal: Principal, zone_id: int) -> Zone:
    """Unbekannt und nicht sichtbar sind ununterscheidbar."""
    zone = visible_zone(session, principal, zone_id)
    if zone is None:
        raise RoomApiError(404, "Raum nicht gefunden.", "not_found")
    return zone


def forbidden() -> RoomApiError:
    return RoomApiError(403, "Dafür fehlt die Berechtigung.", "forbidden")


def need(principal: Principal, permission: str, zone: Zone | None = None) -> None:
    """403 ohne das Recht; ohne `zone` zählt nur das anlagenweite."""
    if not has_permission(principal, permission, zone.id if zone is not None else None):
        raise forbidden()


def audit_scope(principal: Principal) -> ZoneScope:
    """Der Bereich von `audit.read` (anlagenweit oder Räume); ohne das Recht 403."""
    try:
        return require_scope(principal, "audit.read")
    except Forbidden:
        raise forbidden() from None


def _actor(principal: Principal) -> change_log.Actor:
    return change_log.Actor(principal.user_id, principal.token_id, "web")


def require_setting(session: Session) -> Setting:
    settings = read_setting(session)
    if settings is None:
        raise RoomApiError(503, "Die Einrichtung ist unvollständig.", "setup_incomplete")
    return settings


def _actions(principal: Principal, zone: Zone) -> ActionsOut:
    return ActionsOut(
        override=has_permission(principal, "override.create", zone.id),
        cancel_override=has_permission(principal, "override.cancel", zone.id),
        edit_setpoint_step=has_permission(principal, "setpoint.write", zone.id),
        edit_mode_setpoints=has_permission(principal, "setpoint.write", zone.id),
        jump_next=has_permission(principal, "override.create", zone.id),
        set_operating_mode=has_permission(principal, "zone.manage", zone.id),
        set_pi_integral=(
            has_permission(principal, "zone.manage", zone.id)
            and pi_view.visible_to(principal)
            and bool(zone.pi_enabled)
        ),
    )


def _rooms(
    session: Session, principal: Principal, zones: list[Zone], now: datetime, settings: Setting
) -> tuple[list[RoomOut], dict[str, object]]:
    context = zone_status_context(session, principal, zones, now, settings)
    states = cast("dict[int, tuple[ZoneState, SensorStatus]]", context["states"])
    setpoints = cast("dict[int, Any]", context["setpoints"])
    overrides = cast("dict[int, ZoneOverride]", context["overrides"])
    decisions = cast("dict[int, ShadowDecision]", context["decisions"])
    banners = cast("dict[int, Any]", context["emergency_banners"])
    tracks = cast("dict[int, list[dict[str, Any]]]", context["day_tracks"])
    mode_names = cast("dict[int, str]", context["mode_names"])

    rooms: list[RoomOut] = []
    for zone in zones:
        entry = states.get(zone.id)
        state, status = entry if entry is not None else (None, None)
        setpoint = setpoints[zone.id]
        override = overrides.get(zone.id)
        decision = decisions.get(zone.id)
        banner = banners.get(zone.id)
        measured = state.measured_at if state is not None else None
        rooms.append(
            RoomOut(
                id=zone.id,
                name=zone.display_name,
                operating_mode=NamedOut(
                    code=zone.operating_mode.code, label=zone.operating_mode.label
                ),
                temperature_c=decimal_text(state.temperature_c) if state is not None else None,
                measured_at=utc_iso(measured),
                measured_age_seconds=(
                    max(0, int((now - measured).total_seconds())) if measured is not None else None
                ),
                measurement_stale=status is not None and status.code != "ok",
                sensor=SensorOut(
                    status_code=status.code if status is not None else "unknown",
                    status_label=status.label if status is not None else "unbekannt",
                    stuck=bool(state and state.sensor_stuck),
                    window_open=state.window_open if state is not None else None,
                    window_open_by_temperature=bool(state and state.window_open_by_temperature),
                    window_alarm=bool(state and state.window_alarm),
                ),
                virtual_window_heating_exempt=(
                    bool(state and state.window_open_by_temperature)
                    and on_off_actuators_only(session, zone)
                ),
                setpoint=SetpointOut(
                    temperature_c=format(setpoint.temperature_c, "f"),
                    reason=setpoint.reason,
                    mode_id=setpoint.mode_id,
                    mode_name=(
                        mode_names.get(setpoint.mode_id) if setpoint.mode_id is not None else None
                    ),
                ),
                override=(
                    OverrideOut(
                        id=override.id,
                        temperature_c=decimal_text(override.temperature_c),
                        starts_at=cast("str", utc_iso(override.starts_at)),
                        ends_at=utc_iso(override.ends_at),
                    )
                    if override is not None
                    else None
                ),
                decision=(
                    DecisionOut(
                        would_heat=decision.would_heat,
                        outcome_code=decision.outcome_code,
                        reason=pi_view.reason_for(principal, decision.reason),
                        decided_at=cast("str", utc_iso(decision.decided_at)),
                        planned_setpoint_c=decimal_text(decision.scheduled_setpoint_c),
                    )
                    if decision is not None
                    else None
                ),
                emergency=(
                    EmergencyOut(
                        stage=banner.stage,
                        stage_label=resident_stage_label(banner.stage),
                        headline=banner.headline,
                        detail=banner.detail,
                    )
                    if banner is not None
                    else None
                ),
                plan_applies=zone.operating_mode.code == "auto" and override is None,
                day_track=[
                    DaySegmentOut(
                        start_minute=int(segment["start"]),
                        end_minute=round(
                            (float(segment["left"]) + float(segment["width"]))
                            * MINUTES_PER_DAY
                            / 100
                        ),
                        mode_name=str(segment["mode_name"]),
                        temperature_c=decimal_text(segment["temperature"]),
                        warmth=float(segment["warmth"]),
                    )
                    for segment in tracks.get(zone.id, [])
                ],
                pi=_pi(session, principal, zone, state),
                actions=_actions(principal, zone),
            )
        )
    return rooms, context


def _outdoor(
    session: Session, principal: Principal, settings: Setting, now: datetime
) -> OutdoorOut | None:
    """Außentemperatur für die Anlagensicht; die Wohnungssicht bekommt sie nicht (wie bisher)."""
    if principal.ui_profile is not WebUiProfile.ADMIN:
        return None
    reading = outdoor_reading(session, settings, now)
    fresh = reading.status == OK and reading.temperature_c is not None
    return OutdoorOut(
        status=reading.status,
        temperature_c=decimal_text(reading.temperature_c) if fresh else None,
        measured_at=utc_iso(reading.measured_at),
    )


def _actuation(request: Request, session: Session, settings: Setting) -> ActuationOut:
    armed = bool(settings.control_armed)
    sending = bool(getattr(request.app.state, "sending_allowed", False))
    state: Literal["dry_run", "armed_restart_missing", "live"]
    if armed and sending:
        state = "live"
    elif armed:
        state = "armed_restart_missing"
    else:
        state = "dry_run"
    leading = cluster.is_leader(session, holder=cluster.instance_id())
    cluster_state: Literal["leading", "standby", "determining"] = "leading"
    determining_until: datetime | None = None
    if not leading:
        cluster_state = "standby"
        started = getattr(request.app.state, "process_started_at", None)
        if started is not None:
            until = started + timedelta(seconds=cluster.takeover_timeout_seconds(settings))
            if utcnow() < until:
                cluster_state = "determining"
                determining_until = until
    return ActuationOut(
        control_armed=armed,
        sending_allowed=sending,
        cluster_standby=not leading,
        cluster_state=cluster_state,
        determining_until=utc_iso(determining_until),
        state=state,
    )


def _detail(
    session: Session, principal: Principal, zone: Zone, now: datetime
) -> RoomDetailOut:
    settings = require_setting(session)
    rooms, context = _rooms(session, principal, [zone], now, settings)
    room = rooms[0]
    stored = {
        row.setpoint_mode_id: row.temperature_c
        for row in session.scalars(select(ZoneSetpoint).where(ZoneSetpoint.zone_id == zone.id))
    }
    modes = list(
        session.scalars(select(SetpointMode).order_by(SetpointMode.sort_order, SetpointMode.name))
    )
    upcoming = next_switch(session, zone, now)
    mode_names = {mode.id: mode.name for mode in modes}
    vacation = current_or_upcoming_vacation(session, now)
    return RoomDetailOut(
        **room.model_dump(),
        minimum_temperature_c=format(cast("Decimal", context["minimum_temperature"]), "f"),
        maximum_temperature_c=format(cast("Decimal", context["maximum_temperature"]), "f"),
        modes=[
            ModeSetpointOut(
                mode_id=mode.id,
                code=mode.code,
                name=mode.name,
                temperature_c=decimal_text(stored.get(mode.id)),
                is_current=mode.id == room.setpoint.mode_id,
                notice=setpoint_notice(session, mode.id, stored.get(mode.id)),
                zero_refused=FROST_ZERO_REFUSED if is_frost_mode(session, mode.id) else None,
            )
            for mode in modes
        ],
        operating_modes=[
            NamedOut(code=kind.code, label=kind.label)
            for kind in session.scalars(select(OperatingMode).order_by(OperatingMode.id))
        ],
        next_switch=(
            NextSwitchOut(
                at=cast("str", utc_iso(upcoming.at)),
                temperature_c=format(upcoming.setpoint.temperature_c, "f"),
                reason=upcoming.setpoint.reason,
                mode_id=upcoming.setpoint.mode_id,
                mode_name=(
                    mode_names.get(upcoming.setpoint.mode_id)
                    if upcoming.setpoint.mode_id is not None
                    else None
                ),
            )
            if upcoming is not None
            else None
        ),
        vacation=(
            VacationOut(
                starts_at=cast("str", utc_iso(vacation.starts_at)),
                ends_at=cast("str", utc_iso(vacation.ends_at)),
                setback_temperature_c=format(vacation.setback_temperature_c, "f"),
                running=vacation.starts_at <= now,
            )
            if vacation is not None
            else None
        ),
    )


def _temperature(text: str) -> Decimal:
    try:
        return Decimal(text.strip().replace(",", "."))
    except InvalidOperation as exc:
        raise RoomApiError(
            422, "Bitte eine gültige Temperatur angeben.", "validation", "temperature_c"
        ) from exc


def _refs(zones: list[Zone], include: Callable[[Zone], bool]) -> list[RoomRefOut]:
    return [RoomRefOut(id=zone.id, name=zone.display_name) for zone in zones if include(zone)]


def _plant(
    request: Request,
    session: Session,
    principal: Principal,
    zones: list[Zone],
    states: dict[int, tuple[ZoneState, SensorStatus]],
    now: datetime,
) -> PlantOut:
    """Die Quellen der Übersicht, nur lesend: `app.state`, Zustände, Urlaub."""
    vacation = current_or_upcoming_vacation(session, now)
    return PlantOut(
        bridge_reachable=getattr(request.app.state, "bridge_reachable", None),
        silent_sensor_rooms=_refs(
            zones, lambda z: z.id in states and states[z.id][1].code != "ok"
        ),
        stuck_sensor_rooms=_refs(
            zones, lambda z: z.id in states and bool(states[z.id][0].sensor_stuck)
        ),
        window_alarm_rooms=_refs(
            zones, lambda z: z.id in states and bool(states[z.id][0].window_alarm)
        ),
        vacation=(
            VacationStatusOut(
                starts_at=cast("str", utc_iso(vacation.starts_at)),
                ends_at=cast("str", utc_iso(vacation.ends_at)),
                setback_temperature_c=format(vacation.setback_temperature_c, "f"),
                running=vacation.starts_at <= now,
            )
            if vacation is not None
            else None
        ),
        may_create_zone=has_permission(principal, "zone.manage"),
    )


def _home(
    zones: list[Zone], context: dict[str, object], now: datetime
) -> HomeOut:
    """Dieselbe Entscheidung wie die Wohnungs-Startseite (`shared.home_notice.home_notice`)."""
    notice = home_notice(
        zones,
        cast("dict[int, tuple[ZoneState, SensorStatus]]", context["states"]),
        cast("dict[int, Any]", context["emergency_banners"]),
    )
    if notice is None:
        return HomeOut(calm=True, notice=None)
    measured = cast("datetime | None", notice.get("measured_at"))
    return HomeOut(
        calm=False,
        notice=HomeNoticeOut(
            kind=cast("Literal['sensor', 'notbetrieb', 'window']", notice["kind"]),
            zone_name=cast("str", notice["zone_name"]),
            stage_label=cast("str | None", notice.get("stage_label")),
            detail=cast("str | None", notice.get("detail")),
            measured_age_seconds=(
                max(0, int((now - measured).total_seconds())) if measured is not None else None
            ),
        ),
    )


# -- Lesen ------------------------------------------------------------------------------


@router.get("/rooms")
def list_rooms(
    request: Request,
    principal: Annotated[Principal, Depends(current_principal)],
    session: Annotated[Session, Depends(get_session, scope="function")],
) -> RoomsOut:
    zones = visible_zones(session, principal, "zone.read")
    settings = read_setting(session)
    if settings is None:
        if zones:
            raise RoomApiError(503, "Die Einrichtung ist unvollständig.", "setup_incomplete")
        return RoomsOut(
            timezone="UTC",
            poll_interval_seconds=60,
            now_fraction=0.0,
            actuation=ActuationOut(
                control_armed=False,
                sending_allowed=False,
                cluster_standby=False,
                state="dry_run",
            ),
            plant=(
                _plant(request, session, principal, [], {}, utcnow())
                if principal.ui_profile is WebUiProfile.ADMIN
                else None
            ),
            home=(
                HomeOut(calm=True, notice=None)
                if principal.ui_profile is WebUiProfile.TENANT
                else None
            ),
            outdoor=None,
            rooms=[],
        )
    now = utcnow()
    rooms, context = _rooms(session, principal, zones, now, settings)
    admin_ui = principal.ui_profile is WebUiProfile.ADMIN
    return RoomsOut(
        timezone=cast("str", context["timezone"]),
        poll_interval_seconds=cast("int", context["poll_interval_seconds"]),
        now_fraction=cast("float", context["now_fraction"]),
        actuation=_actuation(request, session, settings),
        plant=(
            _plant(
                request,
                session,
                principal,
                zones,
                cast("dict[int, tuple[ZoneState, SensorStatus]]", context["states"]),
                now,
            )
            if admin_ui
            else None
        ),
        home=_home(zones, context, now) if not admin_ui else None,
        outdoor=_outdoor(session, principal, settings, now),
        rooms=rooms,
    )


@router.get("/rooms/{zone_id}")
def show_room(
    zone_id: int,
    principal: Annotated[Principal, Depends(current_principal)],
    session: Annotated[Session, Depends(get_session, scope="function")],
) -> RoomDetailOut:
    zone = visible_zone_or_404(session, principal, zone_id)
    return _detail(session, principal, zone, utcnow())


# -- Schreiben --------------------------------------------------------------------------


@router.post("/rooms/{zone_id}/override")
def create_room_override(
    zone_id: int,
    body: OverrideIn,
    principal: Annotated[Principal, Depends(current_principal)],
    session: Annotated[Session, Depends(get_session, scope="function")],
) -> RoomDetailOut:
    """Übersteuerung anlegen, mit Protokolleintrag wie bei MCP."""
    zone = visible_zone_or_404(session, principal, zone_id)
    need(principal, "override.create", zone)
    temperature = _temperature(body.temperature_c)
    now = utcnow()
    end_at: datetime | None
    if body.end == "next_switch":
        end_at = end_of_next_switch(session, zone, now)
        if end_at is None:
            raise RoomApiError(
                409, "Für diesen Raum ist kein Zeitplan hinterlegt.", "no_schedule", "end"
            )
    elif body.end == "duration":
        if body.duration_minutes is None or body.duration_minutes <= 0:
            raise RoomApiError(
                422, "Bitte eine Dauer in Minuten angeben.", "validation", "duration_minutes"
            )
        end_at = now + timedelta(minutes=body.duration_minutes)
    else:
        end_at = None
    try:
        change_log.create_override(session, _actor(principal), zone, temperature, end_at, now=now)
    except DomainError as exc:
        raise validation_error(exc) from exc
    return _detail(session, principal, zone, now)


@router.post("/rooms/{zone_id}/override/cancel")
def cancel_room_override(
    zone_id: int,
    principal: Annotated[Principal, Depends(current_principal)],
    session: Annotated[Session, Depends(get_session, scope="function")],
) -> RoomDetailOut:
    zone = visible_zone_or_404(session, principal, zone_id)
    need(principal, "override.cancel", zone)
    recorded = change_log.cancel_override(session, _actor(principal), zone)
    if recorded.result is None:
        raise RoomApiError(409, "Für diesen Raum läuft keine Übersteuerung.", "no_override")
    return _detail(session, principal, zone, utcnow())


_WRITE_ATTEMPTS = 2  # the second one takes the write lock up front: a third would not differ


@router.put("/rooms/{zone_id}/modes/{mode_id}/setpoint")
def set_mode_setpoint(
    zone_id: int,
    mode_id: int,
    body: ModeSetpointIn,
    principal: Annotated[Principal, Depends(current_principal)],
    session: Annotated[Session, Depends(get_session, scope="function")],
) -> RoomDetailOut:
    """Ein Modus-Sollwert wie im Formular `/zones/{id}/setpoints` (nur Anlagensicht);
    `null` löscht den Sollwert dieses Modus."""
    zone = visible_zone_or_404(session, principal, zone_id)
    need(principal, "setpoint.write", zone)
    if session.get(SetpointMode, mode_id) is None:
        raise RoomApiError(404, "Modus nicht gefunden.", "mode_not_found")
    value = _temperature(body.temperature_c) if body.temperature_c is not None else None
    for attempt in range(_WRITE_ATTEMPTS):
        try:
            if attempt:
                # SQLite: another connection committed between our first read and the write
                # (the control loop, a second request). Our view was stale and the database
                # refused at once, `busy_timeout` does not wait for that. Nothing of the
                # first attempt is left; the next one holds the write lock before it reads, so
                # nobody can overtake it (MariaDB answers the same way, 1020/1213, and does
                # without the lock). Karte 9C24BDA9.
                restart_for_writing(session)
                zone = visible_zone_or_404(session, principal, zone_id)
                need(principal, "setpoint.write", zone)  # the view is new: check again
            update_setpoints(session, zone, {mode_id: value}, user_id=principal.user_id)
            session.flush()  # a collision shows here, inside the guard -- not at the commit
            break
        except DomainError as exc:
            if exc.field == "mode_id":  # the mode (or room) vanished while we wrote
                raise RoomApiError(404, "Modus nicht gefunden.", "mode_not_found") from exc
            raise validation_error(exc) from exc
        except (OperationalError, IntegrityError) as exc:
            if not is_collision(exc):
                raise
            session.rollback()
            if attempt == _WRITE_ATTEMPTS - 1:
                # Even the attempt with the lock found the database busy for longer than
                # `busy_timeout`: not a split-second overtaking but a stuck writer. Nobody
                # changed this temperature -- the text must not say so, it names the real
                # reason (Karte 9C24BDA9, Abnahme B1).
                raise RoomApiError(
                    409,
                    "Die Temperatur wurde nicht gespeichert: Die Datenbank war gerade belegt. "
                    "Bitte in einem Moment noch einmal speichern.",
                    "database_busy",
                    "temperature_c",
                ) from exc
    return _detail(session, principal, zone, utcnow())


@router.post("/rooms/{zone_id}/setpoint-step")
def step_room_setpoint(
    zone_id: int,
    body: StepIn,
    principal: Annotated[Principal, Depends(current_principal)],
    session: Annotated[Session, Depends(get_session, scope="function")],
) -> RoomDetailOut:
    """Der Thermostat-Schritt (ein halbes Grad) auf den Sollwert des Modus, wie
    dem früheren `adjust_thermostat`; kein Übersteuern."""
    zone = visible_zone_or_404(session, principal, zone_id)
    need(principal, "setpoint.write", zone)
    now = utcnow()
    require_setting(session)
    for attempt in range(_WRITE_ATTEMPTS):
        try:
            if attempt:
                # As in `set_room_setpoint`: two clicks overlap, SQLite refuses the stale
                # one (MariaDB: 1020). The next attempt reads what the other one wrote.
                restart_for_writing(session)
                zone = visible_zone_or_404(session, principal, zone_id)
                need(principal, "setpoint.write", zone)
            shown = resolved_setpoint(session, zone, now)
            step_setpoint(
                session,
                zone,
                body.mode_id,
                1 if body.direction == "up" else -1,
                fallback=shown.temperature_c if shown.mode_id == body.mode_id else None,
                user_id=principal.user_id,
            )
            session.flush()
            break
        except DomainError as exc:
            if exc.field == "mode_id":
                raise RoomApiError(
                    404, "Für diesen Modus gibt es keinen Sollwert.", "mode_not_found"
                ) from exc
            raise RoomApiError(409, exc.notice, "limit_reached", exc.field) from exc
        except (OperationalError, IntegrityError) as exc:
            if not is_collision(exc):
                raise
            session.rollback()
            if attempt == _WRITE_ATTEMPTS - 1:
                raise RoomApiError(
                    409,
                    "Die Temperatur wurde nicht geändert: Die Datenbank war gerade belegt. "
                    "Bitte in einem Moment noch einmal drücken.",
                    "database_busy",
                ) from exc
    return _detail(session, principal, zone, now)


@router.put("/rooms/{zone_id}/operating-mode")
def change_operating_mode(
    zone_id: int,
    body: OperatingModeIn,
    principal: Annotated[Principal, Depends(current_principal)],
    session: Annotated[Session, Depends(get_session, scope="function")],
) -> RoomDetailOut:
    """Betriebsart wechseln (`domain.zones.set_operating_mode`). In der früheren HTML-Oberfläche
    geht das nur im Raumformular (`zone.manage`, Anlagensicht); hier dieselben Bedingungen."""
    zone = visible_zone_or_404(session, principal, zone_id)
    need(principal, "zone.manage", zone)
    try:
        set_operating_mode(session, zone, body.code, actor_id=principal.user_id)
    except UnknownOperatingMode as exc:
        raise RoomApiError(422, str(exc), "validation", "code") from exc
    return _detail(session, principal, zone, utcnow())


@router.post("/rooms/{zone_id}/jump-next")
def jump_room_to_next_switch(
    zone_id: int,
    body: JumpNextIn,
    principal: Annotated[Principal, Depends(current_principal)],
    session: Annotated[Session, Depends(get_session, scope="function")],
) -> RoomDetailOut:
    """Nächste Phase vorziehen (`domain.schedule.jump_to_next_switch`)."""
    zone = visible_zone_or_404(session, principal, zone_id)
    need(principal, "override.create", zone)
    now = utcnow()
    require_setting(session)
    try:
        override = jump_to_next_switch(
            session,
            zone,
            now=now,
            replace=body.replace,
            user_id=principal.user_id,
            token_id=principal.token_id,
            source="web",
        )
    except OverrideAlreadyRunning as exc:
        raise RoomApiError(409, exc.notice, "override_running", exc.field) from exc
    except ScheduleError as exc:
        raise RoomApiError(409, exc.notice, "no_schedule", exc.field) from exc
    audit.record(
        session, source="web", action="override.jump_next", object_type="zone",
        object_id=str(zone.id),
        summary=f"Nächste Phase in '{zone.display_name}' vorgezogen",
        user_id=principal.user_id, token_id=principal.token_id,
        detail=(
            f"{override.temperature_c} °C bis "
            f"{utc_iso(override.ends_at) or 'unbefristet'}"
            + ("; laufende Übersteuerung ersetzt" if body.replace else "")
        ),
    )
    return _detail(session, principal, zone, now)


@router.post("/rooms/{zone_id}/pi/reset")
def reset_room_pi_integral(
    zone_id: int,
    principal: Annotated[Principal, Depends(current_principal)],
    session: Annotated[Session, Depends(get_session, scope="function")],
) -> RoomDetailOut:
    """„I zurücksetzen“ vormerken; der nächste Regelzyklus übernimmt es (nur Verwalter)."""
    zone = visible_zone_or_404(session, principal, zone_id)
    try:
        pi_intervention.request_reset(session, principal, zone, source="web")
    except Forbidden as exc:
        raise forbidden() from exc
    except pi_intervention.PiInterventionError as exc:
        raise _pi_error(exc) from exc
    return _detail(session, principal, zone, utcnow())


@router.put("/rooms/{zone_id}/pi/integral")
def set_room_pi_integral(
    zone_id: int,
    body: PiIntegralIn,
    principal: Annotated[Principal, Depends(current_principal)],
    session: Annotated[Session, Depends(get_session, scope="function")],
) -> RoomDetailOut:
    """„I setzen“ vormerken (0 bis 1); der nächste Regelzyklus übernimmt es (nur Verwalter)."""
    zone = visible_zone_or_404(session, principal, zone_id)
    try:
        pi_intervention.request_set(session, principal, zone, body.value, source="web")
    except Forbidden as exc:
        raise forbidden() from exc
    except pi_intervention.PiInterventionError as exc:
        raise _pi_error(exc) from exc
    return _detail(session, principal, zone, utcnow())


def _pi_error(exc: pi_intervention.PiInterventionError) -> RoomApiError:
    status = 409 if exc.code in ("pi_not_active", "busy") else 422
    return RoomApiError(status, exc.message, exc.code, exc.field)
