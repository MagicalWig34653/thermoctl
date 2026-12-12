"""Tests for the pure control decision `thermoctl.domain.regelung.entscheiden`.

This task is measured by its tests (assignment task 6): each of the six rules
individually, their precedence against one another, the edge cases exactly at
the threshold, and explicitly the defect of the legacy system that `thermoctl`
must not repeat.
"""

from dataclasses import FrozenInstanceError
from decimal import Decimal

import pytest

from thermoctl.domain.control_decision import (
    REASON_CODE_BLOCKED_MINIMUM_DURATION,
    REASON_CODE_FROST_OVERRIDES_WINDOW,
    REASON_CODE_FROST_SENSOR_FAILURE,
    REASON_CODE_HEATING,
    REASON_CODE_NO_SOURCE,
    REASON_CODE_OFF,
    REASON_CODE_UNCHANGED,
    REASON_CODE_VALVE_PROTECTION,
    REASON_CODE_WINDOW_OPEN,
    Situation,
    decide,
)
from thermoctl.domain.zone_settings import ControlParameters


def test_decision_reason_uses_german_temperature_and_hysteresis_text() -> None:
    decision = decide(_lage(
        measured_c=Decimal("19.90"),
        setpoint_c=Decimal("20.0"),
        heating_now=True,
        parameter=_parameter(hysteresis_k=Decimal("0.10")),
    ))
    assert "Ist 19,9 °C innerhalb der Hysterese um Soll 20,0 °C ± 0,10 K" in decision.reason


def _parameter(
    *,
    hysteresis_k: Decimal = Decimal("0.5"),
    min_on_seconds: int = 300,
    min_off_seconds: int = 300,
    sensor_timeout_seconds: int = 600,
    temperature_offset_k: Decimal = Decimal("0.0"),
    window_resume_delay_seconds: int = 300,
    solar_setback_max_k: Decimal = Decimal("2.0"),
    valve_protection_enabled: bool = False,
    valve_protection_interval_days: int = 30,
    valve_protection_duration_minutes: int = 10,
) -> ControlParameters:
    return ControlParameters(
        hysteresis_k=hysteresis_k,
        min_on_seconds=min_on_seconds,
        min_off_seconds=min_off_seconds,
        sensor_timeout_seconds=sensor_timeout_seconds,
        temperature_offset_k=temperature_offset_k,
        window_resume_delay_seconds=window_resume_delay_seconds,
        solar_setback_max_k=solar_setback_max_k,
        valve_protection_enabled=valve_protection_enabled,
        valve_protection_interval_days=valve_protection_interval_days,
        valve_protection_duration_minutes=valve_protection_duration_minutes,
    )


def _lage(
    *,
    measured_c: Decimal | None = Decimal("20.0"),
    setpoint_c: Decimal = Decimal("21.0"),
    setpoint_reason: str = "Zeitplan: Modus Tag ab 06:00",
    frost_c: Decimal = Decimal("16.0"),
    operating_mode: str = "auto",
    heating_now: bool = False,
    held_for_s: int | None = 1000,
    window_open: bool = False,
    window_closed_for_s: int | None = 1000,
    sensor_status: str = "ok",
    parameter: ControlParameters | None = None,
    override_active: bool = False,
    valve_protection_due: bool = False,
    valve_protection_active: bool = False,
    on_off_actuators_only: bool = False,
    window_open_by_temperature: bool = False,
) -> Situation:
    return Situation(
        measured_c=measured_c,
        setpoint_c=setpoint_c,
        setpoint_reason=setpoint_reason,
        frost_c=frost_c,
        operating_mode=operating_mode,
        heating_now=heating_now,
        held_for_s=held_for_s,
        window_open=window_open,
        window_closed_for_s=window_closed_for_s,
        sensor_status=sensor_status,
        parameter=parameter or _parameter(),
        override_active=override_active,
        valve_protection_due=valve_protection_due,
        valve_protection_active=valve_protection_active,
        on_off_actuators_only=on_off_actuators_only,
        window_open_by_temperature=window_open_by_temperature,
    )


def test_control_inputs_and_outputs_are_immutable_and_safety_flags_default_off() -> None:
    situation = Situation(
        measured_c=Decimal("20.0"),
        setpoint_c=Decimal("21.0"),
        setpoint_reason="Schedule",
        frost_c=Decimal("16.0"),
        operating_mode="auto",
        heating_now=False,
        held_for_s=None,
        window_open=False,
        window_closed_for_s=None,
        sensor_status="ok",
        parameter=_parameter(),
    )
    decision = decide(situation)

    assert situation.override_active is False
    assert situation.valve_protection_due is False
    assert situation.valve_protection_active is False
    assert situation.on_off_actuators_only is False
    assert situation.window_open_by_temperature is False
    with pytest.raises(FrozenInstanceError):
        situation.heating_now = True  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        decision.heating = not decision.heating  # type: ignore[misc]


def test_status_and_mode_codes_are_compared_by_value_not_object_identity() -> None:
    no_source = "_".join(("keine", "quelle"))
    stale = "".join(("ver", "altet"))
    off = "".join(("o", "ff"))

    missing = decide(_lage(sensor_status=no_source, measured_c=Decimal("5.0")))
    frost = decide(_lage(sensor_status=stale, measured_c=Decimal("15.0")))
    no_protection = decide(_lage(
        operating_mode=off,
        measured_c=Decimal("21.0"),
        setpoint_c=Decimal("16.0"),
        parameter=_parameter(valve_protection_enabled=True, min_off_seconds=0),
        valve_protection_due=True,
    ))

    assert missing.reason_code == REASON_CODE_NO_SOURCE
    assert frost.reason_code == REASON_CODE_FROST_SENSOR_FAILURE
    assert no_protection.reason_code != REASON_CODE_VALVE_PROTECTION


def test_resume_delay_ends_exactly_at_its_configured_boundary() -> None:
    decision = decide(_lage(
        window_closed_for_s=300,
        measured_c=Decimal("5.0"),
        parameter=_parameter(window_resume_delay_seconds=300, min_off_seconds=0),
    ))

    assert decision.heating is True
    assert decision.reason_code == REASON_CODE_HEATING


@pytest.mark.parametrize(
    ("heating_now", "expected_state"),
    [(True, "Heizen"), (False, "Aus")],
)
def test_minimum_duration_reason_names_the_state_that_is_actually_held(
    heating_now: bool, expected_state: str,
) -> None:
    decision = decide(_lage(
        heating_now=heating_now,
        held_for_s=1,
        parameter=_parameter(min_on_seconds=300, min_off_seconds=300),
    ))

    assert decision.reason_code == REASON_CODE_BLOCKED_MINIMUM_DURATION
    assert f"Zustand '{expected_state}'" in decision.reason


def test_minimum_duration_uses_the_limit_for_the_current_state() -> None:
    decision = decide(_lage(
        heating_now=True,
        held_for_s=20,
        parameter=_parameter(min_on_seconds=30, min_off_seconds=10),
    ))

    assert decision.reason_code == REASON_CODE_BLOCKED_MINIMUM_DURATION


def test_valve_protection_accepts_a_valid_status_code_built_at_runtime() -> None:
    ok = "".join(("o", "k"))
    decision = decide(_lage(
        sensor_status=ok,
        measured_c=Decimal("21.0"),
        setpoint_c=Decimal("16.0"),
        parameter=_parameter(valve_protection_enabled=True, min_off_seconds=0),
        valve_protection_due=True,
    ))

    assert decision.reason_code == REASON_CODE_VALVE_PROTECTION


def test_rule7_a_due_valve_protection_run_heats_with_an_explicit_reason() -> None:
    decision = decide(_lage(
        measured_c=Decimal("21.0"), setpoint_c=Decimal("16.0"),
        parameter=_parameter(valve_protection_enabled=True, min_off_seconds=0),
        valve_protection_due=True,
    ))
    assert decision.heating is True
    assert decision.reason_code == REASON_CODE_VALVE_PROTECTION
    assert decision.reason == (
        "Ventilschutzlauf — die Regelung entscheidet unabhängig von der Raumregelung "
        "für 10 Minuten auf Heizen. Im Trockenlauf wird die Entscheidung nur protokolliert; "
        "im scharfen Betrieb nach einem Neustart geht sie an den zugeordneten Aktor."
    )


def test_rule7_a_stale_sensor_never_starts_valve_protection() -> None:
    decision = decide(_lage(
        measured_c=Decimal("21.0"), setpoint_c=Decimal("16.0"),
        sensor_status="veraltet",
        parameter=_parameter(valve_protection_enabled=True, min_off_seconds=0),
        valve_protection_due=True,
    ))

    assert decision.heating is False
    assert decision.reason_code == REASON_CODE_FROST_SENSOR_FAILURE


@pytest.mark.parametrize(
    ("changes", "reason_code"),
    [
        ({"sensor_status": "keine_quelle", "measured_c": None}, REASON_CODE_NO_SOURCE),
        ({"operating_mode": "off"}, REASON_CODE_UNCHANGED),
        ({"window_open": True}, REASON_CODE_WINDOW_OPEN),
        ({"override_active": True}, REASON_CODE_UNCHANGED),
    ],
)
def test_rule7_never_overrides_a_higher_priority_rule(
    changes: dict[str, object], reason_code: str,
) -> None:
    arguments: dict[str, object] = {
        "measured_c": Decimal("21.0"), "setpoint_c": Decimal("16.0"),
        "parameter": _parameter(valve_protection_enabled=True, min_off_seconds=0),
        "valve_protection_due": True,
    }
    arguments.update(changes)
    decision = decide(_lage(**arguments))  # type: ignore[arg-type]
    assert decision.heating is False
    assert decision.reason_code == reason_code


def test_rule7_is_off_by_default() -> None:
    decision = decide(_lage(
        measured_c=Decimal("21.0"), setpoint_c=Decimal("16.0"),
        valve_protection_due=True, parameter=_parameter(min_off_seconds=0),
    ))
    assert decision.heating is False


# ---------------------------------------------------------------------------
# Rule 1 — sensor failure
# ---------------------------------------------------------------------------


def test_rule1_a_stale_sensor_controls_to_frost_protection() -> None:
    """A stale reading no longer supports a normal heating decision — but it does
    support frost protection.

    Shutting off permanently would be the more dangerous answer: that is exactly
    how a pipe freezes in January. Instead, the frost-protection setpoint
    applies; it is low enough that the system, working off a wrong value, heats
    at most to a harmless level.
    """
    e = decide(
        _lage(sensor_status="veraltet", measured_c=Decimal("10.0"), setpoint_c=Decimal("21.0"),
              frost_c=Decimal("16.0"))
    )
    assert e.heating is True
    assert e.reason_code == REASON_CODE_FROST_SENSOR_FAILURE
    assert "16,0 °C" in e.reason and "Frostschutz" in e.reason


def test_rule1_a_stale_sensor_does_not_heat_to_the_normal_setpoint() -> None:
    """With a failed sensor, the actual setpoint explicitly no longer applies."""
    e = decide(
        _lage(sensor_status="veraltet", measured_c=Decimal("18.0"), setpoint_c=Decimal("21.0"),
              frost_c=Decimal("16.0"))
    )
    # At 21 °C, 18 °C would trigger heating; at the frost-protection value of 16 °C it does not.
    assert e.heating is False
    assert e.reason_code == REASON_CODE_FROST_SENSOR_FAILURE


def test_rule1_no_source_does_not_heat() -> None:
    """Without any measured value there is nothing to control against — then only off remains."""
    e = decide(_lage(sensor_status="keine_quelle", measured_c=None))
    assert e.heating is False
    assert e.reason_code == REASON_CODE_NO_SOURCE


def test_rule1_a_stale_sensor_without_a_value_does_not_heat() -> None:
    """Stale AND without a value: even frost protection needs something to measure against."""
    e = decide(_lage(sensor_status="veraltet", measured_c=None))
    assert e.heating is False
    assert e.reason_code == REASON_CODE_NO_SOURCE


def test_rule1_safety_net_status_ok_without_a_measured_value() -> None:
    """A contract violation by the caller (status 'ok', but no measured value) does
    not lead to a crash, but to the same safe answer as 'keine_quelle'."""
    e = decide(_lage(sensor_status="ok", measured_c=None))
    assert e.heating is False
    assert e.reason_code == REASON_CODE_NO_SOURCE


# ---------------------------------------------------------------------------
# Rule 2 — operating mode 'off'
# ---------------------------------------------------------------------------


def test_rule2_off_runs_through_the_normal_rule() -> None:
    """'off' does not mean powerless: the caller has already resolved soll_c to the
    frost-protection value (aufgeloester_sollwert), and from here on the normal
    hysteresis simply applies to it — with a sufficiently cold measured value,
    heating happens even in state 'off'."""
    e = decide(
        _lage(
            operating_mode="off",
            setpoint_c=Decimal("16.0"),
            setpoint_reason="Betriebsart Aus — Frostschutz",
            measured_c=Decimal("10.0"),
            heating_now=False,
        )
    )
    assert e.heating is True
    assert e.reason_code == REASON_CODE_HEATING


def test_regel2_off_schaltet_auch_wieder_aus() -> None:
    e = decide(
        _lage(
            operating_mode="off",
            setpoint_c=Decimal("16.0"),
            measured_c=Decimal("18.0"),
            heating_now=True,
        )
    )
    assert e.heating is False
    assert e.reason_code == REASON_CODE_OFF


# ---------------------------------------------------------------------------
# Rule 3 — window open
# ---------------------------------------------------------------------------


def test_rule3_an_open_window_does_not_heat_despite_a_cold_room() -> None:
    """Cold enough that the ordinary setpoint would call for heat, but still above
    the frost-protection threshold (default 16.0 °C ± 0.5K here) -- the frost
    exception (below) does not apply, so the window still wins."""
    e = decide(_lage(window_open=True, measured_c=Decimal("18.0"), setpoint_c=Decimal("21.0")))
    assert e.heating is False
    assert e.reason_code == REASON_CODE_WINDOW_OPEN


def test_rule3_a_temperature_inferred_window_shuts_off_exactly_like_a_real_one() -> None:
    """Task instruction: the temperature-based guess must act like a real contact
    -- same outcome, same reason code -- only the reason *text* may differ."""
    real = decide(_lage(window_open=True, measured_c=Decimal("18.0"), setpoint_c=Decimal("21.0")))
    guessed = decide(_lage(
        window_open=True,
        window_open_by_temperature=True,
        measured_c=Decimal("18.0"),
        setpoint_c=Decimal("21.0"),
    ))
    assert guessed.heating is real.heating is False
    assert guessed.reason_code == real.reason_code == REASON_CODE_WINDOW_OPEN


def test_rule3_a_temperature_inferred_window_says_so_in_its_own_reason() -> None:
    """Grundsatz 5: whoever reads the logged reason later must be able to tell a
    guess from a measurement, not just infer it from the interface's status chip."""
    real = decide(_lage(window_open=True, measured_c=Decimal("18.0"), setpoint_c=Decimal("21.0")))
    guessed = decide(_lage(
        window_open=True,
        window_open_by_temperature=True,
        measured_c=Decimal("18.0"),
        setpoint_c=Decimal("21.0"),
    ))
    assert guessed.reason == real.reason + " Fenster wegen eines Temperatursturzes vermutet."
    assert "vermutet" not in real.reason


def test_the_temperature_note_only_appears_while_the_window_is_actually_open() -> None:
    """A reported virtual window without a heating effect adds no reason text."""
    e = decide(_lage(window_open=False, window_open_by_temperature=True))
    assert "vermutet" not in e.reason


# ---------------------------------------------------------------------------
# Rule 4 — restart delay
# ---------------------------------------------------------------------------


def test_regel4_wiederanlaufverzoegerung_haelt_ab() -> None:
    """Window only just closed again — the system should not immediately start
    heating against a room that is still cooling down."""
    e = decide(
        _lage(
            window_open=False,
            window_closed_for_s=100,
            parameter=_parameter(window_resume_delay_seconds=300),
            measured_c=Decimal("5.0"),
            setpoint_c=Decimal("21.0"),
        )
    )
    assert e.heating is False
    assert "Wiederanlauf" in e.reason


def test_rule4_after_the_delay_expires_the_normal_rule_applies_again() -> None:
    e = decide(
        _lage(
            window_open=False,
            window_closed_for_s=301,
            parameter=_parameter(window_resume_delay_seconds=300),
            measured_c=Decimal("5.0"),
            setpoint_c=Decimal("21.0"),
        )
    )
    assert e.heating is True
    assert e.reason_code == REASON_CODE_HEATING


def test_rule4_no_delay_without_a_known_closing_time() -> None:
    """`fenster_zu_seit_s is None` means 'no pending delay' (the window has never
    been open since recording began) — then there is nothing to wait out."""
    e = decide(
        _lage(
            window_open=False,
            window_closed_for_s=None,
            measured_c=Decimal("5.0"),
            setpoint_c=Decimal("21.0"),
        )
    )
    assert e.heating is True


# ---------------------------------------------------------------------------
# Rule 5 — minimum switching duration
# ---------------------------------------------------------------------------


def test_rule5_the_minimum_on_time_keeps_the_valve_open() -> None:
    """Even though the hysteresis has long demanded 'off', a heating phase that
    has only just begun stays on for min_on_seconds — valve protection."""
    e = decide(
        _lage(
            heating_now=True,
            held_for_s=10,
            parameter=_parameter(min_on_seconds=300),
            measured_c=Decimal("30.0"),
            setpoint_c=Decimal("21.0"),
        )
    )
    assert e.heating is True
    assert e.reason_code == REASON_CODE_BLOCKED_MINIMUM_DURATION


def test_rule5_the_minimum_off_time_keeps_the_valve_closed() -> None:
    e = decide(
        _lage(
            heating_now=False,
            held_for_s=10,
            parameter=_parameter(min_off_seconds=300),
            measured_c=Decimal("5.0"),
            setpoint_c=Decimal("21.0"),
        )
    )
    assert e.heating is False
    assert e.reason_code == REASON_CODE_BLOCKED_MINIMUM_DURATION


def test_rule5_an_unknown_elapsed_time_does_not_lift_the_block_artificially() -> None:
    """`seit_s is None` means 'duration of the current state unknown', typically the
    first cycle after a restart with no history. A lock based on an unknown
    duration would itself be arbitrary; so it does not apply here, and the
    hysteresis continues to decide as usual — a freshly started service does not
    get stuck in a deadline that never began."""
    e = decide(
        _lage(
            heating_now=True,
            held_for_s=None,
            parameter=_parameter(min_on_seconds=300),
            measured_c=Decimal("30.0"),
            setpoint_c=Decimal("21.0"),
        )
    )
    assert e.heating is False
    assert e.reason_code == REASON_CODE_OFF


def test_rule5_a_protection_run_that_has_lost_rule7_falls_back_to_the_minimum_duration() -> (
    None
):
    """`valve_protection_active` only says a previous cycle's marker is still set —
    not that rule 7 still wins this cycle. Here an override starts while the marker
    from an earlier, genuine protection run is still set (the marker itself is only
    cleared once the run's persisted duration elapses, in `services/shadow_run.py`).
    Rule 7 now loses to the override, so this is an interrupted run: it must fall
    back to the minimum switch duration like any other decision, exactly as if the
    marker had never been set (checked below as the counter-proof)."""
    situation = _lage(
        heating_now=False,
        held_for_s=60,
        measured_c=Decimal("5.0"),
        setpoint_c=Decimal("21.0"),
        parameter=_parameter(
            hysteresis_k=Decimal("0.5"),
            min_off_seconds=300,
            valve_protection_enabled=True,
        ),
        override_active=True,
        valve_protection_due=True,
        valve_protection_active=True,
    )
    e = decide(situation)
    assert e.heating is False
    assert e.reason_code == REASON_CODE_BLOCKED_MINIMUM_DURATION

    # Counter-proof: the identical situation but without the leftover marker reaches
    # the same result. Marker set or not must not change the outcome once rule 7 no
    # longer wins — that is exactly what the fix restores.
    without_marker = _lage(
        heating_now=False,
        held_for_s=60,
        measured_c=Decimal("5.0"),
        setpoint_c=Decimal("21.0"),
        parameter=_parameter(
            hysteresis_k=Decimal("0.5"),
            min_off_seconds=300,
            valve_protection_enabled=True,
        ),
        override_active=True,
        valve_protection_due=True,
        valve_protection_active=False,
    )
    e_without_marker = decide(without_marker)
    assert (e_without_marker.heating, e_without_marker.reason_code) == (
        e.heating,
        e.reason_code,
    )


def test_rule5_a_genuinely_still_winning_protection_run_overrides_the_minimum_duration() -> (
    None
):
    """The counterpart to the test above: an undisturbed protection run — marker
    set, rule 7 still wins — must still be exempt from a minimum switch duration
    left over from before the run started. Otherwise the exemption meant to survive
    a mid-run service restart (the marker is the only memory of the run then) would
    be lost, and the whole point of rule 7 running independently of rule 5 would be
    undone."""
    situation = _lage(
        heating_now=False,
        held_for_s=60,
        measured_c=Decimal("21.0"),
        setpoint_c=Decimal("21.0"),
        parameter=_parameter(
            hysteresis_k=Decimal("0.5"),
            min_off_seconds=300,
            valve_protection_enabled=True,
        ),
        override_active=False,
        valve_protection_due=True,
        valve_protection_active=True,
    )
    e = decide(situation)
    assert e.heating is True
    assert e.reason_code == REASON_CODE_VALVE_PROTECTION


# ---------------------------------------------------------------------------
# Rule 5 fix — a protection run's own duration must not be extended by
# min_on_seconds (found and fixed 2026-09-02: a protection run was turning
# into permanent heating)
# ---------------------------------------------------------------------------


def test_a_valve_protection_run_no_longer_turns_into_permanent_heating() -> None:
    """Regression test for the exact five-cycle reproduction from the decision
    entry: a zone whose min_on_seconds (1200s / 20 minutes) outlives its
    protection run (10 minutes = 600s) — a legal configuration, since both are
    independent per-zone settings — with the room already at setpoint and no
    heat demand.

    Before the fix, cycle 3 (the run's closing cycle) answered
    'gesperrt_mindestdauer' with heating=True, because the minimum switch
    duration held the valve open past the run's own end; from the next cycle
    the marker was gone and the held-open state read as ordinary regular
    heating, which the room's temperature then kept forever (matching the
    documented cycles 4 and 5). This test proves cycle 3 now shuts off
    instead, and that control then stays off exactly as ordinary hysteresis
    with no demand would."""
    parameter = _parameter(
        hysteresis_k=Decimal("0.5"),
        min_on_seconds=1200,
        min_off_seconds=300,
        valve_protection_enabled=True,
        valve_protection_interval_days=30,
        valve_protection_duration_minutes=10,
    )
    measured_c = Decimal("21.0")
    setpoint_c = Decimal("21.0")  # at setpoint — no heat demand

    # Cycle 1 — protection due, zone was off for a long time before.
    cycle_1 = decide(_lage(
        heating_now=False, held_for_s=100_000,
        measured_c=measured_c, setpoint_c=setpoint_c, parameter=parameter,
        valve_protection_due=True, valve_protection_active=False,
    ))
    assert (cycle_1.heating, cycle_1.reason_code) == (True, REASON_CODE_VALVE_PROTECTION)

    # Cycle 2 — run ongoing, 5 minutes in.
    cycle_2 = decide(_lage(
        heating_now=True, held_for_s=300,
        measured_c=measured_c, setpoint_c=setpoint_c, parameter=parameter,
        valve_protection_due=True, valve_protection_active=True,
    ))
    assert (cycle_2.heating, cycle_2.reason_code) == (True, REASON_CODE_VALVE_PROTECTION)

    # Cycle 3 — the run has just closed: `_advance_valve_protection` in
    # services/shadow_run.py already cleared `valve_protection_started_at` and
    # set `last_valve_protection_at` for this very cycle before calling
    # decide(), so `valve_protection_due` is now False — but it still reports
    # `valve_protection_active=True` for this one cycle, since that write
    # happened *during* this cycle, not before it. Held for 10 of the
    # required 20 minutes.
    cycle_3 = decide(_lage(
        heating_now=True, held_for_s=600,
        measured_c=measured_c, setpoint_c=setpoint_c, parameter=parameter,
        valve_protection_due=False, valve_protection_active=True,
    ))
    assert cycle_3.heating is False
    assert cycle_3.reason_code == REASON_CODE_UNCHANGED

    # Cycles 4 and 5 — the marker is gone from here on (as in the real
    # system, `_apply_decision_to_state` never re-sets it for a heating=False
    # decision); control genuinely stays off, both right after and much
    # later, instead of latching into permanent heating.
    for held_for_s in (0, 10_000_000):
        later_cycle = decide(_lage(
            heating_now=False, held_for_s=held_for_s,
            measured_c=measured_c, setpoint_c=setpoint_c, parameter=parameter,
            valve_protection_due=False, valve_protection_active=False,
        ))
        assert later_cycle.heating is False


def test_min_on_seconds_still_holds_a_genuinely_regular_heating_state() -> None:
    """The taktschutz counterpart to the fix above, and the reason the fix is
    scoped to `valve_protection_active` rather than dropped altogether: an
    on-state that is ordinary regular heating (no protection marker at all)
    must keep respecting min_on_seconds, even though hysteresis alone would
    already want to switch off. Losing this would make the fix worse than the
    bug it replaces."""
    e = decide(_lage(
        heating_now=True, held_for_s=60,
        measured_c=Decimal("30.0"), setpoint_c=Decimal("21.0"),
        parameter=_parameter(hysteresis_k=Decimal("0.5"), min_on_seconds=1200),
        valve_protection_active=False, valve_protection_due=False,
    ))
    assert e.heating is True
    assert e.reason_code == REASON_CODE_BLOCKED_MINIMUM_DURATION


def test_a_due_protection_run_still_starts_despite_a_running_minimum_off_duration() -> (
    None
):
    """Requirement: a protection run must still be able to start while
    min_off_seconds has not yet elapsed — unaffected by this fix, which only
    loosens the min_on axis. Here the marker survived from before a restart
    (`valve_protection_active=True` while `heating_now` is still False, the
    scenario `test_rule5_a_genuinely_still_winning_protection_run_overrides_
    the_minimum_duration` above also covers, here with different numbers to
    exercise a second point on the same axis)."""
    e = decide(_lage(
        heating_now=False, held_for_s=59,
        measured_c=Decimal("21.0"), setpoint_c=Decimal("21.0"),
        parameter=_parameter(
            hysteresis_k=Decimal("0.5"),
            min_off_seconds=600,
            valve_protection_enabled=True,
        ),
        override_active=False,
        valve_protection_due=True,
        valve_protection_active=True,
    ))
    assert e.heating is True
    assert e.reason_code == REASON_CODE_VALVE_PROTECTION


# ---------------------------------------------------------------------------
# Rule 6 — hysteresis, including edge cases
# ---------------------------------------------------------------------------


def test_rule6_switches_on_below_setpoint_minus_hysteresis() -> None:
    e = decide(
        _lage(
            heating_now=False,
            measured_c=Decimal("20.4"),
            setpoint_c=Decimal("21.0"),
            parameter=_parameter(hysteresis_k=Decimal("0.5")),
        )
    )
    assert e.heating is True
    assert e.reason_code == REASON_CODE_HEATING


def test_rule6_switches_off_above_setpoint_plus_hysteresis() -> None:
    e = decide(
        _lage(
            heating_now=True,
            measured_c=Decimal("21.6"),
            setpoint_c=Decimal("21.0"),
            parameter=_parameter(hysteresis_k=Decimal("0.5")),
        )
    )
    assert e.heating is False
    assert e.reason_code == REASON_CODE_OFF


def test_rule6_exactly_on_the_switch_on_threshold_does_not_switch_on_yet() -> None:
    """current == setpoint - h: exactly at the threshold, it does not yet switch on."""
    e = decide(
        _lage(
            heating_now=False,
            measured_c=Decimal("20.5"),
            setpoint_c=Decimal("21.0"),
            parameter=_parameter(hysteresis_k=Decimal("0.5")),
        )
    )
    assert e.heating is False
    assert e.reason_code == REASON_CODE_UNCHANGED


def test_rule6_exactly_on_the_switch_off_threshold_does_not_switch_off_yet() -> None:
    """current == setpoint + h: exactly at the threshold, it does not yet switch off."""
    e = decide(
        _lage(
            heating_now=True,
            measured_c=Decimal("21.5"),
            setpoint_c=Decimal("21.0"),
            parameter=_parameter(hysteresis_k=Decimal("0.5")),
        )
    )
    assert e.heating is True
    assert e.reason_code == REASON_CODE_UNCHANGED


def test_rule6_inside_the_hysteresis_nothing_changes_in_either_direction() -> None:
    aus_bleibt_aus = decide(
        _lage(heating_now=False, measured_c=Decimal("21.0"), setpoint_c=Decimal("21.0"))
    )
    an_bleibt_an = decide(
        _lage(heating_now=True, measured_c=Decimal("21.0"), setpoint_c=Decimal("21.0"))
    )
    assert aus_bleibt_aus.heating is False
    assert an_bleibt_an.heating is True
    assert aus_bleibt_aus.reason_code == an_bleibt_an.reason_code == REASON_CODE_UNCHANGED


def test_rule6_unchanged_reason_names_the_true_gap_when_off_far_above_the_setpoint() -> None:
    """Reproduces the found defect: heating off, far *above* setpoint+h.

    `unverändert` (stay off) is reached whenever the lower band edge was not crossed
    -- not only inside the band. Fed with the motivating production case (frost
    protection 16.0 °C, room at 27.40 °C, ± 0.10K) the old, single sentence claimed
    "innerhalb der Hysterese ... ± 0.10K", which is false by 11.3K. The reason must
    instead say the room is *above* the setpoint and that heating stays off because it
    already was off -- and it must not claim the value sits inside the band.
    """
    e = decide(
        _lage(
            heating_now=False,
            measured_c=Decimal("27.40"),
            setpoint_c=Decimal("16.0"),
            parameter=_parameter(hysteresis_k=Decimal("0.10")),
        )
    )
    assert e.heating is False
    assert e.reason_code == REASON_CODE_UNCHANGED
    assert "27,4 °C" in e.reason
    assert "16,0 °C" in e.reason
    assert "über" in e.reason
    assert "bereits aus" in e.reason
    assert "innerhalb" not in e.reason


def test_rule6_unchanged_reason_names_the_true_gap_when_on_far_below_the_setpoint() -> None:
    """Mirror of the above: heating already on, far *below* setpoint-h.

    `unverändert` (keep heating) is reached whenever the upper band edge was not
    crossed -- not only inside the band. The reason must say the room is *below* the
    setpoint and that heating continues because it already was on, not that the value
    sits inside the band.
    """
    e = decide(
        _lage(
            heating_now=True,
            measured_c=Decimal("9.0"),
            setpoint_c=Decimal("21.0"),
            parameter=_parameter(hysteresis_k=Decimal("0.5")),
        )
    )
    assert e.heating is True
    assert e.reason_code == REASON_CODE_UNCHANGED
    assert "9,0 °C" in e.reason
    assert "21,0 °C" in e.reason
    assert "unter" in e.reason
    assert "läuft bereits" in e.reason
    assert "innerhalb" not in e.reason


def test_rule6_unchanged_reason_says_within_band_only_when_it_actually_is() -> None:
    """Contrast case: genuinely inside the band, both directions."""
    off = decide(
        _lage(
            heating_now=False,
            measured_c=Decimal("20.8"),
            setpoint_c=Decimal("21.0"),
            parameter=_parameter(hysteresis_k=Decimal("0.5")),
        )
    )
    on = decide(
        _lage(
            heating_now=True,
            measured_c=Decimal("21.2"),
            setpoint_c=Decimal("21.0"),
            parameter=_parameter(hysteresis_k=Decimal("0.5")),
        )
    )
    assert off.heating is False
    assert on.heating is True
    assert off.reason_code == on.reason_code == REASON_CODE_UNCHANGED
    assert "innerhalb der Hysterese" in off.reason
    assert "innerhalb der Hysterese" in on.reason


@pytest.mark.parametrize(
    ("heating_now", "measured_c", "protection_active", "expected_heating", "expected_reason"),
    [
        (False, Decimal("20.0"), False, True, REASON_CODE_HEATING),
        (False, Decimal("21.0"), False, False, REASON_CODE_UNCHANGED),
        (False, Decimal("22.0"), False, False, REASON_CODE_UNCHANGED),
        (True, Decimal("20.0"), False, True, REASON_CODE_UNCHANGED),
        (True, Decimal("21.0"), False, True, REASON_CODE_UNCHANGED),
        (True, Decimal("22.0"), False, False, REASON_CODE_OFF),
        (False, Decimal("20.0"), True, True, REASON_CODE_HEATING),
        (False, Decimal("21.0"), True, True, REASON_CODE_VALVE_PROTECTION),
        (False, Decimal("22.0"), True, True, REASON_CODE_VALVE_PROTECTION),
        (True, Decimal("20.0"), True, True, REASON_CODE_HEATING),
        (True, Decimal("21.0"), True, True, REASON_CODE_VALVE_PROTECTION),
        (True, Decimal("22.0"), True, True, REASON_CODE_VALVE_PROTECTION),
    ],
    ids=[
        "off-below-without-marker",
        "off-inside-without-marker",
        "off-above-without-marker",
        "on-below-without-marker",
        "on-inside-without-marker",
        "on-above-without-marker",
        "off-below-with-marker",
        "off-inside-with-marker",
        "off-above-with-marker",
        "on-below-with-marker",
        "on-inside-with-marker",
        "on-above-with-marker",
    ],
)
def test_valve_protection_marker_only_changes_decisions_that_keep_protection_heating(
    heating_now: bool,
    measured_c: Decimal,
    protection_active: bool,
    expected_heating: bool,
    expected_reason: str,
) -> None:
    decision = decide(
        _lage(
            heating_now=heating_now,
            measured_c=measured_c,
            setpoint_c=Decimal("21.0"),
            parameter=_parameter(
                hysteresis_k=Decimal("0.5"),
                min_on_seconds=0,
                min_off_seconds=0,
                valve_protection_enabled=True,
            ),
            valve_protection_due=protection_active,
            valve_protection_active=protection_active,
        )
    )

    assert decision.heating is expected_heating
    assert decision.reason_code == expected_reason


# ---------------------------------------------------------------------------
# The defect of the legacy system
# ---------------------------------------------------------------------------


def test_the_legacy_defect_no_constant_toggling_at_the_setpoint() -> None:
    """The legacy system decides `if ist < soll: an, sonst aus` — without hysteresis
    the valve toggles on every cycle at ist == soll (on, off, on, off, ...),
    because equality re-evaluates the same comparison each time with no memory
    of the previous state. This test runs several cycles with exactly
    `ist == soll` and shows that `thermoctl`, thanks to hysteresis, stays at the
    last-chosen state on every cycle, regardless of whether that state started
    as 'on' or 'off'.
    """
    measured_c = Decimal("21.0")
    setpoint_c = Decimal("21.0")
    parameter = _parameter(hysteresis_k=Decimal("0.5"), min_on_seconds=0, min_off_seconds=0)

    for start_state in (False, True):
        heating_now = start_state
        for cycle in range(5):
            e = decide(
                _lage(
                    measured_c=measured_c,
                    setpoint_c=setpoint_c,
                    heating_now=heating_now,
                    held_for_s=1000,
                    parameter=parameter,
                )
            )
            assert e.heating == start_state, f"cycle {cycle}: switched unexpectedly"
            assert e.reason_code == REASON_CODE_UNCHANGED
            heating_now = e.heating


# ---------------------------------------------------------------------------
# Precedence against one another — every pair of adjacent rules
# ---------------------------------------------------------------------------


def test_precedence_sensor_failure_beats_the_resolved_setpoint() -> None:
    """With a failed sensor, the frost-protection value applies, no matter what
    the schedule says."""
    e = decide(
        _lage(sensor_status="veraltet", operating_mode="off", measured_c=Decimal("5.0"),
              setpoint_c=Decimal("21.0"), frost_c=Decimal("16.0"))
    )
    assert e.reason_code == REASON_CODE_FROST_SENSOR_FAILURE
    assert e.heating is True
    assert "16,0 °C" in e.reason


def test_precedence_an_open_window_still_beats_frost_protection_above_the_frost_threshold(
) -> None:
    """An open window wins against frost protection as long as the room has not
    actually fallen below the frost-protection setpoint (16.0 °C default here,
    ± 0.5K) -- 5.0 °C is far below the ordinary setpoint the stale sensor falls back
    to, so this alone must not heat; see the frost-breach counterpart below for what
    the owner's 2026-09-06 decision changed."""
    e = decide(
        _lage(sensor_status="veraltet", measured_c=Decimal("18.0"), window_open=True)
    )
    assert e.heating is False
    assert e.reason_code == REASON_CODE_WINDOW_OPEN


def test_precedence_frost_protection_now_beats_an_open_window_even_on_sensor_failure(
) -> None:
    """Reversed by the project owner's decision (2026-09-06): an open window no
    longer wins unconditionally against frost protection. Heating against an open
    window is expensive, but a frozen pipe is more expensive still -- so once the
    room actually falls below the frost-protection setpoint, the zone heats
    regardless of whether that setpoint is in force because of a stale sensor
    (rule 1) or the frost exception's own check (rule 3): both read the same
    `frost_c`, and here the room is 11K below it."""
    e = decide(
        _lage(sensor_status="veraltet", measured_c=Decimal("5.0"), window_open=True)
    )
    assert e.heating is True
    assert e.reason_code == REASON_CODE_FROST_SENSOR_FAILURE


def test_precedence_sensor_failure_beats_an_open_window() -> None:
    """Specifically required in the assignment: sensor failure wins even against an open window."""
    e = decide(
        _lage(sensor_status="keine_quelle", measured_c=None, window_open=True)
    )
    assert e.reason_code == REASON_CODE_NO_SOURCE


def test_precedence_operating_mode_off_still_loses_to_an_open_window_above_frost(
) -> None:
    """'off' merely leads to the frost-protection setpoint; an open window still
    wins as long as that setpoint (here also the frost value itself) is not
    actually breached."""
    e = decide(
        _lage(
            operating_mode="off",
            setpoint_c=Decimal("16.0"),
            measured_c=Decimal("18.0"),  # below setpoint, but above the frost band
            window_open=True,
        )
    )
    assert e.heating is False
    assert e.reason_code == REASON_CODE_WINDOW_OPEN


def test_precedence_frost_protection_now_beats_an_open_window_in_off_mode_too() -> None:
    """Reversed by the same 2026-09-06 decision: 'off' merely leads to the
    frost-protection setpoint (rule 2), and now that setpoint's own frost
    exception in rule 3 wins against the open window too, exactly as it does
    against the ordinary schedule setpoint."""
    e = decide(
        _lage(
            operating_mode="off",
            setpoint_c=Decimal("16.0"),
            measured_c=Decimal("5.0"),
            window_open=True,
        )
    )
    assert e.heating is True
    assert e.reason_code == REASON_CODE_FROST_OVERRIDES_WINDOW


def test_the_temperature_note_reaches_the_frost_override_reason_too() -> None:
    """The note is appended at every reason site `on_off_zone_note` already
    reaches, rule 6's frost-override branch included -- not only rule 3's own
    direct 'window shuts off' return."""
    e = decide(
        _lage(
            operating_mode="off",
            setpoint_c=Decimal("16.0"),
            measured_c=Decimal("5.0"),
            window_open=True,
            window_open_by_temperature=True,
        )
    )
    assert e.heating is True
    assert e.reason_code == REASON_CODE_FROST_OVERRIDES_WINDOW
    assert "vermutet" in e.reason


def test_precedence_an_open_window_beats_the_restart_delay() -> None:
    """Contradictory input (window open, but a 'closed since' duration is also
    set) — rule 3 wins regardless of what rule 4 would say about it. Kept above the
    frost band so rule 3's own frost exception does not engage and mask what this
    test checks."""
    e = decide(
        _lage(
            window_open=True,
            window_closed_for_s=1,
            parameter=_parameter(window_resume_delay_seconds=300),
            measured_c=Decimal("18.0"),
        )
    )
    assert e.reason_code == REASON_CODE_WINDOW_OPEN


def test_precedence_the_restart_delay_beats_the_minimum_switch_time() -> None:
    """Window only just closed AND the current (off) state has also not yet reached
    the minimum duration — rule 4 decides with its own reasoning, not with that of
    rule 5."""
    e = decide(
        _lage(
            window_open=False,
            window_closed_for_s=10,
            parameter=_parameter(window_resume_delay_seconds=300, min_off_seconds=300),
            heating_now=False,
            held_for_s=10,
            measured_c=Decimal("5.0"),
        )
    )
    assert e.heating is False
    assert e.reason_code == REASON_CODE_OFF
    assert e.reason_code != REASON_CODE_BLOCKED_MINIMUM_DURATION


def test_precedence_the_minimum_switch_time_beats_the_hysteresis() -> None:
    """Specifically required in the assignment (in substance): a minimum duration
    still in progress holds the state, even though the hysteresis has long
    called for something else."""
    e = decide(
        _lage(
            heating_now=True,
            held_for_s=5,
            parameter=_parameter(min_on_seconds=300, hysteresis_k=Decimal("0.5")),
            measured_c=Decimal("30.0"),
            setpoint_c=Decimal("21.0"),
        )
    )
    assert e.heating is True
    assert e.reason_code == REASON_CODE_BLOCKED_MINIMUM_DURATION


def test_precedence_an_open_window_beats_the_minimum_switch_time() -> None:
    """Specifically required in the assignment: an open window wins against a
    minimum switching duration in progress that could otherwise have held the
    heating state."""
    e = decide(
        _lage(
            window_open=True,
            heating_now=True,
            held_for_s=5,
            parameter=_parameter(min_on_seconds=300),
            measured_c=Decimal("30.0"),
        )
    )
    assert e.heating is False
    assert e.reason_code == REASON_CODE_WINDOW_OPEN


# ---------------------------------------------------------------------------
# Edge case minimum switching duration: the lock ends exactly at the stated time
# ---------------------------------------------------------------------------


def test_exactly_at_the_minimum_duration_the_block_is_over() -> None:
    """seit_s == min_on_seconds: the lock is already over at this point
    (`<` instead of `<=` in the condition), the hysteresis decides normally again."""
    e = decide(
        _lage(
            heating_now=True,
            held_for_s=300,
            parameter=_parameter(min_on_seconds=300, hysteresis_k=Decimal("0.5")),
            measured_c=Decimal("30.0"),
            setpoint_c=Decimal("21.0"),
        )
    )
    assert e.reason_code != REASON_CODE_BLOCKED_MINIMUM_DURATION
    assert e.heating is False
    assert e.reason_code == REASON_CODE_OFF


# ---------------------------------------------------------------------------
# The offset has an effect
# ---------------------------------------------------------------------------


def test_the_offset_changes_the_decision_when_it_reaches_past_the_hysteresis() -> None:
    """The same raw measured value leads to a different decision with a
    sufficiently large offset — calibration takes effect before the rule, as
    required in section 6."""
    ohne_offset = decide(
        _lage(
            measured_c=Decimal("20.0"),
            setpoint_c=Decimal("21.0"),
            heating_now=False,
            parameter=_parameter(hysteresis_k=Decimal("0.5"), temperature_offset_k=Decimal("0.0")),
        )
    )
    mit_offset = decide(
        _lage(
            measured_c=Decimal("20.0"),
            setpoint_c=Decimal("21.0"),
            heating_now=False,
            parameter=_parameter(hysteresis_k=Decimal("0.5"), temperature_offset_k=Decimal("2.0")),
        )
    )
    assert ohne_offset.heating is True
    assert mit_offset.heating is False
    assert ohne_offset.reason_code != mit_offset.reason_code


# ---------------------------------------------------------------------------
# The reasoning carries concrete numbers, not a template
# ---------------------------------------------------------------------------


def test_the_reason_carries_the_actual_numbers_of_the_hysteresis_decision() -> None:
    e = decide(
        _lage(
            heating_now=False,
            measured_c=Decimal("20.4"),
            setpoint_c=Decimal("21.0"),
            parameter=_parameter(hysteresis_k=Decimal("0.5")),
        )
    )
    assert "20,4 °C" in e.reason
    assert "21,0 °C" in e.reason
    assert "0,50 K" in e.reason


def test_the_reason_carries_the_actual_numbers_of_the_minimum_duration_decision() -> None:
    e = decide(
        _lage(
            heating_now=True,
            held_for_s=42,
            parameter=_parameter(min_on_seconds=300),
            measured_c=Decimal("30.0"),
        )
    )
    assert "42" in e.reason
    assert "300" in e.reason


def test_the_reason_carries_the_actual_numbers_of_the_restart_delay() -> None:
    e = decide(
        _lage(
            window_open=False,
            window_closed_for_s=17,
            parameter=_parameter(window_resume_delay_seconds=300),
            measured_c=Decimal("5.0"),
        )
    )
    assert "17" in e.reason
    assert "300" in e.reason


# ---------------------------------------------------------------------------
# Frost protection overrides an open window (owner's decision, 2026-09-06):
# a room must not be allowed to freeze just because a window was left open.
# ---------------------------------------------------------------------------


def test_frost_override_exactly_at_the_threshold_does_not_engage_yet() -> None:
    """measured == frost_c - h: exactly at the threshold, the exception does not
    yet engage -- mirrors rule 6's own '<' (not '<=') at its threshold."""
    e = decide(_lage(
        window_open=True,
        heating_now=False,
        measured_c=Decimal("15.5"),  # frost_c(16.0) - h(0.5)
        frost_c=Decimal("16.0"),
        parameter=_parameter(hysteresis_k=Decimal("0.5")),
    ))
    assert e.heating is False
    assert e.reason_code == REASON_CODE_WINDOW_OPEN


def test_frost_override_engages_just_below_the_threshold() -> None:
    e = decide(_lage(
        window_open=True,
        heating_now=False,
        measured_c=Decimal("15.4"),
        frost_c=Decimal("16.0"),
        parameter=_parameter(hysteresis_k=Decimal("0.5")),
    ))
    assert e.heating is True
    assert e.reason_code == REASON_CODE_FROST_OVERRIDES_WINDOW
    assert "Frostschutz" in e.reason
    assert "Fenster" in e.reason


def test_frost_override_does_not_flap_and_holds_heating_inside_its_own_band() -> None:
    """Once engaged, the exception uses the same hysteresis as everywhere else in
    this function -- it must not disengage the moment the room merely reaches the
    frost value again, only once it clears frost_c + h."""
    e = decide(_lage(
        window_open=True,
        heating_now=True,
        measured_c=Decimal("15.9"),  # above frost_c, still inside the ± h band
        frost_c=Decimal("16.0"),
        parameter=_parameter(hysteresis_k=Decimal("0.5")),
    ))
    assert e.heating is True
    assert e.reason_code == REASON_CODE_FROST_OVERRIDES_WINDOW


def test_frost_override_disengages_only_once_above_frost_plus_hysteresis() -> None:
    e = decide(_lage(
        window_open=True,
        heating_now=True,
        measured_c=Decimal("16.6"),  # frost_c(16.0) + h(0.5) + 0.1
        frost_c=Decimal("16.0"),
        parameter=_parameter(hysteresis_k=Decimal("0.5")),
    ))
    assert e.heating is False
    assert e.reason_code == REASON_CODE_WINDOW_OPEN


def test_already_engaged_can_hold_heating_for_many_cycles_not_just_one() -> None:
    """Regression for a review finding (2026-09-06): an earlier version of the
    comment above `already_engaged` claimed the imprecise case -- regular heating
    already on for an unrelated reason when the window opens, and the room happens
    to sit inside the frost band -- only keeps heating "one cycle longer than
    strictly required". That is not true: as long as `measured_c` stays inside the
    band, `already_engaged` keeps reading `True` indefinitely, because it reuses
    `heating_now` without recording that the exception itself, rather than the
    unrelated reason, is what is holding the state. Not a safety problem (the room
    genuinely is inside the frost band throughout), but the reason recorded
    (`REASON_CODE_FROST_OVERRIDES_WINDOW`) then persists across cycles whose
    original trigger for `heating_now=True` was something else entirely (ordinary
    heating, or -- see the sibling case in the review report -- a valve-protection
    run)."""
    heating_now = True
    measured_c = Decimal("15.9")  # inside frost_c(16.0) +/- h(0.5), started heating
    for _ in range(5):
        e = decide(_lage(
            window_open=True,
            heating_now=heating_now,
            measured_c=measured_c,
            frost_c=Decimal("16.0"),
            parameter=_parameter(hysteresis_k=Decimal("0.5")),
        ))
        assert e.heating is True
        assert e.reason_code == REASON_CODE_FROST_OVERRIDES_WINDOW
        heating_now = e.heating


def test_frost_override_still_respects_the_minimum_switch_duration() -> None:
    """'Mindestschaltdauern gelten unverändert weiter': even a room well below frost
    does not switch on before its minimum off duration has elapsed."""
    e = decide(_lage(
        window_open=True,
        heating_now=False,
        held_for_s=10,
        measured_c=Decimal("10.0"),
        frost_c=Decimal("16.0"),
        parameter=_parameter(hysteresis_k=Decimal("0.5"), min_off_seconds=300),
    ))
    assert e.heating is False
    assert e.reason_code == REASON_CODE_BLOCKED_MINIMUM_DURATION


def test_frost_override_is_not_attributed_to_an_interrupted_protection_run() -> None:
    """Befund C (review 2026-09-06): a valve-protection run already under way when
    the window opens must not be misattributed to the frost exception merely
    because the room happens to sit inside the frost band at that moment --
    `heating_now=True` here traces back to the protection run
    (`valve_protection_active=True`), not to any frost engagement. The window still
    outranks an interrupted protection run exactly as it always did (rule 3 beats
    rule 7): the room is not below the frost threshold, so the correct answer is
    the ordinary window-open 'off', not 'heating stays on, frost override'."""
    e = decide(_lage(
        window_open=True,
        heating_now=True,
        held_for_s=1000,
        measured_c=Decimal("16.0"),  # inside the frost band, not below it
        frost_c=Decimal("16.0"),
        valve_protection_active=True,
        parameter=_parameter(hysteresis_k=Decimal("0.5")),
    ))
    assert e.heating is False
    assert e.reason_code == REASON_CODE_WINDOW_OPEN


def test_frost_override_still_engages_for_a_protection_run_genuinely_below_frost() -> None:
    """Counter-proof: if the room is *genuinely* below the frost threshold, the
    exception engages regardless of a coinciding protection run -- the first term
    of `wants_frost_heat` (`measured_c < frost_low`) does not depend on
    `valve_protection_active` at all, only the continuation term does."""
    e = decide(_lage(
        window_open=True,
        heating_now=True,
        held_for_s=1000,
        measured_c=Decimal("10.0"),  # genuinely below frost_c - h
        frost_c=Decimal("16.0"),
        valve_protection_active=True,
        parameter=_parameter(hysteresis_k=Decimal("0.5")),
    ))
    assert e.heating is True
    assert e.reason_code == REASON_CODE_FROST_OVERRIDES_WINDOW


# ---------------------------------------------------------------------------
# EIN/AUS-actuators are not switched off by an open window (owner's decision,
# 2026-09-06): floor heating on plain on/off valves is too sluggish for a
# window-triggered shutoff to make sense. Self-regulating (mixed) zones are
# unaffected -- `on_off_actuators_only` defaults to `False` for them.
# ---------------------------------------------------------------------------


def test_on_off_zone_keeps_heating_despite_an_open_window() -> None:
    e = decide(_lage(
        window_open=True,
        on_off_actuators_only=True,
        measured_c=Decimal("20.0"),
        setpoint_c=Decimal("21.0"),
        parameter=_parameter(hysteresis_k=Decimal("0.5")),
    ))
    assert e.heating is True
    assert e.reason_code == REASON_CODE_HEATING
    assert "EIN/AUS" in e.reason


def test_a_mixed_zone_still_switches_off_for_the_same_situation() -> None:
    """Counter-proof for the test above: identical situation, but
    `on_off_actuators_only=False` (a zone with at least one self-regulating valve,
    or no actuators at all) — the window still wins, exactly as before."""
    e = decide(_lage(
        window_open=True,
        on_off_actuators_only=False,
        measured_c=Decimal("20.0"),
        setpoint_c=Decimal("21.0"),
        parameter=_parameter(hysteresis_k=Decimal("0.5")),
    ))
    assert e.heating is False
    assert e.reason_code == REASON_CODE_WINDOW_OPEN


def test_on_off_zone_also_skips_the_resume_delay() -> None:
    """Rule 4 (the post-window cool-down wait) does not apply either -- an
    EIN/AUS-zone never actually switched off, so there is nothing to resume from."""
    e = decide(_lage(
        window_open=False,
        window_closed_for_s=100,
        on_off_actuators_only=True,
        measured_c=Decimal("5.0"),
        setpoint_c=Decimal("21.0"),
        parameter=_parameter(window_resume_delay_seconds=300, hysteresis_k=Decimal("0.5")),
    ))
    assert e.heating is True
    assert e.reason_code == REASON_CODE_HEATING
    assert "Wiederanlauf" not in e.reason


def test_on_off_zone_targets_the_normal_setpoint_not_the_frost_value() -> None:
    """The interplay of both changes: an EIN/AUS-zone with an open window and a
    room far below frost protection still regulates against its ordinary setpoint,
    not the frost value -- rule 3's frost-overrides-window exception is rule 3's
    own exception, and this zone skips rule 3 entirely, never reaching it."""
    e = decide(_lage(
        window_open=True,
        on_off_actuators_only=True,
        measured_c=Decimal("5.0"),
        setpoint_c=Decimal("21.0"),
        frost_c=Decimal("16.0"),
        parameter=_parameter(hysteresis_k=Decimal("0.5")),
    ))
    assert e.heating is True
    assert e.reason_code == REASON_CODE_HEATING
    assert e.reason_code != REASON_CODE_FROST_OVERRIDES_WINDOW
    assert "21,0 °C" in e.reason
    assert "EIN/AUS" in e.reason


@pytest.mark.parametrize(
    ("window_open", "on_off_only", "noted"),
    [(True, True, True), (True, False, False), (False, True, False)],
)
def test_the_on_off_window_note_needs_both_an_open_window_and_only_on_off_actuators(
    window_open: bool, on_off_only: bool, noted: bool
) -> None:
    e = decide(_lage(window_open=window_open, on_off_actuators_only=on_off_only))

    assert ("EIN/AUS-Aktor" in e.reason) is noted


@pytest.mark.parametrize(("status", "starts"), [("ok", True), ("veraltet", False)])
def test_frost_override_behind_an_open_window_names_a_failed_sensor_differently(
    status: str, starts: bool
) -> None:
    e = decide(_lage(window_open=True, measured_c=Decimal("10.0"), sensor_status=status))

    assert e.heating is True
    assert ("Zusätzlich Ausnahmeregel" in e.reason) is not starts


def test_a_running_heater_far_below_the_band_says_below_not_inside() -> None:
    e = decide(_lage(measured_c=Decimal("15.0"), heating_now=True))

    assert "unter Soll" in e.reason


def test_an_idle_heater_exactly_on_the_upper_band_edge_is_inside_the_hysteresis() -> None:
    e = decide(_lage(measured_c=Decimal("21.5"), heating_now=False))

    assert e.heating is False
    assert "innerhalb der Hysterese" in e.reason
