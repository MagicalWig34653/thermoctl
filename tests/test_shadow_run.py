"""Tests for the shadow run (`thermoctl.services.shadow_run`).

This task is measured by its tests (assignment task 9): that exactly one row per zone
and cycle is produced, that the minimum switching duration via `seit_s` really has an
effect, that a broken zone does not hold up the rest — and above all, that in this
phase nothing gets published anywhere.
"""

import asyncio
import contextlib
import json
import types
from collections.abc import Iterator, Mapping
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from threading import Event

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.testclient import TestClient

from tests.helpers import (
    capability,
    create_device,
    create_mode,
    create_settings,
    create_zone,
    create_zone_state,
    integration,
    role,
    sensor_status_of,
    source,
)
from thermoctl import app as app_modul
from thermoctl.app import create_app
from thermoctl.config import Settings, get_settings
from thermoctl.db.base import Base
from thermoctl.db.engine import session_factory
from thermoctl.db.models.device import ZoneDevice, ZoneTemperatureSource
from thermoctl.db.models.lookup import DeviceCapability, SensorStatus
from thermoctl.db.models.measurement import Measurement
from thermoctl.db.models.operations import AuditEvent, ClusterClaim, Setting
from thermoctl.db.models.override import ZoneOverride
from thermoctl.db.models.state import ShadowDecision, ZoneState
from thermoctl.db.models.zone import Zone, ZoneSetpoint
from thermoctl.domain.zone_settings import on_off_actuators_only
from thermoctl.integrations.mqtt import client as client_modul
from thermoctl.integrations.mqtt.client import MqttClient
from thermoctl.services import cluster, fault_dispatch, meross_refresh, shadow_run
from thermoctl.services import shadow_loop as loop_modul
from thermoctl.services.ingest import advance_zone_state

NOW = datetime(2026, 8, 29, 8, 0)
DATENPFAD = Path(__file__).parent / "sample_data" / "installation-examples.json"


def _own_database(tmp_path: Path, name: str) -> tuple[Engine, sessionmaker[Session]]:
    """A dedicated, named SQLite file per test.

    `_schattenschleife` and `_mqtt_nachricht_verarbeiten` open their own sessions
    via `app.state.session_factory` -- the transaction-isolated `session` fixture
    in this file does not fit here, because these functions have to commit to
    achieve anything that a second, independently opened session can see again.
    """
    engine = create_engine(f"sqlite:///{tmp_path}/{name}.db", future=True)
    Base.metadata.create_all(engine)
    return engine, session_factory(engine)


def _zone_with_state(
    session: Session,
    name: str,
    *,
    measured_c: Decimal | None,
    now: datetime = NOW,
    status: str = "ok",
) -> Zone:
    zone = create_zone(session, name)
    state = ZoneState(
        zone_id=zone.id,
        temperature_c=measured_c,
        measured_at=now,
        sensor_status_id=sensor_status_of(session, status).id,
        updated_at=now,
    )
    session.add(state)
    session.flush()
    return zone


def test_one_cycle_with_a_fresh_reading_writes_a_row_with_a_reason(
    session: Session,
) -> None:
    create_settings(session, hysteresis=Decimal("0.30"))
    zone = _zone_with_state(session, "büro", measured_c=Decimal("10.0"))

    rows = shadow_run.cycle(session, NOW)

    assert len(rows) == 1
    row = rows[0]
    assert row.zone_id == zone.id
    assert row.would_heat is True
    assert row.outcome_code == "heizen"
    assert row.reason and "Ist" in row.reason
    assert row.previous_would_heat is None  # no history in the first cycle
    assert session.query(ShadowDecision).count() == 1


def test_frost_setpoint_is_selected_for_the_exact_zone_and_configured_mode(
    session: Session,
) -> None:
    settings = create_settings(session)
    other_mode = create_mode(session, "other")
    target = create_zone(session, "target-frost")
    other = create_zone(session, "other-frost")
    session.add_all([
        ZoneSetpoint(
            zone_id=target.id,
            setpoint_mode_id=settings.frost_protection_mode_id,
            temperature_c=Decimal("12.0"),
        ),
        ZoneSetpoint(
            zone_id=target.id,
            setpoint_mode_id=other_mode.id,
            temperature_c=Decimal("13.0"),
        ),
        ZoneSetpoint(
            zone_id=other.id,
            setpoint_mode_id=settings.frost_protection_mode_id,
            temperature_c=Decimal("14.0"),
        ),
    ])
    session.flush()

    assert shadow_run._frost_setpoint(session, target, settings) == Decimal("12.0")


def test_missing_zone_frost_setpoint_does_not_leak_from_neighbouring_rows(
    session: Session,
) -> None:
    settings = create_settings(session)
    lower = create_zone(session, "lower-frost")
    target = create_zone(session, "missing-frost")
    upper = create_zone(session, "upper-frost")
    lower_mode = create_mode(session, "lower-mode")
    upper_mode = create_mode(session, "upper-mode")
    session.add_all([
        ZoneSetpoint(
            zone_id=lower.id,
            setpoint_mode_id=settings.frost_protection_mode_id,
            temperature_c=Decimal("10.0"),
        ),
        ZoneSetpoint(
            zone_id=upper.id,
            setpoint_mode_id=settings.frost_protection_mode_id,
            temperature_c=Decimal("11.0"),
        ),
        ZoneSetpoint(
            zone_id=target.id,
            setpoint_mode_id=lower_mode.id,
            temperature_c=Decimal("12.0"),
        ),
        ZoneSetpoint(
            zone_id=target.id,
            setpoint_mode_id=upper_mode.id,
            temperature_c=Decimal("13.0"),
        ),
    ])
    session.flush()

    assert shadow_run._frost_setpoint(session, target, settings) == Decimal("16.0")


def testprevious_state_uses_only_the_target_zones_latest_uninterrupted_run(
    session: Session,
) -> None:
    create_settings(session)
    target = create_zone(session, "target-history")
    other = create_zone(session, "other-history")
    for zone, moment, heating in (
        (target, NOW - timedelta(seconds=40), False),
        (target, NOW - timedelta(seconds=30), True),
        (target, NOW - timedelta(seconds=10), True),
        (other, NOW - timedelta(seconds=5), False),
    ):
        session.add(ShadowDecision(
            decided_at=moment,
            zone_id=zone.id,
            temperature_c=Decimal("20.0"),
            setpoint_c=Decimal("21.0"),
            setpoint_reason="Test",
            would_heat=heating,
            previous_would_heat=None,
            outcome_code="test",
            reason="Test",
        ))
    session.flush()

    assert shadow_run.previous_state(session, target.id, NOW) == (True, 30, True, "hysteresis")


def test_emptyprevious_state_does_not_leak_from_lower_or_higher_zone_ids(
    session: Session,
) -> None:
    create_settings(session)
    lower = create_zone(session, "lower-history")
    target = create_zone(session, "empty-history")
    upper = create_zone(session, "upper-history")
    for zone in (lower, upper):
        session.add(ShadowDecision(
            decided_at=NOW - timedelta(seconds=10),
            zone_id=zone.id,
            temperature_c=Decimal("20.0"),
            setpoint_c=Decimal("21.0"),
            setpoint_reason="Test",
            would_heat=True,
            previous_would_heat=None,
            outcome_code="test",
            reason="Test",
        ))
    session.flush()

    assert shadow_run.previous_state(session, target.id, NOW) == (False, None, None, None)


def test_shadow_valve_protection_closes_on_schedule_without_claiming_actuation(
    session: Session,
) -> None:
    create_settings(session)
    zone = _zone_with_state(session, "ventilschutz", measured_c=Decimal("21.0"))
    zone.created_at = NOW - timedelta(days=31)
    zone.valve_protection_enabled = True
    zone.valve_protection_interval_days = 30
    zone.valve_protection_duration_minutes = 10
    zone.min_on_seconds = 0
    zone.min_off_seconds = 0
    session.flush()

    first = shadow_run.cycle(session, NOW)[0]
    middle = shadow_run.cycle(session, NOW + timedelta(minutes=5))[0]
    session.expire_all()  # same persisted facts a newly started process would read
    last_on = shadow_run.cycle(session, NOW + timedelta(minutes=9, seconds=59))[0]
    state_at_end = session.get(ZoneState, zone.id)
    assert state_at_end is not None
    state_at_end.temperature_c = Decimal("16.0")  # inside hysteresis, normally "keep state"
    ended = shadow_run.cycle(session, NOW + timedelta(minutes=10))[0]

    assert [first.outcome_code, middle.outcome_code, last_on.outcome_code] == [
        "ventilschutz", "ventilschutz", "ventilschutz",
    ]
    assert ended.would_heat is False
    state = session.get(ZoneState, zone.id)
    assert state is not None
    assert state.valve_protection_started_at is None
    assert state.last_valve_protection_at == NOW + timedelta(minutes=10)


def test_completed_shadow_valve_protection_does_not_fill_every_following_cycle(
    session: Session,
) -> None:
    create_settings(session)
    zone = _zone_with_state(session, "shadow-cadence", measured_c=Decimal("21.0"))
    zone.created_at = NOW - timedelta(days=2)
    zone.valve_protection_enabled = True
    zone.valve_protection_interval_days = 1
    zone.valve_protection_duration_minutes = 10
    zone.min_on_seconds = 0
    zone.min_off_seconds = 0
    session.flush()

    started = shadow_run.cycle(session, NOW)[0]
    ended = shadow_run.cycle(session, NOW + timedelta(minutes=10))[0]
    following = shadow_run.cycle(session, NOW + timedelta(minutes=11))[0]

    assert started.outcome_code == "ventilschutz"
    assert ended.outcome_code != "ventilschutz"
    assert following.outcome_code != "ventilschutz"


def test_regular_heating_ends_protection_and_keeps_its_hysteresis_state(
    session: Session,
) -> None:
    create_settings(session, hysteresis=Decimal("0.30"))
    zone = _zone_with_state(session, "regular-takes-over", measured_c=Decimal("21.0"))
    zone.created_at = NOW - timedelta(days=31)
    zone.valve_protection_enabled = True
    zone.valve_protection_interval_days = 30
    zone.valve_protection_duration_minutes = 10
    zone.min_on_seconds = 0
    zone.min_off_seconds = 0
    session.flush()

    protection = shadow_run.cycle(session, NOW)[0]
    state = session.get(ZoneState, zone.id)
    assert state is not None
    state.temperature_c = Decimal("15.0")
    regular = shadow_run.cycle(session, NOW + timedelta(minutes=1))[0]
    assert state.valve_protection_started_at is None
    state.temperature_c = Decimal("16.0")
    held_by_hysteresis = shadow_run.cycle(session, NOW + timedelta(minutes=2))[0]

    assert protection.outcome_code == "ventilschutz"
    assert regular.outcome_code == "heizen"
    assert held_by_hysteresis.would_heat is True
    assert held_by_hysteresis.outcome_code == "unveraendert"


def test_valve_protection_duration_is_independent_of_minimum_on_time(
    session: Session,
) -> None:
    create_settings(session)
    zone = _zone_with_state(session, "exact-duration", measured_c=Decimal("21.0"))
    zone.created_at = NOW - timedelta(days=2)
    zone.valve_protection_enabled = True
    zone.valve_protection_interval_days = 1
    zone.valve_protection_duration_minutes = 10
    zone.min_on_seconds = 300
    zone.min_off_seconds = 0
    session.flush()

    moments = [
        NOW,
        NOW + timedelta(minutes=1),
        NOW + timedelta(minutes=4, seconds=59),
        NOW + timedelta(minutes=5),
        NOW + timedelta(minutes=9, seconds=59),
        NOW + timedelta(minutes=10),
    ]
    rows = [shadow_run.cycle(session, moment)[0] for moment in moments]

    assert [row.outcome_code for row in rows[:-1]] == ["ventilschutz"] * 5
    assert rows[-1].would_heat is False
    state = session.get(ZoneState, zone.id)
    assert state is not None
    assert state.last_regular_heat_at is None
    assert state.last_valve_protection_at == moments[-1]


def test_equal_interval_and_duration_waits_a_full_interval_after_completion(
    session: Session,
) -> None:
    create_settings(session)
    zone = _zone_with_state(session, "equal", measured_c=Decimal("21.0"))
    zone.created_at = NOW - timedelta(days=2)
    zone.valve_protection_enabled = True
    zone.valve_protection_interval_days = 1
    zone.valve_protection_duration_minutes = 1440
    zone.min_on_seconds = 0
    zone.min_off_seconds = 0
    session.flush()

    started = shadow_run.cycle(session, NOW)[0]
    ended = shadow_run.cycle(session, NOW + timedelta(days=1))[0]
    next_cycle = shadow_run.cycle(session, NOW + timedelta(days=1, minutes=1))[0]

    assert started.outcome_code == "ventilschutz"
    assert ended.would_heat is False
    assert next_cycle.would_heat is False
    state = session.get(ZoneState, zone.id)
    assert state is not None
    assert state.valve_protection_started_at is None
    assert state.last_valve_protection_at == NOW + timedelta(days=1)


def test_expired_valve_protection_is_closed_even_after_missing_its_exact_deadline(
    session: Session,
) -> None:
    create_settings(session)
    zone = _zone_with_state(session, "late-protection-end", measured_c=Decimal("21.0"))
    zone.created_at = NOW - timedelta(days=2)
    zone.valve_protection_enabled = True
    zone.valve_protection_interval_days = 1
    zone.valve_protection_duration_minutes = 10
    zone.min_on_seconds = 0
    zone.min_off_seconds = 0
    state = session.get(ZoneState, zone.id)
    assert state is not None
    state.valve_protection_started_at = NOW - timedelta(minutes=11)
    session.flush()

    row = shadow_run.cycle(session, NOW)[0]

    assert row.outcome_code != "ventilschutz"
    assert state.valve_protection_started_at is None
    assert state.last_valve_protection_at == NOW


def test_valve_protection_becomes_due_at_the_exact_interval_boundary(
    session: Session,
) -> None:
    create_settings(session)
    zone = _zone_with_state(session, "exact-protection-due", measured_c=Decimal("21.0"))
    zone.created_at = NOW - timedelta(days=30)
    zone.valve_protection_enabled = True
    zone.valve_protection_interval_days = 30
    zone.min_on_seconds = 0
    zone.min_off_seconds = 0
    session.flush()

    row = shadow_run.cycle(session, NOW)[0]

    assert row.outcome_code == "ventilschutz"


def test_only_an_active_override_of_the_same_zone_blocks_valve_protection(
    session: Session,
) -> None:
    create_settings(session)
    target = _zone_with_state(session, "target-override", measured_c=Decimal("21.0"))
    other = _zone_with_state(session, "other-override", measured_c=Decimal("21.0"))
    for zone in (target, other):
        zone.created_at = NOW - timedelta(days=31)
        zone.valve_protection_enabled = True
        zone.valve_protection_interval_days = 30
        zone.min_on_seconds = 0
        zone.min_off_seconds = 0
    session.add_all([
        ZoneOverride(
            zone_id=target.id,
            temperature_c=Decimal("21.0"),
            starts_at=NOW - timedelta(hours=1),
            ends_at=NOW + timedelta(hours=1),
            source_id=source(session, "system").id,
        ),
        ZoneOverride(
            zone_id=other.id,
            temperature_c=Decimal("21.0"),
            starts_at=NOW + timedelta(hours=1),
            ends_at=None,
            source_id=source(session, "system").id,
        ),
    ])
    session.flush()

    rows = shadow_run.cycle(session, NOW)
    by_zone = {row.zone_id: row for row in rows}

    assert by_zone[target.id].outcome_code != "ventilschutz"
    assert by_zone[other.id].outcome_code == "ventilschutz"


def test_override_is_active_at_its_start_and_inactive_at_its_end(
    session: Session,
) -> None:
    create_settings(session)
    starts_now = _zone_with_state(session, "override-start", measured_c=Decimal("21.0"))
    ends_now = _zone_with_state(session, "override-end", measured_c=Decimal("21.0"))
    for zone in (starts_now, ends_now):
        zone.created_at = NOW - timedelta(days=31)
        zone.valve_protection_enabled = True
        zone.valve_protection_interval_days = 30
        zone.min_on_seconds = 0
        zone.min_off_seconds = 0
    session.add_all([
        ZoneOverride(
            zone_id=starts_now.id,
            temperature_c=Decimal("21.0"),
            starts_at=NOW,
            ends_at=NOW + timedelta(hours=1),
            source_id=source(session, "system").id,
        ),
        ZoneOverride(
            zone_id=ends_now.id,
            temperature_c=Decimal("21.0"),
            starts_at=NOW - timedelta(hours=1),
            ends_at=NOW,
            source_id=source(session, "system").id,
        ),
    ])
    session.flush()

    rows = shadow_run.cycle(session, NOW)
    by_zone = {row.zone_id: row for row in rows}

    assert by_zone[starts_now.id].outcome_code != "ventilschutz"
    assert by_zone[ends_now.id].outcome_code == "ventilschutz"


def test_recent_regular_heating_prevents_a_due_valve_protection_run(session: Session) -> None:
    create_settings(session)
    zone = _zone_with_state(session, "bewegt", measured_c=Decimal("21.0"))
    zone.created_at = NOW - timedelta(days=90)
    zone.valve_protection_enabled = True
    zone.min_off_seconds = 0
    session.add(ShadowDecision(
        decided_at=NOW - timedelta(days=29), zone_id=zone.id,
        temperature_c=Decimal("15.0"), setpoint_c=Decimal("16.0"),
        setpoint_reason="Zeitplan", would_heat=True, previous_would_heat=False,
        outcome_code="heizen", reason="Reguläres Heizen",
    ))
    session.flush()

    row = shadow_run.cycle(session, NOW)[0]

    assert row.would_heat is False
    assert row.outcome_code != "ventilschutz"
    state = session.get(ZoneState, zone.id)
    assert state is not None
    assert state.last_regular_heat_at == NOW - timedelta(days=29)


def test_empty_regular_heat_history_is_compacted_only_once(
    session: Session, monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_settings(session)
    zone = _zone_with_state(session, "never-heated", measured_c=Decimal("21.0"))
    zone.min_on_seconds = 0
    zone.min_off_seconds = 0
    session.flush()
    original_scalar = session.scalar
    bridge_queries = 0

    def counting_scalar(statement, *args, **kwargs):
        nonlocal bridge_queries
        sql = str(statement)
        if "shadow_decision" in sql and "outcome_code" in sql:
            bridge_queries += 1
        return original_scalar(statement, *args, **kwargs)

    monkeypatch.setattr(session, "scalar", counting_scalar)

    for minute in range(3):
        shadow_run.cycle(session, NOW + timedelta(minutes=minute))

    state = session.get(ZoneState, zone.id)
    assert state is not None
    assert bridge_queries == 1
    assert state.regular_heat_history_compacted is True
    assert state.last_regular_heat_at is None


def test_valve_protection_timestamps_keep_microseconds_after_a_database_roundtrip(
    session: Session,
) -> None:
    create_settings(session)
    moment = NOW.replace(microsecond=987654)
    zone = _zone_with_state(session, "precise", measured_c=Decimal("21.0"), now=moment)
    state = session.get(ZoneState, zone.id)
    assert state is not None
    state.last_regular_heat_at = moment
    state.valve_protection_started_at = moment
    state.last_valve_protection_at = moment
    session.flush()
    session.expire(state)

    assert state.last_regular_heat_at == moment
    assert state.valve_protection_started_at == moment
    assert state.last_valve_protection_at == moment


def test_several_cycles_with_an_unchanged_situation_yield_unchanged_without_a_flood_of_rows(
    session: Session,
) -> None:
    create_settings(session, hysteresis=Decimal("0.30"))
    # Frost-protection fallback is 16.0 °C (no schedule configured); 16.0 °C sits
    # inside the ±0.30 K hysteresis band and therefore never changes anything.
    zone = _zone_with_state(session, "flur", measured_c=Decimal("16.0"))
    # Minimum switching duration set to 0: otherwise rule 5 (minimum switching
    # duration) would already kick in from the second cycle and yield
    # 'gesperrt_mindestdauer' instead of 'unverändert' — regardless of the fact
    # that nothing about the situation changed. That is not the behavior this
    # test is meant to demonstrate here (the next test covers that).
    zone.min_on_seconds = 0
    zone.min_off_seconds = 0
    session.flush()

    for i in range(3):
        result = shadow_run.cycle(session, NOW + timedelta(minutes=i))
        assert len(result) == 1  # exactly one row per cycle, no gap

    rows = list(
        session.scalars(
            select(ShadowDecision)
            .where(ShadowDecision.zone_id == zone.id)
            .order_by(ShadowDecision.decided_at)
        )
    )
    assert len(rows) == 3  # no flood of rows across the three cycles
    assert [z.outcome_code for z in rows] == ["unveraendert"] * 3
    assert [z.would_heat for z in rows] == [False, False, False]


def test_the_elapsed_time_grows_across_cycles_and_resets_on_a_change(
    session: Session,
) -> None:
    """The minimum switching duration only works if `seit_s` keeps growing across cycles.

    Without deriving it from the zone's own decision history, `seit_s` would be
    `None` on every cycle, and rule 5 (minimum switching duration) would never
    kick in during shadow operation — without a single test ever catching that.
    The sequence here forces the rule to decide twice: once while the minimum
    duration has not yet elapsed (the lock holds), once after (the lock lifts).
    """
    create_settings(session, hysteresis=Decimal("0.50"))
    zone = create_zone(session, "keller")
    zone.min_on_seconds = 100
    zone.min_off_seconds = 5
    session.flush()

    def _state(measured_c: Decimal, now: datetime) -> None:
        bisherig = session.get(ZoneState, zone.id)
        if bisherig is not None:
            session.delete(bisherig)
            session.flush()
        session.add(
            ZoneState(
                zone_id=zone.id,
                temperature_c=measured_c,
                measured_at=now,
                sensor_status_id=sensor_status_of(session, "ok").id,
                updated_at=now,
            )
        )
        session.flush()

    # Cycle 1 (t=0s): far above the setpoint (frost-protection fallback 16.0 °C) —
    # no history, stays off.
    _state(Decimal("20.0"), NOW)
    z1 = shadow_run.cycle(session, NOW)[0]
    assert z1.would_heat is False
    assert z1.outcome_code == "unveraendert"

    # Cycle 2 (t=+10s): far below the setpoint. seit_s=10s is enough for
    # min_off_seconds=5, the hysteresis switches on.
    moment_two = NOW + timedelta(seconds=10)
    _state(Decimal("5.0"), moment_two)
    z2 = shadow_run.cycle(session, moment_two)[0]
    assert z2.would_heat is True
    assert z2.outcome_code == "heizen"
    assert z2.previous_would_heat is False

    # Cycle 3 (t=+20s): above the setpoint again, but the heating phase only
    # started 10s ago — with min_on_seconds=100 the lock holds, regardless of
    # the hysteresis.
    moment_three = NOW + timedelta(seconds=20)
    _state(Decimal("20.0"), moment_three)
    z3 = shadow_run.cycle(session, moment_three)[0]
    assert z3.would_heat is True
    assert z3.outcome_code == "gesperrt_mindestdauer"
    assert z3.previous_would_heat is True

    # Cycle 4 (t=+130s): the same situation as before, but the heating phase
    # (started at cycle 2) has now been running for 120s — longer than
    # min_on_seconds=100. The lock lifts, the hysteresis switches off. That
    # would be impossible if `seit_s` had not kept growing across all three
    # preceding cycles.
    moment_four = NOW + timedelta(seconds=130)
    _state(Decimal("20.0"), moment_four)
    z4 = shadow_run.cycle(session, moment_four)[0]
    assert z4.would_heat is False
    assert z4.outcome_code == "aus"
    assert z4.previous_would_heat is True

    # Cycle 5 (t=+131s): immediately after the switch, below the setpoint again.
    # seit_s falls back to 1s on the change — too short for min_off_seconds=5,
    # the lock holds again, even though the same zone was unlocked seconds
    # earlier.
    moment_five = NOW + timedelta(seconds=131)
    _state(Decimal("5.0"), moment_five)
    z5 = shadow_run.cycle(session, moment_five)[0]
    assert z5.would_heat is False
    assert z5.outcome_code == "gesperrt_mindestdauer"


def test_a_zone_without_a_temperature_source_gets_a_no_source_row(session: Session) -> None:
    create_settings(session)
    zone = create_zone(session, "abstellraum")  # no ZoneState row at all

    rows = shadow_run.cycle(session, NOW)

    assert len(rows) == 1
    assert rows[0].zone_id == zone.id
    assert rows[0].outcome_code == "keine_quelle"
    assert rows[0].would_heat is False
    assert rows[0].temperature_c is None


def test_a_zone_without_a_window_contact_heats_despite_an_unknown_window_state(
    session: Session,
) -> None:
    create_settings(session)
    zone = _zone_with_state(session, "ohne-fensterkontakt", measured_c=Decimal("5.0"))
    state = session.get(ZoneState, zone.id)
    assert state is not None and state.window_open is None

    row = shadow_run.cycle(session, NOW)[0]

    assert row.would_heat is True
    assert row.outcome_code == "heizen"


def test_window_state_is_safe_when_only_one_required_lookup_exists(session: Session) -> None:
    create_settings(session)
    zone = _zone_with_state(session, "missing-contact-lookup", measured_c=Decimal("5.0"))
    state = session.get(ZoneState, zone.id)
    assert state is not None
    state.window_open = False
    contact = session.scalar(
        select(DeviceCapability).where(DeviceCapability.code == "contact")
    )
    if contact is not None:
        session.delete(contact)
        session.flush()

    window_role = role(session, "window_contact")
    device = create_device(session, "lookup-guard-contact")
    session.add(ZoneDevice(
        zone_id=zone.id,
        device_id=device.id,
        device_role_id=window_role.id,
    ))
    session.flush()

    assert shadow_run._window_situation(session, zone, state, NOW) == (False, None)


def test_window_closing_history_ignores_stored_future_contact_rows(session: Session) -> None:
    create_settings(session)
    zone = _zone_with_state(session, "kontakt-zukunft", measured_c=Decimal("5.0"))
    state = session.get(ZoneState, zone.id)
    assert state is not None
    state.window_open = False
    contact = capability(session, "contact")
    device = create_device(session, "kontakt-zukunft-geraet")
    session.add(ZoneDevice(
        zone_id=zone.id, device_id=device.id, device_role_id=role(session, "window_contact").id,
    ))
    for text, at in (
        ("false", NOW - timedelta(minutes=60)),
        ("true", NOW - timedelta(minutes=30)),
        ("false", NOW + timedelta(days=365)),
        ("true", NOW + timedelta(days=366)),
    ):
        session.add(Measurement(
            device_id=device.id, capability_id=contact.id, value_text=text,
            measured_at=at, received_at=NOW,
        ))
    session.flush()

    assert shadow_run._window_situation(session, zone, state, NOW) == (False, 1800)


def _actuator(session: Session, zone: Zone, *, thermostat_mode: str, suffix: str) -> None:
    device = create_device(session, f"{zone.name}-aktor{suffix}")
    session.add(ZoneDevice(
        zone_id=zone.id,
        device_id=device.id,
        device_role_id=role(session, "actuator").id,
        thermostat_mode=thermostat_mode,
    ))
    session.flush()


def test_on_off_actuators_only_is_false_for_a_zone_without_any_actuator(
    session: Session,
) -> None:
    """No actuators at all keeps the more cautious, existing behaviour -- see
    `Situation.on_off_actuators_only`'s own docstring: the zone must have *at
    least one* actuator to count as EIN/AUS-only."""
    zone = create_zone(session, "ohne-aktor")

    assert on_off_actuators_only(session, zone) is False


def test_on_off_actuators_only_is_false_for_a_mixed_zone(session: Session) -> None:
    """One self-regulating valve next to one ordinary switch -- the mixed-zone
    case the whole exception explicitly stays out of (owner's decision,
    2026-09-06): a single self-regulating actuator anywhere in the zone is
    enough to keep it out of the EIN/AUS-only category."""
    zone = create_zone(session, "gemischt")
    _actuator(session, zone, thermostat_mode="self_regulating", suffix="-heizkoerper")
    _actuator(session, zone, thermostat_mode="controlled", suffix="-schalter")

    assert on_off_actuators_only(session, zone) is False


def test_on_off_actuators_only_is_true_for_several_plain_switch_actuators(
    session: Session,
) -> None:
    """Several EIN/AUS actuators, none self-regulating -- the exception's own
    target case (e.g. two relays driving one floor-heating circuit)."""
    zone = create_zone(session, "reines-einaus")
    _actuator(session, zone, thermostat_mode="controlled", suffix="-1")
    _actuator(session, zone, thermostat_mode="controlled", suffix="-2")

    assert on_off_actuators_only(session, zone) is True


def test_closing_a_window_starts_a_growing_restart_delay(
    session: Session,
) -> None:
    settings = create_settings(session)
    settings.default_window_resume_delay_seconds = 120
    zone = _zone_with_state(session, "fensterpause", measured_c=Decimal("5.0"))
    zone.min_off_seconds = 0
    contact = DeviceCapability(code="contact", label="Kontakt")
    session.add(contact)
    session.flush()
    device_name = json.loads(DATENPFAD.read_text(encoding="utf-8"))["geraete"][0]
    device = create_device(session, device_name)
    session.add(
        ZoneDevice(
            zone_id=zone.id,
            device_id=device.id,
            device_role_id=role(session, "window_contact").id,
        )
    )
    for value, moment in (
        ("false", NOW - timedelta(seconds=30)),
        ("true", NOW - timedelta(seconds=20)),
    ):
        session.add(
            Measurement(
                device_id=device.id,
                capability_id=contact.id,
                value_text=value,
                measured_at=moment,
                received_at=moment,
            )
        )
    state = session.get(ZoneState, zone.id)
    assert state is not None
    state.window_open = False
    session.flush()

    first = shadow_run.cycle(session, NOW)[0]
    zweite = shadow_run.cycle(session, NOW + timedelta(seconds=30))[0]

    assert first.would_heat is False
    assert first.outcome_code == "aus"
    assert "Fenster seit 20s zu" in first.reason
    assert "Fenster seit 50s zu" in zweite.reason

    # Repeating the already-current value is not another closing event.
    repeated_at = NOW + timedelta(seconds=40)
    session.add(Measurement(
        device_id=device.id,
        capability_id=contact.id,
        value_text="true",
        measured_at=repeated_at,
        received_at=repeated_at,
    ))
    session.flush()
    assert shadow_run._window_situation(session, zone, state, repeated_at) == (False, 60)

    # A sensor timestamp can be slightly ahead of the cycle clock. Durations exposed
    # to the control loop are clamped to zero, never made negative or rounded up.
    future_false = NOW + timedelta(seconds=50)
    future_true = NOW + timedelta(seconds=51)
    for value, moment in (("false", future_false), ("true", future_true)):
        session.add(Measurement(
            device_id=device.id,
            capability_id=contact.id,
            value_text=value,
            measured_at=moment,
            received_at=moment,
        ))
    session.flush()
    assert shadow_run._window_situation(session, zone, state, NOW) == (False, 0)


def test_a_failing_zone_does_not_hold_up_the_others(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    create_settings(session)
    healthy = _zone_with_state(session, "gesund", measured_c=Decimal("10.0"))
    kaputt = _zone_with_state(session, "kaputt", measured_c=Decimal("10.0"))
    assert kaputt.id > healthy.id  # order by id, the way `zyklus()` walks through them

    original = shadow_run.control_parameters

    def _manchmal_kaputt(session: Session, zone: Zone) -> object:
        if zone.id == kaputt.id:
            raise RuntimeError("Simulated error in one zone")
        return original(session, zone)

    monkeypatch.setattr(shadow_run, "control_parameters", _manchmal_kaputt)

    rows = shadow_run.cycle(session, NOW)

    assert [z.zone_id for z in rows] == [healthy.id]
    # The failed attempt of the broken zone left behind no (half-finished) row —
    # the per-zone savepoint rolled it back completely.
    assert session.query(ShadowDecision).filter_by(zone_id=kaputt.id).count() == 0
    assert session.query(ShadowDecision).count() == 1


def test_a_failing_first_zone_does_not_prevent_later_zones(
    session: Session, monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_settings(session)
    broken = _zone_with_state(session, "broken-first", measured_c=Decimal("10.0"))
    healthy = _zone_with_state(session, "healthy-second", measured_c=Decimal("10.0"))
    assert broken.id < healthy.id
    original = shadow_run.control_parameters

    def fail_first(session: Session, zone: Zone) -> object:
        if zone.id == broken.id:
            raise RuntimeError("Simulated error in first zone")
        return original(session, zone)

    monkeypatch.setattr(shadow_run, "control_parameters", fail_first)

    rows = shadow_run.cycle(session, NOW)

    assert [row.zone_id for row in rows] == [healthy.id]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_no_publishing_despite_a_heating_decision(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Demonstrates the hard boundary from section 1 of the spec with a fake
    client: a full cycle arrives at 'would heat' -- yet every attempt to
    publish via the reachable MQTT client remains without effect.
    """

    class GefaelschterClient:
        def __init__(self) -> None:
            self.published: list[tuple[str, str]] = []

        async def publish(self, topic: str, payload: str) -> None:
            self.published.append((topic, payload))

    create_settings(session)
    _zone_with_state(session, "wohnzimmer", measured_c=Decimal("5.0"))
    rows = shadow_run.cycle(session, NOW)
    assert rows[0].would_heat is True  # the starting situation is armed: it would heat

    monkeypatch.setattr(client_modul.aiomqtt, "Client", GefaelschterClient)
    settings = Settings(
        _env_file=None,
        database_url="sqlite://",
        secret_key="k" * 32,
        mqtt_enabled=True,
        mqtt_host="mqtt.example.invalid",
    )

    async def leerer_handler(_topic: str, _payload: bytes, **_: object) -> None:
        return None

    client = MqttClient(settings, leerer_handler)
    gefälscht = GefaelschterClient()
    client._client = gefälscht  # type: ignore[assignment]

    result = await client.publishing(
        "zigbee2mqtt/Ventil/set", '{"state": "ON"}', switches=True
    )

    assert result is False
    assert gefälscht.published == []


def test_the_background_run_does_not_start_without_mqtt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Requirement from the assignment: without `mqtt_enabled` **and** without Meross
    credentials, no background task may be created at startup -- the test suite builds
    the application constantly. (With Meross credentials alone the shadow loop does
    start, deliberately, since finding 3 of the cross review -- see the two tests
    below.)
    """
    # A named file instead of 'sqlite://': an unnamed in-memory database would be
    # its own, empty database per connection -- the application and this test
    # would then see two different, both empty, databases, without any error
    # having occurred that would explain it.
    datenbank_url = f"sqlite:///{tmp_path}/hintergrundlauf.db"
    own_engine = create_engine(datenbank_url, future=True)
    Base.metadata.create_all(own_engine)
    settings = Settings(_env_file=None, database_url=datenbank_url, secret_key="h" * 32)
    monkeypatch.setenv("THERMOCTL_DATABASE_URL", settings.database_url)
    monkeypatch.setenv("THERMOCTL_SECRET_KEY", settings.secret_key.get_secret_value())
    # The loop-lag monitor is a task of its own with its own switch; it has its own
    # test (`test_the_lifespan_starts_the_loop_monitor_only_when_enabled`).
    monkeypatch.setenv("THERMOCTL_LOOP_MONITOR_ENABLED", "false")
    get_settings.cache_clear()

    def _should_not_have_started(*args: object, **kwargs: object) -> None:
        raise AssertionError(
            "asyncio.create_task() was called even though mqtt_enabled=False"
        )

    monkeypatch.setattr(app_modul.asyncio, "create_task", _should_not_have_started)

    anwendung = create_app()
    anwendung.state.engine.dispose()
    anwendung.state.engine = own_engine
    anwendung.state.session_factory = lambda: Session(own_engine)

    with TestClient(anwendung):
        pass

    own_engine.dispose()
    get_settings.cache_clear()


@pytest.mark.parametrize(
    ("mqtt_enabled", "meross_email", "meross_password", "expected"),
    [
        (False, None, None, False),
        (True, None, None, True),
        (False, "a@b.de", "geheim", True),
        # An email without a password (or the reverse) cannot sign in -- reporting
        # that as "configured" would start a loop with nothing to reconcile.
        (False, "a@b.de", None, False),
        (False, None, "geheim", False),
    ],
)
def test_shadow_loop_needed_reflects_mqtt_and_meross_together(
    mqtt_enabled: bool,
    meross_email: str | None,
    meross_password: str | None,
    expected: bool,
) -> None:
    """Finding 3 of the cross review: the shadow loop is not gated behind
    `mqtt_enabled` alone any more -- Meross credentials alone must start it too, since
    the Meross cloud is independent of the local Zigbee2MQTT broker."""
    settings = Settings(
        _env_file=None,
        database_url="sqlite://",
        secret_key="p" * 32,
        mqtt_enabled=mqtt_enabled,
        meross_email=meross_email,
        meross_password=meross_password,  # type: ignore[arg-type]
    )
    assert loop_modul._shadow_loop_needed(settings) is expected


def test_the_lifespan_starts_the_shadow_loop_for_meross_credentials_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The gating decision proven above end to end: with `mqtt_enabled=False` but
    Meross credentials set, the lifespan still starts exactly the shadow loop -- no
    MQTT client, because there is no broker configured."""
    datenbank_url = f"sqlite:///{tmp_path}/meross-ohne-mqtt.db"
    own_engine = create_engine(datenbank_url, future=True)
    Base.metadata.create_all(own_engine)
    settings = Settings(_env_file=None, database_url=datenbank_url, secret_key="n" * 32)
    monkeypatch.setenv("THERMOCTL_DATABASE_URL", settings.database_url)
    monkeypatch.setenv("THERMOCTL_SECRET_KEY", settings.secret_key.get_secret_value())
    monkeypatch.setenv("THERMOCTL_MEROSS_EMAIL", "a@b.de")
    monkeypatch.setenv("THERMOCTL_MEROSS_PASSWORD", "geheim")
    # Only the control-loop tasks are counted here; the monitor has its own test.
    monkeypatch.setenv("THERMOCTL_LOOP_MONITOR_ENABLED", "false")
    get_settings.cache_clear()

    started: list[object] = []
    original_create_task = app_modul.asyncio.create_task

    def _recording_create_task(coro: object, *args: object, **kwargs: object) -> object:
        started.append(coro)
        return original_create_task(coro, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(app_modul.asyncio, "create_task", _recording_create_task)

    anwendung = create_app()
    anwendung.state.engine.dispose()
    anwendung.state.engine = own_engine
    anwendung.state.session_factory = lambda: Session(own_engine)

    with TestClient(anwendung):
        pass

    assert len(started) == 1
    assert started[0].cr_code.co_name == "_shadow_loop"  # type: ignore[attr-defined]

    own_engine.dispose()
    get_settings.cache_clear()


@pytest.mark.parametrize(("enabled", "expected"), [(True, ["monitor_loop_lag"]), (False, [])])
def test_the_lifespan_starts_the_loop_monitor_only_when_enabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, enabled: bool, expected: list[str]
) -> None:
    """The loop-lag monitor is started by `loop_monitor_enabled` alone -- independent of
    MQTT and Meross -- and it is the only task here, so the switch is what decides."""
    datenbank_url = f"sqlite:///{tmp_path}/monitor.db"
    own_engine = create_engine(datenbank_url, future=True)
    Base.metadata.create_all(own_engine)
    monkeypatch.setenv("THERMOCTL_DATABASE_URL", datenbank_url)
    monkeypatch.setenv("THERMOCTL_SECRET_KEY", "m" * 32)
    monkeypatch.setenv("THERMOCTL_LOOP_MONITOR_ENABLED", "true" if enabled else "false")
    get_settings.cache_clear()

    started: list[str] = []
    original_create_task = app_modul.asyncio.create_task

    def _recording_create_task(coro: object, *args: object, **kwargs: object) -> object:
        started.append(coro.cr_code.co_name)  # type: ignore[attr-defined]
        return original_create_task(coro, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(app_modul.asyncio, "create_task", _recording_create_task)

    anwendung = create_app()
    anwendung.state.engine.dispose()
    anwendung.state.engine = own_engine
    anwendung.state.session_factory = lambda: Session(own_engine)

    with TestClient(anwendung):
        pass

    assert started == expected

    own_engine.dispose()
    get_settings.cache_clear()


@contextlib.contextmanager
def _require_heartbeat_during_sql(engine: Engine, sql_prefix: str) -> Iterator[None]:
    """The loop must handle a callback before the selected DB operation can finish."""
    loop = asyncio.get_running_loop()
    result: list[bool] = []

    def pause_sql(
        _connection: object, _cursor: object, statement: str, *_args: object
    ) -> None:
        if not result and statement.startswith(sql_prefix):
            heartbeat = Event()
            loop.call_soon_threadsafe(heartbeat.set)
            result.append(heartbeat.wait(timeout=2))

    event.listen(engine, "before_cursor_execute", pause_sql)
    try:
        yield
    finally:
        event.remove(engine, "before_cursor_execute", pause_sql)
    assert result == [True], f"Die Ereignisschleife blockiert während {sql_prefix}: {result}"


@pytest.mark.anyio
async def test_the_shadow_loop_reads_the_interval_and_writes_a_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`_schattenschleife` waits out the interval configured in
    `setting.shadow_interval_seconds` and then really writes a result -- in its
    own session, as the assignment requires (not in the session that set up the
    lifespan).
    """
    engine, fabrik = _own_database(tmp_path, "schleife")
    with fabrik() as http_session:
        create_settings(http_session)
        settings = http_session.get(Setting, 1)
        assert settings is not None
        settings.shadow_interval_seconds = 42
        sensor_status_of(http_session, "keine_quelle")  # `zonenzustand_fortschreiben` needs it
        create_zone(http_session, "flur")
        http_session.commit()

    fake_app = types.SimpleNamespace(state=types.SimpleNamespace(session_factory=fabrik))
    waited: list[float] = []

    async def _sleep(seconds: float) -> None:
        waited.append(seconds)
        if len(waited) == 2:
            # Simulates the shutdown abort while the loop is waiting during the
            # second pass.
            raise asyncio.CancelledError

    monkeypatch.setattr(app_modul.asyncio, "sleep", _sleep)

    with (
        _require_heartbeat_during_sql(engine, "INSERT INTO shadow_decision"),
        pytest.raises(asyncio.CancelledError),
    ):
        await loop_modul._shadow_loop(fake_app)  # type: ignore[arg-type]

    assert waited[0] == 42  # read from setting.shadow_interval_seconds, not the
    # built-in default value

    with fabrik() as http_session:
        rows = list(http_session.scalars(select(ShadowDecision)))
    assert len(rows) == 1  # one pass before the simulated abort
    assert rows[0].outcome_code == "keine_quelle"  # the zone has no temperature source

    engine.dispose()


@pytest.mark.anyio
async def test_the_shadow_loop_still_runs_cycle_when_the_meross_sign_in_hits_a_network_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Internet outage regression: the Meross sign-in (`ensure_transport`, before
    `cycle()`) raised `URLError`, the loop's outer `except` swallowed it and `cycle()`
    never ran -- no regulation for any zone, Meross or not."""
    import urllib.error

    from thermoctl.services.meross_session import MerossSessionCache

    engine, fabrik = _own_database(tmp_path, "meross-netz")
    with fabrik() as http_session:
        create_settings(http_session)
        sensor_status_of(http_session, "keine_quelle")
        create_zone(http_session, "flur")
        http_session.commit()

    class _DownTransport:
        calls = 0

        async def post_json(self, url: str, body: object, headers: object) -> object:
            _DownTransport.calls += 1
            raise urllib.error.URLError("Temporary failure in name resolution")

    async def _no_publication(*args: object, **kwargs: object) -> None:
        return None

    monkeypatch.setattr(loop_modul, "publication_cycle", _no_publication)
    monkeypatch.setattr(
        loop_modul,
        "get_settings",
        lambda: Settings(meross_email="a@b.de", meross_password="geheim"),  # type: ignore[arg-type]
    )
    # The detached reconciliation reads its own `get_settings`; without the same
    # account there it can reset the cache this test inspects (timing dependent).
    monkeypatch.setattr(
        "thermoctl.services.meross_refresh.get_settings", loop_modul.get_settings
    )
    cache = MerossSessionCache()
    fake_app = types.SimpleNamespace(
        state=types.SimpleNamespace(
            session_factory=fabrik,
            publisher=object(),
            meross_transport=_DownTransport(),
            meross_session_cache=cache,
            publication_state=object(),
        )
    )
    waited: list[float] = []

    async def _sleep(seconds: float) -> None:
        waited.append(seconds)
        if len(waited) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(app_modul.asyncio, "sleep", _sleep)

    with pytest.raises(asyncio.CancelledError):
        await loop_modul._shadow_loop(fake_app)  # type: ignore[arg-type]

    assert _DownTransport.calls == 1
    assert cache.retry_after is not None
    with fabrik() as http_session:
        assert http_session.query(ShadowDecision).count() == 1  # cycle() ran

    engine.dispose()


@pytest.mark.anyio
async def test_the_shadow_loop_survives_a_missing_interval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a `setting` row (setup not completed), the loop must neither crash
    nor hang -- it falls back to the built-in default value and tries again next
    time."""
    engine, fabrik = _own_database(tmp_path, "ohne-setting")
    fake_app = types.SimpleNamespace(state=types.SimpleNamespace(session_factory=fabrik))
    waited: list[float] = []

    async def _sleep(seconds: float) -> None:
        waited.append(seconds)
        if len(waited) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(app_modul.asyncio, "sleep", _sleep)

    with pytest.raises(asyncio.CancelledError):
        await loop_modul._shadow_loop(fake_app)  # type: ignore[arg-type]

    assert waited == [60, 60]  # built-in default value, twice in a row

    with fabrik() as http_session:
        assert http_session.query(ShadowDecision).count() == 0  # no crash, but also no
        # row without a zone

    engine.dispose()


@pytest.mark.anyio
async def test_the_shadow_loop_runs_nothing_while_another_instance_leads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Aktiv-Bereitschafts-Verbund: a standby's shadow loop still wakes up on
    schedule, but must not advance sensor state, write a shadow decision, or touch
    the claim it does not hold -- `try_become_leader` reports `False`, and that
    alone must be enough to skip the entire rest of the pass."""
    engine, fabrik = _own_database(tmp_path, "verbund-standby")
    with fabrik() as http_session:
        create_settings(http_session)
        sensor_status_of(http_session, "keine_quelle")
        create_zone(http_session, "flur")
        http_session.add(
            ClusterClaim(
                id=1, holder_id="die-aktive-instanz", expires_at=datetime(2099, 1, 1)
            )
        )
        http_session.commit()

    fake_app = types.SimpleNamespace(state=types.SimpleNamespace(session_factory=fabrik))
    waited: list[float] = []

    async def _sleep(seconds: float) -> None:
        waited.append(seconds)
        if len(waited) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(app_modul.asyncio, "sleep", _sleep)

    with pytest.raises(asyncio.CancelledError):
        await loop_modul._shadow_loop(fake_app)  # type: ignore[arg-type]

    assert len(waited) == 2  # one full standby pass ran before the simulated abort

    with fabrik() as http_session:
        assert http_session.query(ShadowDecision).count() == 0
        claim = http_session.get(ClusterClaim, 1)
        assert claim is not None
        assert claim.holder_id == "die-aktive-instanz"  # untouched by the standby

    engine.dispose()


@pytest.mark.anyio
async def test_the_shadow_loop_claims_an_unheld_row_and_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The counterpart: an expired (or never-claimed) row is exactly what a
    takeover looks like -- this pass must claim it *and* still run the cycle
    that same pass, not wait for the next one."""
    engine, fabrik = _own_database(tmp_path, "verbund-uebernahme")
    with fabrik() as http_session:
        create_settings(http_session)
        sensor_status_of(http_session, "keine_quelle")
        create_zone(http_session, "flur")
        http_session.add(
            ClusterClaim(
                id=1,
                holder_id="eine-abgestuerzte-instanz",
                expires_at=datetime(1970, 1, 1),
            )
        )
        http_session.commit()

    fake_app = types.SimpleNamespace(state=types.SimpleNamespace(session_factory=fabrik))
    waited: list[float] = []

    async def _sleep(seconds: float) -> None:
        waited.append(seconds)
        if len(waited) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(app_modul.asyncio, "sleep", _sleep)

    with pytest.raises(asyncio.CancelledError):
        await loop_modul._shadow_loop(fake_app)  # type: ignore[arg-type]

    with fabrik() as http_session:
        assert http_session.query(ShadowDecision).count() == 1
        claim = http_session.get(ClusterClaim, 1)
        assert claim is not None
        assert claim.holder_id == cluster.instance_id()
        assert claim.expires_at > datetime(2026, 1, 1)

    engine.dispose()


@pytest.mark.anyio
async def test_the_shadow_loop_leads_before_its_first_sleep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ursache B. A freshly started instance must not sit out a whole interval
    in Bereitschaft (`cluster_standby` in `web/ui_api_rooms.py`) when nothing
    stands in its way: the claim is unheld, exactly as a real installation's
    migration seeds it (`bb4a0ff63b2d`, `holder_id=""`). Before the fix, the
    loop only ever called `try_become_leader` *after* its first
    `asyncio.sleep(interval)` -- so the claim stayed unheld, and `is_leader`
    (what `web/ui_api_rooms.py` and every actuator's `switching_allowed` check
    actually ask) read `False`, for the whole first interval. This test proves
    the claim is already held by this instance by the time the loop's very
    first `asyncio.sleep` call happens -- inspected from inside the
    monkeypatched `sleep` itself, before it has a chance to return."""
    engine, fabrik = _own_database(tmp_path, "verbund-sofort-fuehrend")
    with fabrik() as http_session:
        create_settings(http_session)
        http_session.add(ClusterClaim(id=1, holder_id="", expires_at=datetime(1970, 1, 1)))
        http_session.commit()

    fake_app = types.SimpleNamespace(state=types.SimpleNamespace(session_factory=fabrik))
    holder_seen_before_first_sleep_returns: list[str | None] = []

    async def _sleep(seconds: float) -> None:
        with fabrik() as http_session:
            claim = http_session.get(ClusterClaim, 1)
            holder_seen_before_first_sleep_returns.append(
                claim.holder_id if claim is not None else None
            )
        raise asyncio.CancelledError

    monkeypatch.setattr(app_modul.asyncio, "sleep", _sleep)

    with pytest.raises(asyncio.CancelledError):
        await loop_modul._shadow_loop(fake_app)  # type: ignore[arg-type]

    assert holder_seen_before_first_sleep_returns == [cluster.instance_id()]

    engine.dispose()


@pytest.mark.anyio
async def test_an_exception_in_the_initial_claim_does_not_end_the_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cross-review finding on Ursache B: the pre-loop claim added above sits
    in its own `try/except Exception`, deliberately -- without it, a database
    hiccup right at startup (not yet reachable, connection reset) would end the
    whole background task without a retry: it runs
    before the loop's own `try/except`, and a task that dies this way raises
    no regular pass. The exception may only surface when `_lifespan` awaits the
    task during shutdown. This raises on the very first claim
    attempt and proves the loop logs it, keeps running, and still leads on
    its first regular pass -- exactly as if the initial claim had never been
    attempted at all."""
    engine, fabrik = _own_database(tmp_path, "anspruch-schlaegt-fehl")
    with fabrik() as http_session:
        create_settings(http_session)
        sensor_status_of(http_session, "keine_quelle")
        create_zone(http_session, "flur")
        http_session.add(ClusterClaim(id=1, holder_id="", expires_at=datetime(1970, 1, 1)))
        http_session.commit()

    fake_app = types.SimpleNamespace(state=types.SimpleNamespace(session_factory=fabrik))

    original_try_become_leader = cluster.try_become_leader
    calls = 0

    def _first_attempt_fails(
        session: Session, *, holder: str, timeout_seconds: int
    ) -> bool:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("Simulated database failure during the initial claim")
        return original_try_become_leader(
            session, holder=holder, timeout_seconds=timeout_seconds
        )

    monkeypatch.setattr(cluster, "try_become_leader", _first_attempt_fails)

    waited: list[float] = []

    async def _sleep(seconds: float) -> None:
        waited.append(seconds)
        if len(waited) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(app_modul.asyncio, "sleep", _sleep)

    with pytest.raises(asyncio.CancelledError):
        await loop_modul._shadow_loop(fake_app)  # type: ignore[arg-type]

    assert calls == 2  # the initial attempt failed, the first regular pass tried again
    with fabrik() as http_session:
        claim = http_session.get(ClusterClaim, 1)
        assert claim is not None
        assert claim.holder_id == cluster.instance_id()  # led on the first regular pass
        assert http_session.query(ShadowDecision).count() == 1  # and the cycle actually ran

    engine.dispose()


@pytest.mark.anyio
async def test_the_shadow_loop_survives_an_exception_in_the_cycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An error in one cycle (here: `zonenzustand_fortschreiben` fails) does not end
    the loop -- log it, keep going, the next pass runs regularly."""
    engine, fabrik = _own_database(tmp_path, "fehler-im-zyklus")
    with fabrik() as http_session:
        create_settings(http_session)
        sensor_status_of(http_session, "keine_quelle")
        create_zone(http_session, "flur")
        http_session.commit()

    fake_app = types.SimpleNamespace(state=types.SimpleNamespace(session_factory=fabrik))

    aufrufe = 0
    original = loop_modul.advance_zone_state

    def _first_attempt_fails(session: Session, now: datetime) -> None:
        nonlocal aufrufe
        aufrufe += 1
        if aufrufe == 1:
            raise ValueError("Simulated error in the first cycle")
        original(session, now)

    monkeypatch.setattr(loop_modul, "advance_zone_state", _first_attempt_fails)

    waited: list[float] = []

    async def _sleep(seconds: float) -> None:
        waited.append(seconds)
        if len(waited) == 3:
            raise asyncio.CancelledError

    monkeypatch.setattr(app_modul.asyncio, "sleep", _sleep)

    with pytest.raises(asyncio.CancelledError):
        await loop_modul._shadow_loop(fake_app)  # type: ignore[arg-type]

    assert aufrufe == 2  # the first attempt failed, the second continued regularly
    with fabrik() as http_session:
        assert http_session.query(ShadowDecision).count() == 1  # only the second cycle wrote

    engine.dispose()


@pytest.mark.anyio
async def test_the_shadow_loop_triggers_retention_once_a_day(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both retention jobs run from the same loop once per day, not every cycle."""
    engine, fabrik = _own_database(tmp_path, "aufbewahrung")
    with fabrik() as http_session:
        create_settings(http_session)
        sensor_status_of(http_session, "keine_quelle")
        create_zone(http_session, "flur")
        http_session.commit()

    fake_app = types.SimpleNamespace(state=types.SimpleNamespace(session_factory=fabrik))

    # The first call sets 'naechste_aufbewahrung' to NOW+1 day; the second (the
    # measurement time of the single cycle before the abort) is two days later --
    # well above that, so retention must show up exactly once.
    moments = iter([NOW, NOW + timedelta(days=2)])
    monkeypatch.setattr(loop_modul, "utcnow", lambda: next(moments))

    aufrufe: list[tuple[str, datetime]] = []
    delete_measurements_original = loop_modul.delete_old_measurements
    delete_shadow_original = loop_modul.delete_old_shadow_decisions

    def _measurements(session: Session, now: datetime, **kwargs: object) -> int:
        aufrufe.append(("measurement", now))
        return delete_measurements_original(session, now, **kwargs)  # type: ignore[arg-type]

    def _shadow(session: Session, now: datetime, **kwargs: object) -> int:
        aufrufe.append(("shadow_decision", now))
        return delete_shadow_original(session, now, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(loop_modul, "delete_old_measurements", _measurements)
    monkeypatch.setattr(loop_modul, "delete_old_shadow_decisions", _shadow)

    waited: list[float] = []

    async def _sleep(seconds: float) -> None:
        waited.append(seconds)
        if len(waited) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(app_modul.asyncio, "sleep", _sleep)

    with (
        _require_heartbeat_during_sql(engine, "SELECT measurement.id"),
        pytest.raises(asyncio.CancelledError),
    ):
        await loop_modul._shadow_loop(fake_app)  # type: ignore[arg-type]

    assert aufrufe == [
        ("measurement", NOW + timedelta(days=2)),
        ("shadow_decision", NOW + timedelta(days=2)),
    ]

    engine.dispose()

    engine.dispose()


@pytest.mark.anyio
async def test_processing_an_mqtt_message_writes_in_its_own_session(
    tmp_path: Path,
) -> None:
    """The lifespan's MQTT handler processes a message in a freshly opened session
    -- independent of the one that started the service."""
    engine, fabrik = _own_database(tmp_path, "mqtt-handler")
    with fabrik() as http_session:
        integration(http_session, "zigbee2mqtt")
        http_session.add(DeviceCapability(code="temperature", label="Temperaturmessung"))
        http_session.commit()

    fake_app = types.SimpleNamespace(state=types.SimpleNamespace(session_factory=fabrik))
    settings = Settings(
        _env_file=None,
        database_url="sqlite://",
        secret_key="q" * 32,
        mqtt_base_topic="testbasis",
    )

    with _require_heartbeat_during_sql(engine, "INSERT INTO measurement"):
        await app_modul._process_mqtt_message(
            fake_app,  # type: ignore[arg-type]
            settings,
            "testbasis/Sensor1",
            b'{"temperature": 21.5}',
        )

    with fabrik() as http_session:
        count = http_session.query(Measurement).count()
    assert count == 1

    engine.dispose()


class _HangingStream:
    """An MQTT message stream that never delivers -- like a real, quiet connection.

    It only breaks off when the task is cancelled from outside. That is exactly
    the case that must reliably work on shutdown: without a hanging process.
    """

    def __aiter__(self) -> _HangingStream:
        return self

    async def __anext__(self) -> object:
        await asyncio.Event().wait()
        raise AssertionError("unreachable")  # pragma: no cover


class _FalscherAiomqttClient:
    def __init__(self, **_argumente: object) -> None:
        self.messages = _HangingStream()

    async def __aenter__(self) -> _FalscherAiomqttClient:
        return self

    async def __aexit__(self, *_argumente: object) -> None:
        return None

    async def subscribe(self, _topic: str) -> None:
        return None

    async def publish(self, _topic: str, _payload: str) -> None:
        return None


def test_the_lifespan_starts_and_stops_mqtt_and_the_shadow_loop_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The actual proof of 'clean shutdown': both background tasks run
    (the MQTT connection deliberately hangs in a never-delivering message loop),
    and `with TestClient(...)` still returns -- no hanging process on shutdown."""
    engine, fabrik = _own_database(tmp_path, "lifespan-mqtt")
    with fabrik() as http_session:
        sensor_status_of(http_session, "keine_quelle")
        http_session.commit()

    monkeypatch.setattr(client_modul.aiomqtt, "Client", _FalscherAiomqttClient)
    monkeypatch.setenv("THERMOCTL_DATABASE_URL", "sqlite://")
    monkeypatch.setenv("THERMOCTL_SECRET_KEY", "l" * 32)
    monkeypatch.setenv("THERMOCTL_MQTT_ENABLED", "true")
    monkeypatch.setenv("THERMOCTL_MQTT_HOST", "mqtt.example.invalid")
    get_settings.cache_clear()

    anwendung = create_app()
    anwendung.state.engine.dispose()
    anwendung.state.engine = engine
    anwendung.state.session_factory = fabrik

    with TestClient(anwendung):
        pass  # exiting this block must return, otherwise the test hangs

    engine.dispose()
    get_settings.cache_clear()


def test_the_lifespan_releases_the_cluster_claim_on_a_clean_shutdown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The most common case in an Aktiv-Bereitschafts-Verbund: an orderly restart
    of the active instance. It must give up the claim immediately on shutdown
    instead of leaving a standby to sit out the full takeover timeout -- the
    departing instance already knows it is leaving, a crash never gets that
    chance. The loop's own sleep never actually elapses here (nothing shortens
    the default 60 second interval), so whatever the row looks like after
    shutdown was written by the release call in `_lifespan`'s `finally`, not by
    an ordinary claim renewal mid-loop.
    """
    engine, fabrik = _own_database(tmp_path, "lifespan-release")
    with fabrik() as http_session:
        sensor_status_of(http_session, "keine_quelle")
        http_session.commit()

    monkeypatch.setattr(client_modul.aiomqtt, "Client", _FalscherAiomqttClient)
    monkeypatch.setenv("THERMOCTL_DATABASE_URL", "sqlite://")
    monkeypatch.setenv("THERMOCTL_SECRET_KEY", "r" * 32)
    monkeypatch.setenv("THERMOCTL_MQTT_ENABLED", "true")
    monkeypatch.setenv("THERMOCTL_MQTT_HOST", "mqtt.example.invalid")
    get_settings.cache_clear()

    anwendung = create_app()
    anwendung.state.engine.dispose()
    anwendung.state.engine = engine
    anwendung.state.session_factory = fabrik

    holder = cluster.instance_id()
    with fabrik() as http_session:
        http_session.add(
            ClusterClaim(id=1, holder_id=holder, expires_at=datetime(2099, 1, 1))
        )
        http_session.commit()

    with TestClient(anwendung):
        pass

    with fabrik() as http_session:
        claim = http_session.get(ClusterClaim, 1)
        assert claim is not None
        assert claim.holder_id == ""  # released, immediately claimable again
        assert claim.expires_at < datetime(2000, 1, 1)

    engine.dispose()
    get_settings.cache_clear()


@pytest.mark.anyio
async def test_the_bridge_state_reports_only_the_change(tmp_path: Path) -> None:
    """Zigbee2MQTT sends `bridge/state` again on every reconnect.

    What gets reported is the change, not the state — otherwise, after a night
    with flaky radio, you would get a hundred identical notices and end up
    muting them.
    """
    engine, fabrik = _own_database(tmp_path, "bridge_notice")
    with fabrik() as http_session:
        integration(http_session, "zigbee2mqtt")
        source(http_session, "system")
        http_session.commit()

    sent_count: list[object] = []

    async def mitschreiben(
        _session_factory: object, _settings: object, notice: object
    ) -> None:
        sent_count.append(notice)

    fake_app = types.SimpleNamespace(
        state=types.SimpleNamespace(session_factory=fabrik, bridge_reachable=True)
    )
    settings = Settings(
        _env_file=None, database_url="sqlite://", secret_key="q" * 32,
        mqtt_base_topic="testbasis",
    )

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(app_modul, "deliver", mitschreiben)
        # Two 'offline' calls — only the first one is a change.
        for _ in range(2):
            await app_modul._process_mqtt_message(
                fake_app,  # type: ignore[arg-type]
                settings, "testbasis/bridge/state", b'{"state": "offline"}',
            )
        # Back to 'online': the all-clear.
        await app_modul._process_mqtt_message(
            fake_app,  # type: ignore[arg-type]
            settings, "testbasis/bridge/state", b'{"state": "online"}',
        )
        # An unreadable payload changes nothing and reports nothing.
        await app_modul._process_mqtt_message(
            fake_app,  # type: ignore[arg-type]
            settings, "testbasis/bridge/state", b"{kaputt",
        )

    assert [m.severity for m in sent_count] == ["stoerung", "entwarnung"]  # type: ignore[attr-defined]
    with fabrik() as http_session:
        entries = http_session.query(AuditEvent).count()
    assert entries == 2, "Every notice sent gets an audit entry."

    engine.dispose()


@pytest.mark.anyio
async def test_a_switched_off_notice_kind_is_not_delivered(tmp_path: Path) -> None:
    """The gate (`domain.fault_notice.notice_enabled`), applied here in
    `_process_mqtt_message`: with `notify_bridge_faults` off, the bridge notice is
    still audited (the record of what happened stays complete) but never reaches
    `deliver()` -- the generic log-and-webhook path this switch actually governs.

    Cross-review finding: the audit entry used to claim `action="notification.sent"`
    even here, which is not true -- nothing was sent. It must say
    `"notification.suppressed"` instead, and `deliver()` never having run means
    `notify_last_attempt_at` and friends must stay untouched: there was no attempt,
    and the interface must not show a delivery state that never happened.
    """
    engine, fabrik = _own_database(tmp_path, "bridge_notice_aus")
    with fabrik() as http_session:
        integration(http_session, "zigbee2mqtt")
        source(http_session, "system")
        settings_row = create_settings(http_session)
        settings_row.notify_bridge_faults = False
        http_session.commit()

    delivered: list[object] = []

    async def mitschreiben(
        _session_factory: object, _settings: object, notice: object
    ) -> None:
        delivered.append(notice)

    fake_app = types.SimpleNamespace(
        state=types.SimpleNamespace(session_factory=fabrik, bridge_reachable=True)
    )
    settings = Settings(
        _env_file=None, database_url="sqlite://", secret_key="q" * 32,
        mqtt_base_topic="testbasis",
    )

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(app_modul, "deliver", mitschreiben)
        await app_modul._process_mqtt_message(
            fake_app,  # type: ignore[arg-type]
            settings, "testbasis/bridge/state", b'{"state": "offline"}',
        )

    assert delivered == []
    with fabrik() as http_session:
        entry = http_session.query(AuditEvent).one()
        assert entry.action == "notification.suppressed", (
            "The audit trail stays complete even when delivery is switched off, "
            "but it must not claim a notice was sent when it was not."
        )
        setting_row = http_session.get(Setting, 1)
        assert setting_row is not None
        assert setting_row.notify_last_attempt_at is None
        assert setting_row.notify_last_ok is None
        assert setting_row.notify_last_error is None

    engine.dispose()


@pytest.mark.anyio
async def test_a_delivery_attempt_that_fails_over_the_network_is_still_audited_as_sent(
    tmp_path: Path,
) -> None:
    """The other half of the fix above, and per the reviewer's request the more
    interesting of the two: the notice kind is switched *on*, so `deliver()` is
    actually invoked -- but the webhook itself is unreachable.

    The audit entry still says `"notification.sent"` here, deliberately. The audit
    trail records that this service dispatched a notification attempt, which is
    true regardless of what happens on the wire afterwards; whether that attempt
    actually reached its destination is a separate question with its own answer in
    `setting.notify_last_ok`/`notify_last_error` (`integrations/notification.py::
    deliver`), not something the audit trail re-derives from network timing it
    cannot observe at the moment the fault itself is recorded. Renaming the action
    to something like "attempted" for every dispatch would make the ordinary,
    successful case read as tentative when it almost never is.
    """
    engine, fabrik = _own_database(tmp_path, "bridge_notice_scheitert")
    with fabrik() as http_session:
        integration(http_session, "zigbee2mqtt")
        source(http_session, "system")
        create_settings(http_session)  # all three switches default on
        http_session.commit()

    fake_app = types.SimpleNamespace(
        state=types.SimpleNamespace(session_factory=fabrik, bridge_reachable=True)
    )
    settings = Settings(
        _env_file=None, database_url="sqlite://", secret_key="q" * 32,
        mqtt_base_topic="testbasis",
        notify_webhook="https://example.invalid/meldung",
    )

    from thermoctl.integrations import http

    def _unreachable(request: object, timeout: float) -> object:
        raise OSError("Gegenstelle nicht erreichbar")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(http, "open_url", _unreachable)
        # `_process_mqtt_message` awaits `deliver()` directly (unlike the shadow
        # loop's fire-and-forget dispatch) -- nothing further to wait for here.
        await app_modul._process_mqtt_message(
            fake_app,  # type: ignore[arg-type]
            settings, "testbasis/bridge/state", b'{"state": "offline"}',
        )

    with fabrik() as http_session:
        entry = http_session.query(AuditEvent).one()
        assert entry.action == "notification.sent", (
            "An attempt really was dispatched -- the audit trail is not the "
            "place that records whether the network call behind it succeeded."
        )
        setting_row = http_session.get(Setting, 1)
        assert setting_row is not None
        assert setting_row.notify_last_attempt_at is not None
        assert setting_row.notify_last_ok is False
        assert setting_row.notify_last_error is not None

    engine.dispose()


@pytest.mark.anyio
async def test_the_shadow_loop_reports_a_new_sensor_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The notice really goes out — until now only that it was created was proven.

    The zone starts in state `ok` and loses its measurement source. Exactly this
    change is worth reporting; the second cycle with an unchanged situation must
    not report again. A state with no history explicitly does not report --
    otherwise every still-unconfigured zone would fire on the very first start.
    """
    engine, fabrik = _own_database(tmp_path, "schleife-meldung")
    with fabrik() as http_session:
        create_settings(http_session)
        source(http_session, "system")
        sensor_status_of(http_session, "keine_quelle")
        sensor_status_of(http_session, "ok")
        zone = create_zone(http_session, "flur-ohne-quelle")
        create_zone_state(http_session, zone)  # starts as 'ok'
        http_session.commit()

    sent_count: list[object] = []
    mqtt_notices: list[tuple[str, str, bool]] = []

    async def mitschreiben(
        _session_factory: object, _settings: object, notice: object
    ) -> None:
        sent_count.append(notice)

    class NoticePublisher:
        async def publishing(
            self,
            topic: str,
            payload: str,
            *,
            switches: bool,
            retained: bool = False,
        ) -> bool:
            if "/state/sensor_fault" in topic:
                # The audit row is committed before the detached MQTT notice starts.
                # A network call inside the control transaction would not see it here.
                with fabrik() as independent_session:
                    assert independent_session.query(AuditEvent).count() == 1
                mqtt_notices.append((topic, payload, switches))
            return True

    waited: list[float] = []

    async def _sleep(seconds: float) -> None:
        waited.append(seconds)
        if len(waited) == 3:
            raise asyncio.CancelledError

    fake_app = types.SimpleNamespace(
        state=types.SimpleNamespace(
            session_factory=fabrik,
            publisher=NoticePublisher(),
            publication_state=app_modul.PublicationState(),
            sending_allowed=False,
        )
    )
    monkeypatch.setattr(app_modul.asyncio, "sleep", _sleep)
    monkeypatch.setattr(loop_modul, "deliver", mitschreiben)

    with pytest.raises(asyncio.CancelledError):
        await loop_modul._shadow_loop(fake_app)  # type: ignore[arg-type]

    # Sending has run alongside since the closing review, so that a hanging
    # webhook does not shift the cycle cadence. The still-open tasks are
    # awaited here so the test does not depend on when the event loop gets
    # around to them.
    for task in list(loop_modul._running_notices):
        await task

    assert len(sent_count) == 1, (
        "Two cycles with the same fault yield one notice, not two."
    )
    notice_states = [
        payload
        for topic, payload, _ in mqtt_notices
        if not topic.endswith("/attributes")
    ]
    assert notice_states == ["ON"]
    assert all(switches is False for _, _, switches in mqtt_notices)

    engine.dispose()


@pytest.mark.anyio
async def test_the_shadow_loop_reports_a_newly_stuck_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stuck-reading counterpart of `test_the_shadow_loop_reports_a_new_sensor_failure`
    above -- same "notice really goes out, only once" proof, for
    `notify_stuck_sensor` instead of `notify_sensor_faults`.

    The zone's source has reported the same value every six minutes for well over
    the configured `stuck_reading_hours`, and its most recent reading is fresh
    enough that `sensor_status` still reads `ok` -- exactly the case the project
    owner's decision governs: reported, but `decide()` is never touched by it (that
    guarantee is proven separately, in `test_control_decision_state_table.py`, which
    never gained a `sensor_stuck` parameter at all).
    """
    engine, fabrik = _own_database(tmp_path, "schleife-festhaengend")
    with fabrik() as http_session:
        settings_row = create_settings(http_session)
        settings_row.stuck_reading_hours = 1
        source(http_session, "system")
        sensor_status_of(http_session, "keine_quelle")
        sensor_status_of(http_session, "veraltet")
        sensor_status_of(http_session, "ok")
        temperature = DeviceCapability(code="temperature", label="Temperaturmessung")
        http_session.add(temperature)
        http_session.flush()
        device = create_device(http_session, "starrer-fuehler")
        zone = create_zone(http_session, "starre-zone")
        http_session.add(ZoneTemperatureSource(zone_id=zone.id, device_id=device.id))
        http_session.flush()
        for step in range(20):
            http_session.add(
                Measurement(
                    device_id=device.id,
                    capability_id=temperature.id,
                    value_numeric=Decimal("22.70"),
                    measured_at=NOW - timedelta(hours=2) + timedelta(minutes=6 * step),
                    received_at=NOW,
                )
            )
        http_session.commit()

    sent_count: list[object] = []

    async def mitschreiben(
        _session_factory: object, _settings: object, notice: object
    ) -> None:
        sent_count.append(notice)

    waited: list[float] = []

    async def _sleep(seconds: float) -> None:
        waited.append(seconds)
        if len(waited) == 3:
            raise asyncio.CancelledError

    fake_app = types.SimpleNamespace(state=types.SimpleNamespace(session_factory=fabrik))
    monkeypatch.setattr(app_modul.asyncio, "sleep", _sleep)
    monkeypatch.setattr(loop_modul, "deliver", mitschreiben)
    # Every cycle sees the same `now` -- the measurement history above is anchored
    # to the fixed `NOW`, not the real wall clock `_shadow_loop` would otherwise ask
    # `utcnow()` for.
    monkeypatch.setattr(loop_modul, "utcnow", lambda: NOW)

    with pytest.raises(asyncio.CancelledError):
        await loop_modul._shadow_loop(fake_app)  # type: ignore[arg-type]

    for task in list(loop_modul._running_notices):
        await task

    assert len(sent_count) == 1, (
        "Two cycles with the same stuck reading yield one notice, not two."
    )
    assert sent_count[0].kind == "stuck_sensor"  # type: ignore[attr-defined]
    assert sent_count[0].severity == "stoerung"  # type: ignore[attr-defined]
    assert "regelt unverändert" in sent_count[0].text  # type: ignore[attr-defined]

    with fabrik() as http_session:
        state = http_session.get(ZoneState, zone.id)
        assert state is not None and state.sensor_stuck is True
        codes = {row.id: row.code for row in http_session.query(SensorStatus)}
        assert codes[state.sensor_status_id] == "ok", (
            "The reading counts as suspiciously unmoving, but it is still current "
            "-- sensor_status itself, and therefore decide()'s frost-protection "
            "fallback, must stay untouched."
        )

    engine.dispose()


@pytest.mark.parametrize(
    ("before", "after", "expected_notices"),
    [(True, False, ["entwarnung"]), (False, True, ["stoerung"]), (True, True, [])],
)
def test_window_alarm_notices_remember_the_last_known_state_after_restart(
    tmp_path: Path, before: bool, after: bool, expected_notices: list[str]
) -> None:
    engine, factory = _own_database(tmp_path, "fensteralarm-neustart")
    try:
        with factory.begin() as session:
            settings = create_settings(session)
            settings.default_sensor_timeout_seconds = 1800
            settings.window_alarm_open_minutes = 10
            settings.window_alarm_outdoor_threshold_c = Decimal("5")
            source(session, "system")
            status = sensor_status_of(session, "keine_quelle")
            temperature_id = capability(session, "temperature").id
            contact_id = capability(session, "contact").id
            outdoor_id = create_device(session, "außen").id
            window_id = create_device(session, "kontakt").id
            settings.outdoor_temperature_source_device_id = outdoor_id
            zone = create_zone(session, "fenster")
            zone_id = zone.id
            session.add(ZoneDevice(
                zone_id=zone_id,
                device_id=window_id,
                device_role_id=role(session, "window_contact").id,
            ))
            session.add(ZoneState(
                zone_id=zone_id, sensor_status_id=status.id, window_open=True,
                window_open_since=NOW - timedelta(hours=1), window_alarm=before, updated_at=NOW,
            ))

        def cycle_at(now: datetime, alarm: bool | None) -> list[str]:
            with factory.begin() as session:
                if alarm is not None:
                    session.add_all([
                        Measurement(
                            device_id=outdoor_id, capability_id=temperature_id,
                            value_numeric=Decimal("-2" if alarm else "10"),
                            measured_at=now, received_at=now,
                        ),
                        Measurement(
                            device_id=window_id, capability_id=contact_id, value_text="false",
                            measured_at=now, received_at=now,
                        ),
                    ])
                advance_zone_state(session, now)
                state = session.get(ZoneState, zone_id)
                assert state is not None and state.window_alarm is alarm
                return [
                    notice.severity
                    for notice in fault_dispatch._window_alarm_notices(
                        session, session.get(Setting, 1)
                    )
                ]

        assert cycle_at(NOW, before) == []
        assert cycle_at(NOW + timedelta(hours=1), None) == []
        engine.dispose()
        # Reopen the same database with a fresh engine and sessions after the gap.
        engine, factory = _own_database(tmp_path, "fensteralarm-neustart")
        recovered_at = NOW + timedelta(hours=1, minutes=1)
        assert cycle_at(recovered_at, after) == expected_notices
        assert cycle_at(recovered_at + timedelta(minutes=1), after) == []
    finally:
        engine.dispose()


@pytest.mark.anyio
async def test_the_shadow_loop_reports_a_forgotten_open_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The window-alarm counterpart of the two notice tests above -- same "notice
    really goes out, only once" proof, for `notify_window_alarm` and its own
    `fenster:<zone id>` key and `.../state/window_alarm` topic (not `sensor:<zone
    id>`/`.../state/sensor_fault`: this condition can hold while the zone's own
    sensor is perfectly fine, so it must never share that entity).

    The zone's window has already been open for an hour before the loop ever
    runs (`ZoneState` seeded directly, the same way `create_zone_state` seeds a
    fresh row for other tests) -- `window_open_since` must survive unchanged
    across `advance_zone_state`, and the alarm condition already holds on the very
    first cycle.
    """
    engine, fabrik = _own_database(tmp_path, "schleife-fensteralarm")
    with fabrik() as http_session:
        settings_row = create_settings(http_session)
        settings_row.window_alarm_open_minutes = 10
        settings_row.window_alarm_outdoor_threshold_c = Decimal("5.0")
        settings_row.default_sensor_timeout_seconds = 86400
        source(http_session, "system")
        sensor_status_of(http_session, "keine_quelle")
        sensor_status_of(http_session, "ok")
        temperature = DeviceCapability(code="temperature", label="Temperaturmessung")
        contact = DeviceCapability(code="contact", label="Kontakt")
        http_session.add_all([temperature, contact])
        http_session.flush()

        outdoor_device = create_device(http_session, "aussenfuehler")
        settings_row.outdoor_temperature_source_device_id = outdoor_device.id
        http_session.add(
            Measurement(
                device_id=outdoor_device.id,
                capability_id=temperature.id,
                value_numeric=Decimal("-2.0"),
                measured_at=NOW,
                received_at=NOW,
            )
        )

        zone = create_zone(http_session, "fenster-alarm-zone")
        window_device = create_device(http_session, "fenster-kontakt")
        http_session.add(
            ZoneDevice(
                zone_id=zone.id,
                device_id=window_device.id,
                device_role_id=role(http_session, "window_contact").id,
            )
        )
        opened_at = NOW - timedelta(hours=1)
        http_session.add(
            Measurement(
                device_id=window_device.id,
                capability_id=contact.id,
                # "false" is an open contact -- see
                # `test_zone_state_inverts_the_zigbee_contact_value_exactly_once`
                # in `test_ingest.py`.
                value_text="false",
                measured_at=opened_at,
                received_at=opened_at,
            )
        )
        http_session.add(
            ZoneState(
                zone_id=zone.id,
                sensor_status_id=sensor_status_of(http_session, "keine_quelle").id,
                window_open=True,
                window_open_since=opened_at,
                window_alarm=False,
                updated_at=opened_at,
            )
        )
        http_session.commit()

    sent_count: list[object] = []
    mqtt_notices: list[tuple[str, str, bool]] = []

    async def mitschreiben(
        _session_factory: object, _settings: object, notice: object
    ) -> None:
        sent_count.append(notice)

    class NoticePublisher:
        async def publishing(
            self,
            topic: str,
            payload: str,
            *,
            switches: bool,
            retained: bool = False,
        ) -> bool:
            if "/state/window_alarm" in topic:
                mqtt_notices.append((topic, payload, switches))
            return True

    waited: list[float] = []

    async def _sleep(seconds: float) -> None:
        waited.append(seconds)
        if len(waited) == 2:
            raise asyncio.CancelledError

    fake_app = types.SimpleNamespace(
        state=types.SimpleNamespace(
            session_factory=fabrik,
            publisher=NoticePublisher(),
            publication_state=app_modul.PublicationState(),
            sending_allowed=False,
        )
    )
    monkeypatch.setattr(app_modul.asyncio, "sleep", _sleep)
    monkeypatch.setattr(loop_modul, "deliver", mitschreiben)
    # Every cycle sees the same `now` -- `opened_at` above is anchored to the
    # fixed `NOW`, not the real wall clock `_shadow_loop` would otherwise ask
    # `utcnow()` for.
    monkeypatch.setattr(loop_modul, "utcnow", lambda: NOW)

    with pytest.raises(asyncio.CancelledError):
        await loop_modul._shadow_loop(fake_app)  # type: ignore[arg-type]

    for task in list(loop_modul._running_notices):
        await task

    assert len(sent_count) == 1, (
        "Two cycles with the same active window alarm yield one notice, not two."
    )
    assert sent_count[0].kind == "window_alarm"  # type: ignore[attr-defined]
    assert sent_count[0].severity == "stoerung"  # type: ignore[attr-defined]
    assert sent_count[0].key == f"fenster:{zone.id}"  # type: ignore[attr-defined]

    notice_states = [
        payload for topic, payload, _ in mqtt_notices if not topic.endswith("/attributes")
    ]
    assert notice_states == ["ON"]
    assert all(switches is False for _, _, switches in mqtt_notices)

    with fabrik() as http_session:
        state = http_session.get(ZoneState, zone.id)
        assert state is not None
        assert state.window_alarm is True
        assert state.window_open_since == opened_at, (
            "The window has stayed open the whole time -- the clock must not "
            "have been reset by the cycle that just confirmed the alarm."
        )

    engine.dispose()


@pytest.mark.anyio
async def test_a_switched_off_sensor_notice_still_reaches_home_assistant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The requirement this exists to satisfy: turning the webhook path off for a
    notice kind must not blind Home Assistant, which reaches the same event over
    its own path (`services/publishing.py::send_fault_notice`). Same scenario as
    the test above, `notify_sensor_faults` switched off.

    Also covers the reviewer's finding for this path: the audit entry must say
    `"notification.suppressed"`, not `"notification.sent"`, and `notify_last_*`
    must stay untouched -- `deliver()` never ran, so there is no delivery outcome
    to report.
    """
    engine, fabrik = _own_database(tmp_path, "schleife-meldung-aus")
    with fabrik() as http_session:
        settings_row = create_settings(http_session)
        settings_row.notify_sensor_faults = False
        source(http_session, "system")
        sensor_status_of(http_session, "keine_quelle")
        sensor_status_of(http_session, "ok")
        zone = create_zone(http_session, "flur-ohne-quelle-aus")
        create_zone_state(http_session, zone)  # starts as 'ok'
        http_session.commit()

    delivered: list[object] = []
    mqtt_notices: list[tuple[str, str, bool]] = []

    async def mitschreiben(
        _session_factory: object, _settings: object, notice: object
    ) -> None:
        delivered.append(notice)

    class NoticePublisher:
        async def publishing(
            self,
            topic: str,
            payload: str,
            *,
            switches: bool,
            retained: bool = False,
        ) -> bool:
            if "/state/sensor_fault" in topic:
                mqtt_notices.append((topic, payload, switches))
            return True

    waited: list[float] = []

    async def _sleep(seconds: float) -> None:
        waited.append(seconds)
        if len(waited) == 2:
            raise asyncio.CancelledError

    fake_app = types.SimpleNamespace(
        state=types.SimpleNamespace(
            session_factory=fabrik,
            publisher=NoticePublisher(),
            publication_state=app_modul.PublicationState(),
            sending_allowed=False,
        )
    )
    monkeypatch.setattr(app_modul.asyncio, "sleep", _sleep)
    monkeypatch.setattr(loop_modul, "deliver", mitschreiben)

    with pytest.raises(asyncio.CancelledError):
        await loop_modul._shadow_loop(fake_app)  # type: ignore[arg-type]

    for task in list(loop_modul._running_notices):
        await task

    assert delivered == [], "notify_sensor_faults=False must silence the webhook path."
    notice_states = [
        payload
        for topic, payload, _ in mqtt_notices
        if not topic.endswith("/attributes")
    ]
    assert notice_states == ["ON"], "Home Assistant is not coupled to that switch."

    with fabrik() as http_session:
        entry = (
            http_session.query(AuditEvent)
            .filter(AuditEvent.object_type == "fault")
            .one()
        )
        assert entry.action == "notification.suppressed"
        setting_row = http_session.get(Setting, 1)
        assert setting_row is not None
        assert setting_row.notify_last_attempt_at is None
        assert setting_row.notify_last_ok is None
        assert setting_row.notify_last_error is None

    engine.dispose()


@pytest.mark.anyio
async def test_the_shadow_loop_also_publishes_when_a_publisher_is_configured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With MQTT configured the cycle does two things, not one.

    The other loop test builds an app without a publisher, which is what a test
    harness looks like -- so the publishing half of the cycle never ran in any test,
    even though it is the half that talks to the plant. Here the app carries one, and
    it has to be used.
    """
    engine, fabrik = _own_database(tmp_path, "schleife-mit-veröffentlichung")
    with fabrik() as http_session:
        create_settings(http_session)
        sensor_status_of(http_session, "keine_quelle")
        create_zone(http_session, "flur")
        http_session.commit()

    sent: list[tuple[str, str, bool]] = []

    class Recorder:
        async def publishing(
            self, topic: str, payload: str, *, switches: bool, retained: bool = False
        ) -> bool:
            sent.append((topic, payload, switches))
            return True

    from thermoctl.services.meross_session import MerossSessionCache
    from thermoctl.services.publishing import PublicationState

    class _UnusedJsonTransport:
        """No Meross account is configured in this test's settings, so
        `ensure_transport()` returns before ever calling this -- present only so the
        `_shadow_loop` branch that fetches a Meross session alongside a real
        publisher runs at all."""

        async def post_json(self, *args: object, **kwargs: object) -> dict[str, object]:
            raise AssertionError(
                "Ohne Meross-Zugangsdaten hätte hier nichts angerufen werden dürfen"
            )

    fake_app = types.SimpleNamespace(
        state=types.SimpleNamespace(
            session_factory=fabrik,
            publisher=Recorder(),
            publication_state=PublicationState(),
            meross_transport=_UnusedJsonTransport(),
            meross_session_cache=MerossSessionCache(),
        )
    )

    # The loop waits first and cycles afterwards, so the abort belongs on the second
    # wait -- exactly one pass runs.
    waited: list[float] = []

    async def _sleep(seconds: float) -> None:
        waited.append(seconds)
        if len(waited) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(app_modul.asyncio, "sleep", _sleep)
    with pytest.raises(asyncio.CancelledError):
        await loop_modul._shadow_loop(fake_app)  # type: ignore[arg-type]

    # Nothing switched -- every message from the publication cycle is a state message.
    assert sent, "Der Zyklus hat nichts veröffentlicht"
    assert all(switches is False for _topic, _payload, switches in sent)
    engine.dispose()


@pytest.mark.anyio
async def test_the_shadow_loop_passes_the_meross_session_cache_and_frozen_bolt_through(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cross-review finding B. `_shadow_loop`'s call to `publication_cycle()` used to
    pass `meross_transport=meross_transport` and nothing else Meross-related --
    `meross_session_cache` was simply missing from the call, even though the
    function accepts it and `app.state.meross_session_cache` exists right there.
    The practical effect: `invalidate_meross_session()` inside
    `services/publishing.py` (finding A's own retry logic depends on it, for the
    *next* sign-in) was never reachable in real operation, only in tests that call
    `publication_cycle()` directly -- exactly the gap that let it go unnoticed.

    Rather than reconstructing a full heating decision just to reach a live Meross
    switch (a much heavier and more indirect way to prove the same fact),
    `publication_cycle` itself is monkeypatched to record what it was called
    with -- checking the actual wiring in `app.py`, not a reimplementation of it.
    """
    engine, fabrik = _own_database(tmp_path, "schleife-meross-cache")
    with fabrik() as http_session:
        create_settings(http_session)
        sensor_status_of(http_session, "keine_quelle")
        create_zone(http_session, "flur")
        http_session.commit()

    class Recorder:
        async def publishing(
            self, topic: str, payload: str, *, switches: bool, retained: bool = False
        ) -> bool:
            return True

    from thermoctl.services.meross_session import MerossSessionCache
    from thermoctl.services.publishing import PublicationState

    class _UnusedJsonTransport:
        """No Meross account is configured in this test's settings, so
        `ensure_transport()` returns before ever calling this."""

        async def post_json(self, *args: object, **kwargs: object) -> dict[str, object]:
            raise AssertionError(
                "Ohne Meross-Zugangsdaten hätte hier nichts angerufen werden dürfen"
            )

    session_cache = MerossSessionCache()
    fake_app = types.SimpleNamespace(
        state=types.SimpleNamespace(
            session_factory=fabrik,
            publisher=Recorder(),
            publication_state=PublicationState(),
            meross_transport=_UnusedJsonTransport(),
            meross_session_cache=session_cache,
            # The frozen, start-of-process bolt (finding C) -- `_lifespan` always
            # sets this before either background task starts; a bare
            # `SimpleNamespace` here has to say so explicitly.
            sending_allowed=True,
        )
    )

    captured: dict[str, object] = {}
    real_publication_cycle = loop_modul.publication_cycle

    async def _recording_publication_cycle(*args: object, **kwargs: object) -> int:
        captured.update(kwargs)
        return await real_publication_cycle(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(loop_modul, "publication_cycle", _recording_publication_cycle)

    waited: list[float] = []

    async def _sleep(seconds: float) -> None:
        waited.append(seconds)
        if len(waited) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(app_modul.asyncio, "sleep", _sleep)
    with pytest.raises(asyncio.CancelledError):
        await loop_modul._shadow_loop(fake_app)  # type: ignore[arg-type]

    # The property finding B is about: the cache and the frozen bolt actually
    # reached `publication_cycle` -- not `None` and not the unhelpful default.
    assert captured.get("meross_session_cache") is session_cache
    assert captured.get("meross_switching_allowed") is True
    engine.dispose()


@pytest.mark.anyio
async def test_the_meross_sign_in_never_happens_while_a_write_transaction_is_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cross-review finding D. In an earlier version, awaiting the Meross sign-in
    from *inside* the cycle's own `session_scope` kept the SQLite file locked for as
    long as the cloud's HTTP call took (up to its own 20 second timeout) -- other
    requests answered with 500 and 401 for the whole duration. `ensure_transport()`
    is deliberately called before `with session_scope(...)` opens to avoid exactly
    that (see the comment right above that call in `_shadow_loop`). The reviewer
    reproduced the old bug by hand, moving that one call back inside the block, and
    the entire test suite -- coverage unchanged at 100% -- stayed green: nothing
    tests the property itself, only that some particular ordering happened to hold.

    This tests the property directly instead of the call order in the source:
    `session_scope` is wrapped to record whether a write transaction is open, and
    the stand-in Meross transport checks that flag the instant its own network call
    (`post_json`, from `sign_in()`) is reached. A regression that moves the
    sign-in back inside `session_scope` -- by whatever means -- makes this fail,
    without caring how the source happens to be structured to achieve that.
    """
    engine, fabrik = _own_database(tmp_path, "meross-vor-transaktion")
    with fabrik() as http_session:
        create_settings(http_session)
        sensor_status_of(http_session, "keine_quelle")
        create_zone(http_session, "flur")
        http_session.commit()

    session_open = False
    violation_seen = False

    real_session_scope = loop_modul.session_scope

    @contextlib.contextmanager
    def _tracking_session_scope(
        factory: sessionmaker[Session],
    ) -> Iterator[Session]:
        nonlocal session_open
        with real_session_scope(factory) as http_session:
            session_open = True
            try:
                yield http_session
            finally:
                session_open = False

    monkeypatch.setattr(loop_modul, "session_scope", _tracking_session_scope)

    call_count = 0

    class _CheckingTransport:
        async def post_json(
            self, url: str, body: Mapping[str, object], headers: Mapping[str, str]
        ) -> Mapping[str, object]:
            nonlocal violation_seen, call_count
            call_count += 1
            if session_open:
                violation_seen = True
            # Any failure is fine here -- the property under test is *when* this
            # was reached, not what it returns. `ensure_transport()` treats a
            # `MerossError` (which `sign_in()` raises for a malformed answer) the
            # same as any other rejected sign-in: no transport, nothing cached.
            return {"apiStatus": 5000, "info": "absichtlich kein Erfolg"}

    class _Publisher:
        """A stand-in publisher -- needed only so the guard around
        `ensure_transport()` (`if ... publisher is not None and meross_http is not
        None`) actually lets the call through; without it this test would exercise
        nothing at all."""

        async def publishing(
            self, topic: str, payload: str, *, switches: bool, retained: bool = False
        ) -> bool:
            return True

    from thermoctl.services.publishing import PublicationState

    fake_app = types.SimpleNamespace(
        state=types.SimpleNamespace(
            session_factory=fabrik,
            meross_transport=_CheckingTransport(),
            publisher=_Publisher(),
            publication_state=PublicationState(),
        )
    )
    monkeypatch.setattr(
        loop_modul,
        "get_settings",
        lambda: Settings(
            _env_file=None,
            database_url="sqlite://",
            secret_key="q" * 32,
            meross_email="a@b.de",
            meross_password="geheim",  # type: ignore[arg-type]
        ),
    )

    waited: list[float] = []

    async def _sleep(seconds: float) -> None:
        waited.append(seconds)
        if len(waited) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(app_modul.asyncio, "sleep", _sleep)
    with pytest.raises(asyncio.CancelledError):
        await loop_modul._shadow_loop(fake_app)  # type: ignore[arg-type]

    assert call_count == 1, "Die Anmeldung wurde nie versucht -- der Test prüft nichts"
    assert not violation_seen, (
        "Die Meross-Anmeldung lief während eine Schreibtransaktion offen war"
    )
    engine.dispose()


@pytest.mark.anyio
async def test_the_shadow_loop_commits_before_a_slow_meross_reconciliation_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Finding 2 of the cross review: sign-in and the device list are two HTTP calls
    to somebody else's cloud (each with a 20 second timeout) -- awaiting them inside
    the cycle's own `session_scope`, as an earlier version did, would keep that
    transaction open and delay the cycle's commit and its next `sleep` by however long
    the cloud takes. A transport that hangs until released proves the fix: the cycle's
    own result is committed, and the loop reaches its next wait, while the
    reconciliation is still stuck.
    """
    engine, fabrik = _own_database(tmp_path, "meross-nicht-blockierend")
    with fabrik() as http_session:
        create_settings(http_session)
        sensor_status_of(http_session, "keine_quelle")
        create_zone(http_session, "flur")
        http_session.commit()

    entered = asyncio.Event()
    release = asyncio.Event()

    class _HangingTransport:
        async def post_json(
            self, url: str, body: Mapping[str, object], headers: Mapping[str, str]
        ) -> Mapping[str, object]:
            entered.set()
            await release.wait()
            # Only reached once the test releases the lock below, purely so the
            # detached task can finish cleanly instead of hanging forever.
            raise OSError("Netz weg")

    fake_app = types.SimpleNamespace(
        state=types.SimpleNamespace(
            session_factory=fabrik, meross_transport=_HangingTransport()
        )
    )
    def _meross_settings() -> Settings:
        return Settings(
            _env_file=None,
            database_url="sqlite://",
            secret_key="q" * 32,
            meross_email="a@b.de",
            meross_password="geheim",  # type: ignore[arg-type]
        )

    # The loop and the detached reconciliation (`services/meross_refresh.py`) each
    # read the settings through their own module.
    monkeypatch.setattr(loop_modul, "get_settings", _meross_settings)
    monkeypatch.setattr(meross_refresh, "get_settings", _meross_settings)

    # Captured before `asyncio.sleep` is patched below -- `app_modul.asyncio` is the
    # same module object as `asyncio` here, so patching one patches both; a plain
    # function reference taken beforehand keeps working regardless.
    real_sleep = asyncio.sleep

    waited: list[float] = []

    async def _sleep(seconds: float) -> None:
        waited.append(seconds)
        if len(waited) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(app_modul.asyncio, "sleep", _sleep)

    with pytest.raises(asyncio.CancelledError):
        await loop_modul._shadow_loop(fake_app)  # type: ignore[arg-type]

    # The cycle's own result was committed and the loop reached its second wait --
    # which it could not have done had it awaited the hanging transport inline, since
    # nothing has released it yet at this point.
    with fabrik() as http_session:
        assert http_session.query(ShadowDecision).count() == 1

    # Only now give the event loop a turn (the fake `sleep` above never truly
    # suspends, so nothing scheduled via `create_task` inside the loop got to run
    # before this point) -- proof that the detached reconciliation really was started,
    # not merely never reached.
    # Der Abgleich liest zuerst das Konto aus der Datenbank, also mehr als ein Umlauf.
    await asyncio.wait_for(entered.wait(), 5)
    assert entered.is_set()

    # Cleanup: release the transport and let the still-running detached task finish
    # before the engine underneath it is disposed of.
    release.set()
    await real_sleep(0)

    engine.dispose()


def test_a_plant_without_a_window_contact_reports_no_window(session: Session) -> None:
    """A plant that has neither the capability nor the role knows of no window.

    Not the same as "the window is closed for long enough": the second value stays
    `None`, so the restart delay after closing cannot start counting from a window
    that does not exist.
    """
    from thermoctl.services.shadow_run import _window_situation

    zone = create_zone(session, "fensterlos")
    create_settings(session)
    state = create_zone_state(session, zone)
    state.window_open = False
    session.flush()

    assert _window_situation(
        session, zone, state, datetime(2026, 8, 30, 10, 0)
    ) == (False, None)


def test_a_window_that_was_never_seen_closed_reports_no_duration(
    session: Session,
) -> None:
    """The contact exists and reports "closed", but nobody ever saw it change.

    Without a closing moment there is no duration to compare the restart delay
    against -- and inventing one would let the heating come back on immediately after
    a restart, which is exactly what the delay is there to prevent.
    """
    from thermoctl.db.models.lookup import DeviceCapability, DeviceRole
    from thermoctl.services.shadow_run import _window_situation

    zone = create_zone(session, "fensterzone")
    create_settings(session)
    state = create_zone_state(session, zone)
    state.window_open = False
    session.add(DeviceCapability(code="contact", label="Kontakt"))
    session.add(DeviceRole(code="window_contact", label="Fensterkontakt"))
    session.flush()

    assert _window_situation(
        session, zone, state, datetime(2026, 8, 30, 10, 0)
    ) == (False, None)
