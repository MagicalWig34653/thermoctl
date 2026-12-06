"""Pure PI and window functions for the optional per-zone PI controller (Beta).

This module builds the pure PI and window functions as their own step, ahead of wiring
them into the control loop. Nothing here is wired to
`thermoctl.domain.control_decision.decide()` yet -- that is a separate, later task. The
existing 2.376-line state-table test therefore stays the exhaustive specification of
the precedence chain for `pi_enabled=False`, unaffected by this module.

Purity (CLAUDE.md's ban on hidden state): every function here takes its previous state
and every input value as an argument, and returns the new state and its result as a
value. No clock, no database, no globals, no mutation of the arguments (every
dataclass is frozen). The caller -- eventually `services/shadow_run.py` -- owns the
actual `ControllerState` row and decides when to call which function below:

- A cycle where PI's own rules govern (nothing overrides it): `pi_cycle()`.
- A cycle where an *earlier* precedence rule already decided the outcome and PI must
  not accumulate anything for it (window open, frost protection, sensor failure, a
  running valve-protection cycle, or a corrupted/missing PI state, or the moment a
  dry run turns armed): `reset_pi_state()`, with the reason code that names the rule.
  It resets the modulator and hold time and *carries the integral over* (frozen, not
  integrated); only `integral_expired_without_heating()` drops it (> 24 h without
  heating).
  A caller does **not** need a separate function for "override begins/ends" or
  "boost begins/ends" -- see the module docstring of `pi_cycle()` for why those are
  already covered by the ordinary setpoint-context reset in `pi_cycle()` itself.

Section 3's schaltspiel calculation is why `pi_min_on_seconds` / `pi_min_off_seconds`
are *soft* minimums here, unlike `min_on_seconds` / `min_off_seconds` in
`control_decision.py`, which stay hard. See `window_modulate()`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal

from thermoctl.domain.thermostat_mode import switches

# --- Fixed by the spec (section 3): the window length is deliberately not a third
# tuning parameter, and the remainder's bound matches it exactly. ---
WINDOW_SECONDS = 900
REMAINDER_LIMIT_S = Decimal(900)

# The activation ceiling from section 3: "PI darf nur aktiviert werden, wenn der
# Regelzyklus höchstens 60 Sekunden ... ist."
MAX_CONTROL_CYCLE_SECONDS = 60

# Impulsschutz C (Karte 87E5B330): ab so viel über dem Soll startet kein Impuls mehr.
PULSE_GUARD_SURPLUS_K = Decimal("0.1")

# --- Reset reasons -- one per row of section 4's table that resets PI state, plus
# the two housekeeping cases from section 2 (context change, time gap) and the
# arming/invalid-state case from section 4's closing paragraph. Whoever persists
# these values keeps them stable: they are diagnosis, read by people. ---
RESET_REASON_WINDOW_OPEN = "fenster_offen"
RESET_REASON_FROST = "frostschutz"
RESET_REASON_SENSOR_FAILURE = "sensorausfall"
RESET_REASON_VALVE_PROTECTION = "ventilschutz"
# No longer produced (a context change resets nothing since 2026-11); kept so that
# rows written earlier still show a readable reason in the protocol.
RESET_REASON_CONTEXT_CHANGE = "sollwertkontext_wechsel"
RESET_REASON_TIME_GAP = "zeitluecke"
RESET_REASON_ARMING = "scharfschaltung"
RESET_REASON_INVALID_STATE = "ungueltiger_zustand"
# The one reset left that drops a stored integral: more than `NO_HEATING_RESET_AFTER`
# without any heating (see `integral_expired_without_heating()`).
RESET_REASON_NO_HEATING = "keine_heizaktivitaet_24h"

# Decision of the project owner (2026-11): window, frost protection, sensor failure,
# valve protection and a restart/update carry the integral over instead of clearing
# it; it is cleared only after this long without any heating.
NO_HEATING_RESET_AFTER = timedelta(hours=24)

# Manueller Eingriff eines Verwalters (`domain/pi_intervention`), im Schaltprotokoll der Grund
# des Zyklus, der ihn übernommen hat.
RESET_REASON_MANUAL_RESET = "manuell_reset"
RESET_REASON_MANUAL_SET = "manuell_gesetzt"

# --- What happened to the integrator this cycle (section 4's "Integrator" column). ---
INTEGRATOR_CONTINUE = "weiter"
INTEGRATOR_HOLD = "angehalten"
INTEGRATOR_RESET = "zurueckgesetzt"
# Nur durch den manuellen Eingriff "I setzen": der Wert wurde auf Anweisung gesetzt.
INTEGRATOR_SET = "gesetzt"

# --- Why the modulator's on/off output is what it is this cycle. ---
MODULATOR_REASON_REGULAR = "regulaer"
MODULATOR_REASON_HELD = "gehalten_mindestdauer"
MODULATOR_REASON_TASTGRAD_VORRANG = "pi_tastgrad_vorrang"
# Impulsschutz C (Karte 87E5B330): Raum mindestens `surplus_block_k` über dem Soll.
MODULATOR_REASON_SURPLUS_BLOCK = "pi_ueber_soll"


def _clamp01(value: Decimal) -> Decimal:
    return max(Decimal(0), min(Decimal(1), value))


def _clamp_remainder(value: Decimal) -> Decimal:
    return max(-REMAINDER_LIMIT_S, min(REMAINDER_LIMIT_S, value))


def window_start_for(now: datetime) -> datetime:
    """Floors `now` to the enclosing 15-minute UTC boundary (section 3).

    `now` must be timezone-aware. The spec fixes the window to UTC quarter-hours
    deliberately -- not to the zone's local time -- so a summer-time change never
    moves the boundary.
    """
    if now.tzinfo is None:
        raise ValueError("now muss zeitzonenbewusst sein.")
    minute = (now.minute // 15) * 15
    return now.replace(minute=minute, second=0, microsecond=0)


# --------------------------------------------------------------------------- #
# Section 2 -- the PI arithmetic itself.
# --------------------------------------------------------------------------- #


def pi_dt(
    *,
    previous_evaluated_at: datetime | None,
    now: datetime,
    expected_cycle_seconds: int,
) -> Decimal | None:
    """The elapsed time to integrate over, or `None` if it must not be integrated.

    Section 2, third paragraph: `dt <= 0`, a gap of more than two expected cycles, or
    no previous evaluation at all (missing state) all mean the same thing -- a service
    outage must not retroactively become an hours-long control deviation. When this
    returns `None`, `pi_cycle()` does not integrate: it restarts the modulator with
    `RESET_REASON_TIME_GAP` but *freezes* the integral (only a missing previous
    evaluation leaves nothing to freeze, so I stays 0 there).
    """
    if previous_evaluated_at is None:
        return None
    dt = Decimal(str((now - previous_evaluated_at).total_seconds()))
    if dt <= 0:
        return None
    if dt > 2 * expected_cycle_seconds:
        return None
    return dt


def pi_arithmetic(
    *,
    integral: Decimal,
    error_k: Decimal,
    dt_seconds: Decimal,
    gain_per_k: Decimal,
    integral_time_minutes: Decimal,
    surplus_decay_factor: Decimal = Decimal(1),
    integral_separation_k: Decimal = Decimal(0),
    feedforward_duty: Decimal = Decimal(0),
) -> tuple[Decimal, Decimal]:
    """One PI step: `(u, neuer Integralanteil)` (section 2).

    `dt_seconds` must already be a validated, positive duration -- callers get that
    from `pi_dt()`. Conditional integration is the first anti-windup guard: once `u`
    is exactly saturated (0 or 1) *and* the error still pushes further into the same
    saturation, the integral is frozen rather than driven further past the bound it
    is already clamped to; in the opposite direction it is free to unwind.

    `surplus_decay_factor` (0..1, default 1 = unchanged) scales every *negative*
    integral increment, i.e. unwinding while the room is above the setpoint (`e < 0`).
    With 0 the integral is kept at a surplus (sun heating the room does not erase the
    heating demand the room will have again at night); with 1 it unwinds as before.
    It scales only the free unwinding: the lock at `u = 0` above stays as it is. A
    value outside 0..1 is clamped, a negative one would turn unwinding into winding up.

    `integral_separation_k` (default 0 = off) is integral separation: with a value
    above 0 and `e > k` (strictly, signed: far *below* the setpoint, never a surplus)
    the integral is frozen -- neither raised nor unwound -- because a large error that
    the plant delay has not yet answered would only wind it up (it overshoots when the
    setpoint is reached). From `e <= k` on it integrates as before.
    """
    u_before = _clamp01(gain_per_k * error_k + integral + feedforward_duty)
    stuck_high = u_before == 1 and error_k > 0
    stuck_low = u_before == 0 and error_k < 0
    separated = integral_separation_k > 0 and error_k > integral_separation_k
    if stuck_high or stuck_low or separated:
        new_integral = integral
    else:
        ti_seconds = integral_time_minutes * 60
        increment = (gain_per_k / ti_seconds) * error_k * dt_seconds
        if error_k < 0:
            increment = increment * _clamp01(surplus_decay_factor)
        new_integral = _clamp01(integral + increment)
    u = _clamp01(gain_per_k * error_k + new_integral + feedforward_duty)
    return u, new_integral


# --------------------------------------------------------------------------- #
# Section 3 -- the window modulator: duty cycle to on/off decision.
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ModulatorState:
    """The window modulator's own persisted state (part of section 5's field list)."""

    on: bool
    held_for_s: int | None
    remainder_s: Decimal
    window_start: datetime | None
    frozen_duty: Decimal | None


NEUTRAL_MODULATOR_STATE = ModulatorState(
    on=False,
    held_for_s=None,
    remainder_s=Decimal(0),
    window_start=None,
    frozen_duty=None,
)


@dataclass(frozen=True)
class ModulatorResult:
    on: bool
    state: ModulatorState
    switched: bool
    reason_code: str
    integrator_action: str


def _held_after(held_for_s: int | None, dt_seconds: Decimal) -> int:
    increment = int(dt_seconds)
    return increment if held_for_s is None else held_for_s + increment


def window_modulate(
    state: ModulatorState,
    *,
    now: datetime,
    u_raw: Decimal,
    dt_seconds: Decimal,
    pi_min_on_seconds: int,
    pi_min_off_seconds: int,
    error_k: Decimal | None = None,
    surplus_block_k: Decimal | None = None,
    live_duty: bool = False,
    pulse_credit: bool = False,
) -> ModulatorResult:
    """One regular modulator cycle (section 3).

    The duty cycle is frozen at the start of each 15-minute UTC window and held for
    its whole length; only the *distribution* of on/off pulses within the window
    reacts every cycle, via the signed remainder. The PI minimum durations
    (`pi_min_on_seconds` / `pi_min_off_seconds`) hold the current state by default --
    "grundsätzlich bis zum passenden PI-Wert" -- but they are a soft minimum, not a
    hard one: two situations override the hold and switch immediately, tagged
    `pi_tastgrad_vorrang`:

    1. The frozen duty is exactly 0 while the actuator is on, or exactly 1 while it
       is off -- the actuator must not stay in a state the duty forbids entirely.
    2. Holding the current state this cycle would push the remainder past its
       [-900, 900] bound -- the bound exists so a blocked minimum duration cannot
       accumulate an unlimited heating-time debt (section 3, "Verworfen und schlecht
       lösbar").

    Once the minimum duration is satisfied, the remainder's sign decides: positive
    favours on, non-positive favours off (the spec's explicit tie-break, "bei
    gleichem Betrag gewinnt Aus"). That is a regular switch, not a `pi_tastgrad_vorrang`
    one -- the minimum duration was never in the way.

    Impulsschutz C (`surplus_block_k`, `None` = aus): liegt der Raum mindestens so
    viel über dem Soll (`error_k <= -surplus_block_k`), startet kein Impuls, ein
    laufender endet nach seiner Mindestdauer, und ein positiver Fensterrest verfällt
    -- sonst käme der Vorschuss später als Nachhol-Impuls heraus. `u = 1` bleibt
    absolut (die Schutzregel oben geht vor).

    Impulsschutz A (`live_duty`, Standard aus): statt des am Fensteranfang
    eingefrorenen Tastgrads gilt der dieses Zyklus; `frozen_duty` trägt dann den
    aktuellen Wert. Ohne die Regel heizt ein Fenster, das kalt begann, mit seinem
    Anfangswert weiter, obwohl der Raum inzwischen warm ist.

    Impulsschutz B (`pulse_credit`, Standard aus): ein *neuer* Impuls startet erst,
    wenn der Fensterrest -- die geschuldete Heizzeit -- die Mindest-Impulslänge deckt
    (höchstens die Restgrenze von 900 s). Ohne die Regel startet schon ein Rest von
    wenigen Sekunden einen ganzen Mindestimpuls; bei kleinem Tastgrad heizt der Regler
    so Zeit vor, die der Raum noch gar nicht verlangt hat. Der Mittelwert bleibt gleich
    (der Impuls kommt später, nicht seltener), ein laufender Impuls wird nicht gekürzt.
    """
    if not Decimal(0) <= u_raw <= Decimal(1):
        raise ValueError("u_raw muss zwischen 0 und 1 liegen.")
    if dt_seconds <= 0:
        raise ValueError("dt_seconds muss positiv sein.")

    boundary = window_start_for(now)
    if live_duty or state.window_start != boundary or state.frozen_duty is None:
        working = replace(state, window_start=boundary, frozen_duty=u_raw)
    else:
        working = state
    duty = working.frozen_duty
    assert duty is not None

    required_min = pi_min_on_seconds if working.on else pi_min_off_seconds
    below_min = working.held_for_s is not None and working.held_for_s < required_min

    def settle(on: bool, *, reason: str, forgive_credit: bool = False) -> ModulatorResult:
        switched = on != working.on
        on_seconds = dt_seconds if on else Decimal(0)
        remainder = _clamp_remainder(working.remainder_s + duty * dt_seconds - on_seconds)
        if forgive_credit:
            remainder = min(remainder, Decimal(0))
        held = int(dt_seconds) if switched else _held_after(working.held_for_s, dt_seconds)
        new_state = ModulatorState(
            on=on,
            held_for_s=held,
            remainder_s=remainder,
            window_start=working.window_start,
            frozen_duty=working.frozen_duty,
        )
        integrator_action = (
            INTEGRATOR_HOLD if (not switched and reason == MODULATOR_REASON_HELD)
            else INTEGRATOR_CONTINUE
        )
        return ModulatorResult(
            on=on,
            state=new_state,
            switched=switched,
            reason_code=reason,
            integrator_action=integrator_action,
        )

    # u=0 and u=1 are absolute, not just a one-off nudge when the state first
    # contradicts them (section 3: "u = 0 bleibt aus und u = 1 bleibt ein"). Without
    # this the ordinary tie-break below ("bei gleichem Betrag gewinnt Aus") would flip
    # a u=1 zone back off the very cycle its remainder first settles at exactly 0.
    if duty == 1 or duty == 0:
        target = duty == 1
        if target != working.on:
            reason = MODULATOR_REASON_TASTGRAD_VORRANG if below_min else MODULATOR_REASON_REGULAR
        else:
            reason = MODULATOR_REASON_REGULAR
        return settle(target, reason=reason)

    surplus = (
        surplus_block_k is not None
        and error_k is not None
        and error_k <= -surplus_block_k
    )
    if surplus and not (working.on and below_min):
        return settle(False, reason=MODULATOR_REASON_SURPLUS_BLOCK, forgive_credit=True)

    if below_min:
        on_seconds = dt_seconds if working.on else Decimal(0)
        projected = working.remainder_s + duty * dt_seconds - on_seconds
        if projected > REMAINDER_LIMIT_S or projected < -REMAINDER_LIMIT_S:
            return settle(not working.on, reason=MODULATOR_REASON_TASTGRAD_VORRANG)
        return settle(working.on, reason=MODULATOR_REASON_HELD)

    if pulse_credit and not working.on:
        wants_on = working.remainder_s >= min(Decimal(pi_min_on_seconds), REMAINDER_LIMIT_S)
    else:
        wants_on = working.remainder_s > 0
    return settle(wants_on, reason=MODULATOR_REASON_REGULAR)


# --------------------------------------------------------------------------- #
# Section 5 -- the combined PI state, and reset/orchestration on top of it.
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class PiState:
    """The zone's PI operating state -- an input and an output, never held anywhere.

    Mirrors section 5's field list (integral, last evaluated timestamp, setpoint
    context key, the modulator's own fields, last reset reason) plus
    `awaiting_boundary_until`, which implements the "decide with hysteresis until the
    next full window boundary" rule from section 4's closing paragraph without giving
    the modulator itself a notion of "not yet armed".
    """

    integral: Decimal
    last_evaluated_at: datetime | None
    setpoint_context_key: str | None
    modulator: ModulatorState
    awaiting_boundary_until: datetime | None
    last_reset_reason: str | None


NEUTRAL_PI_STATE = PiState(
    integral=Decimal(0),
    last_evaluated_at=None,
    setpoint_context_key=None,
    modulator=NEUTRAL_MODULATOR_STATE,
    awaiting_boundary_until=None,
    last_reset_reason=None,
)


def reset_pi_state(
    reason: str,
    *,
    now: datetime | None = None,
    await_next_boundary: bool = False,
    integral: Decimal = Decimal(0),
) -> PiState:
    """"Zurücksetzen" from section 4: remainder = 0, no adopted duty, no hold time
    -- and `I` taken over from `integral` (clamped to [0, 1]; default 0 = the
    classic reset, used only where nothing is stored).

    Since the owner's decision of 2026-11 the callers pass the stored integral here:
    these gates reset the modulator, never the integral (the integral is not
    integrated meanwhile, only carried). Dropping it is
    `integral_expired_without_heating()`'s job alone.

    Callers use this directly -- not `pi_cycle()` -- for every precedence rule whose
    own decision already governs `heating` and that must not let PI accumulate
    anything meanwhile: window open (`RESET_REASON_WINDOW_OPEN`, including the resume
    delay -- both are "window open" for this purpose, since the resume wait is not a
    setpoint change), frost protection (`RESET_REASON_FROST`), sensor failure
    (`RESET_REASON_SENSOR_FAILURE`), and a valve-protection run
    (`RESET_REASON_VALVE_PROTECTION`) -- the caller calls this every cycle the run is
    active: the modulator stays neutral throughout, not just on the first cycle, while
    the integral is carried unchanged ("während des Laufs bei null halten" no longer
    applies to it since 2026-11).

    `await_next_boundary=True` is for the arming transition (dry run to armed) and
    for a missing or corrupted PI state, both `RESET_REASON_ARMING` /
    `RESET_REASON_INVALID_STATE`: "Bis zur nächsten vollständigen Fenstergrenze
    entscheidet nach diesem Übergang die Hysterese." It requires `now`, so the
    returned state can compute *which* boundary is next.
    """
    awaiting = None
    if await_next_boundary:
        if now is None:
            raise ValueError("await_next_boundary braucht `now`.")
        awaiting = window_start_for(now) + timedelta(seconds=WINDOW_SECONDS)
    return PiState(
        integral=_clamp01(integral),
        last_evaluated_at=now,
        setpoint_context_key=None,
        modulator=NEUTRAL_MODULATOR_STATE,
        awaiting_boundary_until=awaiting,
        last_reset_reason=reason,
    )


def integral_expired_without_heating(
    *,
    now: datetime,
    last_heating_at: datetime | None,
    earliest_decision_at: datetime | None,
    heating_now: bool,
) -> bool:
    """Whether the stored integral is dropped: more than `NO_HEATING_RESET_AFTER`
    without heating.

    `last_heating_at` is the newest decision that wanted heating. Without one, the
    reference is `earliest_decision_at` (the zone's oldest remaining decision): a
    zone whose whole retained history shows no heating for over 24 h has not heated
    for over 24 h -- this also holds when old heating rows were purged by retention.
    With no history at all (a new zone) there is nothing to drop. Heating in this
    very cycle (`heating_now`) always keeps the integral.
    """
    if heating_now:
        return False
    reference = last_heating_at if last_heating_at is not None else earliest_decision_at
    if reference is None:
        return False
    return now - reference > NO_HEATING_RESET_AFTER


@dataclass(frozen=True)
class PiCycleInput:
    now: datetime
    error_k: Decimal
    setpoint_context_key: str
    expected_cycle_seconds: int
    gain_per_k: Decimal
    integral_time_minutes: Decimal
    pi_min_on_seconds: int
    pi_min_off_seconds: int
    # Optional rules, all with defaults that reproduce the earlier behaviour exactly.
    surplus_decay_factor: Decimal = Decimal(1)
    integral_separation_k: Decimal = Decimal(0)
    feedforward_duty: Decimal = Decimal(0)
    # Impulsschutz (Karte 87E5B330), `None`/`False` = aus: siehe `window_modulate()`.
    surplus_block_k: Decimal | None = None
    live_duty: bool = False
    pulse_credit: bool = False


@dataclass(frozen=True)
class PiCycleOutput:
    state: PiState
    pi_available: bool
    heating: bool | None
    duty_raw: Decimal | None
    reason_code: str | None
    integrator_action: str
    # Whether the modulator's on/off output flipped *this* cycle -- lets a caller
    # that persists "timestamp of the last switch" separately from the modulator's
    # own `held_for_s` (see `ModulatorState`) tell a genuine flip apart from an
    # ordinary continuing cycle, without reaching into `window_modulate()` itself.
    # `False` whenever no modulator run happened this cycle (awaiting a window
    # boundary, or a time gap/context reset that only resets state).
    switched: bool
    # The feed-forward share that went into `duty_raw` (0 if none, and 0 in cycles
    # that computed no duty). `duty_raw` itself includes it.
    feedforward_duty: Decimal = Decimal(0)


def pi_cycle(state: PiState, cycle: PiCycleInput) -> PiCycleOutput:
    """One regular PI cycle -- everything that is *not* one of section 4's
    suppressing rules (those go through `reset_pi_state()` directly, see there).

    A change of the setpoint context (schedule mode switch, start or end of an
    override/boost, other override temperature, start or end of a vacation) does
    **not** reset anything: the project owner's decision of 2026-11 supersedes
    section 2's former "jede Änderung des wirksamen Sollwertkontexts setzt zurück".
    The old reset dropped the integral to 0 although the room still needed it
    (observed: 3-6 h below setpoint afterwards). The caller still forms
    `cycle.setpoint_context_key` from the origin and identity of the effective
    setpoint; this function only stores the new key. Integral, modulator (window
    remainder, frozen duty, running phase and its hold time) carry on unchanged, so
    the minimum-duration invariant cannot be undermined by a context change. The
    integral stays bounded by the anti-windup clamp, whatever the new setpoint.
    What still resets the modulator lives elsewhere: section 4's gates
    (`reset_pi_state()`), restart/invalid state, and the time gap below -- none of
    them drops the integral; only the 24 h rule does
    (`integral_expired_without_heating()`).
    """
    if state.awaiting_boundary_until is not None and cycle.now < state.awaiting_boundary_until:
        return PiCycleOutput(
            state=replace(state, last_evaluated_at=cycle.now),
            pi_available=False,
            heating=None,
            duty_raw=None,
            reason_code=state.last_reset_reason,
            integrator_action=INTEGRATOR_HOLD,
            switched=False,
        )

    base = state
    base = replace(base, setpoint_context_key=cycle.setpoint_context_key)

    dt = pi_dt(
        previous_evaluated_at=base.last_evaluated_at,
        now=cycle.now,
        expected_cycle_seconds=cycle.expected_cycle_seconds,
    )
    if dt is None:
        # Zeitlücke (Entscheidung des Projektinhabers nach dem Vorfall 2026-11-09):
        # der Integralanteil wird *eingefroren*, nicht verworfen -- es wird weder
        # über die Lücke integriert noch zurückgesetzt. Modulator, Fensterrest und
        # eingefrorener Tastgrad beginnen neu, ein Fenster kann die Lücke nicht
        # überdauern. Ohne vorherige Auswertung gibt es nichts einzufrieren.
        new_state = replace(
            reset_pi_state(RESET_REASON_TIME_GAP, now=cycle.now),
            setpoint_context_key=cycle.setpoint_context_key,
        )
        integrator_action = INTEGRATOR_RESET
        if base.last_evaluated_at is not None:
            new_state = replace(new_state, integral=base.integral)
            integrator_action = INTEGRATOR_HOLD
        return PiCycleOutput(
            state=new_state,
            pi_available=False,
            heating=None,
            duty_raw=None,
            reason_code=RESET_REASON_TIME_GAP,
            integrator_action=integrator_action,
            switched=False,
        )

    u, new_integral = pi_arithmetic(
        integral=base.integral,
        error_k=cycle.error_k,
        dt_seconds=dt,
        gain_per_k=cycle.gain_per_k,
        integral_time_minutes=cycle.integral_time_minutes,
        surplus_decay_factor=cycle.surplus_decay_factor,
        integral_separation_k=cycle.integral_separation_k,
        feedforward_duty=cycle.feedforward_duty,
    )
    modulator_result = window_modulate(
        base.modulator,
        now=cycle.now,
        u_raw=u,
        dt_seconds=dt,
        pi_min_on_seconds=cycle.pi_min_on_seconds,
        pi_min_off_seconds=cycle.pi_min_off_seconds,
        error_k=cycle.error_k,
        surplus_block_k=cycle.surplus_block_k,
        live_duty=cycle.live_duty,
        pulse_credit=cycle.pulse_credit,
    )
    integral_for_state = (
        base.integral
        if modulator_result.integrator_action == INTEGRATOR_HOLD
        else new_integral
    )
    new_state = PiState(
        integral=integral_for_state,
        last_evaluated_at=cycle.now,
        setpoint_context_key=cycle.setpoint_context_key,
        modulator=modulator_result.state,
        awaiting_boundary_until=None,
        last_reset_reason=base.last_reset_reason,
    )
    return PiCycleOutput(
        state=new_state,
        pi_available=True,
        heating=modulator_result.on,
        duty_raw=u,
        reason_code=modulator_result.reason_code,
        integrator_action=modulator_result.integrator_action,
        switched=modulator_result.switched,
        feedforward_duty=cycle.feedforward_duty,
    )


# --------------------------------------------------------------------------- #
# Section 3 / "Feststehender Zuschnitt" -- eligibility.
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ActuatorProfile:
    """What `pi_eligible()` needs to know about one of a zone's assigned actuators.

    Deliberately not a database row -- the caller builds this from
    `domain.switch_commands.switch_commands()` /
    `domain.switch_commands.thermostat_commands()` plus the `thermostat_mode` on
    the zone-device assignment, keeping this module free of any session or model
    import (see `tests/test_architecture.py`).
    """

    thermostat_mode: str
    has_switch_capability: bool
    has_thermostat_capability: bool


@dataclass(frozen=True)
class PiEligibility:
    eligible: bool
    reason: str


def pi_eligible(
    actuators: Sequence[ActuatorProfile],
    *,
    control_cycle_seconds: int,
    pi_min_on_seconds: int,
    pi_min_off_seconds: int,
) -> PiEligibility:
    """Whether a zone may use PI at all ("Feststehender Zuschnitt" and section 3).

    Device-accurate, not zone-wide -- the project owner runs one room with a
    self-regulating thermostatic valve *and* a Meross switch, and wants PI to govern
    the switch alone. `domain/switch_commands.py` already draws that line for us:

    - A valve outside the `controlled` mode (`self_regulating` or `reading_only`, see
      `ZoneDevice.thermostat_mode` and `domain/thermostat_mode.py`) never receives an
      on/off command, whatever capabilities it declares -- `switch_commands()` and
      `thermostat_commands()` both filter it out (`ZoneDevice.thermostat_mode == controlled`
      in each query). It only ever gets a setpoint (`self_regulating`) or just the actual value
      (`reading_only`), from `domain/self_regulating.py`, a path PI's `heating` decision
      never reaches. Such an actuator is therefore skipped here: it neither excludes the
      zone nor counts toward the "at least one switch actuator" requirement below.
    - An actuator that is **not** self-regulating but carries the `thermostat`
      capability is consumed by `thermostat_commands()`, which turns `heating` into
      a setpoint jump -- exactly the fast on/off taktung PI must not feed it. Such a
      zone stays excluded outright, regardless of what else is assigned to it.
    - An actuator that is neither self-regulating nor carries `switch` is a
      misconfigured actuator slot and excludes the zone the same way, not silently.
    - The zone still needs **at least one** ordinary (non-self-regulating) switch
      actuator -- that is the only kind of device PI's decision can actually reach.

    The control-cycle bound is section 3's activation condition: PI only makes sense
    when the cycle can resolve to its own minimum durations without a third parameter.
    """
    if not actuators:
        return PiEligibility(False, "Kein gewöhnlicher Schaltaktor zugeordnet.")
    has_ordinary_switch = False
    for actuator in actuators:
        if not switches(actuator.thermostat_mode):
            # Never reaches switch_commands() or thermostat_commands() -- see the
            # docstring above. Neither excludes the zone nor satisfies the
            # "at least one switch actuator" requirement.
            continue
        if actuator.has_thermostat_capability:
            return PiEligibility(
                False, "Ein Gerät mit der Fähigkeit 'thermostat' ist der Zone zugeordnet."
            )
        if not actuator.has_switch_capability:
            return PiEligibility(
                False, "Ein Aktor ohne die Fähigkeit 'switch' ist der Zone zugeordnet."
            )
        has_ordinary_switch = True
    if not has_ordinary_switch:
        return PiEligibility(False, "Kein gewöhnlicher Schaltaktor zugeordnet.")
    if control_cycle_seconds <= 0:
        return PiEligibility(False, "Der Regelzyklus ist ungültig.")
    if control_cycle_seconds > MAX_CONTROL_CYCLE_SECONDS:
        return PiEligibility(
            False,
            f"Der Regelzyklus darf höchstens {MAX_CONTROL_CYCLE_SECONDS}s betragen.",
        )
    if control_cycle_seconds > pi_min_on_seconds or control_cycle_seconds > pi_min_off_seconds:
        return PiEligibility(
            False, "Der Regelzyklus ist länger als eine der PI-Mindestdauern."
        )
    return PiEligibility(True, "Die Zone erfüllt die Voraussetzungen für PI.")
