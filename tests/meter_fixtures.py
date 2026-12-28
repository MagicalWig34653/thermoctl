"""Shared setup of the meter adapter tests (REST and MCP). All numbers and values are invented."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy.orm import Session

from tests.helpers import create_settings, create_zone, source, user_with_permissions
from thermoctl.db.base import utcnow
from thermoctl.db.models.metering import MeterDay, MeterMonth, MeterPoint, MeterReadingRow
from thermoctl.db.models.zone import Zone
from thermoctl.domain.credentials.tokens import issue_token
from thermoctl.services import metering

D = Decimal
BATH_NUMBER, FLAT_NUMBER, FOUND_NUMBER = "0A1B2C3D", "0A1B2C3E", "FFFF0001"


@dataclass
class House:
    bath: Zone
    kitchen: Zone
    bath_point: MeterPoint
    flat_point: MeterPoint


def house(session: Session) -> House:
    """One meter point in the bathroom, one without a room, with a few booked days."""
    create_settings(session)
    for code in ("api", "mcp", "web", "system"):
        source(session, code)
    bath, kitchen = create_zone(session, "bath"), create_zone(session, "kitchen")
    start = datetime(2026, 5, 30, 8)
    points = []
    for name, number, zone_id in (
        ("Cold water bath", BATH_NUMBER, bath.id),
        ("Cold water flat", FLAT_NUMBER, None),
    ):
        points.append(
            metering.adopt_meter(
                session, name=name, kind="cold_water", source="mqtt", external_id=number,
                start_value=D("100"), at=start, zone_id=zone_id,
            )
        )
    bath_point, flat_point = points
    session.add_all([
        MeterDay(meter_point_id=bath_point.id, day=date(2026, 5, 30), consumption=D("0.100"),
                 estimated=False),
        MeterDay(meter_point_id=bath_point.id, day=date(2026, 6, 2), consumption=D("0.200"),
                 estimated=True),
        MeterMonth(meter_point_id=bath_point.id, month=date(2026, 5, 1), consumption=D("0.100"),
                   end_reading=D("100.100"), estimated=False),
        MeterMonth(meter_point_id=bath_point.id, month=date(2026, 6, 1), consumption=D("0.200"),
                   end_reading=D("100.300"), estimated=True),
    ])
    session.flush()
    return House(bath, kitchen, bath_point, flat_point)


def token(session: Session, name: str, *permissions: tuple[str, int | None]) -> str:
    owner = user_with_permissions(session, name, list(permissions))
    _token, plaintext = issue_token(session, owner, name, list(permissions), None)
    return plaintext


def flowing(session: Session, point: MeterPoint, hours: int = 8) -> None:
    """A counter that rose in each of the last `hours` full hours, up to now."""
    meter = point_meter(session, point)
    now = utcnow().replace(minute=0, second=0, microsecond=0)
    for back in range(hours + 1, 0, -1):
        at = now - timedelta(hours=back)
        value = D("100") + D("0.010") * (hours + 2 - back)
        session.add(MeterReadingRow(meter_id=meter.id, hour=at, value=value, received_at=at))
        meter.last_value, meter.last_at = value, at
    meter.installed_at = now - timedelta(days=3)
    session.flush()


def point_meter(session: Session, point: MeterPoint):  # type: ignore[no-untyped-def]
    from sqlalchemy import select

    from thermoctl.db.models.metering import Meter

    return session.scalars(
        select(Meter).where(Meter.meter_point_id == point.id, Meter.removed_at.is_(None))
    ).one()


def found(
    inbox: metering.MeterInbox, number: str = FOUND_NUMBER, value: str = "42.000",
    kind: str = "cold_water",
) -> str:
    """The receiver reports a meter nobody has adopted; returns its discovery id."""
    inbox.note(metering.MeterReading(
        source="mqtt", external_id=number, kind=kind, unit="m3", value=D(value),
        received_at=utcnow(), signal=-70,
    ))
    return next(e.id for e in inbox.entries() if e.reading.external_id == number)
