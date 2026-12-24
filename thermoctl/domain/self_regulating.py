"""What thermoctl writes to a thermostatic valve that regulates itself.

Two ways to run a radiator thermostat, and the difference is who decides:

* **thermoctl decides** (the default). It computes on/off with hysteresis, minimum
  switching duration and window-open, and drives the valve. The thermostat is a dumb
  switch that happens to speak a thermostat's language.
* **The valve decides** (this module). thermoctl only says what to aim for. The valve
  runs its own loop against its own sensor, and where it accepts one, against the room
  temperature thermoctl measures elsewhere.

The second is what a radiator thermostat is built for, and it has one concrete
advantage: its own sensor sits on the radiator, where it reads several degrees too
warm. Fed the temperature of a sensor on the far wall, it regulates against the room
instead of against itself.

**Writing a setpoint here moves a valve.** It is not a display value. Everything that
leaves this module therefore travels as a switching message and through both dry-run
bolts -- the same as an on/off command, because the physical effect is the same.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from thermoctl.db.models.device import Device, DeviceProperty, DevicePropertyValue, ZoneDevice
from thermoctl.db.models.lookup import DeviceCapability, DeviceRole
from thermoctl.db.models.sensor_failure import ZoneSensorFailureState
from thermoctl.db.models.state import ZoneState
from thermoctl.db.models.zone import Zone
from thermoctl.domain.emergency_operation import STAGE_ERSATZQUELLE
from thermoctl.domain.schedule import frost_protection_temperature, resolved_setpoint
from thermoctl.domain.thermostat_mode import (
    MODE_READING_ONLY,
    MODE_SELF_REGULATING,
    writes_anything,
    writes_setpoint,
)

# The property a valve accepts its target on. Same name as in the capability
# detection -- a valve without it is not recognised as one in the first place.
SETPOINT_PROPERTY = "occupied_heating_setpoint"

# Notbetrieb-Übergabe (plan Auftrag 7b, item 2; confirmed against a Bosch
# BTH-RA in `lokal/plaene/0.11.0-geraetevertrag.md` (b)): the property that
# actually arms heating on a device whose `system_mode` is a fixed display
# value, and the one value this version ever writes to it.
HANDOVER_OPERATING_MODE_PROPERTY = "operating_mode"
HANDOVER_OPERATING_MODE_VALUE = "manual"

# Where a measured room temperature can be written, in the order we would rather use
# them. Zigbee2MQTT does not agree on one name across manufacturers: a WT-A03E takes
# `external_temperature_input`, others `external_temperature` or `remote_temperature`.
# Only what the device actually reports as writable is used -- this list decides the
# order, never whether a property exists.
TEMPERATURE_PROPERTIES = (
    "external_temperature_input",
    "external_temperature",
    "remote_temperature",
    "external_measured_room_sensor",
)


def temperature_property_name(writable_names: Iterable[str]) -> str | None:
    """The property a measured room temperature is written to, or `None`.

    The one place that decides it (`valve_commands`, `domain/data_flow.py` and the
    assignment map ask here): the first of `TEMPERATURE_PROPERTIES` the device reports
    as writable.
    """
    names = set(writable_names)
    return next((name for name in TEMPERATURE_PROPERTIES if name in names), None)


@dataclass(frozen=True)
class ValveCommand:
    """What one self-regulating valve should be told, and why.

    `reason` is not decoration: it goes into the log beside the message, and "why is
    this valve being told 7 degrees" is the question someone asks in front of a cold
    room in January.
    """

    device: Device
    # `None` bei `reading_only`: der Sollwert am Gerät wird nie angefasst, die
    # Nachricht trägt nur die Temperatur-Eigenschaft (`domain/thermostat_mode.py`).
    setpoint_c: Decimal | None
    temperature_c: Decimal | None
    temperature_property: str | None
    reason: str


def _writable_properties(session: Session, device: Device) -> dict[str, DeviceProperty]:
    return {
        row.name: row
        for row in session.scalars(
            select(DeviceProperty).where(
                DeviceProperty.device_id == device.id,
                DeviceProperty.is_writable.is_(True),
            )
        )
    }


def _in_range(property_model: DeviceProperty, value: Decimal) -> bool:
    """Whether the device would accept this number at all.

    Asked before sending, not after: Zigbee2MQTT discards a payload outside the
    declared range without an error, so an unchecked value looks like a message that
    went out and did nothing.
    """
    if property_model.min_value is not None and value < property_model.min_value:
        return False
    return not (property_model.max_value is not None and value > property_model.max_value)


def handover_capable(session: Session, device: Device) -> bool:
    """Whether `device` has a confirmed contract for the Notbetrieb-Übergabe
    (plan Auftrag 7b, item 2): both `occupied_heating_setpoint` and
    `operating_mode` writable, and -- where the device actually declares the
    values `operating_mode` accepts at all -- `manual` among them.

    Deliberately conservative: a device that does not declare `operating_mode`
    as writable at all gets no handover, only silence, visibly reasoned
    (`emergency_actuator_plan.REASON_NO_WRITE_KEIN_VERTRAG`) -- plan item 2's
    own "kein erfundener Property-Name". An empty `DevicePropertyValue` set is
    not itself a rejection: the same "no declared values means unrestricted"
    reading `domain/wall_controller_channels.py::configure_channel` already uses
    for a fixed value on another kind of channel.
    """
    writable = _writable_properties(session, device)
    setpoint = writable.get(SETPOINT_PROPERTY)
    operating_mode = writable.get(HANDOVER_OPERATING_MODE_PROPERTY)
    if setpoint is None or operating_mode is None:
        return False
    allowed = set(
        session.scalars(
            select(DevicePropertyValue.value).where(
                DevicePropertyValue.property_id == operating_mode.id
            )
        )
    )
    return not allowed or HANDOVER_OPERATING_MODE_VALUE in allowed


def valve_commands(session: Session, zone: Zone, now: datetime) -> list[ValveCommand]:
    """What every `self_regulating` and `reading_only` valve of this zone should be told.

    A `reading_only` valve (`domain/thermostat_mode.py`) gets a command with
    `setpoint_c=None`: only the measured room temperature, never a setpoint -- not
    even frost protection with an open window. Without a writable, in-range
    temperature property (or without a measurement) it gets no command at all.

    The setpoint is the one the zone is aiming for -- schedule, override and boost
    already resolved, so a boost reaches these valves like any other.

    **An open window lowers it to frost protection.** Without that, "open window stops
    the heating" would quietly stop applying to exactly these zones: thermoctl no
    longer switches them, so the only way it can still act is through the number it
    writes. The valve keeps regulating -- towards a temperature it will not reach.

    **While the zone regulates on its replacement source the valve gets no room
    temperature**, not even once the wall probe is back and being checked: writing one
    makes the valve's own reading an echo (`domain/temperature_source_health.py`), so
    thermoctl itself would take the replacement away and start emergency operation.
    """
    actuator = session.scalar(select(DeviceRole).where(DeviceRole.code == "actuator"))
    thermostat = session.scalar(
        select(DeviceCapability).where(DeviceCapability.code == "thermostat")
    )
    if actuator is None or thermostat is None:
        return []

    state = session.get(ZoneState, zone.id)
    window_open = bool(state is not None and state.window_open)
    if window_open:
        setpoint = frost_protection_temperature(session, zone)
        reason = "Fenster offen — Frostschutz"
    else:
        resolved = resolved_setpoint(session, zone, now)
        setpoint, reason = resolved.temperature_c, resolved.reason

    failure = session.get(ZoneSensorFailureState, zone.id)
    on_replacement = failure is not None and failure.stage == STAGE_ERSATZQUELLE
    measured = None if state is None or on_replacement else state.temperature_c

    commands: list[ValveCommand] = []
    for device, mode in session.execute(
        select(Device, ZoneDevice.thermostat_mode)
        .join(ZoneDevice, ZoneDevice.device_id == Device.id)
        .where(
            ZoneDevice.zone_id == zone.id,
            ZoneDevice.device_role_id == actuator.id,
            ZoneDevice.thermostat_mode.in_((MODE_SELF_REGULATING, MODE_READING_ONLY)),
        )
        .order_by(ZoneDevice.sort_order, ZoneDevice.id)
    ):
        writable = _writable_properties(session, device)
        sets_setpoint = writes_setpoint(mode)
        target = writable.get(SETPOINT_PROPERTY)
        if not writes_anything(mode, has_setpoint_property=target is not None):
            # Setpoint mode on a valve without a writable setpoint: nothing at all.
            continue
        if target is not None and sets_setpoint and not _in_range(target, setpoint):
            # Either not a valve we can aim, or a setpoint it would discard. Sending
            # it anyway would look like a command and change nothing.
            continue

        temperature_property = temperature_property_name(writable)
        temperature = measured
        if temperature_property is not None and temperature is not None:
            if not _in_range(writable[temperature_property], temperature):
                temperature_property, temperature = None, None
        else:
            temperature_property, temperature = None, None

        if not sets_setpoint:
            if temperature_property is None:
                continue
            commands.append(
                ValveCommand(
                    device=device,
                    setpoint_c=None,
                    temperature_c=temperature,
                    temperature_property=temperature_property,
                    reason="Nur Raumtemperatur (Sollwert bleibt am Gerät)",
                )
            )
            continue

        commands.append(
            ValveCommand(
                device=device,
                setpoint_c=setpoint,
                temperature_c=temperature,
                temperature_property=temperature_property,
                reason=reason,
            )
        )
    return commands
