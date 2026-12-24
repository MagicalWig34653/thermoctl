"""Storage of water meter readings (`services/metering.py`) and its retention."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.helpers import create_settings, create_zone
from thermoctl.db.models.metering import Meter, MeterDay, MeterMonth, MeterPoint, MeterReadingRow
from thermoctl.db.models.operations import ClusterClaim
from thermoctl.services import cluster, metering, retention

D = Decimal
START = datetime(2026, 5, 30, 8)


@pytest.fixture
def point(session: Session) -> MeterPoint:
    create_settings(session)
    zone = create_zone(session, "bath")
    return metering.adopt_meter(
        session,
        name="Cold water bath",
        kind="cold_water",
        source="mqtt",
        external_id="00000001",
        start_value=D("100"),
        at=START,
        zone_id=zone.id,
    )


def reading(value: str, at: datetime | None, **changes: str) -> metering.MeterReading:
    fields = {"source": "mqtt", "external_id": "00000001", "kind": "cold_water", "unit": "m3"}
    return metering.MeterReading(**{**fields, **changes}, value=D(value), received_at=at)


def days(session: Session) -> list[tuple[date, Decimal, bool]]:
    rows = session.scalars(select(MeterDay).order_by(MeterDay.day))
    return [(r.day, r.consumption, r.estimated) for r in rows]


def months(session: Session) -> list[tuple[date, Decimal, Decimal | None, bool]]:
    rows = session.scalars(select(MeterMonth).order_by(MeterMonth.month))
    return [(r.month, r.consumption, r.end_reading, r.estimated) for r in rows]


def hours(session: Session) -> list[tuple[datetime, Decimal]]:
    rows = session.scalars(select(MeterReadingRow).order_by(MeterReadingRow.hour))
    return [(r.hour, r.value) for r in rows]


def test_readings_become_hours_days_and_months(session: Session, point: MeterPoint) -> None:
    for value, at in (
        ("100.100", START + timedelta(minutes=10)),
        ("100.250", START + timedelta(minutes=40)),
        ("100.300", START + timedelta(hours=1, minutes=5)),
    ):
        assert metering.record_reading(session, reading(value, at)) == "booked"
    # A gap over the month change: local midnight 30 May to local midnight 2 June.
    metering.record_reading(session, reading("100.400", datetime(2026, 5, 30, 22)))
    metering.record_reading(session, reading("103.400", datetime(2026, 6, 2, 22)))

    assert hours(session)[:2] == [
        (datetime(2026, 5, 30, 8), D("100.250")),
        (datetime(2026, 5, 30, 9), D("100.300")),
    ]
    assert days(session) == [
        (date(2026, 5, 30), D("0.400"), False),
        (date(2026, 5, 31), D("1.000"), True),
        (date(2026, 6, 1), D("1.000"), True),
        (date(2026, 6, 2), D("1.000"), True),
    ]
    assert months(session) == [
        (date(2026, 5, 1), D("1.400"), D("101.400"), True),
        (date(2026, 6, 1), D("2.000"), D("103.400"), True),
    ]


def test_the_cutoff_reading_stays_in_the_month(session: Session, point: MeterPoint) -> None:
    point.cutoff_month, point.cutoff_day = 5, 30
    metering.record_reading(session, reading("100.500", START + timedelta(hours=1)))
    metering.record_reading(session, reading("100.600", datetime(2026, 5, 30, 22)))
    metering.record_reading(session, reading("101.000", datetime(2026, 5, 31, 9)))
    row = session.scalars(select(MeterMonth)).one()
    assert (row.cutoff_date, row.cutoff_reading) == (date(2026, 5, 30), D("100.600"))
    assert row.end_reading == D("101.000")


def test_foreign_retained_and_mismatched_readings_store_nothing(
    session: Session, point: MeterPoint
) -> None:
    later = START + timedelta(hours=1)
    assert metering.record_reading(session, reading("5", later, external_id="99999999")) == (
        "unknown"
    )
    assert metering.record_reading(session, reading("101", later, unit="kWh")) == "unknown"
    assert metering.record_reading(session, reading("101", None)) == "stale"
    assert (hours(session), days(session), months(session)) == ([], [], [])


def test_only_the_leading_instance_writes(session: Session, point: MeterPoint) -> None:
    session.add(
        ClusterClaim(id=1, holder_id="someone-else", expires_at=datetime(2999, 1, 1))
    )
    session.flush()
    later = START + timedelta(hours=1)
    assert metering.record_reading(session, reading("101", later)) == "standby"
    assert (hours(session), days(session), months(session)) == ([], [], [])
    claim = session.get(ClusterClaim, 1)
    assert claim is not None
    claim.holder_id = cluster.instance_id()
    session.flush()
    assert metering.record_reading(session, reading("101", later)) == "booked"


def test_a_reset_is_remembered_and_not_booked(session: Session, point: MeterPoint) -> None:
    later = START + timedelta(hours=1)
    assert metering.record_reading(session, reading("3", later)) == "reset"
    meter = session.scalars(select(Meter)).one()
    assert (meter.reset_at, meter.last_value) == (later, D("100.000"))
    assert days(session) == []
    metering.record_reading(session, reading("100.5", later + timedelta(hours=1)))
    assert meter.reset_at is None


def test_replacement_adds_up_both_meters(session: Session, point: MeterPoint) -> None:
    metering.record_reading(session, reading("100.400", START + timedelta(hours=1)))
    swapped = START + timedelta(hours=2)
    new = metering.replace_meter(
        session,
        point,
        end_value=D("100.500"),
        source="mqtt",
        external_id="00000002",
        start_value=D("0.200"),
        at=swapped,
    )
    later = swapped + timedelta(hours=1)
    assert metering.record_reading(session, reading("100.9", later)) == "unknown"
    metering.record_reading(session, reading("0.450", later, external_id="00000002"))
    old = session.scalars(select(Meter).where(Meter.id != new.id)).one()
    assert (old.removed_at, old.end_value) == (swapped, D("100.500"))
    assert days(session) == [(date(2026, 5, 30), D("0.750"), False)]


def test_replacement_refuses_an_end_value_below_the_last_one(
    session: Session, point: MeterPoint
) -> None:
    with pytest.raises(ValueError):
        metering.replace_meter(
            session,
            point,
            end_value=D("99"),
            source="mqtt",
            external_id="00000002",
            start_value=D("0"),
            at=START + timedelta(hours=2),
        )


def test_a_number_already_in_use_cannot_be_adopted_twice(
    session: Session, point: MeterPoint
) -> None:
    with pytest.raises(ValueError):
        metering.adopt_meter(
            session,
            name="Again",
            kind="cold_water",
            source="mqtt",
            external_id="00000001",
            start_value=D("0"),
            at=START,
        )


def test_retention_keeps_30_days_of_hours_1095_of_days_and_all_months(
    session: Session, point: MeterPoint
) -> None:
    now = datetime(2029, 6, 30, 12)
    meter = session.scalars(select(Meter)).one()
    for age in (31, 29):
        at = now - timedelta(days=age)
        session.add(MeterReadingRow(meter_id=meter.id, hour=at, value=D(1), received_at=at))
    today = now.date()
    for age in (1096, 1095, 1):
        session.add(
            MeterDay(
                meter_point_id=point.id,
                day=today - timedelta(days=age),
                consumption=D(1),
                estimated=False,
            )
        )
    session.add(
        MeterMonth(
            meter_point_id=point.id, month=date(2020, 1, 1), consumption=D(1), estimated=False
        )
    )
    session.flush()

    assert retention.delete_old_meter_readings(session, now, batch_size=1) == 1
    assert retention.delete_old_meter_days(session, now, batch_size=1) == 1
    assert [at for at, _ in hours(session)] == [now - timedelta(days=29)]
    assert [day for day, _, _ in days(session)] == [
        today - timedelta(days=1095),
        today - timedelta(days=1),
    ]
    assert len(months(session)) == 1


def test_times_with_a_zone_are_stored_as_utc(session: Session, point: MeterPoint) -> None:
    berlin = ZoneInfo("Europe/Berlin")
    # 11:00 in Berlin summer time is 09:00 UTC.
    at = datetime(2026, 5, 30, 11, tzinfo=berlin)
    assert metering.record_reading(session, reading("100.2", at)) == "booked"
    assert hours(session) == [(datetime(2026, 5, 30, 9), D("100.200"))]
    metering.replace_meter(
        session,
        point,
        end_value=D("100.3"),
        source="mqtt",
        external_id="00000002",
        start_value=D("0"),
        at=datetime(2026, 5, 30, 12, tzinfo=berlin),
    )
    new = session.scalars(select(Meter).where(Meter.removed_at.is_(None))).one()
    assert (new.installed_at, new.last_at) == (datetime(2026, 5, 30, 10),) * 2


def test_an_unknown_kind_is_not_adopted(session: Session, point: MeterPoint) -> None:
    with pytest.raises(ValueError):
        metering.adopt_meter(
            session,
            name="Heat",
            kind="heat",
            source="mqtt",
            external_id="00000009",
            start_value=D("0"),
            at=START,
        )


def test_a_reading_no_newer_than_the_last_one_changes_nothing(
    session: Session, point: MeterPoint
) -> None:
    assert metering.record_reading(session, reading("101", START)) == "stale"
    assert (hours(session), days(session), months(session)) == ([], [], [])


def test_log_messages_are_english(
    session: Session, point: MeterPoint, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO", logger=metering.__name__)
    caplog.set_level("INFO", logger=retention.__name__)
    metering.record_reading(session, reading("3", START + timedelta(hours=1)))
    retention.delete_old_meter_readings(session, START)
    retention.delete_old_meter_days(session, START)
    assert [record.getMessage() for record in caplog.records] == [
        "Meter value below the last accepted one",
        "Deleted old meter readings",
        "Deleted old daily consumption",
    ]
