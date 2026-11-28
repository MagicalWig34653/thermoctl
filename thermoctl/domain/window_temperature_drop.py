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
recognised two minutes after it was reported, and detection needs two windows and
a few minutes of history. An airing that cools the room by less than the
threshold -- mild weather, a tilted window, a sensor far from it -- is not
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

**Ending the suspicion.** A pure drop trigger has no way to say "the window is
closed again" on its own -- the room may simply have reached a new, colder,
temporarily stable point while still genuinely open, and `decide()` withholding
heat means there is no active source left that could make the temperature *rise*
and signal a close (a real recovery-based reset would be circular: no heat, so no
recovery, so the suspicion would in practice never lift on its own). The only
sound release left is a **bounded hold**: once triggered, the zone counts as open
for at most `window_temp_drop_hold_minutes` (independent of the trigger window),
then automatically reverts to "not currently suspected" and control resumes
normally -- `temperature_detection_still_holding()` below. This is a deliberate
trade-off, spelled out rather than hidden: a window left open for longer than the
hold quietly stops being flagged and heating may resume against it, exactly the
"Stoßlüften" assumption already used elsewhere in this codebase
(`domain.window_alarm`'s forgotten-window minutes). A *fresh* drop within the hold
window re-extends the state as an ordinary consequence of it still measuring
"currently suspected" every cycle; a fresh drop **after** the hold has lapsed can
retrigger it independently, but only if the room is still cooling steeply enough
to cross the threshold again from wherever it currently sits.

**The feedback loop, and why the hold alone does not close it.** Cross-review
finding: "wherever it currently sits" above is not a neutral starting point once
the hold has already lapsed once. The paragraph on the trigger above reasons
about ordinary cooldown -- a room heating on its normal schedule, briefly
unheated between cycles -- and that reasoning does **not** carry over to a room
this detection has itself kept unheated for the length of one or more holds
already: withheld heat over thirty real minutes, in cold weather with middling
insulation, can plausibly cool a room faster than the "a few tenths of a Kelvin"
ordinary-cooldown estimate the threshold is sized against, especially right after
the hold's own window re-primes with a fresh set of falling readings. Nothing
here stops that fresh reading from crossing the threshold again the moment the
hold lapses -- and again after the next one -- for as long as the room keeps
losing heat, which is not bounded by anything discussed so far: the detection can
keep re-triggering itself, indefinitely, off the very cooling it is causing.
Nothing freezes (the frost exception in `domain.control_decision.decide()` still
applies to a temperature-inferred window exactly as to a real one), but the zone
can stay switched off the entire winter with nobody able to see why from the
temperature curve alone, since every individual hold still looks like a
legitimate, bounded response to a fresh drop.

The fix is a second, independent limit on top of the hold: a **cap** on how long
one cumulative streak of suspicion may continue before detection is forced to
stand down regardless of what the temperature is currently doing.

**Second cross-review round, why the first version of the cap never actually
fired.** The first cap measured the streak's age off `zone_state.
window_open_since` -- the same clock the hold reads -- reasoning that this clock
"is never reset while a streak keeps re-triggering itself". That reasoning
missed exactly the noisy case its own threshold docstring already calls out:
`services/ingest.py::advance_zone_state` clears `window_open_since` on **every**
cycle the zone is not currently judged open, and a fresh re-check right at the
hold's boundary can flicker to "not detected" for a single noisy cycle even
while the room is, in fact, still cooling -- exactly the kind of single-sample
noise the reference-point fix above exists to tolerate on the *trigger* side,
but the hold's own re-check is a fresh evaluation each time and is not immune to
it. One such flicker used to reset `window_open_since`, and with it the entire
streak measurement, back to zero -- silently, every time, which is why a
reviewer replaying 20 runs of 420 simulated minutes of realistically noisy
cooling never saw the cap fire even once: every run hit at least one such
flicker long before 90 minutes accumulated.

The cap now measures its own, separate notion of "streak", tracked in
`zone_state.window_temp_drop_streak_started_at` and `zone_state.
window_temp_drop_last_detected_at`, deliberately decoupled from
`window_open_since` and from whether the zone is reported open this exact
cycle: a fresh detection extends the existing streak, rather than starting a
new one, as long as the **gap since the streak was last detected** is within
`window_temp_drop_gap_tolerance_minutes` (`temperature_detection_gap_within_
tolerance()` below) -- short enough to bridge exactly the single- or few-cycle
flicker described above, deliberately much shorter than the hold itself so it
never turns into a second hold of its own. `temperature_detection_cap_exceeded()`
then measures the streak's age off `window_temp_drop_streak_started_at` alone.
Once the cap (`window_temp_drop_max_suspected_minutes`, default 90 -- three
holds' worth, long enough that one drawn-out but genuine airing episode does
not trip it, short enough that a feedback loop cannot silently own the zone for
hours) is reached, `services/ingest.py` enters a **silence**: for
`window_temp_drop_silence_minutes` (default 60) afterwards,
`temperature_detection_still_silenced()` below forces the zone closed regardless
of any fresh drop, tracked in its own persisted deadline
(`zone_state.window_temp_drop_silence_until`) rather than reusing either clock
above -- silence has to keep blocking detection even though the zone itself is
not counted as open during it, and the streak bookkeeping is reset to a clean
slate the moment the cap fires, so whatever triggers next after the silence
starts counting from zero. An hour of actual, undisturbed control is long
enough for real heating to show whether the room still cools the way the
trigger threshold assumes, once it is no longer being switched off by the very
mechanism under test; if the zone is still genuinely losing heat through an
actually open window, ordinary hysteresis and (once the room falls far enough)
the frost exception keep answering that on their own during the silence,
exactly as they would for a zone with detection turned off altogether.

**The residual gap in the cap, stated plainly.** Tolerating a *short*
interruption is not the same as tolerating an unbounded one: if the gap between
two detected cycles genuinely exceeds `window_temp_drop_gap_tolerance_minutes`
-- a real recovery, or a run of noisy misses longer than the tolerance bridges
-- the streak is treated as over and a later re-trigger starts counting from
zero again. A room whose false triggers happen to be spaced further apart than
the tolerance, each briefly withholding heat and then genuinely recovering
enough to reset the gap, could in principle keep doing that indefinitely
without ever reaching the cap. This is accepted rather than solved: closing it
completely would mean either a much longer tolerance (which starts merging
genuinely separate episodes together) or tracking total suspected time across
unrelated episodes forever (which no longer describes "one streak" at all).
Sixty minutes of silence and ninety of cap, like the threshold and the hold
above, are reasoned choices rather than measured ones, and every figure here is
adjustable with bounds in `domain.plant_settings.WINDOW_TEMP_DROP_LIMITS`.

**Third cross-review round: this gap was prose, not a test.** A reviewer
replayed it with realistic five-minute polling: trigger, a full hold, a
15-minute genuine recovery -- just over the ten-minute default tolerance --
trigger again, repeated across many hours. The cap never fired, and the zone
still read open for the majority of that time, since every recovery restarts
the streak at zero. The reviewer judged the trade-off itself acceptable
(closing it fully would cost exactly what the paragraph above says it would),
but pointed out the difference from the short-history gap above: that one is
anchored by its own test; this one was not, and an unrelated future change
could quietly make it worse without anything noticing.
`tests/test_window_temperature_drop.py::
test_a_recovery_just_over_the_tolerance_lets_every_streak_restart` now pins
the exact shape of this trade-off down as a passing test, the same way the
short-history gap already is, rather than leaving it only in this paragraph.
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
# below) produced it -- closes the class of "N simultaneous outliers" rather
# than chasing it one outlier at a time. See the module docstring's "two
# simultaneous outliers" section for the full derivation. Anchored to a value
# this codebase already committed to: `domain.plant_settings.WINDOW_TEMP_DROP_LIMITS`
# bounds the operator's own configurable threshold at 5.0 K, already
# documented there as beyond what an ordinary same-window event could
# plausibly show. 6.0 K sits one Kelvin above that entire configurable range
# -- never masking a threshold an operator may actually set, while still
# rejecting a reading that claims to be more severe than the feature's own
# most sensitive setting.
WINDOW_TEMP_DROP_MAX_PLAUSIBLE_DROP_K = Decimal("6.0")

# How long a temperature-triggered suspicion is trusted without a fresh drop before
# it automatically lapses -- see the module docstring's "Ending the suspicion"
# section for why a bounded hold is the only sound release available here. Chosen
# to match the same order of magnitude as `setting.window_alarm_open_minutes`'s
# "Stoßlüften" assumption (30 minutes) elsewhere in this codebase, for the same
# reason: long enough that an ordinary, deliberate airing does not lapse and
# silently resume heating against an actually open window mid-airing; short enough
# that a false trigger does not withhold heat for the rest of the day. Bounds in
# `domain.plant_settings.WINDOW_TEMP_DROP_LIMITS`.
WINDOW_TEMP_DROP_HOLD_MINUTES = 30

# How long a gap between two detected cycles is still tolerated as "the same
# streak continuing" rather than "a new one starting" -- see the module
# docstring's "why the first version of the cap never actually fired" section.
# Deliberately much shorter than the hold above: this only needs to bridge a
# single noisy re-check flickering false at the hold's own boundary, not to
# grant a second, independent grace period of its own. Ten minutes comfortably
# covers a handful of consecutive missed cycles at any realistic control-cycle
# length while still being unmistakably shorter than the hold. Bounds in
# `domain.plant_settings.WINDOW_TEMP_DROP_LIMITS`.
WINDOW_TEMP_DROP_GAP_TOLERANCE_MINUTES = 10

# The hard cap on one cumulative streak of suspicion -- see the module
# docstring's "feedback loop" section for why the hold alone does not already
# bound this. Three holds' worth: long enough that a single genuine, drawn-out
# airing (open well past the usual few minutes of "Stoßlüften", but still one
# continuous episode) is not cut short by it; short enough that a feedback loop
# of the detection re-triggering off its own withheld heat cannot own the zone
# for hours unnoticed. Bounds in `domain.plant_settings.WINDOW_TEMP_DROP_LIMITS`.
WINDOW_TEMP_DROP_MAX_SUSPECTED_MINUTES = 90

# How long detection stands down once the cap above is reached, before it may
# trigger again at all -- see the module docstring's "feedback loop" section.
# An hour is long enough for ordinary control, running undisturbed, to show
# whether the room actually keeps cooling the way the threshold above assumes
# once it is no longer being switched off by detection itself; short enough that
# a zone genuinely affected by a lingering false trigger is re-evaluated well
# within the same day rather than needing a manual restart. Bounds in
# `domain.plant_settings.WINDOW_TEMP_DROP_LIMITS`.
WINDOW_TEMP_DROP_SILENCE_MINUTES = 60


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

    def value_at(moment: datetime) -> Decimal | None:
        index = bisect_right(times, moment) - 1
        if index < 0:
            return None
        if moment - times[index] > timedelta(minutes=WINDOW_TEMP_DROP_MAX_HOLD_MINUTES):
            return None
        return samples[index][1]

    def values(minutes_ago: int, count: int) -> list[Decimal]:
        found = (value_at(now - timedelta(minutes=minutes_ago + k)) for k in range(count))
        return [value for value in found if value is not None]

    before = values(window_minutes, WINDOW_TEMP_DROP_BASELINE_MINUTES)
    earlier = values(2 * window_minutes, WINDOW_TEMP_DROP_BASELINE_MINUTES)
    current = values(0, WINDOW_TEMP_DROP_CONFIRM_MINUTES + 1)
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


def temperature_detection_still_holding(
    window_open_since: datetime | None,
    now: datetime,
    *,
    hold_minutes: int = WINDOW_TEMP_DROP_HOLD_MINUTES,
) -> bool:
    """Whether a previously triggered temperature-based suspicion is still held.

    See the module docstring's "Ending the suspicion" section for why this bounded
    hold, rather than a recovery signal, is the release this module uses.
    `window_open_since` is the zone's own `window_open_since` clock
    (`zone_state.window_open_since`) -- shared with a real contact's episode
    tracking, since both mean exactly the same thing: since when the zone has
    counted as open. `None` (never opened, or the clock was just cleared) never
    holds.
    """
    if window_open_since is None:
        return False
    age_s = (now - window_open_since).total_seconds()
    return age_s < hold_minutes * 60


def temperature_detection_gap_within_tolerance(
    last_detected_at: datetime | None,
    now: datetime,
    *,
    gap_tolerance_minutes: int = WINDOW_TEMP_DROP_GAP_TOLERANCE_MINUTES,
) -> bool:
    """Whether a fresh detection continues the existing cumulative streak.

    See the module docstring's "why the first version of the cap never
    actually fired" section: a streak's cumulative age is tracked off its own
    clock (`zone_state.window_temp_drop_streak_started_at`), extended rather
    than restarted as long as the gap since it was last actually detected
    (`last_detected_at`, `zone_state.window_temp_drop_last_detected_at`) is
    within this tolerance. `None` (never detected yet) is never within
    tolerance -- there is no streak yet to continue.
    """
    if last_detected_at is None:
        return False
    gap_s = (now - last_detected_at).total_seconds()
    return gap_s <= gap_tolerance_minutes * 60


def temperature_detection_cap_exceeded(
    streak_started_at: datetime | None,
    now: datetime,
    *,
    max_suspected_minutes: int = WINDOW_TEMP_DROP_MAX_SUSPECTED_MINUTES,
) -> bool:
    """Whether one cumulative streak of suspicion has run for too long.

    See the module docstring's "feedback loop" section for why the hold above
    is not, on its own, a bound on this. `streak_started_at` is the streak's
    own clock (`zone_state.window_temp_drop_streak_started_at`) -- deliberately
    not `window_open_since`, which the reported window state and the hold both
    read and which gets cleared on every cycle the zone is not currently judged
    open (see `temperature_detection_gap_within_tolerance` for why that clock
    cannot also serve the cap). `None` never exceeds the cap: nothing has been
    running yet for it to measure.
    """
    if streak_started_at is None:
        return False
    age_s = (now - streak_started_at).total_seconds()
    return age_s >= max_suspected_minutes * 60


def temperature_detection_still_silenced(
    silence_until: datetime | None,
    now: datetime,
) -> bool:
    """Whether detection is still standing down after the cap was last reached.

    `silence_until` is `zone_state.window_temp_drop_silence_until`, set the
    moment the cap fires and read back every cycle afterwards until it lapses --
    its own clock, deliberately not `window_open_since`: silence must keep
    blocking detection even though the zone itself no longer counts as open
    during it, which `window_open_since` alone could not express. `None` (never
    silenced, or the silence already lapsed and was cleared) is never silenced.
    """
    return silence_until is not None and now < silence_until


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
