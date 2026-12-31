"""`services/emergency_state.py` -- the one read REST/MCP/the control page share
(Auftrag 8b, Grundsatz 6)."""

from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

from tests.helpers import capability, create_device, create_settings, create_zone, role
from thermoctl.db.models.device import DeviceCapabilityLink, ZoneDevice
from thermoctl.db.models.sensor_failure import (
    ActuatorEmergencyState,
    SensorFailureEpisode,
    SensorFailureSourceComparison,
    ZoneSensorFailureState,
)
from thermoctl.db.models.zone import Zone
from thermoctl.domain import emergency_operation
from thermoctl.services.emergency_state import (
    emergency_context,
    entered_notice_text,
    zone_emergency_view,
)
from thermoctl.services.shadow_run import actuator_assignments_by_zone

NOW = datetime(2026, 10, 2, 12, 0, 0)


def _switch_actuator(session: Session, zone_id: int) -> ZoneDevice:
    device = create_device(session, f"zone-{zone_id}-floor")
    session.add(
        DeviceCapabilityLink(device_id=device.id, capability_id=capability(session, "switch").id)
    )
    zone_device = ZoneDevice(
        zone_id=zone_id,
        device_id=device.id,
        device_role_id=role(session, "actuator").id,
        thermostat_mode="controlled",
    )
    session.add(zone_device)
    session.flush()
    return zone_device


def test_a_zone_never_touched_by_the_state_machine_reads_as_normal(session: Session) -> None:
    settings = create_settings(session)
    zone = create_zone(session, "Flur")

    view = zone_emergency_view(session, zone, NOW, settings)

    assert view.stage == emergency_operation.STAGE_NORMAL
    assert view.episode_id is None
    assert view.banner is None
    assert view.actuators == ()
    assert view.comparisons == ()


def test_notbetrieb_view_includes_the_switch_actuators_cycle_state(session: Session) -> None:
    settings = create_settings(session)
    zone = create_zone(session, "Flur")
    zone_device = _switch_actuator(session, zone.id)
    episode = SensorFailureEpisode(
        zone_id=zone.id,
        zone_name=zone.display_name,
        started_at=NOW,
        trigger_kind=emergency_operation.TRIGGER_ALLE_QUELLEN,
        profile_version=1,
        fixed_on_seconds=600,
        fixed_off_seconds=1200,
        recovery_seconds=60,
        recovery_samples=2,
        warm_restart_hysteresis_k=Decimal("1"),
        emergency_setpoint_c=Decimal("20"),
        sensor_timeout_seconds=1800,
    )
    session.add(episode)
    session.flush()
    session.add(
        ZoneSensorFailureState(
            zone_id=zone.id,
            episode_id=episode.id,
            stage=emergency_operation.STAGE_NOTBETRIEB,
            recovery_sample_count=0,
        )
    )
    session.add(
        ActuatorEmergencyState(
            zone_device_id=zone_device.id,
            episode_id=episode.id,
            armed_episode_id=episode.id,
            phase="ein",
            phase_deadline_at=NOW + timedelta(minutes=10),
            on_seconds=600,
            off_seconds=1200,
            cycle_source="festtakt",
            warm_locked=False,
            simulated_phase="ein",
            simulated_phase_deadline_at=NOW + timedelta(minutes=10),
            simulated_on_seconds=600,
            simulated_off_seconds=1200,
            simulated_cycle_source="festtakt",
            simulated_warm_locked=False,
            profile_version=1,
        )
    )
    session.flush()

    view = zone_emergency_view(session, zone, NOW, settings)

    assert view.stage == emergency_operation.STAGE_NOTBETRIEB
    assert len(view.actuators) == 1
    actuator = view.actuators[0]
    assert actuator.kind == "switch"
    assert actuator.on_seconds == 600
    assert actuator.off_seconds == 1200
    assert actuator.handover_attempted is False
    assert actuator.handover_status_text == "nicht versucht"
    assert view.banner is not None
    assert "10 Min. an, 20 Min. aus" in view.banner.headline

    text = entered_notice_text(view)
    assert "10/20 min" in text


def test_handover_attempted_but_unresolved_is_visibly_distinct(session: Session) -> None:
    settings = create_settings(session)
    zone = create_zone(session, "Flur")
    device = create_device(session, "thermostat-1")
    session.add(
        DeviceCapabilityLink(
            device_id=device.id, capability_id=capability(session, "thermostat").id
        )
    )
    zone_device = ZoneDevice(
        zone_id=zone.id,
        device_id=device.id,
        device_role_id=role(session, "actuator").id,
        thermostat_mode="self_regulating",
    )
    session.add(zone_device)
    session.flush()
    episode = SensorFailureEpisode(
        zone_id=zone.id,
        zone_name=zone.display_name,
        started_at=NOW,
        trigger_kind=emergency_operation.TRIGGER_ALLE_QUELLEN,
        profile_version=1,
        fixed_on_seconds=600,
        fixed_off_seconds=1200,
        recovery_seconds=60,
        recovery_samples=2,
        warm_restart_hysteresis_k=Decimal("1"),
        emergency_setpoint_c=Decimal("20"),
        sensor_timeout_seconds=1800,
    )
    session.add(episode)
    session.flush()
    session.add(
        ZoneSensorFailureState(
            zone_id=zone.id, episode_id=episode.id, stage=emergency_operation.STAGE_NOTBETRIEB
        )
    )
    session.add(
        ActuatorEmergencyState(
            zone_device_id=zone_device.id,
            episode_id=episode.id,
            armed_episode_id=episode.id,
            handover_attempted_at=NOW,
            handover_result=None,
            profile_version=1,
        )
    )
    session.flush()

    view = zone_emergency_view(session, zone, NOW, settings)

    actuator = view.actuators[0]
    assert actuator.handover_attempted is True
    assert actuator.handover_result is None
    assert actuator.handover_status_text == "versucht, Ergebnis unbekannt"

    text = entered_notice_text(view)
    assert "regelt selbst auf einen Notsollwert von 20 °C." in text


def test_source_comparison_ignores_a_row_with_no_device(session: Session) -> None:
    """A comparison row can survive its device's deletion (SET NULL, like
    every other history table in this module) -- it has nothing to average
    into a per-device suggestion any more, but must not crash the read."""
    settings = create_settings(session)
    zone = create_zone(session, "Flur")
    session.add(
        SensorFailureSourceComparison(
            zone_id=zone.id,
            zone_name=zone.display_name,
            device_id=None,
            device_name="gelöschtes-gerät",
            measured_at=NOW,
            wall_probe_c=Decimal("20.0"),
            raw_c=Decimal("19.0"),
            corrected_c=Decimal("19.0"),
            echo=False,
            usable=True,
        )
    )
    session.flush()

    view = zone_emergency_view(session, zone, NOW, settings)

    assert view.comparisons == ()


def test_source_comparison_average_excludes_echo_and_unusable_rows(session: Session) -> None:
    settings = create_settings(session)
    zone = create_zone(session, "Flur")
    device = create_device(session, "thermostat-2")

    def _row(days_ago: int, wall: Decimal, raw: Decimal, usable: bool, echo: bool) -> None:
        session.add(
            SensorFailureSourceComparison(
                zone_id=zone.id,
                zone_name=zone.display_name,
                device_id=device.id,
                device_name=device.display_name,
                measured_at=NOW - timedelta(days=days_ago),
                wall_probe_c=wall,
                raw_c=raw,
                corrected_c=raw,
                echo=echo,
                usable=usable,
            )
        )

    # Thermostat misst zu warm (raw > wall_probe) -- die Konvention aus
    # `domain/temperature_source_health.py::_corrected` ist `corrected = raw -
    # offset_k`, also muss der Vorschlag hier positiv sein: `offset_k = raw -
    # wall_probe`, damit `raw - offset_k` wieder auf den Wandfühler fällt.
    _row(1, Decimal("20.0"), Decimal("21.0"), True, False)  # raw 1.0 K zu warm
    _row(2, Decimal("20.0"), Decimal("20.5"), True, False)  # raw 0.5 K zu warm
    _row(3, Decimal("30.0"), Decimal("10.0"), True, True)  # echo, excluded
    _row(4, Decimal("30.0"), Decimal("10.0"), False, False)  # unusable, excluded
    session.flush()

    view = zone_emergency_view(session, zone, NOW, settings)

    assert len(view.comparisons) == 1
    comparison = view.comparisons[0]
    assert comparison.sample_count == 2
    assert comparison.mean_deviation_k == Decimal("0.75")
    assert comparison.suggested_offset_text is not None
    assert "+0,75 K" in comparison.suggested_offset_text


def test_applying_the_suggested_offset_corrects_back_to_the_wall_probe(
    session: Session,
) -> None:
    """Proves the sign is the right way round, not just that some number comes
    out: taking the suggested offset and actually applying it the way
    `domain/temperature_source_health.py::_corrected` does
    (`corrected = raw - offset_k`) must land back on the wall probe's value --
    the whole point of the calibration hint (Entscheidung R2)."""
    settings = create_settings(session)
    zone = create_zone(session, "Flur")
    device = create_device(session, "thermostat-warm")
    wall = Decimal("20.0")
    raw = Decimal("21.0")  # thermostat reads 1 K too warm
    session.add(
        SensorFailureSourceComparison(
            zone_id=zone.id,
            zone_name=zone.display_name,
            device_id=device.id,
            device_name=device.display_name,
            measured_at=NOW,
            wall_probe_c=wall,
            raw_c=raw,
            corrected_c=raw,
            echo=False,
            usable=True,
        )
    )
    session.flush()

    view = zone_emergency_view(session, zone, NOW, settings)

    comparison = view.comparisons[0]
    assert comparison.mean_deviation_k == Decimal("1.0")
    corrected = raw - comparison.mean_deviation_k
    assert corrected == wall


def test_source_comparison_is_empty_without_any_history(session: Session) -> None:
    settings = create_settings(session)
    zone = create_zone(session, "Flur")

    view = zone_emergency_view(session, zone, NOW, settings)

    assert view.comparisons == ()


def test_ersatzquelle_notice_text_names_the_device(session: Session) -> None:
    settings = create_settings(session)
    zone = create_zone(session, "Flur")
    device = create_device(session, "thermostat-3")
    session.add(
        ZoneSensorFailureState(
            zone_id=zone.id,
            stage=emergency_operation.STAGE_ERSATZQUELLE,
            active_source_device_id=device.id,
        )
    )
    session.flush()

    view = zone_emergency_view(session, zone, NOW, settings)

    assert view.stage == emergency_operation.STAGE_ERSATZQUELLE
    text = entered_notice_text(view)
    assert device.display_name in text


def test_entered_notice_text_notes_a_missing_actuator(session: Session) -> None:
    """Notbetrieb can be reached before any actuator assignment exists yet
    (right after activation, before the first cycle runs) -- the notice text
    must say so plainly instead of silently listing nothing."""
    settings = create_settings(session)
    zone = create_zone(session, "Flur")
    session.add(
        ZoneSensorFailureState(zone_id=zone.id, stage=emergency_operation.STAGE_NOTBETRIEB)
    )
    session.flush()

    view = zone_emergency_view(session, zone, NOW, settings)

    assert view.actuators == ()
    assert "noch kein Aktor zugeordnet" in entered_notice_text(view)


def _thermostat_actuator(session: Session, zone_id: int, sort_order: int) -> ZoneDevice:
    device = create_device(session, f"zone-{zone_id}-thermostat")
    session.add(
        DeviceCapabilityLink(
            device_id=device.id, capability_id=capability(session, "thermostat").id
        )
    )
    zone_device = ZoneDevice(
        zone_id=zone_id,
        device_id=device.id,
        device_role_id=role(session, "actuator").id,
        thermostat_mode="self_regulating",
        sort_order=sort_order,
    )
    session.add(zone_device)
    session.flush()
    return zone_device


@pytest.mark.parametrize("thermostat_first", [True, False])
def test_mixed_zone_banner_names_thermostat_and_floor_in_either_order(
    session: Session, thermostat_first: bool
) -> None:
    settings = create_settings(session)
    zone = create_zone(session, "Bad")
    if thermostat_first:
        _thermostat_actuator(session, zone.id, 0)
        floor = _switch_actuator(session, zone.id)
        floor.sort_order = 1
    else:
        floor = _switch_actuator(session, zone.id)
        floor.sort_order = 0
        _thermostat_actuator(session, zone.id, 1)
    episode = SensorFailureEpisode(
        zone_id=zone.id,
        zone_name=zone.display_name,
        started_at=NOW,
        trigger_kind=emergency_operation.TRIGGER_ALLE_QUELLEN,
        profile_version=1,
        fixed_on_seconds=600,
        fixed_off_seconds=1200,
        recovery_seconds=60,
        recovery_samples=2,
        warm_restart_hysteresis_k=Decimal("1"),
        emergency_setpoint_c=Decimal("20"),
        sensor_timeout_seconds=1800,
    )
    session.add(episode)
    session.flush()
    session.add(
        ZoneSensorFailureState(
            zone_id=zone.id,
            episode_id=episode.id,
            stage=emergency_operation.STAGE_NOTBETRIEB,
            recovery_sample_count=0,
        )
    )
    session.add(
        ActuatorEmergencyState(
            zone_device_id=floor.id,
            episode_id=episode.id,
            armed_episode_id=episode.id,
            phase="ein",
            phase_deadline_at=NOW + timedelta(minutes=10),
            on_seconds=600,
            off_seconds=1200,
            cycle_source="festtakt",
            warm_locked=False,
            simulated_phase="ein",
            simulated_phase_deadline_at=NOW + timedelta(minutes=10),
            simulated_on_seconds=600,
            simulated_off_seconds=1200,
            simulated_cycle_source="festtakt",
            simulated_warm_locked=False,
            profile_version=1,
        )
    )
    session.flush()

    view = zone_emergency_view(session, zone, NOW, settings)

    assert view.banner is not None
    assert view.banner.headline == "Thermostat regelt selbst; Fußboden 10 Min. an, 20 Min. aus"
    assert "Fußboden" in view.banner.detail
    assert "10 Min. an" in view.banner.detail
    for forbidden in ("Kennlinie", "Festtakt", "°C"):
        assert forbidden not in view.banner.headline


# --- Charakterisierung der Ersatzquelle-Vergleiche (vor dem Umbau auf SQL-Aggregation) ---


def _comparison(
    session: Session,
    zone_id: int | None,
    device_id: int | None,
    measured_at: datetime,
    *,
    raw: str | None = "21.00",
    wall: str | None = "20.00",
    echo: bool = False,
    usable: bool = True,
    device_name: str = "Snapshot",
) -> None:
    session.add(
        SensorFailureSourceComparison(
            zone_id=zone_id,
            zone_name="Z",
            device_id=device_id,
            device_name=device_name,
            measured_at=measured_at,
            wall_probe_c=Decimal(wall) if wall is not None else None,
            raw_c=Decimal(raw) if raw is not None else None,
            corrected_c=None,
            echo=echo,
            usable=usable,
        )
    )


def test_comparison_mean_is_exact_decimal_over_two_digit_samples(session: Session) -> None:
    settings = create_settings(session)
    zone = create_zone(session, "Bad")
    device = create_device(session, "Quelle")
    # Abweichungen +0.33, +0.33, +0.34 -> Summe 1.00, Mittel 1/3 (28 Stellen, wie Decimal-Division).
    for index, (raw, wall) in enumerate(
        [("20.33", "20.00"), ("20.33", "20.00"), ("20.34", "20.00")]
    ):
        _comparison(
            session, zone.id, device.id, NOW - timedelta(hours=index), raw=raw, wall=wall
        )
    session.flush()

    (comparison,) = zone_emergency_view(session, zone, NOW, settings).comparisons

    assert comparison.sample_count == 3
    assert comparison.mean_deviation_k == Decimal("1.00") / 3
    assert comparison.mean_deviation_k == Decimal("0.3333333333333333333333333333")
    assert comparison.device_id == device.id


def test_comparison_mean_keeps_the_sign_of_raw_minus_wall_probe(session: Session) -> None:
    settings = create_settings(session)
    zone = create_zone(session, "Bad")
    device = create_device(session, "Quelle")
    _comparison(session, zone.id, device.id, NOW, raw="19.50", wall="20.00")
    _comparison(session, zone.id, device.id, NOW - timedelta(hours=1), raw="19.25", wall="20.00")
    session.flush()

    (comparison,) = zone_emergency_view(session, zone, NOW, settings).comparisons

    assert comparison.mean_deviation_k == Decimal("-0.625")


def test_comparison_window_boundary_is_inclusive_at_exactly_seven_days(session: Session) -> None:
    settings = create_settings(session)
    zone = create_zone(session, "Bad")
    device = create_device(session, "Quelle")
    _comparison(session, zone.id, device.id, NOW - timedelta(days=7), raw="22.00")  # genau drin
    _comparison(
        session, zone.id, device.id, NOW - timedelta(days=7, seconds=1), raw="30.00"
    )  # eine Sekunde zu alt
    session.flush()

    (comparison,) = zone_emergency_view(session, zone, NOW, settings).comparisons

    assert comparison.sample_count == 1
    assert comparison.mean_deviation_k == Decimal("2.00")


def test_comparison_ignores_unusable_echo_and_incomplete_rows_and_other_zones(
    session: Session,
) -> None:
    settings = create_settings(session)
    zone = create_zone(session, "Bad")
    other = create_zone(session, "Flur")
    device = create_device(session, "Quelle")
    _comparison(session, zone.id, device.id, NOW, raw="21.00")  # zaehlt, +1.00
    _comparison(session, zone.id, device.id, NOW, raw="25.00", usable=False)
    _comparison(session, zone.id, device.id, NOW, raw="25.00", echo=True)
    _comparison(session, zone.id, device.id, NOW, raw=None)
    _comparison(session, zone.id, device.id, NOW, wall=None)
    _comparison(session, zone.id, None, NOW, raw="25.00")  # Gerät gelöscht
    _comparison(session, other.id, device.id, NOW, raw="25.00")
    session.flush()

    (comparison,) = zone_emergency_view(session, zone, NOW, settings).comparisons

    assert comparison.sample_count == 1
    assert comparison.mean_deviation_k == Decimal("1.00")


def test_comparison_with_no_samples_in_the_window_is_empty(session: Session) -> None:
    settings = create_settings(session)
    zone = create_zone(session, "Bad")
    device = create_device(session, "Quelle")
    _comparison(session, zone.id, device.id, NOW - timedelta(days=30))
    session.flush()

    assert zone_emergency_view(session, zone, NOW, settings).comparisons == ()


def test_comparisons_group_per_device_sorted_by_the_snapshot_name_without_an_actuator(
    session: Session,
) -> None:
    settings = create_settings(session)
    zone = create_zone(session, "Bad")
    zulu = create_device(session, "zulu")
    alpha = create_device(session, "alpha")
    gone = create_device(session, "wird-geloescht")
    for device, raw, snapshot in ((zulu, "22.00", "mm-zulu"), (alpha, "21.00", "nn-alpha")):
        _comparison(session, zone.id, device.id, NOW, raw=raw, device_name=snapshot)
    # Kein Aktor der Zone -> Anzeigename kommt aus dem Snapshot der Zeile (hier sortiert er
    # nach diesem Namen, nicht nach dem Live-Namen des Geräts).
    _comparison(session, zone.id, gone.id, NOW, raw="20.50", device_name="Snapshot-Name")
    session.flush()

    views = zone_emergency_view(session, zone, NOW, settings).comparisons

    assert [(v.device_name, v.sample_count, v.mean_deviation_k) for v in views] == [
        ("Snapshot-Name", 1, Decimal("0.50")),
        ("mm-zulu", 1, Decimal("2.00")),
        ("nn-alpha", 1, Decimal("1.00")),
    ]


def test_comparison_name_comes_from_the_actuator_device_when_it_is_one(
    session: Session,
) -> None:
    settings = create_settings(session)
    zone = create_zone(session, "Bad")
    actuator = _thermostat_actuator(session, zone.id, 0)
    _comparison(
        session, zone.id, actuator.device_id, NOW, raw="21.00", device_name="Snapshot"
    )
    session.flush()

    (comparison,) = zone_emergency_view(session, zone, NOW, settings).comparisons

    assert comparison.device_name == f"zone-{zone.id}-thermostat"


# --- Statement-Zahl: Nachschlagen einmal je Anfrage statt je Zone ---


def _count_statements(session: Session, action: Callable[[], object]) -> int:
    statements: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany):  # type: ignore[no-untyped-def]
        statements.append(statement)

    engine = session.get_bind()
    event.listen(engine, "before_cursor_execute", record)
    try:
        action()
    finally:
        event.remove(engine, "before_cursor_execute", record)
    return len(statements)


def _zones_with_actuators(session: Session, count: int, prefix: str = "Raum") -> list[Zone]:
    zones = []
    for index in range(count):
        zone = create_zone(session, f"{prefix} {index}")
        _thermostat_actuator(session, zone.id, 0)
        _switch_actuator(session, zone.id)
        zones.append(zone)
    session.flush()
    return zones


def test_the_shared_context_makes_the_statement_count_independent_of_the_zone_count(
    session: Session,
) -> None:
    settings = create_settings(session)
    few = _zones_with_actuators(session, 2)
    many = few + _zones_with_actuators(session, 8, "Weiterer")

    def banners(zones: list[Zone]) -> None:
        context = emergency_context(session, zones, NOW, settings)
        for zone in zones:
            zone_emergency_view(session, zone, NOW, settings, context)

    assert _count_statements(session, lambda: banners(many)) == _count_statements(
        session, lambda: banners(few)
    )
    assert _count_statements(session, lambda: banners(many)) <= 12


def test_the_context_yields_the_same_views_as_one_zone_at_a_time(session: Session) -> None:
    settings = create_settings(session)
    zones = _zones_with_actuators(session, 3)
    device = create_device(session, "Quelle")
    _comparison(session, zones[1].id, device.id, NOW, raw="21.50")
    _comparison(session, zones[2].id, device.id, NOW, raw="19.00")
    session.flush()

    context = emergency_context(session, zones, NOW, settings)

    for zone in zones:
        assert zone_emergency_view(session, zone, NOW, settings, context) == zone_emergency_view(
            session, zone, NOW, settings
        )
    assert zone_emergency_view(session, zones[0], NOW, settings, context).comparisons == ()
    (second,) = zone_emergency_view(session, zones[2], NOW, settings, context).comparisons
    assert second.mean_deviation_k == Decimal("-1.00")


def test_actuator_assignments_by_zone_covers_every_zone_and_no_zones(session: Session) -> None:
    zones = _zones_with_actuators(session, 2)
    empty = create_zone(session, "Leer")
    reading_only = _thermostat_actuator(session, empty.id, 0)
    reading_only.thermostat_mode = "reading_only"
    session.flush()

    result = actuator_assignments_by_zone(session, [*zones, empty])

    assert [kind for _, _, kind in result[zones[0].id]] == ["thermostat", "switch"]
    assert result[empty.id] == []
    assert actuator_assignments_by_zone(session, []) == {}


def test_actuator_assignments_by_zone_without_any_actuator_role_is_empty(
    session: Session,
) -> None:
    zone = create_zone(session, "Flur")

    assert actuator_assignments_by_zone(session, [zone]) == {zone.id: []}
