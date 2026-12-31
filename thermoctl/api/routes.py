import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from thermoctl.api.schemas import (
    AcknowledgeFlow,
    ActuatorEmergencyResponse,
    AdoptMeter,
    BackupOffsetResponse,
    BoostResponse,
    ControlParametersResponse,
    ControlProbeRequest,
    ControlProbeResponse,
    ControlProbeStatusResponse,
    ControlResponse,
    CreateMode,
    CreateOverride,
    CreateSchedulePoint,
    CreateVacation,
    CurvePointResponse,
    DeviceCommandResponse,
    DeviceResponse,
    DiscoveredMeterResponse,
    EmergencyStateResponse,
    HealthResponse,
    MeterConsumptionResponse,
    MeterPointResponse,
    MeterSettingsBody,
    ModeResponse,
    MoveSchedulePoint,
    OverrideResponse,
    PiLastResetResponse,
    PiPendingResponse,
    PiStateResponse,
    ReplaceMeter,
    SchedulePointResponse,
    SensorFailureDefaultsResponse,
    SetArmed,
    SetpointResponse,
    SourceComparisonResponse,
    TokenResponse,
    UpdateMeterPoint,
    VacationResponse,
    WriteControl,
    WriteControlParameters,
    WriteParameter,
    WritePiIntegral,
    WriteSensorFailureDefaults,
    WriteSetpoints,
    WriteSolarLocation,
    WriteZone,
    WriteZoneSensorFailure,
    ZoneResponse,
    ZoneSensorFailureResponse,
    ZoneStateResponse,
)
from thermoctl.auth.dependencies import get_session
from thermoctl.db.base import utcnow
from thermoctl.db.models.credential import ApiToken
from thermoctl.db.models.device import (
    Device,
    DeviceCapabilityLink,
    ZoneDevice,
    ZoneTemperatureSource,
)
from thermoctl.db.models.lookup import DeviceCapability, Integration, SensorStatus
from thermoctl.db.models.measurement import DeviceHealth
from thermoctl.db.models.schedule import SchedulePoint
from thermoctl.db.models.state import ZoneState
from thermoctl.db.models.zone import SetpointMode, Zone, ZoneSetpoint
from thermoctl.domain import change_log, pi_intervention, pi_view
from thermoctl.domain.administration import ConcurrentChange
from thermoctl.domain.authz import (
    Forbidden,
    hidden_device_ids,
    principal_for_token,
    require,
    require_scope,
    visible_zone,
    visible_zones,
)
from thermoctl.domain.credentials.tokens import resolve_token
from thermoctl.domain.device_assignment import (
    TEMPERATURE_SOURCE,
    CapabilityMissing,
    add_temperature_source,
    check_capability,
    check_pure_sensor,
    remove_temperature_source,
    source_device_ids,
)
from thermoctl.domain.device_commands import DEFAULT_LIMIT, list_commands
from thermoctl.domain.modes import DomainError, create_mode, setpoint_notice, update_setpoints
from thermoctl.domain.plant_settings import (
    LIMITS,
    ControlError,
    arm,
    save_sensor_failure_backup_offset,
    save_sensor_failure_plant_defaults,
    save_settings,
    save_solar_location,
    settings,
)
from thermoctl.domain.principal import Principal
from thermoctl.domain.remote_control import RemoteControlError
from thermoctl.domain.remote_control import boost as domain_boost
from thermoctl.domain.schedule import (
    ScheduleError,
    cancel_vacation,
    create_override,
    create_schedule_point,
    create_vacation,
    current_or_upcoming_vacation,
    delete_schedule_point,
    end_of_next_switch,
    move_schedule_point,
)
from thermoctl.domain.sensor_failure_policy import (
    CurvePoint,
    PolicyError,
    ProfileValues,
    default_profile_id,
    list_backup_offset_candidates,
    read_defaults,
    read_profile,
)
from thermoctl.domain.setting_row import read_setting
from thermoctl.domain.time import as_utc, local_time
from thermoctl.domain.zone_settings import (
    PARAMETERS,
    ParameterOutOfRange,
    UnknownParameter,
    control_parameters,
    save_control_parameters,
    save_sensor_failure_parameters,
    sensor_failure_parameters,
    set_fault_notifications,
    set_parameter,
)
from thermoctl.domain.zones import ZoneNameTaken, create_zone, delete_zone, update_zone
from thermoctl.services import control_probe, meter_management, metering
from thermoctl.services.emergency_state import zone_emergency_view
from thermoctl.services.health_report import health_report

router = APIRouter(prefix="/api/v1")


# `auto_error=False`: without this, FastAPI itself responds with 403 and an English
# message when the header is missing. We want 401 and the same response as for an
# invalid token — whether a header was missing or a token is invalid is none of the
# caller's business.
#
# The detour via `HTTPBearer` instead of an ordinary `Header()` parameter has a
# visible reason: only this way does the scheme show up as a `securityScheme` in the
# OpenAPI description. Before, `authorization` appeared on every route as an optional
# header parameter, and the interface under /docs had no login button — you would
# have had to type "Bearer <token>" by hand on every single call.
_bearer = HTTPBearer(auto_error=False, description="API-Token, ausgestellt unter /tokens")


def _token(
    session: Annotated[Session, Depends(get_session, scope="function")],
    access: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)] = None,
) -> ApiToken:
    if access is None or access.scheme.lower() != "bearer":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Ungueltiges Token")
    token = resolve_token(session, access.credentials)
    if token is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Ungueltiges Token")
    if token.is_kiosk:
        # A kiosk token lives on a wall tablet: whoever holds the tablet holds the
        # token. What it may do is therefore bounded by the kiosk page, which only
        # nudges a setpoint by a fixed step and boosts. Through REST the same token
        # carried far more weight -- `setpoint.write` replaces every mode setpoint
        # outright, and `override.create` accepts any temperature with no end time.
        # The narrow surface was the security property; only the kiosk enforces it.
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Kiosk-Token sind nur an der Kioskoberflaeche gueltig",
        )
    if token.source == "oauth":
        # Ein über OAuth ausgestelltes Token ist an den MCP-Server gebunden (RFC 8707,
        # `resource`). Würde REST es annehmen, bekäme jeder KI-Client, dem man den MCP-
        # Zugang erlaubt hat, damit auch die gesamte REST-Fläche.
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "OAuth-Token sind nur am MCP-Server gueltig",
        )
    return token


def _principal(
    session: Annotated[Session, Depends(get_session, scope="function")],
    token: Annotated[ApiToken, Depends(_token)],
) -> Principal:
    return principal_for_token(session, token)


def _visible_zone(session: Session, principal: Principal, zone_id: int) -> Zone:
    zone = visible_zone(session, principal, zone_id)
    if zone is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Zone nicht gefunden")
    return zone


def _domain_error(field: str, notice: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{field}: {notice}")


def _permission(principal: Principal, code: str, zone_id: int | None = None) -> None:
    try:
        require(principal, code, zone_id)
    except Forbidden as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc


def _mode_access(session: Session, principal: Principal) -> None:
    if not visible_zones(session, principal, "zone.read"):
        _permission(principal, "zone.read")


def _checked_sensors(
    session: Session, principal: Principal, device_ids: list[int] | None, zone_obj: Zone | None
) -> list[Device] | None:
    """The requested input sensors, validated before anything is written (`None` = unchanged).

    Changing them is assigning devices, so it needs `device.manage` like the web interface;
    sending the present list back does not. The permission comes first: without it nobody
    learns which devices exist. A device the principal may not see is an unknown one, unless
    this zone already has it. `zone_obj` is `None` for a zone about to be created.
    """
    if device_ids is None:
        return None
    current = set(source_device_ids(session, zone_obj)) if zone_obj is not None else set()
    if set(device_ids) != current:
        _permission(principal, "device.manage", zone_obj.id if zone_obj is not None else None)
    if len(set(device_ids)) != len(device_ids):
        raise _domain_error(
            "temperature_source_device_ids", "Ein Gerät steht doppelt in der Liste."
        )
    unknown = hidden_device_ids(session, principal) - current
    devices: list[Device] = []
    for device_id in device_ids:
        device = session.get(Device, device_id)
        if device is None or device_id in unknown:
            raise _domain_error(
                "temperature_source_device_ids", f"Gerät {device_id} ist nicht bekannt."
            )
        try:
            check_capability(session, device, TEMPERATURE_SOURCE)
            check_pure_sensor(session, device)
        except CapabilityMissing as exc:
            raise _domain_error("temperature_source_device_ids", exc.notice) from exc
        devices.append(device)
    return devices


def _replace_sensors(
    session: Session, zone_obj: Zone, principal: Principal, devices: list[Device] | None
) -> None:
    """Makes the zone's input sensors exactly `devices`; unchanged ones stay untouched."""
    if devices is None:
        return
    wanted = {device.id for device in devices}
    current = source_device_ids(session, zone_obj)
    for device_id in current:
        if device_id not in wanted:
            gone = session.get(Device, device_id)
            assert gone is not None  # foreign key
            remove_temperature_source(session, zone_obj, gone, actor_id=principal.user_id)
    for device in devices:
        if device.id in current:
            continue
        add_temperature_source(session, zone_obj, device, actor_id=principal.user_id)


def _set_fault_notifications(
    session: Session, zone_obj: Zone, principal: Principal, enabled: bool | None
) -> None:
    """`None` (omitted or `null`) leaves the zone's switch as it is."""
    if enabled is None:
        return
    set_fault_notifications(
        session,
        zone_obj,
        enabled,
        user_id=principal.user_id,
        token_id=principal.token_id,
        source="api",
    )


@router.get("/zones", response_model=list[ZoneResponse])
def zones(
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> list[Zone]:
    return visible_zones(session, principal, "zone.read")


@router.get("/zones/{zone_id}", response_model=ZoneResponse)
def zone(
    zone_id: int,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> Zone:
    return _visible_zone(session, principal, zone_id)


@router.post("/zones", response_model=ZoneResponse, status_code=status.HTTP_201_CREATED)
def create_zone_view(
    data: WriteZone,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> Zone:
    _permission(principal, "zone.manage")
    fields = data.model_dump(
        exclude={"temperature_source_device_ids", "fault_notifications_enabled"}
    )
    sensors = _checked_sensors(session, principal, data.temperature_source_device_ids, None)
    try:
        created = create_zone(session, principal, **fields)
    except ZoneNameTaken as exc:
        raise _domain_error("name", "Dieser Name ist bereits vergeben.") from exc
    except ConcurrentChange as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    _replace_sensors(session, created, principal, sensors)
    _set_fault_notifications(session, created, principal, data.fault_notifications_enabled)
    return created


@router.put("/zones/{zone_id}", response_model=ZoneResponse)
def save_zone(
    zone_id: int,
    data: WriteZone,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> Zone:
    zone_obj = _visible_zone(session, principal, zone_id)
    _permission(principal, "zone.manage", zone_id)
    fields = data.model_dump(
        exclude={"temperature_source_device_ids", "fault_notifications_enabled"}
    )
    sensors = _checked_sensors(
        session, principal, data.temperature_source_device_ids, zone_obj
    )
    try:
        update_zone(session, zone_obj, principal, **fields)
    except ZoneNameTaken as exc:
        raise _domain_error("name", "Dieser Name ist bereits vergeben.") from exc
    _replace_sensors(session, zone_obj, principal, sensors)
    _set_fault_notifications(session, zone_obj, principal, data.fault_notifications_enabled)
    return zone_obj


@router.delete("/zones/{zone_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_zone(
    zone_id: int,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> Response:
    zone_obj = _visible_zone(session, principal, zone_id)
    _permission(principal, "zone.manage", zone_id)
    delete_zone(session, zone_obj, principal)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/modes", response_model=list[ModeResponse])
def modes(
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> list[SetpointMode]:
    _mode_access(session, principal)
    return list(
        session.scalars(select(SetpointMode).order_by(SetpointMode.sort_order, SetpointMode.code))
    )


@router.post("/modes", response_model=ModeResponse, status_code=status.HTTP_201_CREATED)
def create_mode_view(
    data: CreateMode,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> SetpointMode:
    _permission(principal, "mode.manage")
    try:
        return create_mode(session, **data.model_dump(), user_id=principal.user_id)
    except DomainError as exc:
        raise _domain_error(exc.field, exc.notice) from exc


def _setpoint_responses(session: Session, zone_id: int) -> list[SetpointResponse]:
    values: dict[int, Decimal] = {
        mode_id: temperature
        for mode_id, temperature in session.execute(
            select(ZoneSetpoint.setpoint_mode_id, ZoneSetpoint.temperature_c).where(
                ZoneSetpoint.zone_id == zone_id
            )
        )
    }
    return [
        SetpointResponse(
            mode_id=m.id, mode_code=m.code, mode_name=m.name, temperature_c=values.get(m.id),
            notice=setpoint_notice(session, m.id, values.get(m.id)),
        )
        for m in session.scalars(
            select(SetpointMode).order_by(SetpointMode.sort_order, SetpointMode.code)
        )
    ]


@router.get("/zones/{zone_id}/setpoints", response_model=list[SetpointResponse])
def setpoints(
    zone_id: int,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> list[SetpointResponse]:
    _visible_zone(session, principal, zone_id)
    return _setpoint_responses(session, zone_id)


@router.put("/zones/{zone_id}/setpoints", response_model=list[SetpointResponse])
def save_setpoints(
    zone_id: int,
    data: WriteSetpoints,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> list[SetpointResponse]:
    zone_obj = _visible_zone(session, principal, zone_id)
    _permission(principal, "setpoint.write", zone_id)
    values = {entry.mode_id: entry.temperature_c for entry in data.setpoints}
    try:
        update_setpoints(session, zone_obj, values, user_id=principal.user_id)
    except DomainError as exc:
        raise _domain_error("temperature_c", exc.notice) from exc
    return _setpoint_responses(session, zone_id)


def _schedule_responses(session: Session, zone_id: int) -> list[SchedulePointResponse]:
    rows = session.execute(
        select(SchedulePoint, SetpointMode)
        .join(SetpointMode, SetpointMode.id == SchedulePoint.setpoint_mode_id)
        .where(SchedulePoint.zone_id == zone_id)
        .order_by(SchedulePoint.weekday, SchedulePoint.minute_of_day)
    )
    return [
        SchedulePointResponse(
            id=p.id,
            weekday=p.weekday,
            minute_of_day=p.minute_of_day,
            mode_id=m.id,
            mode_name=m.name,
        )
        for p, m in rows
    ]


@router.get("/zones/{zone_id}/schedule", response_model=list[SchedulePointResponse])
def schedule(
    zone_id: int,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> list[SchedulePointResponse]:
    _visible_zone(session, principal, zone_id)
    return _schedule_responses(session, zone_id)


@router.post(
    "/zones/{zone_id}/schedule",
    response_model=SchedulePointResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_schedule_point_view(
    zone_id: int,
    data: CreateSchedulePoint,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> SchedulePointResponse:
    zone_obj = _visible_zone(session, principal, zone_id)
    _permission(principal, "schedule.manage", zone_id)
    try:
        point = create_schedule_point(
            session,
            zone_obj,
            weekday=data.weekday,
            minute=data.minute_of_day,
            mode_id=data.mode_id,
            user_id=principal.user_id,
            token_id=principal.token_id,
            source="api",
        )
    except ScheduleError as exc:
        raise _domain_error(exc.field, exc.notice) from exc
    mode = session.get(SetpointMode, point.setpoint_mode_id)
    assert mode is not None
    return SchedulePointResponse(
        id=point.id,
        weekday=point.weekday,
        minute_of_day=point.minute_of_day,
        mode_id=mode.id,
        mode_name=mode.name,
    )


@router.delete("/zones/{zone_id}/schedule/{point_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_schedule_point(
    zone_id: int,
    point_id: int,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> Response:
    zone_obj = _visible_zone(session, principal, zone_id)
    _permission(principal, "schedule.manage", zone_id)
    point = session.get(SchedulePoint, point_id)
    if point is None or point.zone_id != zone_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Zeitplanpunkt nicht gefunden")
    delete_schedule_point(
        session, zone_obj, point, user_id=principal.user_id, token_id=principal.token_id
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/zones/{zone_id}/parameters", response_model=ControlParametersResponse)
def parameter(
    zone_id: int,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> ControlParametersResponse:
    zone_obj = _visible_zone(session, principal, zone_id)
    return ControlParametersResponse(**control_parameters(session, zone_obj).__dict__)


@router.put("/zones/{zone_id}/parameters", response_model=ControlParametersResponse)
def save_parameter(
    zone_id: int,
    data: WriteControlParameters,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> ControlParametersResponse:
    zone_obj = _visible_zone(session, principal, zone_id)
    _permission(principal, "zone.manage", zone_id)
    try:
        save_control_parameters(
            session, zone_obj, data.model_dump(), user_id=principal.user_id,
            token_id=principal.token_id, source="api",
        )
    except ParameterOutOfRange as exc:
        # Not one specific field any more: valve-protection timing and PI (Beta)
        # bounds/eligibility can each reject this combined write.
        raise _domain_error("control_parameters", str(exc)) from exc
    return ControlParametersResponse(**control_parameters(session, zone_obj).__dict__)


@router.put("/zones/{zone_id}/parameters/{name}", response_model=ControlParametersResponse)
def save_single_parameter(
    zone_id: int,
    name: str,
    data: WriteParameter,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> ControlParametersResponse:
    """Sets **one** control parameter and leaves the rest as they are.

    Alongside the PUT for all parameters, not instead of it: whoever just wants to
    change the hysteresis would otherwise have to read all six first and send them
    back -- fixing every inherited value as a zone override in the process.
    """
    zone_obj = _visible_zone(session, principal, zone_id)
    _permission(principal, "zone.manage", zone_id)
    try:
        set_parameter(
            session,
            zone_obj,
            name,
            data.value,
            user_id=principal.user_id,
            token_id=principal.token_id,
            source="api",
        )
    except UnknownParameter as exc:
        # A name that doesn't exist is not invalid input but a route that doesn't
        # exist -- and the list of valid ones belongs in the response.
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"{exc} Möglich sind: {', '.join(p.name for p in PARAMETERS)}.",
        ) from exc
    except ParameterOutOfRange as exc:
        raise _domain_error(name, str(exc)) from exc
    return ControlParametersResponse(**control_parameters(session, zone_obj).__dict__)


@router.post(
    "/zones/{zone_id}/boost",
    response_model=BoostResponse,
    status_code=status.HTTP_201_CREATED,
)
def boost(
    zone_id: int,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> BoostResponse:
    """Pulls the next switch forward.

    The same permission as an override, because it is one -- just one whose value and
    end are determined by the schedule instead of the caller.
    """
    zone_obj = _visible_zone(session, principal, zone_id)
    _permission(principal, "override.create", zone_id)
    try:
        result = domain_boost(
            session,
            zone_obj,
            utcnow(),
            user_id=principal.user_id,
            token_id=principal.token_id,
            source="api",
        )
    except RemoteControlError as exc:
        # No schedule, no stored setpoint: the request is understood but cannot be
        # carried out in this state.
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return BoostResponse(
        zone_id=zone_obj.id,
        mode_code=result.mode_code,
        temperature_c=result.temperature,
        gilt_bis=result.bis,
    )


@router.get("/devices", response_model=list[DeviceResponse])
def devices(
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> list[DeviceResponse]:
    require(principal, "device.read")
    capabilities: dict[int, list[str]] = {}
    for device_id, code in session.execute(
        select(DeviceCapabilityLink.device_id, DeviceCapability.code)
        .join(DeviceCapability, DeviceCapability.id == DeviceCapabilityLink.capability_id)
        .order_by(DeviceCapability.code)
    ):
        capabilities.setdefault(device_id, []).append(code)
    zones: dict[int, set[str]] = {}
    for device_id, name in session.execute(
        select(ZoneDevice.device_id, Zone.name).join(Zone, Zone.id == ZoneDevice.zone_id)
    ):
        zones.setdefault(device_id, set()).add(name)
    for device_id, name in session.execute(
        select(ZoneTemperatureSource.device_id, Zone.name).join(
            Zone, Zone.id == ZoneTemperatureSource.zone_id
        )
    ):
        zones.setdefault(device_id, set()).add(name)

    rows = session.execute(
        select(Device, Integration, DeviceHealth)
        .join(Integration, Integration.id == Device.integration_id)
        .outerjoin(DeviceHealth, DeviceHealth.device_id == Device.id)
        .order_by(Device.display_name, Device.id)
    )
    return [
        DeviceResponse(
            id=device.id,
            external_id=device.external_id,
            display_name=device.display_name,
            integration=integration.code,
            model=device.model,
            is_group=device.is_group,
            capabilities=capabilities.get(device.id, []),
            last_payload_at=state.last_payload_at if state else None,
            battery_percent=state.battery_percent if state else None,
            link_quality=state.link_quality if state else None,
            availability=state.availability if state else None,
            zones=sorted(zones.get(device.id, set())),
        )
        for device, integration, state in rows
    ]


@router.get("/device-commands", response_model=list[DeviceCommandResponse])
def device_commands(
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
    zone: str | None = None,
    from_at: datetime | None = None,
    to_at: datetime | None = None,
    outcome: str | None = None,
    limit: int = DEFAULT_LIMIT,
) -> list[DeviceCommandResponse]:
    """The record of every command sent -- or withheld -- towards an actuator.

    Same permission as the web view (`audit.read`). Held plant-wide it shows the whole
    plant; held only for some zones, only the entries of those zones (rows without a
    zone -- e.g. of a deleted zone -- only plant-wide). Read-only -- a log that could be changed
    through an interface would not be one. `limit` is capped in the domain: the table
    has no retention and grows without bound for as long as the plant runs.
    """
    try:
        scope = require_scope(principal, "audit.read")
    except Forbidden as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
    try:
        entries = list_commands(
            session,
            zone_name=zone,
            from_at=from_at,
            to_at=to_at,
            outcome=outcome,
            limit=limit,
            zone_ids=scope.zone_ids,
        )
    except ValueError as exc:
        raise _domain_error("limit", str(exc)) from exc
    return [
        DeviceCommandResponse(
            id=entry.id,
            sent_at=local_time(entry.sent_at, None),
            source=entry.source,
            zone=entry.zone_name,
            device=entry.device_name,
            command=entry.command,
            payload=entry.payload,
            outcome=entry.outcome,
            error=entry.error,
            reason=pi_view.reason_for(principal, entry.reason),
            entry_kind=entry.entry_kind,
            simulated=entry.simulated,
        )
        for entry in entries
    ]


@router.get(
    "/zones/{zone_id}/emergency-state", response_model=EmergencyStateResponse
)
def zone_emergency_state(
    zone_id: int,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> EmergencyStateResponse:
    """Read-only Notbetrieb state of one zone (Auftrag 8b item 3).

    Same permission and zone isolation as every other per-zone read
    (`zone.read`, `_visible_zone` -- a zone outside the caller's grant is a
    404, the same as `/zones/{zone_id}/state` above). Shares its data with
    the control page via `services/emergency_state.zone_emergency_view`
    (Grundsatz 6) -- this endpoint only shapes that same view into the REST
    contract.
    """
    zone_obj = _visible_zone(session, principal, zone_id)
    settings_row = read_setting(session)
    view = zone_emergency_view(session, zone_obj, utcnow(), settings_row)
    return EmergencyStateResponse(
        zone_id=view.zone_id,
        zone_name=view.zone_name,
        stage=view.stage,
        stage_label=view.stage_label,
        episode_id=view.episode_id,
        failure_started_at=view.failure_started_at,
        active_source_device_id=view.active_source_device_id,
        active_source_device_name=view.active_source_device_name,
        source_measured_at=view.source_measured_at,
        sensor_timeout_seconds=view.sensor_timeout_seconds,
        recovery_started_at=view.recovery_started_at,
        recovery_sample_count=view.recovery_sample_count,
        recovery_samples=view.recovery_samples,
        emergency_setpoint_c=view.emergency_setpoint_c,
        outdoor_c=view.outdoor.temperature_c if view.outdoor is not None else None,
        outdoor_status=view.outdoor.status if view.outdoor is not None else None,
        banner_headline=view.banner.headline if view.banner is not None else None,
        banner_detail=view.banner.detail if view.banner is not None else None,
        actuators=[
            ActuatorEmergencyResponse(
                device_id=actuator.device_id,
                device_name=actuator.device_name,
                kind=actuator.kind,
                phase=actuator.phase,
                phase_deadline_at=actuator.phase_deadline_at,
                on_seconds=actuator.on_seconds,
                off_seconds=actuator.off_seconds,
                cycle_source=actuator.cycle_source,
                handover_attempted=actuator.handover_attempted,
                handover_result=actuator.handover_result,
                handover_status_text=actuator.handover_status_text,
                restore_attempted=actuator.restore_attempted,
                restore_result=actuator.restore_result,
                restore_status_text=actuator.restore_status_text,
            )
            for actuator in view.actuators
        ],
        comparisons=[
            SourceComparisonResponse(
                device_id=comparison.device_id,
                device_name=comparison.device_name,
                sample_count=comparison.sample_count,
                mean_deviation_k=comparison.mean_deviation_k,
                suggested_offset_text=comparison.suggested_offset_text,
            )
            for comparison in view.comparisons
        ],
    )


@router.get("/zones/{zone_id}/state", response_model=ZoneStateResponse)
def zone_state(
    zone_id: int,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> ZoneStateResponse:
    _visible_zone(session, principal, zone_id)
    row = session.execute(
        select(ZoneState, SensorStatus)
        .join(SensorStatus, SensorStatus.id == ZoneState.sensor_status_id)
        .where(ZoneState.zone_id == zone_id)
    ).one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Zonenzustand nicht gefunden")
    state, sensor_state = row
    return ZoneStateResponse(
        zone_id=state.zone_id,
        temperature_c=state.temperature_c,
        measured_at=state.measured_at,
        sensor_status=sensor_state.code,
        sensor_stuck=state.sensor_stuck,
        window_open=state.window_open,
        updated_at=state.updated_at,
    )


@router.get("/me", response_model=TokenResponse)
def ich(
    token: Annotated[ApiToken, Depends(_token)],
    principal: Annotated[Principal, Depends(_principal)],
) -> TokenResponse:
    try:
        require(principal, "token.self")
    except Forbidden as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
    return TokenResponse(
        id=token.id,
        name=token.name,
        prefix=token.prefix,
        user_id=token.user_id,
        expires_at=token.expires_at,
    )


@router.post(
    "/zones/{zone_id}/override",
    response_model=OverrideResponse,
    status_code=status.HTTP_201_CREATED,
)
def override_zone(
    zone_id: int,
    data: CreateOverride,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> object:
    zone_obj = _visible_zone(session, principal, zone_id)
    try:
        require(principal, "override.create", zone_id)
    except Forbidden as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc

    now = utcnow()
    end_at = now + timedelta(minutes=data.duration_minutes) if data.duration_minutes else None
    if data.until_next_switch:
        # The same function as in the interface. Until the final review of subproject
        # 3, the calculation was here a second time — both adapters could have drifted
        # apart after a fix to the timezone handling.
        end_at = end_of_next_switch(session, zone_obj)
    try:
        return create_override(
            session,
            zone_obj,
            data.temperature_c,
            end_at,
            user_id=principal.user_id,
            token_id=principal.token_id,
            source="api",
        )
    except DomainError as exc:  # pragma: no cover
        # Not reachable through this route: `CreateOverride` already enforces the
        # bounds and the single decimal place, so nothing the domain would object to
        # gets this far. It stays because the domain is the place that decides -- if
        # the schema and the domain ever disagree, this turns the disagreement into a
        # 422 instead of a 500.
        raise _domain_error(exc.field, exc.notice) from exc


@router.delete("/zones/{zone_id}/override", status_code=status.HTTP_204_NO_CONTENT)
def delete_override(
    zone_id: int,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> Response:
    zone_obj = _visible_zone(session, principal, zone_id)
    try:
        require(principal, "override.cancel", zone_id)
    except Forbidden as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
    change_log.cancel_override(
        session, change_log.Actor(principal.user_id, principal.token_id, "api"), zone_obj
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Vacation -------------------------------------------------------------------
#
# Plant-wide, unlike `override` above -- there is no `{zone_id}` in the path, and the
# permission is `vacation.manage`, its own and not zone-scoped. See the reasoning in
# `db/models/lookup.py` and `domain.schedule.create_vacation`'s docstring.


@router.get("/vacation", response_model=VacationResponse | None)
def get_vacation(
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> object:
    _permission(principal, "zone.read")
    return current_or_upcoming_vacation(session, utcnow())


@router.post(
    "/vacation", response_model=VacationResponse, status_code=status.HTTP_201_CREATED
)
def post_vacation(
    data: CreateVacation,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> object:
    _permission(principal, "vacation.manage")
    row = settings(session)
    try:
        return create_vacation(
            session,
            start_date=data.start_date,
            end_date=data.end_date,
            setback_temperature_c=data.setback_temperature_c,
            timezone_name=row.timezone,
            user_id=principal.user_id,
            token_id=principal.token_id,
            source="api",
        )
    except (ScheduleError, DomainError) as exc:
        raise _domain_error(exc.field, exc.notice) from exc


@router.delete("/vacation", status_code=status.HTTP_204_NO_CONTENT)
def delete_vacation(
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> Response:
    _permission(principal, "vacation.manage")
    cancel_vacation(session, user_id=principal.user_id, token_id=principal.token_id, source="api")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Control ------------------------------------------------------------------
#
# The same domain functions as the interface. The adapter only translates formats
# and errors; every limit and every permission check lives exactly once, in the domain.


def _control_response(session: Session) -> ControlResponse:
    row = settings(session)
    return ControlResponse(
        control_armed=row.control_armed,
        timezone=row.timezone,
        solar_forecast_enabled=row.solar_forecast_enabled,
        solar_forecast_latitude=row.solar_forecast_latitude,
        solar_forecast_longitude=row.solar_forecast_longitude,
        **{field: getattr(row, field) for field in LIMITS},
    )


@router.get("/health", response_model=HealthResponse)
def health(
    request: Request,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> object:
    # Its own plant-wide permission, so the monitoring agent needs no `zone.read`.
    _permission(principal, "health.read")
    state = request.app.state
    return health_report(
        session,
        bridge_reachable=getattr(state, "bridge_reachable", None),
        bridge_down_since=getattr(state, "bridge_down_since", None),
    )


# Serializes probe starts within this process (see `control_probe_start`).
_PROBE_START = threading.Lock()


@router.post("/control-probe", response_model=ControlProbeResponse)
def control_probe_start(
    data: ControlProbeRequest,
    request: Request,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> ControlProbeResponse:
    """Stellprobe aus der Ferne (Karte E5305D78): one output on for at most five
    minutes, then back to control. Its own plant-wide permission `control.probe`, held
    by the fleet agent's token; every rule is in `domain/control_probe.py`. A refusal
    is an answer (200, `accepted=false`), not an error: the caller passes it on."""
    _permission(principal, "control.probe")
    # Check, record and commit in one go: two callers at once would otherwise both see
    # "no probe running". The settings row lock covers several processes on MariaDB;
    # this lock covers the one process, and SQLite, which has no row lock.
    with _PROBE_START:
        result = control_probe.start_probe(
            session,
            output=data.output,
            person=data.person,
            grant_id=data.grant_id,
            now=utcnow(),
            # The bolt built at process start: "armed, restart missing" is still the dry run.
            sending_allowed=bool(getattr(request.app.state, "sending_allowed", False)),
            user_id=principal.user_id,
            token_id=principal.token_id,
        )
        session.commit()
    return ControlProbeResponse(
        accepted=result.accepted, rejection=result.rejection, ends_at=as_utc(result.ends_at)
    )


@router.get("/control-probe", response_model=ControlProbeStatusResponse)
def control_probe_state(
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> ControlProbeStatusResponse:
    _permission(principal, "control.probe")
    status_now = control_probe.probe_status(session, utcnow())
    return ControlProbeStatusResponse(
        outputs=status_now.outputs,
        active_output=status_now.active_output,
        active_until=as_utc(status_now.active_until),
        last_switch=status_now.last_switch,
    )


@router.get("/control", response_model=ControlResponse)
def control(
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> ControlResponse:
    # Whoever may see the plant may read this: nobody should have to guess "is this
    # thing actually switching right now?".
    _permission(principal, "zone.read")
    return _control_response(session)


@router.put("/control/armed", response_model=ControlResponse)
def control_set_armed(
    data: SetArmed,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> ControlResponse:
    """Flips the bolt that the database holds.

    Its own permission `control.arm`, not `setting.manage`: this changes the persisted
    first stage. The startup-built `MqttClient(switching_allowed=...)` gate stays
    untouched, so neither setpoints nor on/off commands are released until a restart.
    After a restart, setpoints reach self-regulating valves and on/off commands reach
    ordinary actuators.
    """
    _permission(principal, "control.arm")
    try:
        arm(
            session,
            data.armed,
            reason=data.reason,
            user_id=principal.user_id,
            token_id=principal.token_id,
            source="api",
        )
    except ControlError as exc:
        raise _domain_error(exc.field, exc.notice) from exc
    return _control_response(session)


@router.put("/control/defaults", response_model=ControlResponse)
def control_defaults(
    data: WriteControl,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> ControlResponse:
    _permission(principal, "setting.manage")
    values = {field: str(getattr(data, field)) for field in LIMITS}
    try:
        save_settings(
            session,
            values,
            data.timezone,
            user_id=principal.user_id,
            token_id=principal.token_id,
            source="api",
        )
    except ControlError as exc:
        raise _domain_error(exc.field, exc.notice) from exc
    return _control_response(session)


@router.put("/control/solar-location", response_model=ControlResponse)
def control_solar_location(
    data: WriteSolarLocation,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> ControlResponse:
    """Switch and location for the solar forecast.

    An empty coordinate is a valid answer and means "off" -- there is no sensible
    default location (principle 1), so a caller that has none says so by leaving the
    fields empty rather than by sending someone else's.
    """
    _permission(principal, "setting.manage")
    try:
        save_solar_location(
            session,
            enabled=data.enabled,
            latitude_text=data.latitude,
            longitude_text=data.longitude,
            user_id=principal.user_id,
            token_id=principal.token_id,
            source="api",
        )
    except ControlError as exc:
        raise _domain_error(exc.field, exc.notice) from exc
    return _control_response(session)


# --- Notbetrieb bei Sensorausfall (Auftrag 8a) ---------------------------------
#
# Zwei Endpunkte wie im Plan: das anlagenweite Profil samt Notsollwert, und die
# Überschreibung/Ausgleichswerte einer einzelnen Zone. Die Domäne
# (`domain.sensor_failure_policy`, `domain.plant_settings`, `domain.zone_settings`)
# validiert und schreibt; hier wird nur übersetzt, wie bei jedem anderen
# Endpunkt dieser Datei.


def _sensor_failure_defaults_response(session: Session) -> SensorFailureDefaultsResponse:
    defaults = read_defaults(session)
    profile = read_profile(session, default_profile_id(session))
    return SensorFailureDefaultsResponse(
        profile_id=profile.id,
        profile_name=profile.values.name,
        fixed_on_seconds=profile.values.fixed_on_seconds,
        fixed_off_seconds=profile.values.fixed_off_seconds,
        recovery_seconds=profile.values.recovery_seconds,
        recovery_samples=profile.values.recovery_samples,
        warm_restart_hysteresis_k=profile.values.warm_restart_hysteresis_k,
        curve_points=[
            CurvePointResponse(
                outdoor_c=p.outdoor_c, on_seconds=p.on_seconds, off_seconds=p.off_seconds
            )
            for p in profile.values.curve_points
        ],
        emergency_setpoint_c=defaults.emergency_setpoint_c,
    )


@router.get("/control/sensor-failure-defaults", response_model=SensorFailureDefaultsResponse)
def sensor_failure_defaults_view(
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> SensorFailureDefaultsResponse:
    _permission(principal, "zone.read")
    return _sensor_failure_defaults_response(session)


@router.put("/control/sensor-failure-defaults", response_model=SensorFailureDefaultsResponse)
def save_sensor_failure_defaults_view(
    data: WriteSensorFailureDefaults,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> SensorFailureDefaultsResponse:
    _permission(principal, "setting.manage")
    profile_id = default_profile_id(session)
    current = read_profile(session, profile_id)
    values = ProfileValues(
        name=data.profile_name or current.values.name,
        fixed_on_seconds=data.fixed_on_seconds,
        fixed_off_seconds=data.fixed_off_seconds,
        recovery_seconds=data.recovery_seconds,
        recovery_samples=data.recovery_samples,
        warm_restart_hysteresis_k=data.warm_restart_hysteresis_k,
        curve_points=tuple(
            CurvePoint(p.outdoor_c, p.on_seconds, p.off_seconds) for p in data.curve_points
        ),
    )
    try:
        save_sensor_failure_plant_defaults(
            session,
            values,
            profile_id=profile_id,
            emergency_setpoint_c=data.emergency_setpoint_c,
            user_id=principal.user_id,
            token_id=principal.token_id,
            source="api",
        )
    except PolicyError as exc:
        raise _domain_error(exc.field, exc.notice) from exc
    return _sensor_failure_defaults_response(session)


def _zone_sensor_failure_response(session: Session, zone: Zone) -> ZoneSensorFailureResponse:
    effective = sensor_failure_parameters(session, zone)
    return ZoneSensorFailureResponse(
        enabled=zone.sensor_failure_enabled,
        profile_id=zone.sensor_failure_profile_id,
        effective_profile_id=effective.profile.id,
        profile_source=effective.profile_source,
        emergency_setpoint_c=zone.sensor_failure_emergency_setpoint_c,
        effective_emergency_setpoint_c=effective.emergency_setpoint_c,
        setpoint_source=effective.setpoint_source,
        backup_offsets=[
            BackupOffsetResponse(
                zone_device_id=candidate.zone_device_id,
                device_name=candidate.device_name,
                temperature_backup_offset_k=candidate.offset_k,
            )
            for candidate in list_backup_offset_candidates(session, zone)
        ],
    )


@router.get("/zones/{zone_id}/sensor-failure", response_model=ZoneSensorFailureResponse)
def zone_sensor_failure_view(
    zone_id: int,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> ZoneSensorFailureResponse:
    zone_obj = _visible_zone(session, principal, zone_id)
    _permission(principal, "zone.read")
    return _zone_sensor_failure_response(session, zone_obj)


@router.put("/zones/{zone_id}/sensor-failure", response_model=ZoneSensorFailureResponse)
def save_zone_sensor_failure_view(
    zone_id: int,
    data: WriteZoneSensorFailure,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> ZoneSensorFailureResponse:
    zone_obj = _visible_zone(session, principal, zone_id)
    _permission(principal, "zone.manage", zone_id)
    if data.backup_offsets:
        _permission(principal, "device.manage", zone_id)
        valid_ids = {
            candidate.zone_device_id
            for candidate in list_backup_offset_candidates(session, zone_obj)
        }
        unknown = set(data.backup_offsets) - valid_ids
        if unknown:
            raise HTTPException(
                status.HTTP_404_NOT_FOUND,
                f"Zuordnung(en) {sorted(unknown)} gehören nicht zu dieser Zone "
                "oder sind kein Thermostat-Aktor.",
            )
    try:
        save_sensor_failure_parameters(
            session,
            zone_obj,
            enabled=data.enabled,
            profile_id=data.profile_id,
            emergency_setpoint_c=data.emergency_setpoint_c,
            user_id=principal.user_id,
            token_id=principal.token_id,
            source="api",
        )
        for assignment_id, value in (data.backup_offsets or {}).items():
            save_sensor_failure_backup_offset(
                session,
                assignment_id,
                value,
                user_id=principal.user_id,
                token_id=principal.token_id,
                source="api",
            )
    except PolicyError as exc:
        raise _domain_error(exc.field, exc.notice) from exc
    return _zone_sensor_failure_response(session, zone_obj)


@router.put("/zones/{zone_id}/schedule/{point_id}", response_model=SchedulePointResponse)
def reposition_schedule_point(
    zone_id: int,
    point_id: int,
    data: MoveSchedulePoint,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> SchedulePointResponse:
    """Moves a point to a different time -- the counterpart to dragging it in the week
    view. The point keeps its id so a caller can keep tracking it."""
    zone_obj = _visible_zone(session, principal, zone_id)
    _permission(principal, "schedule.manage", zone_id)
    point = session.get(SchedulePoint, point_id)
    if point is None or point.zone_id != zone_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Zeitplanpunkt nicht gefunden")
    try:
        move_schedule_point(
            session,
            zone_obj,
            point,
            weekday=data.weekday,
            minute=data.minute_of_day,
            user_id=principal.user_id,
            token_id=principal.token_id,
            source="api",
        )
    except ScheduleError as exc:
        raise _domain_error(exc.field, exc.notice) from exc
    mode = session.get(SetpointMode, point.setpoint_mode_id)
    assert mode is not None
    return SchedulePointResponse(
        id=point.id,
        weekday=point.weekday,
        minute_of_day=point.minute_of_day,
        mode_id=mode.id,
        mode_name=mode.name,
    )


def _pi_state_response(
    session: Session, zone: Zone, view: pi_intervention.PiStateView
) -> PiStateResponse:
    reset = pi_view.last_reset(session, zone.id)
    return PiStateResponse(
        zone_id=view.zone_id,
        enabled=view.enabled,
        integral=view.integral,
        pending=(
            PiPendingResponse(reason=view.pending.reason, integral=view.pending.integral)
            if view.pending is not None
            else None
        ),
        last_reset=(
            PiLastResetResponse(at=reset.at, reason=reset.reason) if reset is not None else None
        ),
    )


def _pi_intervention_error(exc: pi_intervention.PiInterventionError) -> HTTPException:
    if exc.code in ("pi_not_active", "busy"):
        return HTTPException(status.HTTP_409_CONFLICT, exc.message)
    return _domain_error(exc.field or "value", exc.message)


@router.get("/zones/{zone_id}/pi-state", response_model=PiStateResponse)
def read_zone_pi_state(
    zone_id: int,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> PiStateResponse:
    """I-Anteil des PI-Reglers (`zone.read`, nur Anlagensicht)."""
    zone = _visible_zone(session, principal, zone_id)
    try:
        view = pi_intervention.read_state(session, principal, zone)
    except Forbidden as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
    return _pi_state_response(session, zone, view)


@router.post("/zones/{zone_id}/pi-state/reset", response_model=PiStateResponse)
def reset_zone_pi_integral(
    zone_id: int,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> PiStateResponse:
    """„I zurücksetzen“ vormerken (`zone.manage`, nur Anlagensicht); wirkt im nächsten Zyklus."""
    zone = _visible_zone(session, principal, zone_id)
    try:
        view = pi_intervention.request_reset(session, principal, zone, source="api")
    except Forbidden as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
    except pi_intervention.PiInterventionError as exc:
        raise _pi_intervention_error(exc) from exc
    return _pi_state_response(session, zone, view)


@router.put("/zones/{zone_id}/pi-state/integral", response_model=PiStateResponse)
def set_zone_pi_integral(
    zone_id: int,
    data: WritePiIntegral,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> PiStateResponse:
    """„I setzen“ vormerken (0 bis 1; `zone.manage`, nur Anlagensicht); wirkt im nächsten Zyklus."""
    zone = _visible_zone(session, principal, zone_id)
    try:
        view = pi_intervention.request_set(session, principal, zone, data.value, source="api")
    except Forbidden as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
    except pi_intervention.PiInterventionError as exc:
        raise _pi_intervention_error(exc) from exc
    return _pi_state_response(session, zone, view)


# --- water meters (card 0E1BC613) ----------------------------------------------------
# Rights and rules are in `services/meter_management.py`.

_METER_STATUS = {
    "validation": status.HTTP_422_UNPROCESSABLE_CONTENT,
    "conflict": status.HTTP_409_CONFLICT,
    "busy": status.HTTP_409_CONFLICT,
    "unavailable": status.HTTP_503_SERVICE_UNAVAILABLE,
}


@contextmanager
def _meter_errors() -> Iterator[None]:
    try:
        yield
    except Forbidden as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
    except meter_management.MeterNotFound as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except meter_management.MeterError as exc:
        raise HTTPException(_METER_STATUS[exc.code], exc.message) from exc


def _inbox(request: Request) -> metering.MeterInbox:
    inbox: metering.MeterInbox = request.app.state.meter_inbox
    return inbox


@router.get("/meter-points", response_model=list[MeterPointResponse])
def meter_points(
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
    inbox: Annotated[metering.MeterInbox, Depends(_inbox)],
) -> list[object]:
    """Meter points with `meter.read` or `meter.manage`; values only with `meter.read`."""
    with _meter_errors():
        return list(meter_management.list_points(session, principal, inbox))


@router.get("/meter-points/{point_id}", response_model=MeterPointResponse)
def meter_point(
    point_id: int,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
    inbox: Annotated[metering.MeterInbox, Depends(_inbox)],
) -> object:
    with _meter_errors():
        return meter_management.get_point(session, principal, point_id, inbox)


@router.get("/meter-points/{point_id}/consumption", response_model=MeterConsumptionResponse)
def meter_consumption(
    point_id: int,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
    period: str = "day",
    date: str | None = None,
) -> object:
    """Consumption of the day, month or year around `date` (default: today). `meter.read`."""
    with _meter_errors():
        return meter_management.consumption(session, principal, point_id, period, date)


@router.post("/meter-points/{point_id}/acknowledge-flow", response_model=MeterPointResponse)
def meter_acknowledge_flow(
    point_id: int,
    body: AcknowledgeFlow,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
    inbox: Annotated[metering.MeterInbox, Depends(_inbox)],
) -> object:
    with _meter_errors():
        return meter_management.acknowledge_flow(
            session, principal, point_id, body.answer, inbox, source="api"
        )


@router.get("/meters/discovered", response_model=list[DiscoveredMeterResponse])
def discovered_meters(
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
    inbox: Annotated[metering.MeterInbox, Depends(_inbox)],
) -> list[object]:
    with _meter_errors():
        return list(meter_management.discovered(session, principal, inbox))


@router.post(
    "/meters/discovered/{discovered_id}/dismiss", status_code=status.HTTP_204_NO_CONTENT
)
def dismiss_discovered_meter(
    discovered_id: str,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
    inbox: Annotated[metering.MeterInbox, Depends(_inbox)],
) -> None:
    with _meter_errors():
        meter_management.dismiss(session, principal, discovered_id, inbox, source="api")


@router.post(
    "/meter-points", response_model=MeterPointResponse, status_code=status.HTTP_201_CREATED
)
def adopt_meter_view(
    body: AdoptMeter,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
    inbox: Annotated[metering.MeterInbox, Depends(_inbox)],
) -> object:
    with _meter_errors():
        return meter_management.adopt(
            session, principal, inbox, source="api", **body.model_dump()
        )


@router.put("/meter-points/{point_id}", response_model=MeterPointResponse)
def update_meter_point_view(
    point_id: int,
    body: UpdateMeterPoint,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
    inbox: Annotated[metering.MeterInbox, Depends(_inbox)],
) -> object:
    with _meter_errors():
        return meter_management.update_point(
            session, principal, point_id, name=body.name, zone_id=body.zone_id,
            inbox=inbox, source="api",
        )


@router.post("/meter-points/{point_id}/replace", response_model=MeterPointResponse)
def replace_meter_view(
    point_id: int,
    body: ReplaceMeter,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
    inbox: Annotated[metering.MeterInbox, Depends(_inbox)],
) -> object:
    with _meter_errors():
        return meter_management.replace(
            session, principal, inbox, point_id, source="api", **body.model_dump()
        )


@router.delete("/meter-points/{point_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_meter_point_view(
    point_id: int,
    keep_values: bool,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> None:
    """`keep_values` is required: keep the history, or delete it with the point."""
    with _meter_errors():
        meter_management.remove(
            session, principal, point_id, keep_values=keep_values, source="api"
        )


@router.get("/meter-settings", response_model=MeterSettingsBody)
def read_meter_settings_view(
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> object:
    with _meter_errors():
        return meter_management.read_settings(session, principal)


@router.put("/meter-settings", response_model=MeterSettingsBody)
def save_meter_settings_view(
    body: MeterSettingsBody,
    session: Annotated[Session, Depends(get_session, scope="function")],
    principal: Annotated[Principal, Depends(_principal)],
) -> object:
    with _meter_errors():
        values = meter_management.MeterSettings(**body.model_dump())
        return meter_management.save_settings(session, principal, values, source="api")
