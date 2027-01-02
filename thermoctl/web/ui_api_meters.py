"""The page "meters" of the Svelte interface (`/ui-api/meters`, card D9336213).

A thin adapter (principle 6) over `services/meter_management.py`, which holds rights and
rules for REST, MCP and this page alike. The page is the place to administer meters, so
everything here needs `meter.manage`; counter values only appear with `meter.read` for
that point. Every write answers with the whole page.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import date, datetime, time
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from thermoctl.auth.dependencies import csrf_protection, current_principal, get_session
from thermoctl.db.base import utcnow
from thermoctl.db.models.identity import AccessGroup, GroupPermission
from thermoctl.db.models.lookup import Permission
from thermoctl.db.models.zone import Zone
from thermoctl.domain.authz import Forbidden
from thermoctl.domain.principal import Principal
from thermoctl.domain.setting_row import read_setting
from thermoctl.domain.time import as_utc, utc_iso
from thermoctl.services import meter_management, metering
from thermoctl.web.ui_api_devices import _decimal
from thermoctl.web.ui_api_rooms import RoomApiError, _RoomsRoute, forbidden, invalid_input, need

router = APIRouter(
    prefix="/ui-api",
    dependencies=[Depends(csrf_protection)],
    include_in_schema=False,
    route_class=_RoomsRoute,
)

Json = dict[str, Any]
CurrentPrincipal = Annotated[Principal, Depends(current_principal)]
Database = Annotated[Session, Depends(get_session, scope="function")]

_STATUS = {"validation": 422, "conflict": 409, "busy": 409, "unavailable": 503}


class AdoptIn(BaseModel):
    discovered_id: str
    name: str
    zone_id: int | None = None
    start_value: str | None = None


class PointIn(BaseModel):
    # Only what is sent changes: a dialog or a select must not write back an older value.
    name: str | None = None
    zone_id: int | None = None


class ReplaceIn(BaseModel):
    discovered_id: str
    end_value: str
    start_value: str | None = None
    # The day of the replacement at the plant; empty or today means now.
    day: str | None = None
    # The meter the dialog was opened on ("" for none).
    meter_number: str | None = None


class RemoveIn(BaseModel):
    keep_values: bool
    meter_number: str | None = None


class SettingsIn(BaseModel):
    flow_alert_enabled: bool
    flow_alert_hours: int
    cutoff_month: int
    cutoff_day: int
    reading_retention_days: int
    day_retention_days: int


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except Forbidden:
        raise forbidden() from None
    except meter_management.MeterNotFound as exc:
        raise RoomApiError(404, f"{exc}.", "not_found") from exc
    except meter_management.MeterError as exc:
        raise RoomApiError(_STATUS[exc.code], exc.message, exc.code) from exc


def _inbox(request: Request) -> metering.MeterInbox:
    inbox: metering.MeterInbox = request.app.state.meter_inbox
    return inbox


Inbox = Annotated[metering.MeterInbox, Depends(_inbox)]


def _zone_of_plant(session: Session) -> ZoneInfo:
    setting = read_setting(session)
    assert setting is not None, "setting row missing -- setup incomplete"
    return ZoneInfo(setting.timezone)


def _today(session: Session) -> date:
    return as_utc(utcnow()).astimezone(_zone_of_plant(session)).date()


def _receiver(inbox: metering.MeterInbox) -> Json:
    # The radio board on MQTT is the only source so far.
    known = inbox.receiver("mqtt")
    if known is None:
        return {"state": "never", "since": None}
    return {"state": "connected" if known[0] else "offline", "since": utc_iso(known[1])}


def _point_json(view: meter_management.PointView) -> Json:
    return {
        "id": view.id,
        "name": view.name,
        "kind": view.kind,
        "zone_id": view.zone_id,
        "zone_name": view.zone_name,
        "removed": view.removed,
        "meter_number": view.meter_number,
        "reception": view.reception,
        "last_received_at": utc_iso(view.last_received_at),
        "counter_went_down": view.counter_went_down,
        "values_visible": view.consumption_visible,
        "reading": None if view.reading is None else format(view.reading, "f"),
        "flow_alert": view.flow_alert,
    }


def _readers(session: Session) -> list[str]:
    """The groups that may see consumption anywhere."""
    return list(
        session.scalars(
            select(AccessGroup.name)
            .join(GroupPermission, GroupPermission.access_group_id == AccessGroup.id)
            .join(Permission, Permission.id == GroupPermission.permission_id)
            .where(Permission.code == meter_management.READ)
            .distinct()
            .order_by(AccessGroup.name)
        )
    )


def _page(session: Session, principal: Principal, inbox: metering.MeterInbox) -> Json:
    settings = meter_management.read_settings(session, principal)
    return {
        "today": _today(session).isoformat(),
        "timezone": str(_zone_of_plant(session)),
        "receiver": _receiver(inbox),
        "points": [
            _point_json(view)
            for view in meter_management.list_points(session, principal, inbox)
        ],
        "discovered": [
            {
                "id": entry.id,
                "meter_number": entry.meter_number,
                "kind": entry.kind,
                "reception": entry.reception,
                "received_at": utc_iso(entry.received_at),
            }
            for entry in meter_management.discovered(session, principal, inbox)
        ],
        "zones": [
            {"id": zone.id, "name": zone.display_name}
            for zone in session.scalars(select(Zone).order_by(Zone.display_name, Zone.id))
        ],
        "readers": _readers(session),
        "settings": asdict(settings),
    }


@router.get("/meters")
def show_meters(principal: CurrentPrincipal, session: Database, inbox: Inbox) -> Json:
    need(principal, "meter.manage")
    return _page(session, principal, inbox)


@router.post("/meters/adopt")
def adopt(body: AdoptIn, principal: CurrentPrincipal, session: Database, inbox: Inbox) -> Json:
    need(principal, "meter.manage")
    with _errors():
        meter_management.adopt(
            session, principal, inbox,
            discovered_id=body.discovered_id, name=body.name, zone_id=body.zone_id,
            start_value=_decimal(body.start_value, "start_value"), source="web",
        )
    return _page(session, principal, inbox)


@router.post("/meters/discovered/{discovered_id}/dismiss")
def dismiss(
    discovered_id: str, principal: CurrentPrincipal, session: Database, inbox: Inbox
) -> Json:
    need(principal, "meter.manage")
    with _errors():
        meter_management.dismiss(session, principal, discovered_id, inbox, source="web")
    return _page(session, principal, inbox)


@router.put("/meters/points/{point_id}")
def update_point(
    point_id: int, body: PointIn, principal: CurrentPrincipal, session: Database, inbox: Inbox
) -> Json:
    need(principal, "meter.manage")
    try:
        with _errors():
            meter_management.update_point(
                session, principal, point_id, name=body.name, zone_id=body.zone_id,
                keep_zone="zone_id" not in body.model_fields_set,
                inbox=inbox, source="web",
            )
    except RoomApiError as exc:
        # `meter.manage` is checked above, so the only refusal left is the move that would
        # hand somebody the history of a room whose consumption they may not see.
        if exc.code != "forbidden":
            raise
        raise RoomApiError(
            403,
            "In diesen Raum kann der Zähler nicht verschoben werden: Du würdest damit "
            "Verbrauch sehen, den du bisher nicht sehen darfst.",
            "forbidden",
        ) from exc
    return _page(session, principal, inbox)


def _moment(session: Session, day: str | None) -> datetime | None:
    if not day:
        return None
    try:
        chosen = date.fromisoformat(day)
        if not 2000 <= chosen.year <= 2200:
            raise ValueError
    except ValueError:
        raise invalid_input(field="day", detail="Bitte ein Datum angeben.") from None
    if chosen == _today(session):
        return None
    # The end of that day: the old meter's last value of the day lies before it.
    return datetime.combine(chosen, time(23, 59, 59), tzinfo=_zone_of_plant(session))


@router.post("/meters/points/{point_id}/replace")
def replace(
    point_id: int, body: ReplaceIn, principal: CurrentPrincipal, session: Database, inbox: Inbox
) -> Json:
    need(principal, "meter.manage")
    end_value = _decimal(body.end_value, "end_value")
    if end_value is None:
        raise invalid_input(field="end_value", detail="Bitte den letzten Stand angeben.")
    with _errors():
        meter_management.replace(
            session, principal, inbox, point_id,
            discovered_id=body.discovered_id, end_value=end_value,
            start_value=_decimal(body.start_value, "start_value"),
            at=_moment(session, body.day), source="web", expected=body.meter_number,
        )
    return _page(session, principal, inbox)


@router.post("/meters/points/{point_id}/remove")
def remove(
    point_id: int, body: RemoveIn, principal: CurrentPrincipal, session: Database, inbox: Inbox
) -> Json:
    need(principal, "meter.manage")
    with _errors():
        meter_management.remove(
            session, principal, point_id, keep_values=body.keep_values, source="web",
            expected=body.meter_number,
        )
    return _page(session, principal, inbox)


@router.put("/meters/settings")
def save_settings(
    body: SettingsIn, principal: CurrentPrincipal, session: Database, inbox: Inbox
) -> Json:
    need(principal, "meter.manage")
    with _errors():
        meter_management.save_settings(
            session, principal, meter_management.MeterSettings(**body.model_dump()),
            source="web",
        )
    return _page(session, principal, inbox)
