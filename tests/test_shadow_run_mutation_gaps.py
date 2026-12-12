"""Lücken aus dem Mutationslauf von `services/shadow_run.py` (2026-12-12).

Jeder Test hier hält ein Verhalten fest, das eine einzelne Mutation ändern konnte, ohne dass
irgendein anderer Test es bemerkte. Welche Mutanten gleichwertig sind, steht in
`mutation/cosmic-ray-remeasure-2026-12-12.md`.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.helpers import create_settings, create_zone, role, sensor_status_of
from tests.test_shadow_run_pi import (
    COLD_C,
    NOW,
    _pi_zone,
    _row_for,
)
from tests.test_shadow_run_sensor_failure import (
    _integration_id,
    _link,
    _setup_zone,
    _trv_measurement,
    _wall_state,
)
from thermoctl.db.models.device import Device, ZoneDevice, ZoneTemperatureSource
from thermoctl.db.models.operations import AuditEvent, Setting
from thermoctl.db.models.schedule import SchedulePoint
from thermoctl.db.models.sensor_failure import (
    ActuatorDecision,
    ActuatorEmergencyState,
    SensorFailureEpisode,
    SensorFailureSourceComparison,
    ZoneSensorFailureState,
)
from thermoctl.db.models.state import PiManualRequest, ShadowDecision, ZoneState
from thermoctl.db.models.zone import Zone, ZoneSetpoint
from thermoctl.domain import emergency_actuator_plan, emergency_cycle, emergency_operation
from thermoctl.domain.pi_control import (
    RESET_REASON_FROST,
    RESET_REASON_MANUAL_RESET,
    RESET_REASON_MANUAL_SET,
    RESET_REASON_NO_HEATING,
)
from thermoctl.domain.temperature_source_health import (
    CandidateAssessment,
    SourceHealth,
    ThermostatCandidate,
    WallProbeReading,
)
from thermoctl.services import shadow_run

# --- previous_state ----------------------------------------------------------------------


def _decision(
    session: Session,
    zone: Zone,
    at: datetime,
    heat: bool,
    *,
    controller: str = "hysteresis",
    code: str = "heizt",
) -> ShadowDecision:
    row = ShadowDecision(
        zone_id=zone.id,
        decided_at=at,
        setpoint_reason="",
        would_heat=heat,
        outcome_code=code,
        reason="",
        requested_controller=controller,
        effective_controller=controller,
    )
    session.add(row)
    session.flush()
    return row


def test_a_run_without_an_older_boundary_starts_at_its_recovery_marker(session: Session) -> None:
    create_settings(session)
    zone = create_zone(session, "a")
    marker_code = shadow_run.OUTCOME_CODE_NOTBETRIEB_RUECKKEHR
    _decision(session, zone, NOW - timedelta(seconds=300), True)
    _decision(session, zone, NOW - timedelta(seconds=60), True, controller="pi", code=marker_code)
    _decision(session, zone, NOW - timedelta(seconds=10), True)

    assert shadow_run.previous_state(session, zone.id, NOW) == (True, 60, True, "pi")


def test_a_recovery_marker_of_another_zone_is_ignored(session: Session) -> None:
    create_settings(session)
    zone = create_zone(session, "a")
    other = create_zone(session, "b")
    _decision(session, zone, NOW - timedelta(seconds=300), True)
    _decision(
        session,
        other,
        NOW - timedelta(seconds=60),
        True,
        code=shadow_run.OUTCOME_CODE_NOTBETRIEB_RUECKKEHR,
    )

    assert shadow_run.previous_state(session, zone.id, NOW)[1] == 300


def test_a_run_includes_a_row_with_the_same_time_as_its_boundary(session: Session) -> None:
    create_settings(session)
    zone = create_zone(session, "a")
    at = NOW - timedelta(seconds=120)
    _decision(session, zone, at, False)
    _decision(session, zone, at, True)  # same instant, higher id: first row of the run
    _decision(session, zone, NOW - timedelta(seconds=10), True)

    assert shadow_run.previous_state(session, zone.id, NOW)[1] == 120


# --- recovery marker ---------------------------------------------------------------------


def _switch_assignment(session: Session, zone: Zone) -> ZoneDevice:
    return next(
        zd
        for zd, _d, kind in shadow_run.zone_actuator_assignments(session, zone)
        if kind == emergency_actuator_plan.KIND_SWITCH
    )


def _markers(session: Session) -> list[ShadowDecision]:
    return list(
        session.scalars(
            select(ShadowDecision).where(
                ShadowDecision.outcome_code == shadow_run.OUTCOME_CODE_NOTBETRIEB_RUECKKEHR
            )
        )
    )


@pytest.mark.parametrize(("state", "word"), [(True, "(ein)"), (False, "(aus)")])
def test_the_recovery_marker_names_the_real_relay_state(
    session: Session, state: bool, word: str
) -> None:
    zone = _in_notbetrieb(session)
    row = _actuator_state(session, zone, emergency_actuator_plan.KIND_SWITCH)
    row.last_successful_command_state = state
    session.flush()

    shadow_run._seed_recovery_phase_marker(session, zone, NOW)

    [marker] = _markers(session)
    assert marker.would_heat is state
    assert word in marker.reason


@pytest.mark.parametrize("with_row", [False, True])
def test_no_recovery_marker_without_a_known_relay_state(session: Session, with_row: bool) -> None:
    zone = _in_notbetrieb(session) if with_row else _setup_zone(session)[0]

    shadow_run._seed_recovery_phase_marker(session, zone, NOW)

    assert _markers(session) == []


# --- assignments, phase start ------------------------------------------------------------


def test_an_actuator_without_switch_or_thermostat_capability_gets_no_plan_entry(
    session: Session,
) -> None:
    zone, _wall, _trv, _relais = _setup_zone(session)
    dumb = Device(integration_id=_integration_id(session), external_id="x", display_name="x")
    session.add(dumb)
    session.flush()
    session.add(
        ZoneDevice(
            zone_id=zone.id,
            device_id=dumb.id,
            device_role_id=role(session, "actuator").id,
            thermostat_mode="controlled",
        )
    )
    session.flush()

    names = [d.display_name for _zd, d, _k in shadow_run.zone_actuator_assignments(session, zone)]

    assert names == ["Bad TRV", "Bad Relais"]


@pytest.mark.parametrize(
    ("phase", "seconds"), [(emergency_cycle.PHASE_ON, 20), (emergency_cycle.PHASE_OFF, 30)]
)
def test_the_phase_start_is_the_deadline_minus_that_phases_duration(
    phase: str, seconds: int
) -> None:
    assert shadow_run.derive_switch_phase_started_at(phase, NOW, 20, 30) == NOW - timedelta(
        seconds=seconds
    )


# --- episode bookkeeping -----------------------------------------------------------------


def test_the_episode_start_survives_later_cycles_of_the_same_episode(session: Session) -> None:
    zone, _wall, _trv, _relais = _setup_zone(session)
    _wall_state(session, zone, temperature_c=None, at=NOW - timedelta(hours=1), status="veraltet")
    shadow_run.cycle(session, NOW)
    db_state = session.get(ZoneSensorFailureState, zone.id)
    assert db_state is not None
    assert db_state.failure_started_at == NOW

    shadow_run.cycle(session, NOW + timedelta(seconds=30))

    assert db_state.episode_id is not None
    assert db_state.failure_started_at == NOW


def test_the_joined_sensor_names_of_an_episode_are_cut_to_the_column_width(
    session: Session,
) -> None:
    zone, wall, _trv, _relais = _setup_zone(session)
    wall.display_name = "W" * 90
    second = Device(
        integration_id=_integration_id(session), external_id="w2", display_name="V" * 90
    )
    session.add(second)
    session.flush()
    _link(session, second, "temperature")
    session.add(ZoneTemperatureSource(zone_id=zone.id, device_id=second.id, sort_order=1))
    session.flush()
    _wall_state(session, zone, temperature_c=None, at=NOW - timedelta(hours=1), status="veraltet")

    shadow_run.cycle(session, NOW)

    name = session.scalars(select(SensorFailureEpisode)).one().source_device_name
    assert name is not None
    assert len(name) == 128


# --- comparison log ----------------------------------------------------------------------


def _candidate(device_id: int, *, at: datetime | None, temp: Decimal | None) -> ThermostatCandidate:
    return ThermostatCandidate(
        device_id=device_id,
        device_name=f"trv{device_id}",
        local_temperature_c=temp,
        measured_at=at,
        offset_k=Decimal(0),
        last_external_write_at=None,
    )


def _assessment(device_id: int) -> CandidateAssessment:
    return CandidateAssessment(
        device_id=device_id,
        device_name=f"trv{device_id}",
        raw_temperature_c=Decimal("22.0"),
        corrected_temperature_c=Decimal("21.0"),
        usable=True,
        echo=True,
        reason="",
    )


def _compare(
    session: Session,
    zone: Zone,
    candidates: list[ThermostatCandidate],
    *,
    assessments: tuple[CandidateAssessment, ...] = (),
    wall_c: Decimal | None = Decimal("20.0"),
    stage: str = emergency_operation.STAGE_NORMAL,
) -> dict[int, SensorFailureSourceComparison]:
    health = SourceHealth("wandfuehler", None, True, None, None, "", assessments)
    shadow_run._record_source_comparisons(
        session, zone, WallProbeReading(wall_c, NOW), candidates, health, stage
    )
    rows = session.scalars(select(SensorFailureSourceComparison)).all()
    return {r.device_id: r for r in rows}


def _two_devices(session: Session) -> tuple[Zone, int, int]:
    zone, _wall, trv, relais = _setup_zone(session)
    return zone, trv.id, relais.id


@pytest.mark.parametrize("first", ["never_measured", "nothing_to_compare", "already_logged"])
def test_a_skipped_candidate_does_not_hide_the_next_one(session: Session, first: str) -> None:
    zone, one, two = _two_devices(session)
    good = _candidate(two, at=NOW, temp=Decimal("22.0"))
    if first == "never_measured":
        skipped = _candidate(one, at=None, temp=Decimal("22.0"))
    elif first == "nothing_to_compare":
        skipped = _candidate(one, at=NOW, temp=None)
    else:
        skipped = _candidate(one, at=NOW, temp=Decimal("22.0"))
        _compare(session, zone, [skipped])

    rows = _compare(session, zone, [skipped, good])

    assert two in rows


def test_a_comparison_needs_both_values_outside_ersatzquelle(session: Session) -> None:
    zone, one, two = _two_devices(session)
    both = _candidate(one, at=NOW, temp=Decimal("22.0"))
    assert one in _compare(session, zone, [both])

    no_value = _candidate(two, at=NOW, temp=None)
    assert two not in _compare(session, zone, [no_value])
    assert two in _compare(
        session, zone, [no_value], stage=emergency_operation.STAGE_ERSATZQUELLE
    )


def test_a_comparison_row_carries_the_assessment_or_neutral_values(session: Session) -> None:
    zone, one, two = _two_devices(session)
    rows = _compare(
        session,
        zone,
        [
            _candidate(one, at=NOW, temp=Decimal("22.0")),
            _candidate(two, at=NOW, temp=Decimal("22.0")),
        ],
        assessments=(_assessment(one),),
    )

    first = rows[one]
    assert (first.corrected_c, first.echo, first.usable) == (Decimal("21.0"), True, True)
    assert (rows[two].corrected_c, rows[two].echo, rows[two].usable) == (None, False, False)


# --- emergency actuators -----------------------------------------------------------------


def _in_notbetrieb(session: Session) -> Zone:
    zone, _wall, _trv, _relais = _setup_zone(session)
    _wall_state(session, zone, temperature_c=None, at=NOW - timedelta(hours=1), status="veraltet")
    shadow_run.cycle(session, NOW)
    db_state = session.get(ZoneSensorFailureState, zone.id)
    assert db_state is not None
    assert db_state.stage == emergency_operation.STAGE_NOTBETRIEB
    return zone


def _actuator_state(session: Session, zone: Zone, kind: str) -> ActuatorEmergencyState:
    zone_device = next(
        zd for zd, _d, k in shadow_run.zone_actuator_assignments(session, zone) if k == kind
    )
    row = session.get(ActuatorEmergencyState, zone_device.id)
    assert row is not None
    return row


@pytest.mark.parametrize(("interval", "expected"), [(10, 300), (100, 500)])
def test_a_cycle_state_goes_stale_after_five_intervals_but_at_least_300_seconds(
    session: Session, monkeypatch: pytest.MonkeyPatch, interval: int, expected: int
) -> None:
    seen: list[int] = []
    real = emergency_actuator_plan.plan_switch

    def spy(prior: Any, inp: Any) -> Any:
        seen.append(inp.stale_state_seconds)
        return real(prior, inp)

    monkeypatch.setattr(emergency_actuator_plan, "plan_switch", spy)
    zone, _wall, _trv, _relais = _setup_zone(session)
    settings = session.get(Setting, 1)
    assert settings is not None
    settings.shadow_interval_seconds = interval
    _wall_state(session, zone, temperature_c=None, at=NOW - timedelta(hours=1), status="veraltet")

    shadow_run.cycle(session, NOW)

    assert seen == [expected]


def test_the_handover_is_recorded_as_a_sent_command(session: Session) -> None:
    zone = _in_notbetrieb(session)
    row = _actuator_state(session, zone, emergency_actuator_plan.KIND_THERMOSTAT)

    assert row.simulated_last_command_state is True


def test_a_thermostat_without_a_recorded_handover_gets_one_in_the_same_episode(
    session: Session,
) -> None:
    zone = _in_notbetrieb(session)
    row = _actuator_state(session, zone, emergency_actuator_plan.KIND_THERMOSTAT)
    row.simulated_handover_attempted_at = None
    session.flush()

    shadow_run.cycle(session, NOW + timedelta(seconds=30))

    assert row.simulated_handover_attempted_at == NOW + timedelta(seconds=30)


def test_a_new_episode_hands_the_thermostat_over_again(session: Session) -> None:
    zone = _in_notbetrieb(session)
    row = _actuator_state(session, zone, emergency_actuator_plan.KIND_THERMOSTAT)
    assert row.episode_id is not None
    old = SensorFailureEpisode
    previous = session.get(old, row.episode_id)
    assert previous is not None
    stale = old(
        **{
            c.name: getattr(previous, c.name)
            for c in old.__table__.columns
            if c.name != "id"
        }
    )
    session.add(stale)
    session.flush()
    row.episode_id = stale.id
    session.flush()

    shadow_run.cycle(session, NOW + timedelta(seconds=30))

    assert row.simulated_handover_attempted_at == NOW + timedelta(seconds=30)


@pytest.mark.parametrize(
    "column",
    [
        "simulated_phase",
        "simulated_phase_deadline_at",
        "simulated_on_seconds",
        "simulated_off_seconds",
        "simulated_cycle_source",
        "simulated_warm_locked",
    ],
)
def test_an_incomplete_cycle_state_is_not_resumed(
    session: Session, monkeypatch: pytest.MonkeyPatch, column: str
) -> None:
    zone = _in_notbetrieb(session)
    setattr(_actuator_state(session, zone, emergency_actuator_plan.KIND_SWITCH), column, None)
    session.flush()
    seen: list[object] = []
    real = emergency_actuator_plan.plan_switch

    def spy(prior: Any, inp: Any) -> Any:
        seen.append(prior)
        return real(prior, inp)

    monkeypatch.setattr(emergency_actuator_plan, "plan_switch", spy)
    before = len(session.scalars(select(ActuatorDecision)).all())

    shadow_run.cycle(session, NOW + timedelta(seconds=30))

    assert seen == [None]
    assert len(session.scalars(select(ActuatorDecision)).all()) > before


def test_switching_emergency_operation_off_closes_the_open_episode(session: Session) -> None:
    zone = _in_notbetrieb(session)
    zone.sensor_failure_enabled = False
    session.flush()

    shadow_run.cycle(session, NOW + timedelta(seconds=30))

    assert session.scalars(select(SensorFailureEpisode)).one().ended_at is not None


# --- safe-start wait, history, feed-forward ----------------------------------------------


@pytest.mark.parametrize(
    ("existing", "new", "expected"),
    [
        (NOW + timedelta(seconds=1), None, NOW + timedelta(seconds=1)),  # still pending
        (NOW, None, None),  # ends now: elapsed
        (NOW - timedelta(seconds=1), None, None),  # elapsed
    ],
)
def test_a_wait_ending_now_or_earlier_is_dropped(
    existing: datetime, new: datetime | None, expected: datetime | None
) -> None:
    row = SimpleNamespace(pi_awaiting_boundary_until=existing)
    reset = SimpleNamespace(
        integral=Decimal(0),
        last_evaluated_at=NOW.replace(tzinfo=UTC),
        setpoint_context_key=None,
        modulator=SimpleNamespace(window_start=None, frozen_duty=None, remainder_s=Decimal(0)),
        awaiting_boundary_until=new,
        last_reset_reason=None,
    )

    shadow_run._write_reset_state(row, reset)  # type: ignore[arg-type]

    assert row.pi_awaiting_boundary_until == expected


def test_the_heating_history_is_the_zones_own_newest_heating(session: Session) -> None:
    create_settings(session)
    zone = create_zone(session, "a")
    other = create_zone(session, "b")
    _decision(session, zone, NOW - timedelta(hours=2), True)
    _decision(session, zone, NOW - timedelta(hours=1), False)
    _decision(session, other, NOW - timedelta(minutes=5), True)

    assert shadow_run._heating_history(session, zone.id) == (
        (NOW - timedelta(hours=2)).replace(tzinfo=UTC),
        None,
    )


def test_the_feedforward_window_includes_a_sample_exactly_at_its_start(session: Session) -> None:
    create_settings(session)
    zone, wall, _trv, _relais = _setup_zone_for_outdoor(session)
    settings = session.get(Setting, 1)
    assert settings is not None
    settings.outdoor_temperature_source_device_id = wall.id
    since = NOW - timedelta(hours=1) - shadow_run.FEEDFORWARD_OUTDOOR_TIMEOUT
    _trv_measurement(session, wall, value=Decimal("0.0"), at=since)
    _trv_measurement(session, wall, value=Decimal("10.0"), at=NOW - timedelta(minutes=30))
    parameter = SimpleNamespace(
        pi_feedforward_enabled=True,
        pi_feedforward_smoothing_hours=1,
        pi_feedforward_gain=Decimal("0.02"),
    )

    duty = shadow_run._zone_feedforward_duty(
        session, settings, parameter, Decimal("21.0"), NOW  # type: ignore[arg-type]
    )

    # Mean over the hour is 5 °C (half 0, half 10): 0.02 * (21 - 5).
    assert duty == Decimal("0.32")


def _setup_zone_for_outdoor(session: Session) -> tuple[Zone, Device, None, None]:
    zone = create_zone(session, "aussen")
    device = Device(
        integration_id=_integration_id(session), external_id="aussen", display_name="Außen"
    )
    session.add(device)
    session.flush()
    _link(session, device, "temperature")
    return zone, device, None, None


# --- manual intervention -----------------------------------------------------------------


def test_the_newest_pending_request_wins(session: Session) -> None:
    create_settings(session)
    zone = create_zone(session, "a")
    for reason, integral in (
        (RESET_REASON_MANUAL_SET, Decimal("0.5")),
        (RESET_REASON_MANUAL_RESET, Decimal("0")),
    ):
        session.add(
            PiManualRequest(
                zone_id=zone.id, reason=reason, integral=integral, requested_at=NOW
            )
        )
        session.flush()

    assert shadow_run._claim_manual_request(session, zone.id) == (
        RESET_REASON_MANUAL_RESET,
        Decimal("0"),
    )
    assert session.scalars(select(PiManualRequest)).all() == []


def test_a_missing_audit_source_does_not_stop_the_cycle(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    create_settings(session)
    zone = create_zone(session, "a")

    def missing(*_args: object, **_kwargs: object) -> None:
        raise ValueError("Quelle fehlt")

    monkeypatch.setattr(shadow_run.audit, "record", missing)

    shadow_run._log_dropped_request(session, zone, (RESET_REASON_MANUAL_SET, Decimal(0)), "x")

    assert session.scalars(select(AuditEvent)).all() == []


# --- PI wiring ---------------------------------------------------------------------------


def _cycle_one(session: Session, zone: Zone, now: datetime) -> ShadowDecision:
    return _row_for(shadow_run.cycle(session, now), zone)


def _schedule_frost_mode(session: Session, zone: Zone) -> None:
    settings = session.get(Setting, 1)
    assert settings is not None
    mode_id = settings.frost_protection_mode_id
    for point in session.scalars(select(SchedulePoint).where(SchedulePoint.zone_id == zone.id)):
        point.setpoint_mode_id = mode_id
    session.add(
        ZoneSetpoint(zone_id=zone.id, setpoint_mode_id=mode_id, temperature_c=Decimal("19.0"))
    )
    session.flush()


def _state(session: Session, zone: Zone) -> ZoneState:
    state = session.get(ZoneState, zone.id)
    assert state is not None
    return state


def test_an_armed_zone_does_not_wait_again_on_the_next_armed_cycle(session: Session) -> None:
    zone = _pi_zone(session, "a")
    settings = session.get(Setting, 1)
    assert settings is not None
    settings.control_armed = True
    _state(session, zone).pi_last_control_armed = True

    row = _cycle_one(session, zone, NOW)

    assert row.effective_controller == "pi"


def test_nothing_is_reported_as_dropped_when_there_is_no_integral(session: Session) -> None:
    zone = _pi_zone(session, "a", measured_c=Decimal("25.0"))
    _state(session, zone).pi_integral = Decimal(0)
    _decision(session, zone, NOW - timedelta(days=5), False)

    row = _cycle_one(session, zone, NOW)

    assert row.pi_reset_reason != RESET_REASON_NO_HEATING
    assert row.pi_integrator_action != shadow_run.INTEGRATOR_RESET


def test_a_scheduled_frost_setpoint_gates_pi_as_frost(session: Session) -> None:
    zone = _pi_zone(session, "a")
    _schedule_frost_mode(session, zone)

    row = _cycle_one(session, zone, NOW)

    assert row.pi_reset_reason == RESET_REASON_FROST


def test_the_logged_error_and_proportional_term_use_the_calibrated_reading(
    session: Session,
) -> None:
    zone = _pi_zone(session, "a", measured_c=COLD_C)
    zone.temperature_offset_k = Decimal("0.50")
    zone.pi_gain_per_k = Decimal("0.25")

    row = _cycle_one(session, zone, NOW)

    # 21.0 - (18.0 + 0.5) = 2.5 K; 0.25 per K * 2.5 K.
    assert row.pi_error_k == Decimal("2.5")
    assert row.pi_proportional_term == Decimal("0.625")


@pytest.mark.parametrize(
    ("count", "status", "noted"), [(2, "ok", True), (1, "ok", False), (2, "veraltet", False)]
)
def test_the_reason_names_the_mean_only_with_several_usable_sensors(
    session: Session, count: int, status: str, noted: bool
) -> None:
    zone = _pi_zone(session, "a", pi_enabled=False)
    _state(session, zone).sensor_status_id = sensor_status_of(session, status).id
    for index in range(count):
        device = Device(
            integration_id=_integration_id(session),
            external_id=f"f{index}",
            display_name=f"f{index}",
        )
        session.add(device)
        session.flush()
        _link(session, device, "temperature")
        session.add(
            ZoneTemperatureSource(zone_id=zone.id, device_id=device.id, sort_order=index)
        )
        session.flush()
        _trv_measurement(session, device, value=COLD_C, at=NOW)

    row = _cycle_one(session, zone, NOW)

    assert ("Mittelwert aus" in row.reason) is noted
