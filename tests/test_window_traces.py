"""End to end: real temperature histories, replayed cycle by cycle.

Every cycle goes through `advance_zone_state` against the database and the shipped
default settings -- the same path the running service takes -- so these tests say
whether the installation would have noticed the airing, not whether one function
returns what it was written to return.
"""

from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from tests.helpers import (
    create_device,
    create_settings,
    create_zone,
    sensor_status_of,
)
from tests.test_ingest import _capability as capability
from tests.window_traces import AIRING_A, AIRINGS, JITTERY_SENSOR, NOT_AIRINGS, Trace
from thermoctl.db.models.device import ZoneTemperatureSource
from thermoctl.db.models.measurement import Measurement
from thermoctl.db.models.state import ZoneState
from thermoctl.services.ingest import advance_zone_state

BASE = datetime(2026, 1, 10, 6, 0)
CYCLE = timedelta(seconds=60)


def _replay(session: Session, trace: Trace, threshold_k: str | None = None) -> list[int]:
    """The offsets (seconds) of every cycle at which the zone counted as open."""
    settings = create_settings(session)
    settings.default_sensor_timeout_seconds = 86400
    if threshold_k is not None:
        settings.window_temp_drop_threshold_k = Decimal(threshold_k)
    for code in ("ok", "veraltet", "keine_quelle"):
        sensor_status_of(session, code)
    temperature = capability(session, "temperature")
    device = create_device(session, "trace-sensor")
    zone = create_zone(session, "trace-zone")
    zone.window_temp_drop_detection_enabled = True
    session.add(ZoneTemperatureSource(zone_id=zone.id, device_id=device.id, sort_order=0))
    for offset, value in trace.readings():
        at = BASE + timedelta(seconds=offset)
        session.add(
            Measurement(
                device_id=device.id,
                capability_id=temperature.id,
                value_numeric=value,
                measured_at=at,
                received_at=at,
            )
        )
    session.flush()

    open_at: list[int] = []
    now = BASE + CYCLE
    while now <= BASE + timedelta(seconds=trace.end_s):
        advance_zone_state(session, now)
        state = session.get(ZoneState, zone.id)
        assert state is not None
        if state.window_open_by_temperature:
            open_at.append(int((now - BASE).total_seconds()))
        now += CYCLE
    return open_at


@pytest.mark.parametrize("name", sorted(AIRINGS))
def test_a_real_airing_is_noticed_in_time(session: Session, name: str) -> None:
    trace = AIRINGS[name]

    open_at = _replay(session, trace)

    assert open_at, "the airing was never noticed"
    # Not before the fall starts (that would be a false trigger on the quiet lead-in),
    # and soon enough for the virtual contact to report the airing.
    assert trace.onset_s <= open_at[0] <= trace.onset_s + 30 * 60


@pytest.mark.parametrize("name", sorted(NOT_AIRINGS))
def test_ordinary_cooling_and_noise_are_not_a_window(session: Session, name: str) -> None:
    assert _replay(session, NOT_AIRINGS[name]) == []


@pytest.mark.parametrize(("threshold_k", "triggers"), [(None, True), ("1.1", False)])
def test_a_sensor_jittering_by_the_threshold_is_the_known_limit(
    session: Session, threshold_k: str | None, triggers: bool
) -> None:
    """Held down rather than left to prose: temperature alone cannot tell this
    from an airing. A higher threshold for such a sensor silences it."""
    assert bool(_replay(session, JITTERY_SENSOR, threshold_k)) is triggers


def test_real_airing_closes_after_sustained_recovery(session: Session) -> None:
    open_at = _replay(session, AIRING_A)

    assert 3360 in open_at  # lowest reported temperature
    assert 3600 in open_at  # first rise, too early to confirm
    assert 3900 not in open_at  # confirmed rise
    assert max(open_at) < 3900
