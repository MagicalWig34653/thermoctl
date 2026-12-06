"""Impulsschutz im Schattenlauf (Karte 87E5B330): der Zonenschalter kommt an.

Die Regeln selbst testet `tests/test_pi_pulse_guard.py`. Hier läuft ein echter Zyklus
(`shadow_run.cycle`) gegen die Datenbank: Raum 0,3 K über dem Soll, Integral und
Fensterrest wie nach einem kalten Fensteranfang -- genau die Lage, in der das Wohnzimmer
am Sollwert weiter Impulse bekam.
"""

from datetime import timedelta
from decimal import Decimal

from sqlalchemy.orm import Session

from tests.helpers import create_zone
from tests.test_shadow_run_pi import NOW, NOW_AWARE, _ensure_settings, _pi_zone, _row_for
from thermoctl.db.models.state import ZoneState
from thermoctl.db.models.zone import Zone
from thermoctl.domain.pi_control import MODULATOR_REASON_SURPLUS_BLOCK, window_start_for
from thermoctl.domain.zone_settings import control_parameters
from thermoctl.services import shadow_run

WARM_ABOVE_C = Decimal("21.3")  # Soll 21,0 -> 0,3 K darüber


def _warm_zone_with_credit(session: Session, name: str) -> Zone:
    zone = _pi_zone(session, name, measured_c=WARM_ABOVE_C, pulse_guard=True)
    state = session.get(ZoneState, zone.id)
    assert state is not None
    state.pi_integral = Decimal("0.6")
    state.pi_window_started_at = window_start_for(NOW_AWARE).replace(tzinfo=None)
    state.pi_window_duty = Decimal("0.6")
    state.pi_time_balance_seconds = Decimal(60)
    state.pi_last_switch_heating = False
    state.pi_last_switch_at = NOW - timedelta(minutes=10)
    session.flush()
    return zone


def test_new_zones_keep_the_previous_behaviour(session: Session) -> None:
    """Ab Werk aus (Karte: bestehende Vorgaben bleiben); eingeschaltet wird je Zone."""
    _ensure_settings(session)
    zone = create_zone(session, "schutz-vorgabe")
    session.expire(zone)
    assert zone.pi_pulse_guard_enabled is False
    assert control_parameters(session, zone).pi_pulse_guard_enabled is False


def test_with_the_guard_no_pulse_starts_above_the_setpoint(session: Session) -> None:
    zone = _warm_zone_with_credit(session, "schutz-an")
    row = _row_for(shadow_run.cycle(session, NOW), zone)

    assert row.effective_controller == "pi"
    assert row.would_heat is False
    assert row.pi_min_duration_decision == MODULATOR_REASON_SURPLUS_BLOCK
    assert row.pi_time_balance_after_seconds is not None
    assert row.pi_time_balance_after_seconds <= 0


def test_switched_off_the_old_behaviour_returns(session: Session) -> None:
    zone = _warm_zone_with_credit(session, "schutz-aus")
    zone.pi_pulse_guard_enabled = False
    session.flush()
    row = _row_for(shadow_run.cycle(session, NOW), zone)

    assert row.effective_controller == "pi"
    assert row.would_heat is True
    assert row.pi_min_duration_decision != MODULATOR_REASON_SURPLUS_BLOCK
