"""Water meters for people: who may see what, and the administration (card 0E1BC613).

One operation each for REST and MCP (and later the web interface). Two rights:

* `meter.read` shows consumption. It is per room; a meter point without a room needs it
  plant-wide.
* `meter.manage` administers meters. It shows number, room and reception, **no
  consumption**: every value field stays empty without `meter.read` for that point.

A point the principal may see neither way does not exist for them. Writing operations end
the reading transaction, take the settings row as their lock and commit nothing
themselves; on any error they roll back. Audit entries carry no counter values and no
meter numbers.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from thermoctl import audit
from thermoctl.db.base import utcnow
from thermoctl.db.models.metering import Meter, MeterDay, MeterMonth, MeterPoint, MeterReadingRow
from thermoctl.db.models.operations import Setting
from thermoctl.db.models.zone import Zone
from thermoctl.domain import metering as core
from thermoctl.domain.administration import is_collision
from thermoctl.domain.authz import Forbidden, has_permission, permission_scope, require
from thermoctl.domain.metering import KIND_UNITS, MeterReading
from thermoctl.domain.principal import Principal
from thermoctl.domain.setting_row import claim_setting, read_setting
from thermoctl.domain.time import as_utc, naive_utc
from thermoctl.services import metering

READ, MANAGE = "meter.read", "meter.manage"
PERIODS = ("day", "month", "year")
ANSWERS = ("all_ok", "remind_tomorrow")
# Ranges of the settings.
FLOW_HOURS_RANGE = (1, 48)
READING_DAYS_RANGE = (3, 365)
DAY_DAYS_RANGE = (31, 3650)
# A meter is silent after a day, the receiver after an hour offline.
METER_SILENT = timedelta(hours=24)
RECEIVER_GONE = timedelta(hours=1)
# Weaker than this (dBm) counts as weak reception.
WEAK_SIGNAL_DBM = -90
_VALUE_LIMIT = Decimal(10) ** 11
_ID_LIMIT = 2**31
_HOUR = timedelta(hours=1)


class MeterError(Exception):
    """A refused operation; `code` is for adapters (validation, conflict, busy,
    unavailable), `message` for people."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class MeterNotFound(LookupError):
    pass


@dataclass(frozen=True)
class PointView:
    id: int
    name: str
    kind: str
    unit: str
    zone_id: int | None
    zone_name: str | None
    removed: bool
    meter_number: str | None
    installed_at: datetime | None
    reception: str  # "good", "weak" or "none"
    last_received_at: datetime | None
    # The meter reports less than the last accepted value: was it replaced?
    counter_went_down: bool
    # Everything below stays empty without `meter.read` for this point.
    consumption_visible: bool
    reading: Decimal | None
    continuous_flow: bool | None
    flow_alert: bool | None


@dataclass(frozen=True)
class Bucket:
    start: str  # a date, a month's first day, or a UTC hour
    consumption: Decimal | None
    estimated: bool


@dataclass(frozen=True)
class Consumption:
    point_id: int
    period: str
    start: date
    end: date
    unit: str
    total: Decimal | None  # None: no values, which is not zero
    estimated: bool
    buckets: tuple[Bucket, ...]
    last_received_at: datetime | None


@dataclass(frozen=True)
class DiscoveredView:
    id: str
    meter_number: str
    kind: str
    received_at: datetime | None  # None: a repeated value of unknown age
    reception: str


@dataclass(frozen=True)
class MeterSettings:
    flow_alert_enabled: bool
    flow_alert_hours: int
    cutoff_month: int
    cutoff_day: int
    reading_retention_days: int
    day_retention_days: int


# --- reading -------------------------------------------------------------------------


def _setting(session: Session) -> Setting:
    setting = read_setting(session)
    assert setting is not None, "setting row missing -- setup incomplete"
    return setting


def _require_any(principal: Principal) -> None:
    if permission_scope(principal, READ) is None and not has_permission(principal, MANAGE):
        raise Forbidden(f"Recht {READ} fehlt")


def _visible(principal: Principal, point: MeterPoint) -> bool:
    return has_permission(principal, MANAGE) or has_permission(principal, READ, point.zone_id)


def point_row(session: Session, point_id: int) -> MeterPoint:
    """The stored point, without any rights check."""
    point = session.get(MeterPoint, point_id) if 0 < point_id < _ID_LIMIT else None
    if point is None:
        raise MeterNotFound("Messstelle nicht gefunden")
    return point


def _point(session: Session, principal: Principal, point_id: int) -> MeterPoint:
    _require_any(principal)
    point = point_row(session, point_id)
    if not _visible(principal, point):
        raise MeterNotFound("Messstelle nicht gefunden")
    return point


def _active(session: Session, point: MeterPoint) -> Meter | None:
    return session.scalars(
        select(Meter).where(Meter.meter_point_id == point.id, Meter.removed_at.is_(None))
    ).one_or_none()


def _receiver_gone(inbox: metering.MeterInbox | None, source: str, now: datetime) -> bool:
    known = inbox.receiver(source) if inbox is not None else None
    return known is not None and not known[0] and as_utc(now) - as_utc(known[1]) >= RECEIVER_GONE


def _strength(signal: int | None) -> str:
    return "weak" if signal is not None and signal < WEAK_SIGNAL_DBM else "good"


def _last_received(meter: Meter | None) -> datetime | None:
    # Adopting sets `last_at`; only a later value was received.
    if meter is None or meter.last_at <= meter.installed_at:
        return None
    return as_utc(meter.last_at)


def _arrived(meter: Meter | None, inbox: metering.MeterInbox | None) -> datetime | None:
    """The latest reception: booked, or seen since the start without being booked."""
    seen = inbox.seen(meter.source, meter.external_id) if meter and inbox else None
    moments = [m for m in (_last_received(meter), as_utc(seen) if seen else None) if m]
    return max(moments, default=None)


def _reception(
    meter: Meter | None, inbox: metering.MeterInbox | None, now: datetime
) -> str:
    last = _arrived(meter, inbox)
    if meter is None or last is None or as_utc(now) - last > METER_SILENT:
        return "none"
    if _receiver_gone(inbox, meter.source, now):
        return "none"
    return _strength(inbox.signal(meter.source, meter.external_id) if inbox else None)


def _flow(
    session: Session, point: MeterPoint, meter: Meter, now: datetime
) -> tuple[bool | None, bool]:
    """(continuous flow, alert). (None, False) while the detection is switched off."""
    setting = _setting(session)
    if not setting.meter_flow_alert_enabled:
        return None, False
    since = now - (setting.meter_flow_alert_hours + 2) * _HOUR
    if point.flow_confirmed_at is not None:
        since = min(since, point.flow_confirmed_at - 2 * _HOUR)
    readings = [
        (row.hour, row.value)
        for row in session.scalars(
            select(MeterReadingRow).where(
                MeterReadingRow.meter_id == meter.id, MeterReadingRow.hour >= since
            )
        )
    ]
    continuous = core.continuous_flow(readings, now, setting.meter_flow_alert_hours)
    snoozed = point.flow_snoozed_until is not None and point.flow_snoozed_until > now
    confirmed = point.flow_confirmed_at is not None and core.flow_confirmed(
        readings, point.flow_confirmed_at, now
    )
    return continuous, continuous and not snoozed and not confirmed


def _view(
    session: Session,
    principal: Principal,
    point: MeterPoint,
    inbox: metering.MeterInbox | None,
    now: datetime,
) -> PointView:
    meter = _active(session, point)
    zone = session.get(Zone, point.zone_id) if point.zone_id is not None else None
    visible = has_permission(principal, READ, point.zone_id)
    reading = continuous = alert = None
    if visible:
        latest = meter or session.scalars(
            select(Meter).where(Meter.meter_point_id == point.id).order_by(Meter.id.desc())
        ).first()
        reading = latest.last_value if latest is not None else None
        if meter is not None:
            continuous, alert = _flow(session, point, meter, now)
    return PointView(
        id=point.id,
        name=point.name,
        kind=point.kind,
        unit=KIND_UNITS[point.kind],
        zone_id=point.zone_id,
        zone_name=zone.display_name if zone is not None else None,
        removed=meter is None,
        meter_number=meter.external_id if meter is not None else None,
        installed_at=as_utc(meter.installed_at) if meter is not None else None,
        reception=_reception(meter, inbox, now),
        last_received_at=_arrived(meter, inbox),
        counter_went_down=meter is not None and meter.reset_at is not None,
        consumption_visible=visible,
        reading=reading,
        continuous_flow=continuous,
        flow_alert=alert,
    )


def list_points(
    session: Session, principal: Principal, inbox: metering.MeterInbox | None
) -> list[PointView]:
    _require_any(principal)
    now = utcnow()
    return [
        _view(session, principal, point, inbox, now)
        for point in session.scalars(select(MeterPoint).order_by(MeterPoint.name, MeterPoint.id))
        if _visible(principal, point)
    ]


def get_point(
    session: Session, principal: Principal, point_id: int, inbox: metering.MeterInbox | None
) -> PointView:
    point = _point(session, principal, point_id)
    return _view(session, principal, point, inbox, utcnow())


def _bounds(period: str, day: date) -> tuple[date, date]:
    if period == "day":
        return day, day
    if period == "month":
        start = day.replace(day=1)
        return start, (start + timedelta(days=31)).replace(day=1) - timedelta(days=1)
    return date(day.year, 1, 1), date(day.year, 12, 31)


def _hour_buckets(
    session: Session, point: MeterPoint, day: date, zone: ZoneInfo
) -> tuple[Bucket, ...]:
    """Consumption per UTC hour of a local day, from the stored hourly counter values. An
    hour without a value before it stays empty; gaps are only spread over days."""
    first, last = (
        naive_utc(datetime.combine(d, datetime.min.time(), tzinfo=zone))
        for d in (day, day + timedelta(days=1))
    )
    first = first.replace(minute=0)
    meters = list(session.scalars(select(Meter).where(Meter.meter_point_id == point.id)))
    values = {
        (row.meter_id, row.hour): row.value
        for row in session.scalars(
            select(MeterReadingRow).where(
                MeterReadingRow.meter_id.in_([m.id for m in meters]),
                MeterReadingRow.hour >= first - _HOUR,
                MeterReadingRow.hour < last,
            )
        )
    }
    buckets = []
    hour = first
    while hour < last:
        total: Decimal | None = None
        for meter in meters:
            value = values.get((meter.id, hour))
            if value is None:
                continue
            before = values.get((meter.id, hour - _HOUR))
            installed = meter.installed_at.replace(minute=0, second=0, microsecond=0)
            if before is None and hour - _HOUR <= installed <= hour:
                before = meter.start_value
            if before is not None:
                total = (total or Decimal(0)) + value - before
        buckets.append(Bucket(f"{hour.isoformat()}Z", total, False))
        hour += _HOUR
    return tuple(buckets)


def consumption(
    session: Session,
    principal: Principal,
    point_id: int,
    period: str = "day",
    day: str | None = None,
) -> Consumption:
    """Consumption of the day, month or year around `day` (default: today at the plant)."""
    point = _point(session, principal, point_id)
    require(principal, READ, point.zone_id)
    if period not in PERIODS:
        raise MeterError("validation", "Zeitraum ist day, month oder year.")
    zone = ZoneInfo(_setting(session).timezone)
    try:
        chosen = date.fromisoformat(day) if day else as_utc(utcnow()).astimezone(zone).date()
        if not 2000 <= chosen.year <= 2200:
            raise ValueError
    except ValueError:
        raise MeterError("validation", "Datum im Format JJJJ-MM-TT angeben.") from None
    start, end = _bounds(period, chosen)
    days = {
        row.day: row
        for row in session.scalars(
            select(MeterDay).where(
                MeterDay.meter_point_id == point.id, MeterDay.day >= start, MeterDay.day <= end
            )
        )
    }
    months = {
        row.month: row
        for row in session.scalars(
            select(MeterMonth).where(
                MeterMonth.meter_point_id == point.id,
                MeterMonth.month >= start.replace(day=1),
                MeterMonth.month <= end,
            )
        )
    }
    total: Decimal | None
    if period == "day":
        row = days.get(chosen)
        total, estimated = (None, False) if row is None else (row.consumption, row.estimated)
        buckets = _hour_buckets(session, point, chosen, zone)
    else:
        # The months are kept for good, the days are not: totals come from the months.
        total = sum((m.consumption for m in months.values()), Decimal(0)) if months else None
        estimated = any(m.estimated for m in months.values())
        found = days if period == "month" else months
        starts = (
            [start + timedelta(days=i) for i in range((end - start).days + 1)]
            if period == "month"
            else [date(start.year, month, 1) for month in range(1, 13)]
        )
        buckets = tuple(
            Bucket(
                d.isoformat(),
                found[d].consumption if d in found else None,
                found[d].estimated if d in found else False,
            )
            for d in starts
        )
    return Consumption(
        point_id=point.id,
        period=period,
        start=start,
        end=end,
        unit=KIND_UNITS[point.kind],
        total=total,
        estimated=estimated,
        buckets=buckets,
        last_received_at=_last_received(_active(session, point)),
    )


# --- writing -------------------------------------------------------------------------


@contextmanager
def _writing(session: Session) -> Iterator[None]:
    """One management change at a time. The reading transaction of the request ends first;
    the first statement of the new one is a write on the settings row, which serialises the
    changes on both databases (SQLite refuses "read, then write" after a foreign commit)."""
    try:
        session.commit()
        claim_setting(session)
        yield
        session.flush()
    except OperationalError as exc:
        session.rollback()
        if not is_collision(exc):
            raise
        raise MeterError(
            "busy", "Die Datenbank ist gerade belegt; es wurde nichts geändert. Bitte erneut."
        ) from exc
    except Exception:
        session.rollback()
        raise


def _record(
    session: Session,
    principal: Principal,
    source: str,
    action: str,
    summary: str,
    point_id: int | None = None,
) -> None:
    audit.record(
        session,
        source=source,
        action=action,
        object_type="meter_point",
        object_id=None if point_id is None else str(point_id),
        summary=summary,
        user_id=principal.user_id,
        token_id=principal.token_id,
    )


def acknowledge_flow(
    session: Session,
    principal: Principal,
    point_id: int,
    answer: str,
    inbox: metering.MeterInbox | None,
    *,
    source: str,
) -> PointView:
    """"All fine" (until an hour without consumption) or "remind me tomorrow"."""
    require(principal, READ, _point(session, principal, point_id).zone_id)
    if answer not in ANSWERS:
        raise MeterError("validation", "Antwort ist all_ok oder remind_tomorrow.")
    with _writing(session):
        point = point_row(session, point_id)
        require(principal, READ, point.zone_id)
        now = utcnow()
        meter = _active(session, point)
        if meter is None or not _flow(session, point, meter, now)[0]:
            raise MeterError("validation", "Für diese Messstelle läuft gerade kein Dauerlauf.")
        if answer == "all_ok":
            point.flow_confirmed_at, point.flow_snoozed_until = now, None
        else:
            point.flow_snoozed_until = now + timedelta(hours=24)
        _record(session, principal, source, "meter.flow_ack",
                f"Dauerlauf bestätigt: {point.name}", point.id)
    return _view(session, principal, point_row(session, point_id), inbox, now)


def _need_inbox(inbox: metering.MeterInbox | None) -> metering.MeterInbox:
    if inbox is None:
        raise MeterError(
            "unavailable",
            "Gefundene Zähler kennt nur der laufende thermoctl-Dienst, nicht dieser Prozess.",
        )
    return inbox


def _adopted(session: Session) -> set[tuple[str, str]]:
    return {
        (source, number)
        for source, number in session.execute(
            select(Meter.source, Meter.external_id).where(Meter.removed_at.is_(None))
        )
    }


def discovered(
    session: Session, principal: Principal, inbox: metering.MeterInbox | None
) -> list[DiscoveredView]:
    """Meters the receiver reports that nobody has adopted; no values."""
    require(principal, MANAGE)
    now, taken = utcnow(), _adopted(session)
    return [
        DiscoveredView(
            id=entry.id,
            meter_number=entry.reading.external_id,
            kind=entry.reading.kind,
            received_at=(
                as_utc(entry.reading.received_at) if entry.reading.received_at else None
            ),
            reception=(
                "none"
                if _receiver_gone(inbox, entry.reading.source, now)
                else _strength(entry.reading.signal)
            ),
        )
        for entry in _need_inbox(inbox).entries()
        if (entry.reading.source, entry.reading.external_id) not in taken
    ]


def dismiss(
    session: Session,
    principal: Principal,
    discovered_id: str,
    inbox: metering.MeterInbox | None,
    *,
    source: str,
) -> None:
    require(principal, MANAGE)
    box = _need_inbox(inbox)
    with _writing(session):
        _record(session, principal, source, "meter.dismiss", "Gefundener Zähler nicht übernommen")
        session.flush()
        if not box.dismiss(discovered_id):
            raise MeterNotFound("Gefundener Zähler nicht gefunden")


def _found(
    inbox: metering.MeterInbox | None, discovered_id: str
) -> MeterReading:
    for entry in _need_inbox(inbox).entries():
        if entry.id == discovered_id:
            return entry.reading
    raise MeterNotFound("Gefundener Zähler nicht gefunden")


def _amount(value: Decimal) -> Decimal:
    # Checked after rounding, which is what gets stored.
    if value.is_finite() and 0 <= value < _VALUE_LIMIT:
        value = value.quantize(core.STEP)
        if value < _VALUE_LIMIT:
            return value
    raise MeterError("validation", "Ein Zählerstand ist eine Zahl ab 0.")


def _named(name: str) -> str:
    name = name.strip()
    if not 1 <= len(name) <= 128:
        raise MeterError("validation", "Der Name hat 1 bis 128 Zeichen.")
    return name


def _check_zone(session: Session, zone_id: int | None) -> None:
    if zone_id is not None and (
        not 0 < zone_id < _ID_LIMIT or session.get(Zone, zone_id) is None
    ):
        raise MeterError("validation", "Diesen Raum gibt es nicht.")


def adopt(
    session: Session,
    principal: Principal,
    inbox: metering.MeterInbox | None,
    *,
    discovered_id: str,
    name: str,
    zone_id: int | None,
    start_value: Decimal | None,
    source: str,
) -> PointView:
    """A new meter point for a discovered meter. Without `start_value` consumption counts
    from the value the receiver reported, which the caller does not get to see."""
    require(principal, MANAGE)
    with _writing(session):
        reading = _found(inbox, discovered_id)
        _check_zone(session, zone_id)
        now = utcnow()
        try:
            point = metering.adopt_meter(
                session,
                name=_named(name),
                kind=reading.kind,
                source=reading.source,
                external_id=reading.external_id,
                start_value=_amount(reading.value if start_value is None else start_value),
                at=now,
                zone_id=zone_id,
            )
        except ValueError as exc:
            raise MeterError("conflict", str(exc)) from exc
        setting = _setting(session)
        point.cutoff_month = setting.meter_cutoff_month
        point.cutoff_day = setting.meter_cutoff_day
        point_id = point.id
        _record(session, principal, source, "meter.adopt",
                f"Zähler übernommen: {point.name}", point_id)
    _need_inbox(inbox).forget(reading.source, reading.external_id)
    return _view(session, principal, point_row(session, point_id), inbox, now)


def _check_expected(meter: Meter | None, expected: str | None) -> None:
    """`expected` is the meter number the caller was looking at, "" for a point without a
    meter; `None` skips the check. Someone else may have replaced it in the meantime."""
    if expected is not None and expected != (meter.external_id if meter else ""):
        raise MeterError(
            "conflict", "Der Zähler wurde inzwischen geändert. Bitte prüfe ihn noch einmal."
        )


def update_point(
    session: Session,
    principal: Principal,
    point_id: int,
    *,
    name: str | None,
    zone_id: int | None,
    inbox: metering.MeterInbox | None,
    source: str,
    keep_zone: bool = False,
) -> PointView:
    """Renames a point and sets its room (`None`: no room). A `name` of `None` and
    `keep_zone` leave that part as it is."""
    require(principal, MANAGE)
    with _writing(session):
        point = point_row(session, point_id)
        if keep_zone:
            zone_id = point.zone_id
        _check_zone(session, zone_id)
        # Moving a point moves its history: nobody may hand it to themselves that way.
        if has_permission(principal, READ, zone_id) and not has_permission(
            principal, READ, point.zone_id
        ):
            raise Forbidden(
                f"Recht {READ} fehlt für den bisherigen Raum; in einen Raum, dessen "
                "Verbrauch du siehst, darf die Messstelle so nicht verschoben werden"
            )
        point.name = point.name if name is None else _named(name)
        point.zone_id = zone_id
        _record(session, principal, source, "meter.update",
                f"Messstelle geändert: {point.name}", point.id)
    return _view(session, principal, point_row(session, point_id), inbox, utcnow())


def replace(
    session: Session,
    principal: Principal,
    inbox: metering.MeterInbox | None,
    point_id: int,
    *,
    discovered_id: str,
    end_value: Decimal,
    start_value: Decimal | None,
    at: datetime | None,
    source: str,
    expected: str | None = None,
) -> PointView:
    require(principal, MANAGE)
    with _writing(session):
        point = point_row(session, point_id)
        reading = _found(inbox, discovered_id)
        if reading.kind != point.kind:
            raise MeterError("validation", "Der neue Zähler misst etwas anderes.")
        old = _active(session, point)
        _check_expected(old, expected)
        if old is None:
            raise MeterError("conflict", "Diese Messstelle wurde entfernt.")
        end = _amount(end_value)
        # Refusing an end value below the stored one tells where that one lies. Without
        # `meter.read` it is raised to the stored value instead: nothing more is booked.
        if not has_permission(principal, READ, point.zone_id):
            end = max(end, old.last_value)
        now = utcnow()
        try:
            moment = now if at is None else naive_utc(at)
        except ValueError as exc:  # no UTC equivalent at the edge of the calendar
            raise MeterError("validation", str(exc)) from None
        if moment > now + timedelta(minutes=5):
            raise MeterError("validation", "Das Datum liegt in der Zukunft.")
        try:
            metering.replace_meter(
                session,
                point,
                end_value=end,
                source=reading.source,
                external_id=reading.external_id,
                start_value=_amount(reading.value if start_value is None else start_value),
                at=moment,
            )
        except ValueError as exc:
            raise MeterError("validation", str(exc)) from exc
        point.flow_confirmed_at, point.flow_snoozed_until = None, None
        _record(session, principal, source, "meter.replace",
                f"Zähler getauscht: {point.name}", point.id)
    _need_inbox(inbox).forget(reading.source, reading.external_id)
    return _view(session, principal, point_row(session, point_id), inbox, utcnow())


def remove(
    session: Session,
    principal: Principal,
    point_id: int,
    *,
    keep_values: bool,
    source: str,
    expected: str | None = None,
) -> None:
    """Takes the meter away. With `keep_values` the point and its history stay."""
    require(principal, MANAGE)
    with _writing(session):
        point = point_row(session, point_id)
        _check_expected(_active(session, point), expected)
        name = point.name
        if keep_values:
            meter = _active(session, point)
            if meter is None:
                raise MeterError("conflict", "Diese Messstelle wurde schon entfernt.")
            meter.removed_at, meter.end_value = utcnow(), meter.last_value
            meter.held_value, meter.held_at, meter.reset_at = None, None, None
        else:
            session.delete(point)
        _record(
            session, principal, source, "meter.remove",
            f"Zähler entfernt, Werte {'behalten' if keep_values else 'gelöscht'}: {name}",
            point_id,
        )


def _settings_of(setting: Setting) -> MeterSettings:
    return MeterSettings(
        flow_alert_enabled=setting.meter_flow_alert_enabled,
        flow_alert_hours=setting.meter_flow_alert_hours,
        cutoff_month=setting.meter_cutoff_month,
        cutoff_day=setting.meter_cutoff_day,
        reading_retention_days=setting.meter_reading_retention_days,
        day_retention_days=setting.meter_day_retention_days,
    )


def read_settings(session: Session, principal: Principal) -> MeterSettings:
    require(principal, MANAGE)
    return _settings_of(_setting(session))


def _check_range(value: int, limits: tuple[int, int], label: str) -> None:
    if not limits[0] <= value <= limits[1]:
        raise MeterError("validation", f"{label}: {limits[0]} bis {limits[1]}.")


def save_settings(
    session: Session, principal: Principal, values: MeterSettings, *, source: str
) -> MeterSettings:
    """The settings of all meters; the cutoff date is written to every meter point."""
    require(principal, MANAGE)
    _check_range(values.flow_alert_hours, FLOW_HOURS_RANGE, "Stunden bis zum Dauerlauf")
    _check_range(values.reading_retention_days, READING_DAYS_RANGE, "Tage für Stundenwerte")
    _check_range(values.day_retention_days, DAY_DAYS_RANGE, "Tage für Tageswerte")
    try:
        date(2000, values.cutoff_month, values.cutoff_day)  # a leap year: 29.2. is fine
    except (ValueError, OverflowError):
        raise MeterError("validation", "Diesen Stichtag gibt es nicht.") from None
    with _writing(session):
        setting = _setting(session)
        setting.meter_flow_alert_enabled = values.flow_alert_enabled
        setting.meter_flow_alert_hours = values.flow_alert_hours
        setting.meter_cutoff_month = values.cutoff_month
        setting.meter_cutoff_day = values.cutoff_day
        setting.meter_reading_retention_days = values.reading_retention_days
        setting.meter_day_retention_days = values.day_retention_days
        session.execute(
            update(MeterPoint).values(
                cutoff_month=values.cutoff_month, cutoff_day=values.cutoff_day
            )
        )
        _record(session, principal, source, "meter.settings", "Zähler-Vorgaben geändert")
    return _settings_of(_setting(session))
