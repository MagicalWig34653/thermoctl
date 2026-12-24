"""The pure calculation core of the water meters (`domain/metering.py`). Invented values only."""

from datetime import date, datetime, timedelta
from decimal import Decimal

from thermoctl.domain import metering as m

TZ = "Europe/Berlin"
D = Decimal


def state(value: str, at: datetime) -> m.MeterState:
    return m.MeterState(D(value), at)


def amounts(shares: tuple[m.DayShare, ...]) -> list[tuple[date, Decimal, bool]]:
    return [(s.day, s.amount, s.estimated) for s in shares]


def test_consumption_on_one_day_is_booked_exactly() -> None:
    step = m.apply_reading(
        state("10", datetime(2026, 5, 4, 8)), D("10.125"), datetime(2026, 5, 4, 9), TZ
    )
    assert step.outcome == "booked"
    assert amounts(step.shares) == [(date(2026, 5, 4), D("0.125"), False)]
    assert step.readings == ((datetime(2026, 5, 4, 9), D("10.125")),)


def test_gap_is_spread_over_the_days_and_marked_estimated() -> None:
    # Local midnight to local midnight: three full days, 1 m3, nothing lost to rounding.
    step = m.apply_reading(
        state("10", datetime(2026, 5, 3, 22)), D("11"), datetime(2026, 5, 6, 22), TZ
    )
    assert amounts(step.shares) == [
        (date(2026, 5, 4), D("0.333"), True),
        (date(2026, 5, 5), D("0.334"), True),
        (date(2026, 5, 6), D("0.333"), True),
    ]
    assert [s.end_value for s in step.shares] == [D("10.333"), D("10.667"), D("11.000")]


def test_spring_day_has_23_hours_and_autumn_day_25() -> None:
    # 29 March 2026: 23 h between local midnights; 25 October 2026: 25 h.
    for start, end, day, hours in (
        (datetime(2026, 3, 27, 23), datetime(2026, 3, 29, 22), date(2026, 3, 29), 23),
        (datetime(2026, 10, 23, 22), datetime(2026, 10, 25, 23), date(2026, 10, 25), 25),
    ):
        total = D(24 + hours) / D(10)  # 0.1 m3 per hour
        step = m.apply_reading(state("0", start), total, end, TZ)
        assert amounts(step.shares)[1] == (day, D(hours) / D(10), True)
        assert sum(s.amount for s in step.shares) == total


def test_a_value_below_the_last_one_is_not_booked() -> None:
    before = state("10", datetime(2026, 5, 4, 8))
    step = m.apply_reading(before, D("9.5"), datetime(2026, 5, 4, 9), TZ)
    assert (step.outcome, step.shares, step.readings) == ("reset", (), ())
    assert step.state == before


def test_an_older_or_repeated_time_is_ignored() -> None:
    before = state("10", datetime(2026, 5, 4, 8))
    step = m.apply_reading(before, D("11"), datetime(2026, 5, 4, 8), TZ)
    assert (step.outcome, step.shares, step.state) == ("stale", (), before)


def test_a_jump_is_held_until_a_later_value_confirms_it() -> None:
    start = datetime(2026, 5, 4, 8)
    held = m.apply_reading(state("10", start), D("50"), start + timedelta(hours=1), TZ)
    assert (held.outcome, held.shares, held.readings) == ("held", (), ())
    assert held.state.value == D("10")
    confirmed = m.apply_reading(held.state, D("50.1"), start + timedelta(hours=2), TZ)
    assert confirmed.outcome == "booked"
    assert sum(s.amount for s in confirmed.shares) == D("40.1")
    assert confirmed.state == m.MeterState(D("50.100"), start + timedelta(hours=2))
    assert [value for _, value in confirmed.readings] == [D("50"), D("50.100")]


def test_a_jump_that_is_not_confirmed_is_dropped() -> None:
    start = datetime(2026, 5, 4, 8)
    held = m.apply_reading(state("10", start), D("50"), start + timedelta(hours=1), TZ)
    back = m.apply_reading(held.state, D("10.2"), start + timedelta(hours=2), TZ)
    assert back.outcome == "booked"
    assert sum(s.amount for s in back.shares) == D("0.2")
    assert back.state.held_value is None


def test_cutoff_date_is_clamped_to_the_month() -> None:
    assert m.cutoff_date(2026, 12, 31) == date(2026, 12, 31)
    assert m.cutoff_date(2026, 2, 29) == date(2026, 2, 28)
    assert m.cutoff_date(2028, 2, 29) == date(2028, 2, 29)


def hourly(values: list[str], until: datetime) -> list[tuple[datetime, Decimal]]:
    """One reading per hour, the last one in the hour before `until`."""
    first = until - timedelta(hours=len(values))
    return [(first + timedelta(hours=i, minutes=30), D(v)) for i, v in enumerate(values)]


def test_continuous_flow_needs_a_rise_in_every_one_of_the_last_hours() -> None:
    now = datetime(2026, 5, 4, 12, 10)
    top = datetime(2026, 5, 4, 12)
    rising = [f"10.{i}" for i in range(7)]
    assert m.continuous_flow(hourly(rising, top), now, 6)
    paused = rising[:4] + [rising[3]] + rising[5:]
    assert not m.continuous_flow(hourly(paused, top), now, 6)
    assert not m.continuous_flow(hourly(rising[1:], top), now, 6)  # only five rises
    missing = hourly(rising, top)
    del missing[3]
    assert not m.continuous_flow(missing, now, 6)  # an hour without reception


def test_a_repeated_jump_is_not_confirmed_within_five_minutes() -> None:
    start = datetime(2026, 5, 4, 8)
    held = m.apply_reading(state("10", start), D("50"), start + timedelta(hours=1), TZ)
    again = m.apply_reading(held.state, D("50"), start + timedelta(hours=1, seconds=1), TZ)
    assert (again.outcome, again.state) == ("held", held.state)
    later = m.apply_reading(again.state, D("50"), start + timedelta(hours=1, minutes=5), TZ)
    assert later.outcome == "booked"
