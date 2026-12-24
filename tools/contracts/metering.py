"""Water meter cases: the pure core in `thermoctl/domain/metering.py`. Invented values only."""

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from common import case, case_file

from thermoctl.domain import metering as core

TZ = "Europe/Berlin"
SOURCES = ["thermoctl/domain/metering.py"]


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text)


def _run(events: list[dict[str, Any]], start: tuple[str, str], cutoff: tuple[int, int]) -> Any:
    """Feeds the events through the core and adds up the shares, as the storage does."""
    state = core.MeterState(Decimal(start[0]), _at(start[1]))
    outcomes: list[str] = []
    days: dict[str, dict[str, Any]] = {}
    months: dict[str, Decimal] = {}
    cutoffs: dict[str, Decimal] = {}

    def add(shares: tuple[core.DayShare, ...]) -> None:
        for share in shares:
            day = days.setdefault(
                share.day.isoformat(), {"amount": Decimal(0), "estimated": False}
            )
            day["amount"] += share.amount
            day["estimated"] = day["estimated"] or share.estimated
            month = share.day.isoformat()[:7]
            months[month] = months.get(month, Decimal(0)) + share.amount
            if share.day == core.cutoff_date(share.day.year, *cutoff):
                cutoffs[share.day.isoformat()] = share.end_value

    for event in events:
        at = _at(event["at"])
        if "replace" in event:
            add(core.spread(state.value, state.at, Decimal(event["replace"][0]), at, TZ))
            state = core.MeterState(Decimal(event["replace"][1]), at)
            outcomes.append("replaced")
            continue
        step = core.apply_reading(state, Decimal(event["value"]), at, TZ)
        state = step.state
        add(step.shares)
        outcomes.append(step.outcome)
    return {
        "outcomes": outcomes,
        "days": days,
        "months": months,
        "cutoff_readings": cutoffs,
    }


def _scenario(
    name: str,
    start: tuple[str, str],
    events: list[dict[str, Any]],
    cutoff: tuple[int, int] = (12, 31),
) -> dict[str, Any]:
    given = {"timezone": TZ, "start": start, "cutoff": cutoff, "events": events}
    return case(name, given, _run(events, start, cutoff))


def _reading(at: str, value: str) -> dict[str, Any]:
    return {"at": at, "value": value}


def _consumption() -> list[dict[str, Any]]:
    return [
        _scenario(
            "gap is spread over the days",
            ("10", "2026-05-03T22:00:00Z"),
            [_reading("2026-05-06T22:00:00Z", "11")],
        ),
        _scenario(
            "a falling counter is not booked",
            ("10", "2026-05-04T08:00:00Z"),
            [
                _reading("2026-05-04T09:00:00Z", "9.5"),
                _reading("2026-05-04T10:00:00Z", "10.2"),
            ],
        ),
        _scenario(
            "a jump upwards waits for confirmation",
            ("10", "2026-05-04T08:00:00Z"),
            [
                _reading("2026-05-04T09:00:00Z", "50"),
                _reading("2026-05-04T10:00:00Z", "50.1"),
            ],
        ),
        _scenario(
            "an unconfirmed jump is dropped",
            ("10", "2026-05-04T08:00:00Z"),
            [
                _reading("2026-05-04T09:00:00Z", "50"),
                _reading("2026-05-04T10:00:00Z", "10.2"),
            ],
        ),
        _scenario(
            "replacement adds up both meters",
            ("100", "2026-05-04T08:00:00Z"),
            [
                _reading("2026-05-04T09:00:00Z", "100.4"),
                {"at": "2026-05-04T10:00:00Z", "replace": ("100.5", "0.2")},
                _reading("2026-05-04T11:00:00Z", "0.45"),
            ],
        ),
        _scenario(
            "day with 23 hours",
            ("0", "2026-03-27T23:00:00Z"),
            [_reading("2026-03-29T22:00:00Z", "4.7")],
        ),
        _scenario(
            "day with 25 hours",
            ("0", "2026-10-23T22:00:00Z"),
            [_reading("2026-10-25T23:00:00Z", "4.9")],
        ),
        _scenario(
            "cutoff date",
            ("100", "2026-06-15T08:00:00Z"),
            [
                _reading("2026-06-15T09:00:00Z", "100.5"),
                _reading("2026-06-15T22:00:00Z", "100.6"),
                _reading("2026-06-16T09:00:00Z", "101"),
            ],
            cutoff=(6, 15),
        ),
    ]


def _flow() -> list[dict[str, Any]]:
    now = _at("2026-05-04T12:10:00Z")
    first = _at("2026-05-04T05:30:00Z")
    rising = [(first + timedelta(hours=i), Decimal(f"10.{i}")) for i in range(7)]
    cases = []
    for name, readings in (
        ("rise in each of six hours", rising),
        ("one hour without consumption", rising[:4] + [(rising[4][0], rising[3][1])] + rising[5:]),
        ("one hour without reception", rising[:3] + rising[4:]),
        ("only five hours of rise", rising[1:]),
    ):
        given = {"now": now, "hours": core.FLOW_HOURS, "readings": readings}
        cases.append(case(name, given, core.continuous_flow(readings, now)))
    return cases


def build() -> dict[str, str]:
    return {
        **case_file("metering/consumption.json", SOURCES, _consumption()),
        **case_file("metering/continuous_flow.json", SOURCES, _flow()),
    }
