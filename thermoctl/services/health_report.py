"""The operating state a remote monitoring agent reads (`GET /api/v1/health`).

Deliberately narrow: counts, times and the few fault kinds that can be told from
stored state without guessing. No temperature, setpoint, schedule or device name
leaves through here; a Zigbee device appears only by its network address. A value
that is not known is `None`, never a made-up number.

Reported fault kinds: `sensor_fault` (stale reading), `bridge_fault`,
`command_failure`. A stuck reading and a window alarm have no stored start time,
and a tenant report has no open state at all, so they are not reported.
"""

import re
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

import thermoctl
from thermoctl.db.base import utcnow
from thermoctl.db.models.device import Device, ZoneDevice, ZoneTemperatureSource
from thermoctl.db.models.lookup import CommandOutcome, Integration, SensorStatus
from thermoctl.db.models.measurement import DeviceHealth
from thermoctl.db.models.operations import Setting
from thermoctl.db.models.state import DeviceCommand, ShadowDecision, ZoneState
from thermoctl.db.models.zone import Zone
from thermoctl.domain.device_survey import SILENT_WITHOUT_DEFAULTS_SECONDS, findings, liveness
from thermoctl.domain.fault import OK, VERALTET
from thermoctl.services.device_commands import EXECUTED, FAILED
from thermoctl.services.meross_discovery import INTEGRATION_CODE as MEROSS_INTEGRATION_CODE

#: Only this shape leaves the installation: a free-text name could name a room.
_ZIGBEE_ADDRESS = re.compile(r"0x[0-9a-f]{16}")
#: Same bounds as the fleet protocol (`MAX_PER_DEVICE_ENTRIES`).
_MAX_PER_DEVICE = 128


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC)


def _percent(value: Decimal | None) -> int | None:
    return None if value is None else max(0, min(100, round(value)))


def _signal(lqi: int | None) -> int | None:
    """Zigbee2MQTT's LQI (0-255) on a 0-100 scale."""
    return None if lqi is None else max(0, min(100, round(lqi * 100 / 255)))


def _control(session: Session) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    rows = session.execute(
        select(Zone, ZoneState, SensorStatus.code)
        .outerjoin(ZoneState, ZoneState.zone_id == Zone.id)
        .outerjoin(SensorStatus, SensorStatus.id == ZoneState.sensor_status_id)
        .order_by(Zone.id)
    ).all()
    with_source = set(session.scalars(select(ZoneTemperatureSource.zone_id)))
    last_decision: datetime | None = None
    heating = without_reading = 0
    faults: list[dict[str, Any]] = []
    for zone, state, status in rows:
        # One indexed lookup per zone instead of a scan over the whole shadow log.
        latest = session.execute(
            select(ShadowDecision.decided_at, ShadowDecision.would_heat)
            .where(ShadowDecision.zone_id == zone.id)
            .order_by(ShadowDecision.decided_at.desc(), ShadowDecision.id.desc())
            .limit(1)
        ).first()
        if latest is not None:
            heating += bool(latest.would_heat)
            if last_decision is None or latest.decided_at > last_decision:
                last_decision = latest.decided_at
        if status != OK:
            without_reading += 1
        if status == VERALTET and zone.id in with_source and state.measured_at is not None:
            faults.append(
                {"kind": "sensor_fault", "since": _utc(state.measured_at),
                 "zone": zone.display_name[:128]}
            )
    control = {
        "last_decision": None if last_decision is None else _utc(last_decision),
        "zones": len(rows),
        "zones_with_heat_demand": heating,
        "zones_without_reading": without_reading,
    }
    return control, faults


def _devices(session: Session, bridge_reachable: bool | None) -> dict[str, Any]:
    defaults = session.get(Setting, 1)
    timeout = (
        defaults.default_sensor_timeout_seconds
        if defaults is not None
        else SILENT_WITHOUT_DEFAULTS_SECONDS
    )
    now = utcnow()
    batteries: list[int] = []
    signals: list[int] = []
    silent = 0
    per_device: list[dict[str, Any]] = []
    for device, integration, state in session.execute(
        select(Device, Integration.code, DeviceHealth)
        .join(Integration, Integration.id == Device.integration_id)
        .outerjoin(DeviceHealth, DeviceHealth.device_id == Device.id)
        .where(Device.is_enabled, ~Device.is_group)
        .order_by(Device.external_id, Device.id)
    ):
        last_heard, silent_after = liveness(
            is_meross=integration == MEROSS_INTEGRATION_CODE,
            last_seen_at=device.last_seen_at,
            last_payload_at=state.last_payload_at if state else None,
            sensor_timeout_seconds=timeout,
        )
        availability = state.availability if state else None
        silent += any(
            finding.kind in ("silent", "offline")
            for finding in findings(
                active=True,
                last_heard=last_heard,
                availability=availability,
                battery=None,
                radio_quality=None,
                silent_after_seconds=silent_after,
                now=now,
            )
        )
        battery = _percent(state.battery_percent) if state else None
        signal = _signal(state.link_quality) if state else None
        if battery is not None:
            batteries.append(battery)
        if signal is not None:
            signals.append(signal)
        if (
            (battery is not None or signal is not None)
            and _ZIGBEE_ADDRESS.fullmatch(device.external_id)
            and len(per_device) < _MAX_PER_DEVICE
        ):
            per_device.append(
                {"device_id": device.external_id, "battery_percent": battery,
                 "signal_quality": signal}
            )
    bridge = {None: "unknown", True: "connected", False: "disconnected"}[bridge_reachable]
    return {
        "zigbee_bridge": bridge,
        "weakest_battery_percent": min(batteries, default=None),
        "worst_signal_quality": min(signals, default=None),
        "silent_devices": silent,
        "per_device": per_device,
    }


def _command_failures(session: Session) -> list[dict[str, Any]]:
    """Devices whose latest sent command failed: since the first failure of that run.

    Suppressed (dry run) entries neither start nor end a run -- nothing was sent.
    A disabled device or one no zone uses any more gets no further command, so its
    run could never end; it is not reported.
    """
    executed = (
        select(DeviceCommand.device_id, func.max(DeviceCommand.sent_at).label("at"))
        .join(CommandOutcome, CommandOutcome.id == DeviceCommand.outcome_id)
        .where(CommandOutcome.code == EXECUTED)
        .group_by(DeviceCommand.device_id)
        .subquery()
    )
    rows = session.execute(
        select(DeviceCommand.device_id, DeviceCommand.zone_name, DeviceCommand.sent_at)
        .join(CommandOutcome, CommandOutcome.id == DeviceCommand.outcome_id)
        .outerjoin(executed, executed.c.device_id == DeviceCommand.device_id)
        .where(
            CommandOutcome.code == FAILED,
            DeviceCommand.device_id.in_(
                select(ZoneDevice.device_id)
                .join(Device, Device.id == ZoneDevice.device_id)
                .where(Device.is_enabled)
            ),
            or_(executed.c.at.is_(None), DeviceCommand.sent_at > executed.c.at),
        )
        .order_by(DeviceCommand.sent_at, DeviceCommand.id)
    )
    first: dict[int, dict[str, Any]] = {}
    for device_id, zone_name, sent_at in rows:
        first.setdefault(
            device_id,
            {"kind": "command_failure", "since": _utc(sent_at), "zone": zone_name[:128]},
        )
    return list(first.values())


def health_report(
    session: Session,
    *,
    bridge_reachable: bool | None,
    bridge_down_since: datetime | None,
) -> dict[str, Any]:
    settings = session.get(Setting, 1)
    control, faults = _control(session)
    if bridge_reachable is False and bridge_down_since is not None:
        # Plant-wide fault: there is no room to name.
        faults.append({"kind": "bridge_fault", "since": _utc(bridge_down_since), "zone": ""})
    faults.extend(_command_failures(session))
    return {
        "version": thermoctl.__version__,
        "mode": "armed" if settings is not None and settings.control_armed else "dry_run",
        "control": control,
        "devices": _devices(session, bridge_reachable),
        "open_faults": faults,
    }
