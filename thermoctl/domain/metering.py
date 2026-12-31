"""Calculation core for water meters: from counter values to consumption per local day.

Pure functions, no database, no network, no clock. Times are UTC (naive values count as
UTC), days are local days of the plant's time zone. The cases in `contracts/metering/`
record this behaviour for the later port.
"""

from calendar import monthrange
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from thermoctl.domain.time import as_utc

STEP = Decimal("0.001")
# Fixed codes of the meter kinds and their storage unit. Water only so far.
KIND_UNITS = {"cold_water": "m3", "hot_water": "m3"}
# A rise above allowance + rate * hours since the last value is held back until a later
# value confirms it (in m3; water only).
JUMP_ALLOWANCE = Decimal("1")
JUMP_RATE_PER_HOUR = Decimal("1")
# A held jump is confirmed no sooner than this, so a redelivery cannot confirm itself.
CONFIRM_AFTER = timedelta(minutes=5)
# A silence longer than this that crosses local midnight makes the split an estimate.
GAP = timedelta(hours=2)
# Consecutive hours with a rising counter that count as continuous flow.
FLOW_HOURS = 6


@dataclass(frozen=True)
class MeterReading:
    """What every source hands to thermoctl, whatever the way it was received."""

    source: str
    external_id: str
    kind: str
    unit: str
    value: Decimal
    # None for a value of unknown age (a retained message): it is never booked.
    received_at: datetime | None
    month_end_value: Decimal | None = None
    month_end_date: date | None = None
    # Water only, in litres per hour.
    flow: Decimal | None = None
    # "no_flow", "battery_low", "meter_fault" or None.
    fault: str | None = None
    # Reception strength at the receiver in dBm.
    signal: int | None = None


@dataclass(frozen=True)
class MeterState:
    """The last accepted counter value of one meter, plus a jump waiting for confirmation."""

    value: Decimal
    at: datetime
    held_value: Decimal | None = None
    held_at: datetime | None = None


@dataclass(frozen=True)
class DayShare:
    day: date
    amount: Decimal
    end_value: Decimal
    estimated: bool


@dataclass(frozen=True)
class Step:
    """`outcome` is "booked", "held" (jump), "reset" (value went down) or "stale"."""

    outcome: str
    state: MeterState
    shares: tuple[DayShare, ...] = ()
    readings: tuple[tuple[datetime, Decimal], ...] = ()


def _local_day(moment: datetime, zone: ZoneInfo) -> date:
    return as_utc(moment).astimezone(zone).date()


def _midnight(day: date, zone: ZoneInfo) -> datetime:
    return datetime.combine(day, time(), tzinfo=zone).astimezone(UTC)


def spread(
    start: Decimal, start_at: datetime, end: Decimal, end_at: datetime, tz: str
) -> tuple[DayShare, ...]:
    """Splits a counter difference over the local days in proportion to their duration."""
    zone = ZoneInfo(tz)
    first_moment, last_moment = as_utc(start_at), as_utc(end_at)
    # A value read exactly at local midnight still belongs to the day that just ended.
    day = _local_day(first_moment, zone)
    last_day = _local_day(last_moment - timedelta(microseconds=1), zone)
    total = end - start
    duration = Decimal((last_moment - first_moment) // timedelta(microseconds=1))
    estimated = day < last_day and last_moment - first_moment > GAP
    shares: list[DayShare] = []
    booked = Decimal(0)
    while day <= last_day:
        until = min(_midnight(day + timedelta(days=1), zone), last_moment)
        elapsed = Decimal((until - first_moment) // timedelta(microseconds=1))
        # Rounding the running total keeps the sum of the days equal to the difference.
        running = (total * elapsed / duration).quantize(STEP)
        shares.append(DayShare(day, running - booked, (start + running).quantize(STEP), estimated))
        booked = running
        day += timedelta(days=1)
    return tuple(shares)


def _plausible(delta: Decimal, since: datetime, until: datetime) -> bool:
    hours = Decimal(int((until - since).total_seconds())) / 3600
    return delta <= JUMP_ALLOWANCE + JUMP_RATE_PER_HOUR * hours


def _book(state: MeterState, value: Decimal, at: datetime, tz: str) -> Step:
    return Step(
        "booked",
        MeterState(value, at),
        spread(state.value, state.at, value, at, tz),
        ((at, value),),
    )


def apply_reading(state: MeterState, value: Decimal, at: datetime, tz: str) -> Step:
    """What a counter value received at `at` means after `state`."""
    value = value.quantize(STEP)
    if at <= state.at:
        return Step("stale", state)
    if value < state.value:
        return Step("reset", MeterState(state.value, state.at))
    if _plausible(value - state.value, state.at, at):
        return _book(state, value, at, tz)
    held, held_at = state.held_value, state.held_at
    if (
        held is not None
        and held_at is not None
        and value >= held
        and _plausible(value - held, held_at, at)
    ):
        if at - held_at < CONFIRM_AFTER:
            return Step("held", state)
        first = _book(state, held, held_at, tz)
        second = _book(first.state, value, at, tz)
        return Step(
            "booked",
            second.state,
            first.shares + second.shares,
            first.readings + second.readings,
        )
    return Step("held", MeterState(state.value, state.at, value, at))


def cutoff_date(year: int, month: int, day: int) -> date:
    """The yearly cutoff date; 29 February falls back to the 28th outside leap years."""
    return date(year, month, min(day, monthrange(year, month)[1]))


def flow_confirmed(
    readings: Sequence[tuple[datetime, Decimal]], confirmed_at: datetime, now: datetime
) -> bool:
    """Whether an "all fine" given at `confirmed_at` still holds: the counter rose in every
    full hour from that one on."""
    first = as_utc(confirmed_at).replace(minute=0, second=0, microsecond=0)
    current = as_utc(now).replace(minute=0, second=0, microsecond=0)
    hours = (current - first) // timedelta(hours=1)
    return hours <= 0 or continuous_flow(readings, now, hours)


def continuous_flow(
    readings: Sequence[tuple[datetime, Decimal]], now: datetime, hours: int = FLOW_HOURS
) -> bool:
    """Whether the counter rose in each of the last `hours` full hours.

    An hour without reception, in this window or right before it, claims nothing.
    """
    last_in_hour: dict[datetime, Decimal] = {}
    for at, value in sorted(readings):
        last_in_hour[as_utc(at).replace(minute=0, second=0, microsecond=0)] = value
    current = as_utc(now).replace(minute=0, second=0, microsecond=0)
    values = [last_in_hour.get(current - timedelta(hours=back)) for back in range(hours + 1, 0, -1)]
    return all(
        earlier is not None and later is not None and later > earlier
        for earlier, later in zip(values, values[1:], strict=False)
    )
