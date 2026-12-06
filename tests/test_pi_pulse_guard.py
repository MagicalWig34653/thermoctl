"""Impulsschutz der PI-Regelung (Karte 87E5B330, Wohnzimmer).

Befund: Der Regler gab Heizimpulse, obwohl der Raum schon am oder über dem Sollwert
lag. Drei Ursachen, je eine Regel, jede einzeln abschaltbar (Standard aus im
Domänenaufruf, damit `pi_cycle()` ohne die Schalter unverändert rechnet):

- C (`surplus_block_k`): Liegt der Raum mindestens so viel über dem Soll, startet kein
  neuer Impuls, und der aufgelaufene Heizzeit-Vorschuss verfällt.
- A (`live_duty`): Der Modulator rechnet mit dem Tastgrad *dieses* Zyklus statt mit dem
  am Fensteranfang eingefrorenen.
- B (`pulse_credit`): Ein Impuls startet erst, wenn die geschuldete Heizzeit
  (Fensterrest) die Mindest-Impulslänge deckt -- nicht schon bei jedem Rest über 0.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from thermoctl.domain.pi_control import (
    MODULATOR_REASON_HELD,
    MODULATOR_REASON_REGULAR,
    MODULATOR_REASON_SURPLUS_BLOCK,
    NEUTRAL_MODULATOR_STATE,
    ModulatorState,
    PiCycleInput,
    PiState,
    pi_cycle,
    window_modulate,
)

T0 = datetime(2026, 12, 1, 18, 0, tzinfo=UTC)
DT = Decimal(30)
GUARD = Decimal("0.1")


def _off_with_credit(remainder: str = "120", duty: str = "0.3") -> ModulatorState:
    return replace(
        NEUTRAL_MODULATOR_STATE,
        on=False,
        held_for_s=600,
        remainder_s=Decimal(remainder),
        window_start=T0,
        frozen_duty=Decimal(duty),
    )


# --------------------------------------------------------------------------- #
# C -- keine Impulse bei Ist >= Soll + 0,1 K
# --------------------------------------------------------------------------- #


class TestSurplusBlock:
    def test_without_the_rule_a_pulse_starts_above_the_setpoint(self) -> None:
        """Das Fehlverhalten selbst: 0,2 K über Soll, Rest positiv -> Impuls."""
        result = window_modulate(
            _off_with_credit(),
            now=T0 + timedelta(seconds=30),
            u_raw=Decimal("0.3"),
            dt_seconds=DT,
            pi_min_on_seconds=180,
            pi_min_off_seconds=60,
            error_k=Decimal("-0.2"),
        )
        assert result.on is True

    def test_no_pulse_starts_at_or_above_setpoint_plus_guard(self) -> None:
        for error in ("-0.1", "-0.2", "-1.5"):
            result = window_modulate(
                _off_with_credit(),
                now=T0 + timedelta(seconds=30),
                u_raw=Decimal("0.3"),
                dt_seconds=DT,
                pi_min_on_seconds=180,
                pi_min_off_seconds=60,
                error_k=Decimal(error),
                surplus_block_k=GUARD,
            )
            assert result.on is False, error
            assert result.reason_code == MODULATOR_REASON_SURPLUS_BLOCK
            # Kein Vorschuss, der später als Nachhol-Impuls herauskommt.
            assert result.state.remainder_s <= 0

    def test_just_below_the_guard_it_still_pulses(self) -> None:
        result = window_modulate(
            _off_with_credit(),
            now=T0 + timedelta(seconds=30),
            u_raw=Decimal("0.3"),
            dt_seconds=DT,
            pi_min_on_seconds=180,
            pi_min_off_seconds=60,
            error_k=Decimal("-0.09"),
            surplus_block_k=GUARD,
        )
        assert result.on is True
        assert result.reason_code == MODULATOR_REASON_REGULAR

    def test_a_running_pulse_keeps_its_minimum_then_ends(self) -> None:
        running = replace(
            _off_with_credit(),
            on=True,
            held_for_s=60,
        )
        held = window_modulate(
            running,
            now=T0 + timedelta(seconds=30),
            u_raw=Decimal("0.3"),
            dt_seconds=DT,
            pi_min_on_seconds=180,
            pi_min_off_seconds=60,
            error_k=Decimal("-0.3"),
            surplus_block_k=GUARD,
        )
        assert held.on is True
        assert held.reason_code == MODULATOR_REASON_HELD
        done = window_modulate(
            replace(running, held_for_s=180),
            now=T0 + timedelta(seconds=30),
            u_raw=Decimal("0.3"),
            dt_seconds=DT,
            pi_min_on_seconds=180,
            pi_min_off_seconds=60,
            error_k=Decimal("-0.3"),
            surplus_block_k=GUARD,
        )
        assert done.on is False
        assert done.reason_code == MODULATOR_REASON_SURPLUS_BLOCK

    def test_duty_one_still_heats(self) -> None:
        """u = 1 bleibt absolut (Schutzregel) -- auch ein Überschuss hält sie nicht auf."""
        result = window_modulate(
            _off_with_credit(duty="1"),
            now=T0 + timedelta(seconds=30),
            u_raw=Decimal(1),
            dt_seconds=DT,
            pi_min_on_seconds=180,
            pi_min_off_seconds=60,
            error_k=Decimal("-0.2"),
            surplus_block_k=GUARD,
        )
        assert result.on is True


def _cycle(now: datetime, error: str, **rules: Any) -> PiCycleInput:
    return PiCycleInput(
        now=now,
        error_k=Decimal(error),
        setpoint_context_key="tag",
        expected_cycle_seconds=30,
        gain_per_k=Decimal("0.5"),
        integral_time_minutes=Decimal(90),
        pi_min_on_seconds=180,
        pi_min_off_seconds=60,
        **rules,
    )


def _run_hour(error: str, **rules: Any) -> int:
    """Eine Stunde konstant `error`, Integral 0,25 + Vorsteuerung 0,15. Zählt Impulsstarts."""
    state = PiState(
        integral=Decimal("0.25"),
        last_evaluated_at=T0,
        setpoint_context_key="tag",
        modulator=NEUTRAL_MODULATOR_STATE,
        awaiting_boundary_until=None,
        last_reset_reason=None,
    )
    starts = 0
    for step in range(1, 121):
        out = pi_cycle(
            state,
            _cycle(
                T0 + timedelta(seconds=30 * step),
                error,
                feedforward_duty=Decimal("0.15"),
                surplus_decay_factor=Decimal(0),
                **rules,
            ),
        )
        if out.switched and out.heating:
            starts += 1
        state = out.state
    return starts


def test_pi_cycle_pulses_above_setpoint_without_the_rule() -> None:
    assert _run_hour("-0.2") > 0


def test_pi_cycle_never_starts_a_pulse_above_setpoint_with_the_rule() -> None:
    assert _run_hour("-0.2", surplus_block_k=GUARD) == 0


# --------------------------------------------------------------------------- #
# A -- aktueller Tastgrad statt des am Fensteranfang eingefrorenen
# --------------------------------------------------------------------------- #


def _starts_after_duty_drop(**rules: Any) -> int:
    """Fenster beginnt mit u = 0,6 (Raum kalt), dann fällt u auf 0,02 (Raum warm).

    Zählt die Impulsstarts in den folgenden zehn Zyklen (5 min) desselben Fensters.
    """
    state = replace(
        NEUTRAL_MODULATOR_STATE,
        on=False,
        held_for_s=600,
        remainder_s=Decimal(-20),
        window_start=T0,
        frozen_duty=Decimal("0.6"),
    )
    starts = 0
    for step in range(1, 11):
        result = window_modulate(
            state,
            now=T0 + timedelta(seconds=30 * step),
            u_raw=Decimal("0.02"),
            dt_seconds=DT,
            pi_min_on_seconds=180,
            pi_min_off_seconds=60,
            **rules,
        )
        if result.switched and result.on:
            starts += 1
        state = result.state
    return starts


class TestLiveDuty:
    def test_without_the_rule_the_latched_duty_keeps_pulsing(self) -> None:
        assert _starts_after_duty_drop() >= 1

    def test_with_the_rule_the_current_duty_decides(self) -> None:
        assert _starts_after_duty_drop(live_duty=True) == 0

    def test_the_stored_duty_is_the_current_one(self) -> None:
        result = window_modulate(
            _off_with_credit(duty="0.6"),
            now=T0 + timedelta(seconds=30),
            u_raw=Decimal("0.25"),
            dt_seconds=DT,
            pi_min_on_seconds=180,
            pi_min_off_seconds=60,
            live_duty=True,
        )
        assert result.state.frozen_duty == Decimal("0.25")
        # Fensterrest wächst mit dem aktuellen Tastgrad: 120 + 0,25 * 30 - 30 (Impuls).
        assert result.on is True
        assert result.state.remainder_s == Decimal("97.5")

    def test_pi_cycle_passes_the_rule_through(self) -> None:
        state = PiState(
            integral=Decimal("0.1"),
            last_evaluated_at=T0,
            setpoint_context_key="tag",
            modulator=_off_with_credit(duty="0.6"),
            awaiting_boundary_until=None,
            last_reset_reason=None,
        )
        out = pi_cycle(state, _cycle(T0 + timedelta(seconds=30), "0", live_duty=True))
        assert out.state.modulator.frozen_duty == out.duty_raw


# --------------------------------------------------------------------------- #
# B -- Impulsstart erst, wenn die geschuldete Heizzeit den Mindestimpuls deckt
# --------------------------------------------------------------------------- #


def _decide(remainder: str, duty: str = "0.1", **rules: Any) -> bool:
    return window_modulate(
        _off_with_credit(remainder=remainder, duty=duty),
        now=T0 + timedelta(seconds=30),
        u_raw=Decimal(duty),
        dt_seconds=DT,
        pi_min_on_seconds=180,
        pi_min_off_seconds=60,
        **rules,
    ).on


class TestPulseCredit:
    def test_without_the_rule_any_positive_remainder_starts_a_full_pulse(self) -> None:
        """3 s geschuldet, 180 s geheizt -- das Fehlverhalten bei kleinem Tastgrad."""
        assert _decide("3") is True

    def test_with_the_rule_a_pulse_waits_for_its_minimum_length(self) -> None:
        assert _decide("3", pulse_credit=True) is False
        assert _decide("179.9", pulse_credit=True) is False
        assert _decide("180", pulse_credit=True) is True

    def test_a_running_pulse_is_not_cut_by_the_rule(self) -> None:
        running = replace(
            _off_with_credit(remainder="20", duty="0.4"), on=True, held_for_s=240
        )
        result = window_modulate(
            running,
            now=T0 + timedelta(seconds=30),
            u_raw=Decimal("0.4"),
            dt_seconds=DT,
            pi_min_on_seconds=180,
            pi_min_off_seconds=60,
            pulse_credit=True,
        )
        assert result.on is True

    def test_average_heating_time_is_kept(self) -> None:
        """Kein Heizbedarf geht verloren: über 3 h bleibt die Einschaltzeit bei u * t."""

        def on_seconds(**rules: Any) -> int:
            state = NEUTRAL_MODULATOR_STATE
            total = 0
            for step in range(1, 361):
                result = window_modulate(
                    state,
                    now=T0 + timedelta(seconds=30 * step),
                    u_raw=Decimal("0.1"),
                    dt_seconds=DT,
                    pi_min_on_seconds=180,
                    pi_min_off_seconds=60,
                    **rules,
                )
                total += 30 if result.on else 0
                state = result.state
            return total

        expected = 0.1 * 3 * 3600
        assert abs(on_seconds(pulse_credit=True) - expected) <= 180
        assert abs(on_seconds() - expected) <= 180

    def test_pi_cycle_passes_the_rule_through(self) -> None:
        state = PiState(
            integral=Decimal("0.1"),
            last_evaluated_at=T0,
            setpoint_context_key="tag",
            modulator=_off_with_credit(remainder="3", duty="0.1"),
            awaiting_boundary_until=None,
            last_reset_reason=None,
        )
        without = pi_cycle(state, _cycle(T0 + timedelta(seconds=30), "0"))
        with_rule = pi_cycle(state, _cycle(T0 + timedelta(seconds=30), "0", pulse_credit=True))
        assert without.heating is True
        assert with_rule.heating is False
