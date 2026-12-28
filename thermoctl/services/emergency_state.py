"""The one read of the Notbetrieb runtime state, shared by every adapter.

Auftrag 8b of `lokal/plaene/0.11.0-notbetrieb.md`. Grundsatz 6: the
web UI (`web/ui_api_operations.py`, the start/tenant/kiosk banners), REST
(`GET /api/v1/zones/{id}/emergency-state`) and MCP (`read_emergency_state`)
must describe the exact same persisted state the exact same way -- this
module is where that single reading lives. Everything it returns is either a
column already written by `services/shadow_run.py`/`services/publishing.py`
or a derived value (`domain.emergency_display`) over those columns; nothing
here writes anything.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import Numeric, func, select
from sqlalchemy.orm import Session

from thermoctl.db.models.device import Device, ZoneDevice
from thermoctl.db.models.operations import Setting
from thermoctl.db.models.sensor_failure import (
    ActuatorEmergencyState,
    SensorFailureEpisode,
    SensorFailureSourceComparison,
    ZoneSensorFailureState,
)
from thermoctl.db.models.zone import Zone
from thermoctl.domain import emergency_actuator_plan, emergency_display, emergency_operation
from thermoctl.domain.outdoor import OutdoorReading, outdoor_reading
from thermoctl.services.shadow_run import actuator_assignments_by_zone

# How far back the Ersatzquelle<->Wandfühler comparison looks (plan Auftrag
# 8b item 2, Entscheidung R2: "mittlere Abweichung ... über die letzten Tage").
# Not configurable -- it is a diagnostic window, not a policy value with its
# own correctness requirement (unlike every `sensor_failure_policy.py` field).
COMPARISON_WINDOW_DAYS = 7


@dataclass(frozen=True)
class ActuatorEmergencyView:
    """One actuator assignment's emergency state, as the control page and
    REST/MCP both need it -- the scharfe (not simulated) columns only: this
    view answers "what is actually happening on the plant", the shadow-run
    columns are a separate diagnostic concern (`shadow_decision`/`actuator_
    decision` with `simulated=True`) outside this view's scope."""

    device_id: int
    device_name: str
    kind: str
    phase: str | None
    phase_deadline_at: datetime | None
    on_seconds: int | None
    off_seconds: int | None
    cycle_source: str | None
    handover_attempted: bool
    handover_result: str | None
    handover_status_text: str
    restore_attempted: bool
    restore_result: str | None
    restore_status_text: str


@dataclass(frozen=True)
class SourceComparisonView:
    """`SensorFailureSourceComparison` aggregated per Ersatzquelle-Thermostat
    over `COMPARISON_WINDOW_DAYS` -- the calibration aid behind
    `temperature_backup_offset_k` (Entscheidung R2). Echo-rows (the candidate
    reading its own just-written setpoint back, not an independent
    temperature) are excluded: they would pull the mean toward zero for a
    reason that has nothing to do with calibration."""

    device_id: int
    device_name: str
    sample_count: int
    mean_deviation_k: Decimal | None
    suggested_offset_text: str | None


@dataclass(frozen=True)
class ZoneEmergencyView:
    zone_id: int
    zone_name: str
    stage: str
    stage_label: str
    episode_id: int | None
    failure_started_at: datetime | None
    active_source_device_id: int | None
    active_source_device_name: str | None
    source_measured_at: datetime | None
    sensor_timeout_seconds: int | None
    recovery_started_at: datetime | None
    recovery_sample_count: int
    recovery_samples: int | None
    emergency_setpoint_c: Decimal | None
    outdoor: OutdoorReading | None
    outdoor_status_text: str | None
    actuators: tuple[ActuatorEmergencyView, ...]
    comparisons: tuple[SourceComparisonView, ...]
    banner: emergency_display.ZoneEmergencyBanner | None


def entered_notice_text(view: ZoneEmergencyView) -> str:
    """The body text for `domain.fault_notice.emergency_entered_notice` --
    plan Auftrag 8: "mit tatsächlicher Strategie (Ersatzquelle oder
    Notbetrieb, welche Aktoren wie)". Built from the same `ZoneEmergencyView`
    the control page renders, so the notification can never claim a strategy
    the control page does not also show (Grundsatz 6).
    """
    if view.stage == emergency_operation.STAGE_ERSATZQUELLE:
        name = view.active_source_device_name or "ein anderes Thermostat"
        return (
            f"Der Wandfühler liefert keinen aktuellen Wert mehr. Die Zone "
            f"regelt vorübergehend nach der Temperatur von {name}."
        )
    lines = [
        "Kein Temperaturwert verfügbar. Die Heizung läuft im Notbetrieb:"
    ]
    for actuator in view.actuators:
        if actuator.kind == "thermostat":
            setpoint = view.emergency_setpoint_c
            lines.append(
                f"- {actuator.device_name}: regelt selbst auf einen Notsollwert"
                + (f" von {setpoint} °C." if setpoint is not None else ".")
            )
        else:
            on_m = round((actuator.on_seconds or 0) / 60)
            off_m = round((actuator.off_seconds or 0) / 60)
            lines.append(
                f"- {actuator.device_name}: taktet {on_m}/{off_m} min "
                f"({'Kennlinie' if actuator.cycle_source == 'kennlinie' else 'fester Rhythmus'})."
            )
    if not view.actuators:
        lines.append("- noch kein Aktor zugeordnet.")
    return "\n".join(lines)


@dataclass(frozen=True)
class _ComparisonAggregate:
    device_id: int
    device_name: str
    sample_count: int
    deviation_sum: Decimal


@dataclass
class EmergencyContext:
    """Everything `zone_emergency_view` looks up per zone, loaded once for a
    whole set of zones (a handful of statements instead of ~10 per zone: the
    Raumübersicht showed ten zones with ~119 statements). Build it with
    `emergency_context`; `zone_emergency_view` builds a one-zone context
    itself when none is passed, so single-zone callers are unchanged."""

    states: dict[int, ZoneSensorFailureState]
    episodes: dict[int, SensorFailureEpisode]
    devices: dict[int, Device]
    actuator_rows: dict[int, ActuatorEmergencyState]
    assignments: dict[int, list[tuple[ZoneDevice, Device, str]]]
    comparisons: dict[int, list[_ComparisonAggregate]]
    outdoor: OutdoorReading | None


def emergency_context(
    session: Session, zones: Sequence[Zone], now: datetime, setting_row: Setting | None
) -> EmergencyContext:
    zone_ids = [zone.id for zone in zones]
    states: dict[int, ZoneSensorFailureState] = {}
    episodes: dict[int, SensorFailureEpisode] = {}
    devices: dict[int, Device] = {}
    actuator_rows: dict[int, ActuatorEmergencyState] = {}
    assignments = actuator_assignments_by_zone(session, zones)
    comparisons: dict[int, list[_ComparisonAggregate]] = {}
    if zone_ids:
        states = {
            state.zone_id: state
            for state in session.scalars(
                select(ZoneSensorFailureState).where(ZoneSensorFailureState.zone_id.in_(zone_ids))
            )
        }
        episode_ids = {s.episode_id for s in states.values() if s.episode_id is not None}
        if episode_ids:
            episodes = {
                episode.id: episode
                for episode in session.scalars(
                    select(SensorFailureEpisode).where(SensorFailureEpisode.id.in_(episode_ids))
                )
            }
        device_ids = {
            s.active_source_device_id for s in states.values() if s.active_source_device_id
        }
        zone_device_ids = {zd.id for rows in assignments.values() for zd, _, _ in rows}
        if device_ids:
            devices = {
                device.id: device
                for device in session.scalars(select(Device).where(Device.id.in_(device_ids)))
            }
        if zone_device_ids:
            actuator_rows = {
                row.zone_device_id: row
                for row in session.scalars(
                    select(ActuatorEmergencyState).where(
                        ActuatorEmergencyState.zone_device_id.in_(zone_device_ids)
                    )
                )
            }
        comparisons = _comparison_aggregates(session, zone_ids, now)
    outdoor = outdoor_reading(session, setting_row, now) if setting_row is not None else None
    return EmergencyContext(
        states=states,
        episodes=episodes,
        devices=devices,
        actuator_rows=actuator_rows,
        assignments=assignments,
        comparisons=comparisons,
        outdoor=outdoor,
    )


def _comparison_aggregates(
    session: Session, zone_ids: Sequence[int], now: datetime
) -> dict[int, list[_ComparisonAggregate]]:
    """Count and sum of the deviation per zone and Ersatzquelle, aggregated by the
    database -- the table grows by a row per candidate reading and zone, and
    loading a week of them as ORM objects to average them in Python cost ~0.9 s
    for 75,000 rows. The mean itself is formed in Python from SUM/COUNT (as
    `Decimal` division), not with `AVG`: SQLite and MariaDB return `AVG` with
    different scale/type, SUM over the two-digit columns is exact on both.
    """
    since = now - timedelta(days=COMPARISON_WINDOW_DAYS)
    comparison = SensorFailureSourceComparison
    # Konvention aus `domain/temperature_source_health.py::_corrected`:
    # `corrected = raw - offset_k`. Ein um 1 K zu warm messendes Thermostat
    # (raw = wall + 1) braucht also `offset_k = raw - wall_probe = +1.0`,
    # damit `corrected` danach wieder auf den Wandfühler fällt -- nicht
    # umgekehrt (Kreuzreview von c1ae1c5: das Vorzeichen stand verkehrt).
    rows = session.execute(
        select(
            comparison.zone_id,
            comparison.device_id,
            func.max(comparison.device_name),
            func.count(),
            func.sum(comparison.raw_c - comparison.wall_probe_c, type_=Numeric(18, 2)),
        )
        .where(
            comparison.zone_id.in_(list(zone_ids)),
            comparison.measured_at >= since,
            comparison.usable.is_(True),
            comparison.echo.is_(False),
            comparison.wall_probe_c.is_not(None),
            comparison.raw_c.is_not(None),
            comparison.device_id.is_not(None),
        )
        .group_by(comparison.zone_id, comparison.device_id)
    )
    result: dict[int, list[_ComparisonAggregate]] = {}
    for zone_id, device_id, device_name, count, deviation_sum in rows:
        result.setdefault(zone_id, []).append(
            _ComparisonAggregate(device_id, device_name, count, Decimal(deviation_sum))
        )
    return result


def _comparison_views(
    aggregates: Sequence[_ComparisonAggregate], device_names: dict[int, str]
) -> tuple[SourceComparisonView, ...]:
    views: list[SourceComparisonView] = []
    for aggregate in aggregates:
        mean = aggregate.deviation_sum / aggregate.sample_count
        views.append(
            SourceComparisonView(
                device_id=aggregate.device_id,
                device_name=device_names.get(aggregate.device_id, aggregate.device_name),
                sample_count=aggregate.sample_count,
                mean_deviation_k=mean,
                suggested_offset_text=emergency_display.suggested_offset_text(mean),
            )
        )
    views.sort(key=lambda view: view.device_name)
    return tuple(views)


def zone_emergency_view(
    session: Session,
    zone: Zone,
    now: datetime,
    setting_row: Setting | None,
    context: EmergencyContext | None = None,
) -> ZoneEmergencyView:
    """Everything the control page and REST/MCP show for one zone's Notbetrieb
    state. Never raises for a zone that has never seen a failure -- `stage`
    falls back to `"normal"` and every other field to its "nothing recorded"
    default, exactly like a fresh `ZoneSensorFailureState` row would.

    A caller that renders many zones passes one `emergency_context(...)` for all
    of them; without it the lookups are made for this zone alone.
    """
    if context is None:
        context = emergency_context(session, [zone], now, setting_row)
    db_state = context.states.get(zone.id)
    stage = db_state.stage if db_state is not None else emergency_operation.STAGE_NORMAL
    episode = (
        context.episodes.get(db_state.episode_id)
        if db_state is not None and db_state.episode_id is not None
        else None
    )
    source_device = (
        context.devices.get(db_state.active_source_device_id)
        if db_state is not None and db_state.active_source_device_id is not None
        else None
    )

    assignments = context.assignments[zone.id]
    device_names = {device.id: device.display_name for _, device, _ in assignments}
    actuator_views: list[ActuatorEmergencyView] = []
    for zone_device, device, kind in assignments:
        emergency_row = context.actuator_rows.get(zone_device.id)
        handover_attempted = (
            emergency_row is not None and emergency_row.handover_attempted_at is not None
        )
        restore_attempted = (
            emergency_row is not None and emergency_row.restore_attempted_at is not None
        )
        actuator_views.append(
            ActuatorEmergencyView(
                device_id=device.id,
                device_name=device.display_name,
                kind=kind,
                phase=emergency_row.phase if emergency_row is not None else None,
                phase_deadline_at=(
                    emergency_row.phase_deadline_at if emergency_row is not None else None
                ),
                on_seconds=emergency_row.on_seconds if emergency_row is not None else None,
                off_seconds=emergency_row.off_seconds if emergency_row is not None else None,
                cycle_source=(
                    emergency_row.cycle_source if emergency_row is not None else None
                ),
                handover_attempted=handover_attempted,
                handover_result=(
                    emergency_row.handover_result if emergency_row is not None else None
                ),
                handover_status_text=emergency_display.handover_status_text(
                    handover_attempted,
                    emergency_row.handover_result if emergency_row is not None else None,
                ),
                restore_attempted=restore_attempted,
                restore_result=(
                    emergency_row.restore_result if emergency_row is not None else None
                ),
                restore_status_text=emergency_display.handover_status_text(
                    restore_attempted,
                    emergency_row.restore_result if emergency_row is not None else None,
                ),
            )
        )

    outdoor = context.outdoor

    # A zone with a thermostat AND a floor switch does both at once, so the
    # banner must not stop at whichever actuator sorts first: the thermostat
    # leads, the first armed switch contributes its cycle.
    thermostat_view = next(
        (a for a in actuator_views if a.kind == emergency_actuator_plan.KIND_THERMOSTAT), None
    )
    switch_view = next(
        (
            a
            for a in actuator_views
            if a.kind == emergency_actuator_plan.KIND_SWITCH and a.phase is not None
        ),
        None,
    )
    primary_actuator: ActuatorEmergencyView | None
    if thermostat_view is not None:
        primary_actuator = thermostat_view
    else:
        primary_actuator = actuator_views[0] if actuator_views else None
        switch_view = None
    banner = emergency_display.zone_banner(
        stage=stage,
        actuator_kind=primary_actuator.kind if primary_actuator is not None else None,
        source_device_name=(
            source_device.display_name if source_device is not None else None
        ),
        emergency_setpoint_c=episode.emergency_setpoint_c if episode is not None else None,
        cycle_phase=primary_actuator.phase if primary_actuator is not None else None,
        on_seconds=primary_actuator.on_seconds if primary_actuator is not None else None,
        off_seconds=primary_actuator.off_seconds if primary_actuator is not None else None,
        cycle_source=primary_actuator.cycle_source if primary_actuator is not None else None,
        recovery_sample_count=db_state.recovery_sample_count if db_state is not None else 0,
        recovery_samples=episode.recovery_samples if episode is not None else None,
        switch_cycle_phase=switch_view.phase if switch_view is not None else None,
        switch_on_seconds=switch_view.on_seconds if switch_view is not None else None,
        switch_off_seconds=switch_view.off_seconds if switch_view is not None else None,
        switch_cycle_source=switch_view.cycle_source if switch_view is not None else None,
    )

    return ZoneEmergencyView(
        zone_id=zone.id,
        zone_name=zone.display_name,
        stage=stage,
        stage_label=emergency_display.STAGE_LABELS.get(stage, stage),
        episode_id=episode.id if episode is not None else None,
        failure_started_at=db_state.failure_started_at if db_state is not None else None,
        active_source_device_id=(
            db_state.active_source_device_id if db_state is not None else None
        ),
        active_source_device_name=(
            source_device.display_name if source_device is not None else None
        ),
        source_measured_at=db_state.source_measured_at if db_state is not None else None,
        sensor_timeout_seconds=(
            episode.sensor_timeout_seconds if episode is not None else None
        ),
        recovery_started_at=db_state.recovery_started_at if db_state is not None else None,
        recovery_sample_count=db_state.recovery_sample_count if db_state is not None else 0,
        recovery_samples=episode.recovery_samples if episode is not None else None,
        emergency_setpoint_c=episode.emergency_setpoint_c if episode is not None else None,
        outdoor=outdoor,
        outdoor_status_text=(
            emergency_display.outdoor_status_text(outdoor.status) if outdoor is not None else None
        ),
        actuators=tuple(actuator_views),
        comparisons=_comparison_views(context.comparisons.get(zone.id, []), device_names),
        banner=banner,
    )
