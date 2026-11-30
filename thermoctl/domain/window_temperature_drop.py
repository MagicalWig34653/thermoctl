"""Inferring a probably-open window from nothing but a zone's own temperature.

Only reached for a zone that has **no** window contact assigned at all -- the
project owner's explicit decision (see `services/ingest.py::_window_open`): a real
contact, once assigned, decides exclusively, even while it currently reads
unknown. This module exists for the remaining case, a zone with no contact and the
per-zone switch (`Zone.window_temp_drop_detection_enabled`, default off) turned on.

**The trigger.** `window_open_suspected()` below asks one question: *is the room
clearly colder than it was when the trailing window began?* It is a pure function
over one sensor's timestamped readings; `services/ingest.py` fetches them, this
module never touches the database or the clock.

**How the readings are compared.** Each sensor is read as a step function: a
report counts as the current value until the next one arrives, for at most
`WINDOW_TEMP_DROP_MAX_HOLD_MINUTES`. Three levels are taken from it, all on a
one-minute grid:

* *before* -- the (low) median of the five minutes ending one window ago;
* *earlier* -- the same, two windows ago;
* *now* -- the **highest** of the last two minutes, so the lower level has to
  have lasted that long.

The drop is `before - now`, but never more than twice `earlier - now`: the room
must also be at least half a threshold colder than it was two windows ago.

**Why this replaced the first version** (diagnosed 2026-11-28 against real
histories, because the first version had never triggered on the installation):

* It only looked at reports *inside* the trailing window. Zigbee sensors report
  on change or every few minutes; the reading that held when the window began --
  the very level the room fell from -- was usually just outside it and thrown
  away. A real 0.85 K airing measured by a sensor reporting every ten minutes
  was seen as 0.22 K at most, and for half of all cycles that sensor had fewer
  than two readings in the window at all.
* Its reference, the second-highest earlier reading, discarded exactly the
  pre-drop level during a steady fall.
* Its threshold, 1.5 K in 15 minutes, was a guess. In 108 days of one heating
  season (four rooms, one value a minute) it was reached 1, 3, 1 and 0 times,
  and never in a later late-summer recording of the current sensors.

**What each part protects against.** The step function makes repeated reports of
one value (Zigbee2MQTT republishes the temperature whenever any other property
changes) count once, however many there are. The five-minute median stops a
short spike from becoming the "before" level, and the two-minute confirmation
stops a one-minute dip from counting as "now". The comparison two windows back
rejects a fall that merely undoes a recent rise -- a bathroom after a shower, or
a sensor reporting one stale high value for a few minutes -- because the room
never got colder than it already was.

**The residual gaps, stated plainly.** A sensor that reports rarely and sends one
spurious *low* value keeps it as its level until its next report, and a drop of
that size up to the plausibility cap is believed. A sensor whose own readings
jitter by about the threshold will trigger on that jitter. The first drop is only
recognised once the two-minute confirmation interval has elapsed, and detection
needs two windows and a few minutes of history. An airing that cools the room
by less than the threshold -- mild weather, a tilted window, a sensor far from
it -- is not
noticed: in the recordings above such airings were no faster than ordinary
cooling, and temperature alone cannot tell them apart.

**The plausibility cap.** `WINDOW_TEMP_DROP_MAX_PLAUSIBLE_DROP_K` limits how
large a computed drop is ever believed: a fall of that size within one window
says more about the sensor than about a window. It sits one Kelvin above the
largest threshold an operator may configure (`domain.plant_settings.
WINDOW_TEMP_DROP_LIMITS`), so it can never mask a permitted setting.

**What this deliberately cannot rule out** (the project owner asked this be
written down, not glossed over): a door opened near the sensor, a draught from
another window in the same air volume, or a sensor mounted where normal airflow
already swings by more than the threshold. None of that is distinguishable from an
actually opened window using temperature alone -- there is no second signal here to
cross-check against, unlike a real contact. That is exactly why the default is
**off** per zone (`Zone.window_temp_drop_detection_enabled`) and why the frost-
protection exception in `domain.control_decision.decide()` applies to a temperature-
inferred window exactly as it does to a real one: a false trigger costs comfort
(heat withheld while the guess holds), never a frozen pipe.

**Closing the virtual contact.** A sensor that cooled by at least half the
trigger threshold relative to its pre-drop level can confirm recovery. Its
temperature has to rise at least 0.3 K above its low since opening and remain
there for the confirmation interval, with two reports spanning that interval.
The low is also corroborated by consecutive reports, or by the same
confirmed drop that can open the contact.

After recovery, while any baseline minute still precedes closure, the normal
trigger also needs a new fall on the same sensor. Its current confirmed level
must be at least one threshold below the highest median level since closure.

The virtual contact is published as soon as a drop is detected. The effective
window state requires a usable room temperature and the configured heating-off
delay since detection to have elapsed. If readings go stale, the contact can
still be reported, but loses its effect and the cold-window alarm clock resets.
When readings return, the delay is still measured from the original detection.
At the maximum open duration the contact closes and detection pauses for the
configured silence period.
"""

from bisect import bisect_right
from collections.abc import Sequence
from datetime import datetime, timedelta
from decimal import Decimal
from statistics import median_low

# How far back the drop is measured. Long enough that a handful of Zigbee reporting
# gaps do not starve the window of samples; short enough that "steep" still means
# something -- a drop spread across an hour is not what opening a window looks like.
# Bounds in `domain.plant_settings.WINDOW_TEMP_DROP_LIMITS`.
WINDOW_TEMP_DROP_WINDOW_MINUTES = 15

# The Kelvin drop across that window that counts as a window rather than a
# cooldown. Chosen against real histories (2026-11-28), not guessed: with the
# comparison below, ordinary cooling and sensor noise of the installation's
# current sensors stayed at or below 0.65 K, while the one airing in their
# recording measured 0.85 K and the airings picked from a winter log 1.1-2.7 K.
# No airing in either was confirmed by a window contact, so this remains an
# estimate until it has been watched on the installation; a coarse or jittery
# sensor needs a higher value (or the detection left off). Bounds in
# `domain.plant_settings.WINDOW_TEMP_DROP_LIMITS`.
WINDOW_TEMP_DROP_THRESHOLD_K = Decimal("0.8")

# The "before" and "earlier" levels are medians over this many one-minute steps.
WINDOW_TEMP_DROP_BASELINE_MINUTES = 5

# The lower level has to have held for this long before it counts.
WINDOW_TEMP_DROP_CONFIRM_MINUTES = 2

# For how long one report counts as the sensor's current value. Report-on-change
# sensors stay silent while nothing moves, so this has to be generous; beyond it
# a lower value says nothing about how fast the room got there.
WINDOW_TEMP_DROP_MAX_HOLD_MINUTES = 60

# Third cross-review round: a hard ceiling on how large a *computed* drop is
# ever trusted, regardless of which reference method (`window_open_suspected`
# below) produced it. Anchored to a value
# this codebase already committed to: `domain.plant_settings.WINDOW_TEMP_DROP_LIMITS`
# bounds the operator's own configurable threshold at 5.0 K, already
# documented there as beyond what an ordinary same-window event could
# plausibly show. 6.0 K sits one Kelvin above that entire configurable range
# -- never masking a threshold an operator may actually set, while still
# rejecting a reading that claims to be more severe than the feature's own
# most sensitive setting.
WINDOW_TEMP_DROP_MAX_PLAUSIBLE_DROP_K = Decimal("6.0")

# A 0.3 K rebound clears ordinary one-step fluctuations on sensors reporting
# in tenths of a degree. It still detects partial recovery well before the
# room reaches its original temperature.
WINDOW_TEMP_DROP_RECOVERY_K = Decimal("0.3")


def _value_at(
    samples: Sequence[tuple[datetime, Decimal]], times: list[datetime], moment: datetime
) -> Decimal | None:
    index = bisect_right(times, moment) - 1
    if index < 0 or moment - times[index] > timedelta(minutes=WINDOW_TEMP_DROP_MAX_HOLD_MINUTES):
        return None
    return samples[index][1]


def _levels(
    samples: Sequence[tuple[datetime, Decimal]],
    times: list[datetime],
    end: datetime,
    count: int,
) -> list[Decimal]:
    found = (_value_at(samples, times, end - timedelta(minutes=k)) for k in range(count))
    return [value for value in found if value is not None]


def temperature_drop_k(
    samples: Sequence[tuple[datetime, Decimal]],
    *,
    now: datetime,
    window_minutes: int,
    max_plausible_drop_k: Decimal = WINDOW_TEMP_DROP_MAX_PLAUSIBLE_DROP_K,
) -> Decimal | None:
    """How much colder one sensor is now than when the trailing window began.

    `samples` are `(measured_at, value)` pairs **ordered by time, oldest first**,
    reaching back to `temperature_drop_history_cutoff`. See the module docstring
    for the three levels compared here. `None` means the history cannot answer --
    too short, or interrupted for longer than a report may be carried forward,
    or a fall since the window began that is too large to be believed -- and is
    not a verdict. That last check looks at the fall itself, before the
    comparison further back limits it: otherwise a level jumping 21 -> 30 -> 20.5
    would be reported as an unremarkable 1 K.
    """
    times = [measured_at for measured_at, _ in samples]

    window = timedelta(minutes=window_minutes)
    before = _levels(samples, times, now - window, WINDOW_TEMP_DROP_BASELINE_MINUTES)
    earlier = _levels(samples, times, now - 2 * window, WINDOW_TEMP_DROP_BASELINE_MINUTES)
    current = _levels(samples, times, now, WINDOW_TEMP_DROP_CONFIRM_MINUTES + 1)
    if (
        len(before) < WINDOW_TEMP_DROP_BASELINE_MINUTES
        or len(earlier) < WINDOW_TEMP_DROP_BASELINE_MINUTES
        or len(current) < WINDOW_TEMP_DROP_CONFIRM_MINUTES + 1
    ):
        return None
    level = max(current)
    fall = median_low(before) - level
    if fall >= max_plausible_drop_k:
        return None
    return min(fall, 2 * (median_low(earlier) - level))


def window_open_suspected(
    samples: Sequence[tuple[datetime, Decimal]],
    *,
    now: datetime,
    window_minutes: int = WINDOW_TEMP_DROP_WINDOW_MINUTES,
    drop_threshold_k: Decimal = WINDOW_TEMP_DROP_THRESHOLD_K,
    max_plausible_drop_k: Decimal = WINDOW_TEMP_DROP_MAX_PLAUSIBLE_DROP_K,
) -> bool:
    """Whether one sensor's recent history looks like a just-opened window.

    The threshold belongs to the suspicious side; the plausibility cap and
    anything above it are never believed. `False` also whenever the history
    cannot answer (see `temperature_drop_k`).
    """
    drop = temperature_drop_k(
        samples,
        now=now,
        window_minutes=window_minutes,
        max_plausible_drop_k=max_plausible_drop_k,
    )
    return drop is not None and drop >= drop_threshold_k


def recovery_comparison_expired(closed_at: datetime, now: datetime, window_minutes: int) -> bool:
    """Whether even the oldest minute of the normal baselines follows closure."""
    baseline_span = 2 * window_minutes + WINDOW_TEMP_DROP_BASELINE_MINUTES - 1
    return now - closed_at >= timedelta(minutes=baseline_span)


def temperature_dropped_since(
    samples: Sequence[tuple[datetime, Decimal]],
    *,
    closed_at: datetime,
    now: datetime,
    drop_threshold_k: Decimal,
) -> bool:
    """Confirm a fresh fall from the highest median level since recovery.

    Sample only grid minutes at or after closure. The temperature in effect
    at closure can count if corroborated by the preceding report. Require both
    the median and two consecutive reports to support the threshold so a lone
    high cannot establish a peak just by being held.
    """
    age_minutes = (now - closed_at) // timedelta(minutes=1)
    if age_minutes <= WINDOW_TEMP_DROP_CONFIRM_MINUTES:
        return False

    samples = list(dict(samples).items())
    times = [at for at, _ in samples]
    current = _levels(samples, times, now, WINDOW_TEMP_DROP_CONFIRM_MINUTES + 1)
    if len(current) < WINDOW_TEMP_DROP_CONFIRM_MINUTES + 1:
        return False

    threshold_level = max(current) + drop_threshold_k
    max_gap = timedelta(minutes=WINDOW_TEMP_DROP_MAX_HOLD_MINUTES)
    for minute in range(WINDOW_TEMP_DROP_CONFIRM_MINUTES, age_minutes + 1):
        end = now - timedelta(minutes=minute)
        index = bisect_right(times, end)
        if index < 2:
            break
        last_at, last_value = samples[index - 1]
        previous_at, previous_value = samples[index - 2]
        if min(last_value, previous_value) < threshold_level or last_at - previous_at > max_gap:
            continue
        count = min(WINDOW_TEMP_DROP_BASELINE_MINUTES, age_minutes - minute + 1)
        baseline = _levels(samples, times, end, count)
        if baseline and median_low(baseline) >= threshold_level:
            return True
    return False


def temperature_recovered(
    samples: Sequence[tuple[datetime, Decimal]],
    *,
    opened_at: datetime,
    now: datetime,
    window_minutes: int,
    drop_threshold_k: Decimal,
) -> bool:
    """Whether one sensor took part in the drop and has sustained a rebound.

    The last report at each timestamp wins, as in the trigger. Require actual
    post-opening reports spanning the confirmation interval so that a lone
    outlier cannot close the contact merely by being carried forward.
    """
    samples = list(dict(samples).items())
    times = [measured_at for measured_at, _ in samples]
    baseline = _levels(
        samples, times, opened_at - timedelta(minutes=window_minutes),
        WINDOW_TEMP_DROP_BASELINE_MINUTES,
    )
    max_gap = timedelta(minutes=WINDOW_TEMP_DROP_MAX_HOLD_MINUTES)
    if (
        _value_at(samples, times, opened_at) is None
        or len(baseline) < WINDOW_TEMP_DROP_BASELINE_MINUTES
        or now - times[-1] > max_gap
    ):
        return False

    before = median_low(baseline)
    participation_limit = before - drop_threshold_k / 2
    opening_index = bisect_right(times, opened_at)
    last_report, last_value = samples[opening_index - 1]
    low = before
    # Keep the confirmed trigger level even for a sparse sensor that had only
    # one actual report of the drop at opening. Otherwise require corroboration
    # for the low too: a single downward spike could fake a later rebound.
    opening_samples = samples[:opening_index]
    if window_open_suspected(
        opening_samples, now=opened_at, window_minutes=window_minutes,
        drop_threshold_k=drop_threshold_k,
    ):
        low = max(_levels(
            opening_samples, times[:opening_index], opened_at, WINDOW_TEMP_DROP_CONFIRM_MINUTES + 1,
        ))
    if opening_index >= 2 and last_report - times[opening_index - 2] <= max_gap:
        low = min(low, max(last_value, samples[opening_index - 2][1]))

    rise_since: datetime | None = None
    for at, value in samples[opening_index:]:
        if at - last_report > max_gap:
            rise_since = None
        else:
            low = min(low, max(last_value, value))
        if value < low + WINDOW_TEMP_DROP_RECOVERY_K:
            rise_since = None
        elif rise_since is None:
            rise_since = at
        last_report, last_value = at, value
    return (
        low <= participation_limit
        and rise_since is not None
        and last_report - rise_since >= timedelta(minutes=WINDOW_TEMP_DROP_CONFIRM_MINUTES)
    )


def temperature_drop_history_cutoff(now: datetime, window_minutes: int) -> datetime:
    """The oldest report that can still matter to `temperature_drop_k`.

    Two windows back, plus the baseline minutes, plus the longest time a report
    from before that may still be carried forward into them.
    """
    return now - timedelta(
        minutes=2 * window_minutes
        + WINDOW_TEMP_DROP_BASELINE_MINUTES
        + WINDOW_TEMP_DROP_MAX_HOLD_MINUTES
    )
