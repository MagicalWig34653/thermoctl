from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from thermoctl.domain.window_temperature_drop import (
    WINDOW_TEMP_DROP_GAP_TOLERANCE_MINUTES,
    WINDOW_TEMP_DROP_HOLD_MINUTES,
    WINDOW_TEMP_DROP_MAX_PLAUSIBLE_DROP_K,
    WINDOW_TEMP_DROP_MAX_SUSPECTED_MINUTES,
    WINDOW_TEMP_DROP_THRESHOLD_K,
    temperature_detection_cap_exceeded,
    temperature_detection_gap_within_tolerance,
    temperature_detection_still_holding,
    temperature_detection_still_silenced,
    temperature_drop_history_cutoff,
    temperature_drop_k,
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


# --- temperature_detection_still_holding --------------------------------------


def test_a_fresh_detection_still_holds() -> None:
    since = NOW - timedelta(minutes=5)

    assert temperature_detection_still_holding(since, NOW, hold_minutes=30) is True


def test_holding_lapses_once_the_hold_duration_elapses() -> None:
    since = NOW - timedelta(minutes=30)

    assert temperature_detection_still_holding(since, NOW, hold_minutes=30) is False


def test_holding_lapses_boundary_belongs_to_the_expired_side() -> None:
    just_inside = NOW - timedelta(minutes=30) + timedelta(seconds=1)
    exactly_at = NOW - timedelta(minutes=30)

    assert temperature_detection_still_holding(just_inside, NOW, hold_minutes=30) is True
    assert temperature_detection_still_holding(exactly_at, NOW, hold_minutes=30) is False


def test_no_since_never_holds() -> None:
    assert temperature_detection_still_holding(None, NOW, hold_minutes=30) is False


# --- temperature_detection_cap_exceeded ----------------------------------------


def test_a_short_streak_never_exceeds_the_cap() -> None:
    since = NOW - timedelta(minutes=5)

    assert temperature_detection_cap_exceeded(since, NOW, max_suspected_minutes=90) is False


def test_the_cap_boundary_belongs_to_the_exceeded_side() -> None:
    just_under = NOW - timedelta(minutes=90) + timedelta(seconds=1)
    exactly_at = NOW - timedelta(minutes=90)

    assert temperature_detection_cap_exceeded(just_under, NOW, max_suspected_minutes=90) is False
    assert temperature_detection_cap_exceeded(exactly_at, NOW, max_suspected_minutes=90) is True


def test_no_since_never_exceeds_the_cap() -> None:
    assert temperature_detection_cap_exceeded(None, NOW, max_suspected_minutes=90) is False


# --- temperature_detection_still_silenced --------------------------------------


def test_a_fresh_silence_still_applies() -> None:
    silence_until = NOW + timedelta(minutes=59)

    assert temperature_detection_still_silenced(silence_until, NOW) is True


def test_silence_lapses_once_its_deadline_passes() -> None:
    silence_until = NOW - timedelta(seconds=1)

    assert temperature_detection_still_silenced(silence_until, NOW) is False


def test_silence_boundary_belongs_to_the_lapsed_side() -> None:
    assert temperature_detection_still_silenced(NOW, NOW) is False


def test_no_deadline_is_never_silenced() -> None:
    assert temperature_detection_still_silenced(None, NOW) is False


# --- temperature_drop_history_cutoff -------------------------------------------


def test_history_cutoff_reaches_back_far_enough_for_every_level() -> None:
    """Two windows, five baseline minutes and one hour of carried-forward report."""
    assert temperature_drop_history_cutoff(NOW, 15) == NOW - timedelta(minutes=95)


# --- temperature_detection_gap_within_tolerance --------------------------------


def test_a_recent_detection_is_within_tolerance() -> None:
    last_detected_at = NOW - timedelta(minutes=5)

    assert temperature_detection_gap_within_tolerance(
        last_detected_at, NOW, gap_tolerance_minutes=10
    ) is True


def test_the_tolerance_boundary_belongs_to_the_tolerated_side() -> None:
    """The same convention every other boundary in this module uses -- a gap of
    exactly the tolerance still counts as the same streak continuing."""
    exactly_at = NOW - timedelta(minutes=10)
    just_over = NOW - timedelta(minutes=10) - timedelta(seconds=1)

    assert temperature_detection_gap_within_tolerance(
        exactly_at, NOW, gap_tolerance_minutes=10
    ) is True
    assert temperature_detection_gap_within_tolerance(
        just_over, NOW, gap_tolerance_minutes=10
    ) is False


def test_never_detected_before_is_never_within_tolerance() -> None:
    assert temperature_detection_gap_within_tolerance(None, NOW, gap_tolerance_minutes=10) is False


# --- The cumulative streak, replayed end to end --------------------------------
#
# These two replay the exact composition of `temperature_detection_gap_within_
# tolerance` and `temperature_detection_cap_exceeded` that `services/ingest.py::
# _window_open_from_temperature` performs every cycle -- the level at which the
# second cross-review round's Befund 1 actually lived: not in either function
# alone, but in whether repeatedly composing them across many cycles still lets
# a cumulative streak survive short interruptions. A reviewer replaying 20 runs
# of 420 simulated minutes against the first version of the cap -- which
# measured the streak's age off `window_open_since`, reset on every cycle the
# zone was not currently judged open -- never once saw it fire. These two tests
# pin that regression down where it actually manifests: repeated short gaps
# over hours, not a single isolated call.


def _replay_hold_boundary_flickers(
    *,
    gap_tolerance_minutes: int,
    hold_minutes: int = WINDOW_TEMP_DROP_HOLD_MINUTES,
    max_suspected_minutes: int = WINDOW_TEMP_DROP_MAX_SUSPECTED_MINUTES,
) -> bool:
    """Replays several hours of cycles every 5 minutes, detected every cycle
    except for a single missed one at every hold boundary -- the exact noisy
    re-check the module docstring's threshold section anticipates. Returns
    whether the cap ever fired. `gap_tolerance_minutes` is the one parameter
    the two tests below vary, everything else held fixed between them.
    """
    streak_started_at: datetime | None = None
    last_detected_at: datetime | None = None

    minutes = 0
    while minutes <= 420:
        moment = NOW + timedelta(minutes=minutes)
        # Detected every cycle, except a single flickered miss exactly at
        # every hold boundary.
        detected = minutes == 0 or minutes % hold_minutes != 0
        if detected:
            continues = (
                streak_started_at is not None
                and temperature_detection_gap_within_tolerance(
                    last_detected_at, moment, gap_tolerance_minutes=gap_tolerance_minutes
                )
            )
            streak_started_at = streak_started_at if continues else moment
            last_detected_at = moment
            if temperature_detection_cap_exceeded(
                streak_started_at, moment, max_suspected_minutes=max_suspected_minutes
            ):
                return True
        minutes += 5
    return False


def test_the_cap_survives_repeated_short_interruptions_at_the_hold_boundary() -> None:
    """With the module's own default tolerance (comfortably longer than the
    5-minute step between simulated cycles here), a single missed cycle at
    every hold boundary must not stop the cumulative streak from eventually
    reaching the cap."""
    assert _replay_hold_boundary_flickers(gap_tolerance_minutes=10) is True


def test_the_same_replay_never_caps_without_any_gap_tolerance() -> None:
    """Pins the regression itself down, not just its fix: with zero tolerance
    -- equivalent to the removed, strict 'the span must be perfectly
    unbroken' approach -- the identical flicker pattern above must never let
    the cap fire, even across many simulated hours. If this assertion ever
    starts failing on its own, it is not this test that broke: it means the
    default tolerance was quietly set to zero, or a future change reintroduced
    exactly the defect this module exists to have fixed."""
    assert _replay_hold_boundary_flickers(gap_tolerance_minutes=0) is False


def test_a_recovery_just_over_the_tolerance_lets_every_streak_restart() -> None:
    """Third cross-review round: the residual gap in the cap (see the module
    docstring's own section on it) was prose, not a test -- unlike the
    short-history gap in the reference statistic, which already has one. A
    reviewer replayed it with realistic five-minute polling: a full hold,
    then a genuine recovery just over the default tolerance, then a fresh
    trigger -- repeated many times over several hours. Every recovery
    exceeds the tolerance, so every streak restarts at zero and the cap
    never fires, even though the zone still reads open for the majority of
    the replay (roughly the fraction of each repeating cycle the hold
    occupies).

    Fourth cross-review round: the first version of this test used its own
    locally hardcoded stand-ins for the hold and the tolerance instead of the
    real module constants -- a reviewer raised `WINDOW_TEMP_DROP_GAP_
    TOLERANCE_MINUTES` from 10 to 20 (which would genuinely close this gap in
    production) and not one assertion here noticed, because the test was
    never actually looking at that constant. Coupled to the real constants
    now, the same way the plausibility-cap tests above are: `hold_minutes`
    and `max_suspected_minutes` are the real defaults, and `recovery_minutes`
    is derived from the real `gap_tolerance_minutes` (one polling step above
    it) rather than written down as a bare "15". The `recovery_minutes == 15`
    assertion just below is the tripwire this needs anyway -- today's
    concrete value, pinned so that raising the default tolerance changes what
    `recovery_minutes` derives to and fails *that* assertion immediately,
    rather than leaving a scenario that quietly stops matching production.
    """
    hold_minutes = WINDOW_TEMP_DROP_HOLD_MINUTES
    gap_tolerance_minutes = WINDOW_TEMP_DROP_GAP_TOLERANCE_MINUTES
    max_suspected_minutes = WINDOW_TEMP_DROP_MAX_SUSPECTED_MINUTES
    step_minutes = 5  # a realistic control-cycle length, not derived from
    # anything above -- see `domain.window_temperature_drop`'s own reasoning
    # for why the tolerance is sized to bridge a handful of steps like this.

    # A real recovery just over the tolerance: the smallest one full polling
    # step can show. Derived from the live constant, not hardcoded, so a
    # changed default tolerance changes this scenario's recovery too.
    recovery_minutes = gap_tolerance_minutes + step_minutes
    assert recovery_minutes == 15, (
        "Die Toleranz-Vorgabe hat sich geändert -- prüfe, ob dieses Szenario "
        "(eine Erholung von 'ein Schritt über der Toleranz') noch die reale "
        "Lücke beschreibt, und zieh die Zahl hier bewusst nach."
    )

    # `hold_minutes` and `recovery_minutes` together give the length of one
    # repeating cycle: a full hold, then the recovery, then the next trigger.
    # The last detected step of one repetition sits at `hold_minutes -
    # step_minutes` (the last poll strictly inside the hold); the gap to the
    # very next repetition's first detected step is therefore exactly
    # `recovery_minutes` by construction of `cycle_minutes` below.
    cycle_minutes = hold_minutes + recovery_minutes - step_minutes
    gap_between_detections = cycle_minutes - (hold_minutes - step_minutes)
    assert gap_between_detections == recovery_minutes
    assert gap_between_detections > gap_tolerance_minutes

    repetitions = 20

    streak_started_at: datetime | None = None
    last_detected_at: datetime | None = None
    cap_fired = False
    open_steps = 0
    total_steps = 0

    for repetition in range(repetitions):
        cycle_start = repetition * cycle_minutes
        minutes = 0
        while minutes < cycle_minutes:
            moment = NOW + timedelta(minutes=cycle_start + minutes)
            detected = minutes < hold_minutes
            total_steps += 1
            if detected:
                open_steps += 1
                continues = (
                    streak_started_at is not None
                    and temperature_detection_gap_within_tolerance(
                        last_detected_at, moment, gap_tolerance_minutes=gap_tolerance_minutes
                    )
                )
                streak_started_at = streak_started_at if continues else moment
                last_detected_at = moment
                if temperature_detection_cap_exceeded(
                    streak_started_at, moment, max_suspected_minutes=max_suspected_minutes
                ):
                    cap_fired = True
            minutes += step_minutes

    assert cap_fired is False
    fraction_open = open_steps / total_steps
    # Every streak restarts well before it could ever reach the cap, yet the
    # zone still reads open for the clear majority of the replay -- the
    # accepted trade-off, not a coincidence of these particular numbers.
    assert fraction_open > 0.5
