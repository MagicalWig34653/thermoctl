"""Stores water meter readings and books them into days and months.

Source-independent: whatever receives a meter value hands it over as a `MeterReading`.
The arithmetic is in `domain/metering.py`. Callers commit. Logs carry no counter values
and no full meter numbers. Meters nobody has adopted only live in a `MeterInbox`, in
memory.
"""

import logging
import secrets
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from thermoctl.db.models.metering import Meter, MeterDay, MeterMonth, MeterPoint, MeterReadingRow
from thermoctl.domain import metering as core
from thermoctl.domain.metering import KIND_UNITS, MeterReading
from thermoctl.domain.setting_row import read_setting
from thermoctl.services import cluster

log = logging.getLogger(__name__)

# The radio board holds at most 64 meters; more than that is not a real installation.
MAX_DISCOVERED = 128


@dataclass(frozen=True)
class Discovered:
    """A meter nobody has adopted. `id` is random: the meter number must not end up in
    addresses and logs, and an id from before a restart must not name another meter."""

    id: str
    reading: MeterReading


class MeterInbox:
    """What the sources report that is not stored: meters nobody has adopted, whether a
    receiver is there and how well each meter is received. Empty again after a restart."""

    def __init__(self) -> None:
        # The receiver writes from a worker thread while requests read.
        self._lock = threading.Lock()
        self._discovered: dict[tuple[str, str], Discovered] = {}
        self._dismissed: set[tuple[str, str]] = set()
        self._receivers: dict[str, tuple[bool, datetime]] = {}
        self._signals: dict[tuple[str, str], int] = {}
        self._seen: dict[tuple[str, str], datetime] = {}

    def note(self, reading: MeterReading) -> None:
        key = (reading.source, reading.external_id)
        with self._lock:
            known = self._discovered.get(key)
            if key in self._dismissed or (
                known is None and len(self._discovered) >= MAX_DISCOVERED
            ):
                return
            # A redelivered value says less than one that was received live.
            if (
                known is not None
                and reading.received_at is None
                and known.reading.received_at is not None
            ):
                return
            identifier = known.id if known is not None else secrets.token_hex(8)
            self._discovered[key] = Discovered(identifier, reading)

    def note_signal(self, reading: MeterReading) -> None:
        """When and how well an adopted meter was received."""
        key = (reading.source, reading.external_id)
        with self._lock:
            if reading.signal is not None:
                self._signals[key] = reading.signal
            if reading.received_at is not None:
                self._seen[key] = reading.received_at

    def seen(self, source: str, external_id: str) -> datetime | None:
        return self._seen.get((source, external_id))

    def clear(self) -> None:
        """A (re)start of the service: everything here is forgotten."""
        with self._lock:
            self._discovered.clear()
            self._dismissed.clear()
            self._receivers.clear()
            self._signals.clear()
            self._seen.clear()

    def signal(self, source: str, external_id: str) -> int | None:
        return self._signals.get((source, external_id))

    def forget(self, source: str, external_id: str) -> None:
        with self._lock:
            self._discovered.pop((source, external_id), None)

    def dismiss(self, identifier: str) -> bool:
        """"Not this one": hidden until restart. False if there is no such meter."""
        with self._lock:
            for key, entry in self._discovered.items():
                if entry.id == identifier:
                    if len(self._dismissed) < MAX_DISCOVERED:
                        self._dismissed.add(key)
                    del self._discovered[key]
                    return True
        return False

    def entries(self) -> tuple[Discovered, ...]:
        with self._lock:
            return tuple(self._discovered.values())

    def discovered(self) -> tuple[MeterReading, ...]:
        return tuple(entry.reading for entry in self.entries())

    def set_receiver(self, source: str, online: bool, at: datetime) -> None:
        known = self._receivers.get(source)
        if known is None or known[0] != online:
            self._receivers[source] = (online, at)

    def receiver(self, source: str) -> tuple[bool, datetime] | None:
        """Whether the receiver is there and since when; None if it never said."""
        return self._receivers.get(source)


def _naive_utc(moment: datetime) -> datetime:
    """Stored times are naive UTC; a time with a zone is converted."""
    return moment if moment.tzinfo is None else moment.astimezone(UTC).replace(tzinfo=None)


def _active_meter(session: Session, source: str, external_id: str) -> Meter | None:
    return session.scalars(
        select(Meter)
        .where(
            Meter.source == source,
            Meter.external_id == external_id,
            Meter.removed_at.is_(None),
        )
        .with_for_update()
    ).one_or_none()


def _new_meter(
    session: Session,
    point: MeterPoint,
    source: str,
    external_id: str,
    start_value: Decimal,
    at: datetime,
) -> Meter:
    if _active_meter(session, source, external_id) is not None:
        raise ValueError("Dieser Zähler ist schon einer Messstelle zugeordnet.")
    value = start_value.quantize(core.STEP)
    meter = Meter(
        meter_point_id=point.id,
        source=source,
        external_id=external_id,
        installed_at=at,
        start_value=value,
        last_value=value,
        last_at=at,
    )
    session.add(meter)
    session.flush()
    return meter


def adopt_meter(
    session: Session,
    *,
    name: str,
    kind: str,
    source: str,
    external_id: str,
    start_value: Decimal,
    at: datetime,
    zone_id: int | None = None,
) -> MeterPoint:
    """Creates a meter point with its first meter; consumption counts from `start_value`."""
    at = _naive_utc(at)
    if kind not in KIND_UNITS:
        raise ValueError("Unbekannte Zählerart.")
    point = MeterPoint(name=name, kind=kind, zone_id=zone_id)
    session.add(point)
    session.flush()
    _new_meter(session, point, source, external_id, start_value, at)
    return point


def _timezone(session: Session) -> str:
    setting = read_setting(session)
    assert setting is not None, "setting row missing -- setup incomplete"
    return setting.timezone


def _store_readings(
    session: Session, meter: Meter, readings: tuple[tuple[datetime, Decimal], ...]
) -> None:
    for at, value in readings:
        hour = at.replace(minute=0, second=0, microsecond=0)
        row = session.scalars(
            select(MeterReadingRow).where(
                MeterReadingRow.meter_id == meter.id, MeterReadingRow.hour == hour
            )
        ).one_or_none()
        if row is None:
            row = MeterReadingRow(meter_id=meter.id, hour=hour)
            session.add(row)
        row.value, row.received_at = value, at
        session.flush()


def _book_shares(session: Session, point: MeterPoint, shares: tuple[core.DayShare, ...]) -> None:
    for share in shares:
        day = session.scalars(
            select(MeterDay)
            .where(MeterDay.meter_point_id == point.id, MeterDay.day == share.day)
            .with_for_update()
        ).one_or_none()
        if day is None:
            day = MeterDay(
                meter_point_id=point.id, day=share.day, consumption=Decimal(0), estimated=False
            )
            session.add(day)
        day.consumption += share.amount
        day.estimated = day.estimated or share.estimated
        first = share.day.replace(day=1)
        month = session.scalars(
            select(MeterMonth)
            .where(MeterMonth.meter_point_id == point.id, MeterMonth.month == first)
            .with_for_update()
        ).one_or_none()
        if month is None:
            month = MeterMonth(
                meter_point_id=point.id, month=first, consumption=Decimal(0), estimated=False
            )
            session.add(month)
        month.consumption += share.amount
        month.estimated = month.estimated or share.estimated
        month.end_reading = share.end_value
        cutoff = core.cutoff_date(share.day.year, point.cutoff_month, point.cutoff_day)
        if share.day == cutoff:
            month.cutoff_date, month.cutoff_reading = cutoff, share.end_value
        session.flush()


def record_reading(session: Session, reading: MeterReading) -> str:
    """Takes in one reading. Only the leading instance writes.

    Returns "booked", "held", "reset", "stale", "standby" or "unknown". A meter nobody has
    adopted is never stored.
    """
    if not cluster.is_leader(session, holder=cluster.instance_id()):
        return "standby"
    meter = _active_meter(session, reading.source, reading.external_id)
    if meter is None:
        return "unknown"
    point = session.get_one(MeterPoint, meter.meter_point_id)
    if point.kind != reading.kind or KIND_UNITS.get(reading.kind) != reading.unit:
        return "unknown"
    if reading.received_at is None:
        return "stale"
    received_at = _naive_utc(reading.received_at)
    state = core.MeterState(meter.last_value, meter.last_at, meter.held_value, meter.held_at)
    step = core.apply_reading(state, reading.value, received_at, _timezone(session))
    if step.outcome == "stale":
        return step.outcome
    meter.last_value, meter.last_at = step.state.value, step.state.at
    meter.held_value, meter.held_at = step.state.held_value, step.state.held_at
    if step.outcome == "reset":
        meter.reset_at = meter.reset_at or received_at
        log.warning("Meter value below the last accepted one", extra={"meter_point": point.id})
    elif step.outcome == "booked":
        meter.reset_at = None
        _store_readings(session, meter, step.readings)
        _book_shares(session, point, step.shares)
    session.flush()
    return step.outcome


def replace_meter(
    session: Session,
    point: MeterPoint,
    *,
    end_value: Decimal,
    source: str,
    external_id: str,
    start_value: Decimal,
    at: datetime,
) -> Meter:
    """Swaps the meter of a point: books the old one up to `end_value`, starts the new one."""
    at = _naive_utc(at)
    old = session.scalars(
        select(Meter)
        .where(Meter.meter_point_id == point.id, Meter.removed_at.is_(None))
        .with_for_update()
    ).one()
    end = end_value.quantize(core.STEP)
    if end < old.last_value or at <= old.last_at:
        raise ValueError("Endstand und Datum dürfen nicht vor dem letzten Stand liegen.")
    # Entered by a person, so it needs no confirmation as a jump.
    _book_shares(
        session,
        point,
        core.spread(old.last_value, old.last_at, end, at, _timezone(session)),
    )
    _store_readings(session, old, ((at, end),))
    old.last_value, old.last_at, old.end_value, old.removed_at = end, at, end, at
    old.held_value, old.held_at, old.reset_at = None, None, None
    session.flush()
    return _new_meter(session, point, source, external_id, start_value, at)


def take_in(session: Session, inbox: MeterInbox, reading: MeterReading) -> str:
    """What a source calls for every reading: an adopted meter is recorded
    (`record_reading`), any other one is only remembered. Returns that outcome."""
    adopted = session.scalar(
        select(Meter.id).where(
            Meter.source == reading.source,
            Meter.external_id == reading.external_id,
            Meter.removed_at.is_(None),
        )
    )
    if adopted is None:
        inbox.note(reading)
        return "unknown"
    inbox.forget(reading.source, reading.external_id)
    inbox.note_signal(reading)
    return record_reading(session, reading)
