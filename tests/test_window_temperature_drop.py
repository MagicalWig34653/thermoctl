from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from thermoctl.domain.window_temperature_drop import (
    WINDOW_TEMP_DROP_MAX_PLAUSIBLE_DROP_K,
    WINDOW_TEMP_DROP_THRESHOLD_K,
    temperature_drop_history_cutoff,
    temperature_drop_k,
    temperature_dropped_since,
    window_open_suspected,
)

NOW = datetime(2026, 9, 6, 18, 0)


# --- temperature_drop_k / window_open_suspected -------------------------------


def _samples(*points: tuple[float, str]) -> list[tuple[datetime, Decimal]]:
    """`(minutes before NOW, value)` pairs, oldest first."""
    return [(NOW - timedelta(minutes=ago), Decimal(value)) for ago, value in points]


def _minutely(levels: dict[int, str]) -> list[tuple[datetime, Decimal]]:
    """One reading a minute from 60 minutes ago: `levels[ago]` applies from that
    many minutes ago until the next entry."""
    samples = []
    value = levels[max(levels)]
    for ago in range(max(levels), -1, -1):
        value = levels.get(ago, value)
        samples.append((NOW - timedelta(minutes=ago), Decimal(value)))
    return samples


def _suspected(samples: list[tuple[datetime, Decimal]], **extra: Decimal) -> bool:
    return window_open_suspected(samples, now=NOW, window_minutes=15, **extra)


def test_a_drop_at_exactly_the_threshold_is_suspected() -> None:
    samples = _minutely({60: "21.0", 5: str(Decimal("21.0") - WINDOW_TEMP_DROP_THRESHOLD_K)})

    assert _suspected(samples) is True


def test_a_drop_just_under_the_threshold_is_not_suspected() -> None:
    low = Decimal("21.0") - WINDOW_TEMP_DROP_THRESHOLD_K + Decimal("0.01")

    assert _suspected(_minutely({60: "21.0", 5: str(low)})) is False


def test_the_level_held_when_the_window_began_counts_although_reported_before_it() -> None:
    """The defect that kept the first version silent: a report-on-change sensor's
    last report before the fall is older than the window."""
    samples = _samples((50, "23.32"), (40, "23.25"), (30, "23.19"), (3, "22.56"), (0, "22.34"))

    assert temperature_drop_k(samples, now=NOW, window_minutes=15) == Decimal("0.63")
    # Two minutes later the second, lower report has held long enough.
    later = NOW + timedelta(minutes=2)
    assert temperature_drop_k(samples, now=later, window_minutes=15) == Decimal("0.85")
    assert window_open_suspected(samples, now=later, window_minutes=15) is True


def test_a_steady_fall_is_measured_from_where_the_window_began() -> None:
    """0.1 K every two minutes: 0.9 K between the level fifteen to nineteen minutes
    ago and the last two minutes."""
    samples = [
        (NOW - timedelta(minutes=ago), Decimal("20.0") + Decimal("0.1") * (ago // 2))
        for ago in range(60, -1, -1)
    ]

    assert temperature_drop_k(samples, now=NOW, window_minutes=15) == Decimal("0.7")


def test_a_one_minute_dip_does_not_count() -> None:
    samples = _minutely({60: "21.0", 1: "19.0", 0: "21.0"})
    samples_ending_in_the_dip = _minutely({60: "21.0", 0: "19.0"})

    assert _suspected(samples) is False
    assert _suspected(samples_ending_in_the_dip) is False


@pytest.mark.parametrize(
    "samples", [_samples((63, "21"), (0, "19")), _samples((4, "21"), (2, "19"))],
    ids=["luecke-vor-tief", "unbestaetigtes-hoch"],
)
def test_a_new_drop_after_recovery_requires_confirmed_levels(
    samples: list[tuple[datetime, Decimal]],
) -> None:
    assert temperature_dropped_since(
        samples, closed_at=NOW - timedelta(minutes=6), now=NOW,
        drop_threshold_k=WINDOW_TEMP_DROP_THRESHOLD_K,
    ) is False


def test_a_fall_that_only_undoes_a_recent_rise_is_not_a_window() -> None:
    """After a shower, or a few minutes of one stale high report: steep from the
    peak, but the room is no colder than two windows ago."""
    samples = _minutely({60: "20.0", 25: "21.6", 5: "20.0"})

    assert _suspected(samples) is False


def test_the_room_must_also_be_half_a_threshold_colder_than_two_windows_ago() -> None:
    """A rise of 0.5 K before the window opened still leaves a real airing."""
    samples = _minutely({60: "20.5", 25: "21.0", 5: "20.0"})

    assert temperature_drop_k(samples, now=NOW, window_minutes=15) == Decimal("1.0")
    assert _suspected(samples) is True


def test_a_rare_sensor_keeping_one_spurious_low_value_is_the_accepted_gap() -> None:
    samples = _samples((50, "21.0"), (40, "21.0"), (30, "21.0"), (20, "21.0"), (8, "19.5"))

    assert _suspected(samples) is True


def test_a_report_is_not_carried_forward_for_more_than_an_hour() -> None:
    """After a longer silence a lower value says nothing about how fast it fell."""
    samples = _samples((100, "21.0"), (3, "19.0"))

    assert temperature_drop_k(samples, now=NOW, window_minutes=15) is None
    assert _suspected(samples) is False


@pytest.mark.parametrize(
    "samples",
    [
        [],
        _samples((0, "19.0")),
        # Long enough for the window itself, too short for the comparison before it.
        _samples((25, "21.0"), (3, "19.0")),
    ],
)
def test_too_short_a_history_is_never_suspected(
    samples: list[tuple[datetime, Decimal]],
) -> None:
    assert temperature_drop_k(samples, now=NOW, window_minutes=15) is None
    assert _suspected(samples) is False


def test_a_custom_threshold_is_honoured() -> None:
    samples = _minutely({60: "21.0", 5: "20.5"})

    assert _suspected(samples, drop_threshold_k=Decimal("0.4")) is True
    assert _suspected(samples, drop_threshold_k=Decimal("0.6")) is False


def test_the_plausibility_cap_boundary_belongs_to_the_implausible_side() -> None:
    cap = WINDOW_TEMP_DROP_MAX_PLAUSIBLE_DROP_K
    just_under = _minutely({60: str(Decimal("15.0") + cap - Decimal("0.01")), 5: "15.0"})
    exactly_at = _minutely({60: str(Decimal("15.0") + cap), 5: "15.0"})

    assert _suspected(just_under) is True
    assert _suspected(exactly_at) is False


def test_the_comparison_further_back_cannot_shrink_an_implausible_fall() -> None:
    """Cross-review finding: 30 -> 20.5 is a 9.5 K fall and not believable, even
    though the level two windows ago (21) would limit the computed drop to 1 K."""
    samples = _minutely({60: "21.0", 25: "30.0", 5: "20.5"})

    assert temperature_drop_k(samples, now=NOW, window_minutes=15) is None
    assert _suspected(samples) is False


def test_a_custom_plausibility_cap_is_honoured() -> None:
    samples = _minutely({60: "25.0", 5: "21.0"})

    assert _suspected(samples, max_plausible_drop_k=Decimal("3.0")) is False
    assert _suspected(samples, max_plausible_drop_k=Decimal("5.0")) is True


def test_the_plausibility_cap_never_masks_the_highest_configurable_threshold() -> None:
    """The cap must sit strictly above the highest `window_temp_drop_threshold_k`
    an operator could ever configure, or a legitimately configured threshold
    could be silently defeated by it."""
    from thermoctl.domain.plant_settings import WINDOW_TEMP_DROP_LIMITS

    _minimum, maximum_threshold_k = WINDOW_TEMP_DROP_LIMITS["window_temp_drop_threshold_k"]

    assert WINDOW_TEMP_DROP_MAX_PLAUSIBLE_DROP_K > maximum_threshold_k


# --- History query boundary ---------------------------------------------------


def test_history_cutoff_reaches_back_far_enough_for_every_level() -> None:
    """Two windows, five baseline minutes and one hour of carried-forward report."""
    assert temperature_drop_history_cutoff(NOW, 15) == NOW - timedelta(minutes=95)
