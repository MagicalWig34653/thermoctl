# ruff: noqa: E501
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from thermoctl.db.models.device import (
    ControllerBinding,
    ControllerChannel,
    Device,
    DeviceCapabilityLink,
    DeviceProperty,
    DevicePropertyValue,
    ZoneDevice,
    ZoneTemperatureSource,
)
from thermoctl.db.models.lookup import DeviceCapability, DeviceRole, Integration, SensorStatus
from thermoctl.db.models.measurement import DeviceHealth, Measurement
from thermoctl.db.models.operations import Setting
from thermoctl.db.models.state import ZoneState
from thermoctl.db.models.zone import Zone
from thermoctl.domain.device_assignment import source_device_ids
from thermoctl.domain.device_classes import (
    DeviceDescription,
    descriptions_from_bridge_list,
)
from thermoctl.domain.fault import OK, sensor_state, stuck_reading
from thermoctl.domain.measurement_clock import not_in_future
from thermoctl.domain.outdoor import outdoor_reading
from thermoctl.domain.reading import (
    FIELD_TO_CAPABILITY,
    Reading,
    plausible_number,
    readings_from_payload,
)
from thermoctl.domain.room_temperature import RoomTemperature, SensorInput, room_temperature
from thermoctl.domain.setting_row import read_setting
from thermoctl.domain.wall_controller import execute_action
from thermoctl.domain.wall_controller_channels import apply_read_channels
from thermoctl.domain.window_alarm import window_alarm_state
from thermoctl.domain.window_temperature_drop import (
    recovery_comparison_expired,
    temperature_drop_history_cutoff,
    temperature_drop_k,
    temperature_dropped_since,
    temperature_recovered,
    window_open_suspected,
)
from thermoctl.domain.zone_settings import control_parameters
from thermoctl.integrations.mqtt.zigbee2mqtt import MessageKind, namespaced_device_id, trim

log = logging.getLogger(__name__)

# Text values longer than the column (e.g. the Base64 IR codes of an IR blaster) are
# not stored -- truncating would keep a wrong value that looks right. One warning per
# device/property and process, otherwise every message would repeat it.
_TEXT_MAX_LENGTH = int(DeviceProperty.last_value_text.type.length or 0)
_warned_overlong: set[tuple[str, str]] = set()


def _integration(session: Session) -> Integration:
    integration = session.scalar(select(Integration).where(Integration.code == "zigbee2mqtt"))
    if integration is None:  # pragma: no cover
        # Consistency check against the migration that creates this row. Reachable
        # only with a manually corrupted schema -- a test for this would have to
        # empty the lookup table, and would thereby test the migration, not us.
        raise RuntimeError("Anbindung zigbee2mqtt fehlt in der Nachschlagetabelle")
    return integration


def _device_display_name(name: str, device_prefix: str) -> str:
    if not device_prefix:
        return name
    suffix = " (extern)"
    limit = int(Device.display_name.type.length or 0)
    return f"{name[:limit - len(suffix)]}{suffix}"


def _device(session: Session, name: str, received_at: datetime, device_prefix: str) -> Device:
    integration = _integration(session)
    external_id = namespaced_device_id(device_prefix, name)
    is_external = bool(device_prefix)
    device = session.scalar(
        select(Device).where(
            Device.integration_id == integration.id,
            Device.external_id == external_id,
            Device.is_external_zigbee == is_external,
        )
    )
    if device is None:
        device = Device(
            integration_id=integration.id,
            external_id=external_id,
            is_external_zigbee=is_external,
            display_name=_device_display_name(name, device_prefix),
            is_enabled=True,
            first_seen_at=received_at,
        )
        session.add(device)
        session.flush()
    return device


def _identified_device(
    session: Session,
    name: str,
    address: str,
    present: set[str],
    received_at: datetime,
    device_prefix: str,
) -> Device:
    """The row of this hardware, carried over to the name it has now.

    `external_id` is the topic commands go to, so it must never point at other
    hardware: a row whose name now belongs to another known device is moved out of
    the way (`~<id>~<name>`), not merged and not commanded.
    """
    integration = _integration(session)
    external_id = namespaced_device_id(device_prefix, name)
    origin = (
        Device.integration_id == integration.id,
        Device.is_external_zigbee == bool(device_prefix),
    )
    holder = session.scalar(select(Device).where(*origin, Device.external_id == external_id))
    known = session.scalar(
        select(Device).where(*origin, Device.ieee_address == address).order_by(Device.id).limit(1)
    )
    # The hardware of the name's current row is not in the list any more (or unknown).
    holder_gone = holder is not None and (
        holder.ieee_address is None or holder.ieee_address not in present
    )
    if known is None:
        if holder is not None and holder_gone:
            # First sighting after the update, or replaced hardware under the same name.
            holder.ieee_address = address
            return holder
        if holder is not None:
            _move_aside(session, holder)
        device = _device(session, name, received_at, device_prefix)
        device.ieee_address = address
        return device
    if holder is not None and holder is not known:
        stub = holder.ieee_address is None and holder.model is None
        if stub and not _described(session, holder.id) and not _configured(
            session, holder.id
        ):
            # A state message under the new name arrived before the device list.
            _absorb(session, known, holder)
        elif holder_gone and _configured(session, holder.id) and not _configured(session, known.id):
            # Someone gave the hardware back the name of the configured entry.
            _absorb(session, holder, known)
            holder.ieee_address = address
            return holder
        else:
            _move_aside(session, holder)
    if known.external_id != external_id:
        log.info(
            "Zigbee-Gerät umbenannt", extra={"geraet": name, "vorher": known.display_name}
        )
        known.external_id = external_id
        session.flush()
    return known


def _move_aside(session: Session, device: Device) -> None:
    device.external_id = f"~{device.id}~{device.external_id}"[: Device.external_id.type.length]
    session.flush()


def _described(session: Session, device_id: int) -> bool:
    """Whether a device list has ever described this row (a state message never does)."""
    return any(
        session.scalar(select(model.device_id).where(model.device_id == device_id).limit(1))
        for model in (DeviceProperty, DeviceCapabilityLink)
    )


def _configured(session: Session, device_id: int) -> bool:
    """Whether someone has assigned this device to anything."""
    return any(
        session.scalar(select(column).where(column == device_id).limit(1))
        for column in (
            ZoneDevice.device_id,
            ZoneTemperatureSource.device_id,
            ControllerChannel.device_id,
            ControllerChannel.source_device_id,
            ControllerBinding.device_id,
        )
    )


def _absorb(session: Session, keep: Device, drop: Device) -> None:
    """Removes an unconfigured second row of the same hardware, keeping its history."""
    session.execute(
        update(Measurement).where(Measurement.device_id == drop.id).values(device_id=keep.id)
    )
    _delete_description(session, drop.id)
    session.execute(delete(DeviceHealth).where(DeviceHealth.device_id == drop.id))
    session.delete(drop)
    session.flush()


def _delete_description(session: Session, device_id: int) -> None:
    session.execute(delete(DeviceCapabilityLink).where(DeviceCapabilityLink.device_id == device_id))
    old_ids = select(DeviceProperty.id).where(DeviceProperty.device_id == device_id)
    session.execute(delete(DevicePropertyValue).where(DevicePropertyValue.property_id.in_(old_ids)))
    session.execute(delete(DeviceProperty).where(DeviceProperty.device_id == device_id))


def _process_device_list(
    session: Session,
    payload: bytes,
    received_at: datetime,
    device_names: tuple[str, ...] | None,
    device_prefix: str,
) -> None:
    try:
        descriptions = descriptions_from_bridge_list(payload)
    except ValueError:
        log.warning("Zigbee2MQTT-Geraeteliste ist ungültig")
        return

    capabilities = {
        capability.code: capability for capability in session.scalars(select(DeviceCapability))
    }
    unknown_ones: set[str] = set()
    # From the whole list, not only the selected names: a renamed device is still there.
    present = {description.address for description in descriptions if description.address}
    for description in descriptions:
        if device_names is None or description.name in device_names:
            _save_description(
                session, description, present, received_at, capabilities, unknown_ones,
                device_prefix,
            )
    for code in sorted(unknown_ones):
        log.warning(
            "Geraetefaehigkeit fehlt in der Nachschlagetabelle",
            extra={"faehigkeitscode": code},
        )


def _save_description(
    session: Session,
    description: DeviceDescription,
    present: set[str],
    received_at: datetime,
    capabilities: dict[str, DeviceCapability],
    unknown_ones: set[str],
    device_prefix: str,
) -> None:
    if description.address is None:  # a group has no hardware address
        device = _device(session, description.name, received_at, device_prefix)
    else:
        device = _identified_device(
            session, description.name, description.address, present, received_at, device_prefix,
        )
    device.display_name = _device_display_name(description.name, device_prefix)
    device.model = description.model
    device.is_group = description.ist_group
    if device.first_seen_at is None:
        # Backfill for devices that were not created via ingest — since subproject 3
        # the interface can also create them, and there is no sighting there yet.
        # During ingest itself the value is already set (_geraet).
        device.first_seen_at = received_at

    _delete_description(session, device.id)
    for code in description.capabilities:
        capability = capabilities.get(code)
        if capability is None:
            unknown_ones.add(code)
            continue
        session.add(DeviceCapabilityLink(device_id=device.id, capability_id=capability.id))
    for property_description in description.properties:
        property_model = DeviceProperty(
            device_id=device.id,
            name=property_description.name,
            value_type=property_description.value_type,
            unit=property_description.unit,
            min_value=property_description.min_value,
            max_value=property_description.max_value,
            is_readable=property_description.is_readable,
            is_writable=property_description.is_writable,
        )
        session.add(property_model)
        session.flush()
        for sort_order, value in enumerate(property_description.values):
            session.add(DevicePropertyValue(property_id=property_model.id, value=value, sort_order=sort_order))


def reporting_device_id(session: Session, name: str, device_prefix: str = "") -> int | None:
    """Das Gerät hinter einer Zustandsmeldung, ohne es anzulegen (`_device` legt an)."""
    return session.scalar(
        select(Device.id)
        .join(Integration, Integration.id == Device.integration_id)
        .where(
            Integration.code == "zigbee2mqtt",
            Device.external_id == namespaced_device_id(device_prefix, name),
            Device.is_external_zigbee.is_(bool(device_prefix)),
        )
    )


def _process_state(
    session: Session, name: str, payload: bytes, received_at: datetime, device_prefix: str,
    *, retained: bool,
) -> None:
    readings = readings_from_payload(payload, received_at)
    if not readings:
        return
    device = _device(session, name, received_at, device_prefix)
    try:
        raw_values = json.loads(payload, parse_float=Decimal, parse_int=Decimal)
    except (json.JSONDecodeError, UnicodeDecodeError):  # pragma: no cover
        # Unreachable through this function: `readings_from_payload` above parsed the
        # very same bytes and returned nothing on a failure, so we are already gone.
        # Kept as the second parse's own guard -- it does not get to assume that the
        # first one ran.
        raw_values = {}
    if not isinstance(raw_values, dict):  # pragma: no cover - same reason
        raw_values = {}
    # Read before inserting: afterwards our own new reading would be the most recent
    # one, and the comparison below would compare the message with itself.
    last_pressed = _last_pressed(session, device.id, received_at)
    measured_at = readings[0].measured_at
    changed_values: dict[str, object] = {}
    for property_model in session.scalars(
        select(DeviceProperty).where(DeviceProperty.device_id == device.id)
    ):
        if property_model.name not in raw_values:
            continue
        raw = raw_values[property_model.name]
        if isinstance(raw, Decimal) and not plausible_number(
            FIELD_TO_CAPABILITY.get(property_model.name), raw
        ):
            continue
        if property_model.last_value_at is None or measured_at > property_model.last_value_at:
            changed_values[property_model.name] = raw
        if isinstance(raw, Decimal):
            property_model.last_value_number, property_model.last_value_text = raw, None
        elif isinstance(raw, bool):
            property_model.last_value_number, property_model.last_value_text = None, str(raw).lower()
        elif isinstance(raw, str):
            if len(raw) > _TEXT_MAX_LENGTH:
                if (name, property_model.name) not in _warned_overlong:
                    _warned_overlong.add((name, property_model.name))
                    log.warning(
                        "Textwert zu lang für die Spalte, wird nicht gespeichert",
                        extra={
                            "geraet": name,
                            "eigenschaft": property_model.name,
                            "laenge": len(raw),
                            "maximale_laenge": _TEXT_MAX_LENGTH,
                            "anfang": raw[:20],
                        },
                    )
                raw = None
            property_model.last_value_number, property_model.last_value_text = None, raw
        property_model.last_value_at = measured_at
    capabilities = {
        capability.code: capability for capability in session.scalars(select(DeviceCapability))
    }
    unknown_ones: set[str] = set()
    for reading in readings:
        capability = capabilities.get(reading.capability)
        if capability is None:
            unknown_ones.add(reading.capability)
            continue
        session.add(
            Measurement(
                device_id=device.id,
                capability_id=capability.id,
                value_numeric=reading.number,
                value_text=reading.text,
                measured_at=reading.measured_at,
                received_at=received_at,
            )
        )
    for code in sorted(unknown_ones):
        log.warning(
            "Messwertfähigkeit fehlt in der Nachschlagetabelle",
            extra={"faehigkeitscode": code},
        )

    healthy = session.get(DeviceHealth, device.id)
    if healthy is None:
        healthy = DeviceHealth(
            device_id=device.id,
            last_payload_at=received_at,
            payload_count=0,
        )
        session.add(healthy)
    healthy.last_payload_at = received_at
    healthy.payload_count += 1
    healthy.link_quality = _integer(readings, "link_quality", healthy.link_quality)
    healthy.battery_percent = _decimal_number(readings, "battery", healthy.battery_percent)
    device.last_seen_at = received_at
    if retained:
        # Stored by the broker and repeated on every connection: the values are the device's
        # last known state, but nobody pressed or turned anything just now.
        return
    _execute_button_press(session, device, readings, last_pressed, received_at)
    apply_read_channels(session, device, changed_values, received_at)


def _last_pressed(session: Session, device_id: int, now: datetime) -> datetime | None:
    """When this device last reported a button press -- before this message.

    The guard against duplicate execution: Zigbee2MQTT normally sends state messages
    without the retain flag, but a retained message gets redelivered on **every**
    reconnect. Without this comparison, a flaky network connection would trigger the
    same button press again every time -- and a boost nobody pressed only gets noticed
    once the room is too warm.
    """
    capability_id = session.scalar(
        select(DeviceCapability.id).where(DeviceCapability.code == "action")
    )
    if capability_id is None:
        return None
    return session.scalar(
        select(Measurement.measured_at)
        .where(
            Measurement.device_id == device_id,
            Measurement.capability_id == capability_id,
            not_in_future(now),
        )
        .order_by(Measurement.measured_at.desc(), Measurement.id.desc())
        .limit(1)
    )


def _execute_button_press(
    session: Session,
    device: Device,
    readings: list[Reading],
    last_seen: datetime | None,
    received_at: datetime,
) -> None:
    """Executes what a button press on a controller has bound to it."""
    press = next((b for b in readings if b.capability == "action" and b.text), None)
    if press is None:
        return
    if last_seen is not None and press.measured_at <= last_seen:
        log.debug(
            "Tastendruck bereits verarbeitet, wird übergangen",
            extra={"geraet": device.display_name, "aktion": press.text},
        )
        return
    assert press.text is not None
    execute_action(session, device, press.text, received_at)


def _decimal_number(
    readings: list[Reading], code: str, so_far: Decimal | None
) -> Decimal | None:
    return next(
        (b.number for b in readings if b.capability == code and b.number is not None),
        so_far,
    )


def _integer(readings: list[Reading], code: str, so_far: int | None) -> int | None:
    value = _decimal_number(readings, code, None)
    return int(value) if value is not None else so_far


def _process_availability(
    session: Session, name: str, payload: bytes, received_at: datetime, device_prefix: str
) -> None:
    try:
        data = json.loads(payload)
    # Parentheses, even though Python 3.14 no longer requires them here (PEP 758):
    # without them the line looks exactly like the Python 2 form, which meant
    # something different -- there, the second name bound the exception instead of
    # catching a second class. Whoever misreads this once looks for the bug in the
    # wrong place.
    except (json.JSONDecodeError, UnicodeDecodeError):
        log.warning("Zigbee2MQTT-Erreichbarkeit ist kein gültiges JSON")
        return
    if not isinstance(data, dict) or not isinstance(data.get("state"), str):
        log.warning("Zigbee2MQTT-Erreichbarkeit enthält keinen Zustand")
        return
    device = _device(session, name, received_at, device_prefix)
    healthy = session.get(DeviceHealth, device.id)
    if healthy is None:
        healthy = DeviceHealth(
            device_id=device.id,
            last_payload_at=received_at,
            payload_count=0,
        )
        session.add(healthy)
    healthy.availability = data["state"]


def process_message(
    session: Session,
    topic: str,
    payload: bytes,
    *,
    base: str,
    received_at: datetime,
    device_names: tuple[str, ...] | None = None,
    device_prefix: str = "",
    retained: bool = False,
) -> None:
    """Writes a received Zigbee2MQTT message into the database."""
    trimmed = trim(topic, base)
    if device_names is not None and trimmed.device_name is not None:
        if trimmed.device_name not in device_names:
            return

    if trimmed.kind == MessageKind.DEVICE_LIST:
        _process_device_list(session, payload, received_at, device_names, device_prefix)
    elif trimmed.kind == MessageKind.DEVICE_STATE:
        assert trimmed.device_name is not None
        _process_state(
            session, trimmed.device_name, payload, received_at, device_prefix, retained=retained
        )
    elif trimmed.kind == MessageKind.AVAILABILITY:
        assert trimmed.device_name is not None
        _process_availability(session, trimmed.device_name, payload, received_at, device_prefix)
    else:
        log.info(
            "Zigbee2MQTT-Nachricht wird nicht verarbeitet",
            extra={"nachrichtenart": trimmed.kind.value, "topic": topic},
        )


def _latest_temperature(
    session: Session, device_id: int, temperature: DeviceCapability | None, now: datetime
) -> Measurement | None:
    if temperature is None:
        return None
    return session.scalar(
        select(Measurement)
        .where(
            Measurement.device_id == device_id,
            Measurement.capability_id == temperature.id,
            not_in_future(now),
        )
        .order_by(Measurement.measured_at.desc(), Measurement.id.desc())
        .limit(1)
    )


@dataclass(frozen=True)
class _ZoneRoom:
    """The room verdict plus the raw latest measurement of each sensor."""

    room: RoomTemperature
    measurements: dict[int, Measurement | None]


def _zone_room(
    session: Session,
    sensor_ids: list[int],
    temperature: DeviceCapability | None,
    now: datetime,
    timeout_s: int,
) -> _ZoneRoom:
    measurements = {
        device_id: _latest_temperature(session, device_id, temperature, now) for device_id in sensor_ids
    }
    inputs = [
        SensorInput(
            device_id,
            m.value_numeric if m is not None else None,
            m.measured_at if m is not None else None,
        )
        for device_id, m in measurements.items()
    ]
    return _ZoneRoom(room_temperature(inputs, now, timeout_s), measurements)


def zone_room_temperature(
    session: Session, zone: Zone, now: datetime, timeout_s: int
) -> RoomTemperature:
    """The room temperature verdict of one zone, read fresh from the measurements.

    For callers outside this module that need the sensor count for a reason text
    (Grundsatz 5), e.g. the shadow run.
    """
    temperature = session.scalar(
        select(DeviceCapability).where(DeviceCapability.code == "temperature")
    )
    return _zone_room(
        session, source_device_ids(session, zone), temperature, now, timeout_s
    ).room


def _stuck(
    session: Session,
    device_id: int,
    temperature: DeviceCapability,
    now: datetime,
    duration_hours: int,
) -> bool:
    """Whether one input sensor's reading counts as `festhängend`.

    Only ever called for a sensor that `room_temperature()` already judged
    usable (see `advance_zone_state` below) -- a missing or stale source has its
    own, established indicator and is not a case for this one (task instructions,
    section 4). The zone's `sensor_stuck` is "any sensor is stuck"; a stuck sensor
    keeps counting in the mean (reported, but regulation continues).
    """
    cutoff = now - timedelta(hours=duration_hours)
    history_covers_duration = (
        session.scalar(
            select(Measurement.id)
            .where(
                Measurement.device_id == device_id,
                Measurement.capability_id == temperature.id,
                Measurement.measured_at <= cutoff,
            )
            .limit(1)
        )
        is not None
    )
    values = [
        value
        for value in session.scalars(
            select(Measurement.value_numeric)
            .where(
                Measurement.device_id == device_id,
                Measurement.capability_id == temperature.id,
                Measurement.measured_at >= cutoff,
                Measurement.measured_at <= now,
                Measurement.value_numeric.is_not(None),
            )
        )
        if value is not None
    ]
    return stuck_reading(values, history_covers_duration=history_covers_duration)


def advance_zone_state(session: Session, now: datetime) -> None:
    """Derives the current state of all zones from their temperature source."""
    temperature = session.scalar(
        select(DeviceCapability).where(DeviceCapability.code == "temperature")
    )
    contact = session.scalar(select(DeviceCapability).where(DeviceCapability.code == "contact"))
    window_role = session.scalar(
        select(DeviceRole).where(DeviceRole.code == "window_contact")
    )
    status_ids = {status.code: status.id for status in session.scalars(select(SensorStatus))}
    setting_row = read_setting(session)
    assert setting_row is not None, "setting-Zeile fehlt — Einrichtung unvollständig"
    # Computed once per cycle, not once per zone: there is exactly one outside for
    # the whole plant, and `window_alarm_state` below needs the same reading for
    # every zone evaluated this cycle.
    outdoor = outdoor_reading(session, setting_row, now)
    for zone in session.scalars(select(Zone)):
        sensor_ids = source_device_ids(session, zone)
        timeout_s = control_parameters(session, zone).sensor_timeout_seconds
        zone_room = _zone_room(session, sensor_ids, temperature, now, timeout_s)
        room = zone_room.room
        code = room.status
        if len(sensor_ids) > 1:
            log.debug(
                "Raumtemperatur aus mehreren Fühlern",
                extra={"zone_id": zone.id, "begruendung": room.reason},
            )
        status_id = status_ids.get(code)
        if status_id is None:  # pragma: no cover
            # As above: consistency check against the migration, not against input.
            raise RuntimeError(f"Sensorstatus {code} fehlt in der Nachschlagetabelle")
        state = session.get(ZoneState, zone.id)
        if state is None:
            state = ZoneState(
                zone_id=zone.id,
                sensor_status_id=status_id,
                updated_at=now,
            )
            session.add(state)
        if room.status == OK:
            state.temperature_c = room.mean
            state.measured_at = room.measured_at
        else:
            # No usable sensor: keep the newest reading any sensor has, flagged by
            # the status (`veraltet`/`keine_quelle`) -- with exactly one sensor this
            # is what the zone always showed. Never a mean of stale values.
            known = [m for m in zone_room.measurements.values() if m is not None]
            last_known = max(known, key=lambda m: m.measured_at) if known else None
            state.temperature_c = last_known.value_numeric if last_known is not None else None
            state.measured_at = last_known.measured_at if last_known is not None else None
        state.sensor_status_id = status_id
        usable_ids = [v.device_id for v in room.sensors if v.status == OK]
        state.sensor_stuck = temperature is not None and any(
            _stuck(session, device_id, temperature, now, setting_row.stuck_reading_hours)
            for device_id in usable_ids
        )
        window = _window_open(
            session,
            zone,
            contact,
            window_role,
            temperature,
            sensor_ids,
            now,
            timeout_s,
            state,
            setting_row,
            room_temperature_usable=code == OK,
        )
        # Only set a *new* clock when there isn't one already -- checking
        # `state.window_open_since is None` rather than "was the previous
        # cycle's `window_open` exactly `True`" survives an unknown (`None`)
        # cycle in between without resetting: a contact that goes stale mid-
        # alarm and then reports open again, still, must resume counting from
        # the original opening, not restart at the moment it happened to
        # recover. Only a *confirmed* closed window (`False`) clears the clock
        # -- `None` (the contact went stale or missing mid-cycle) must leave it
        # untouched, or `window_alarm_state` below would read "no window open"
        # and silently report an all-clear for an alarm that, for all this
        # cycle can tell, may still hold. See the cross-review finding this
        # fixed: a contact failing mid-alarm used to flip the alarm straight
        # to `False`.
        if state.window_virtual_since is not None and window.virtual_since is None:
            # A virtual episode must not lend its alarm clock to a new real contact.
            state.window_open_since = None
        if window.effective is True and state.window_open_since is None:
            state.window_open_since = now
        elif window.effective is False:
            state.window_open_since = None
        state.window_open = window.effective
        state.window_open_by_temperature = window.virtual_since is not None
        state.window_virtual_since = window.virtual_since
        state.window_temp_drop_silence_until = window.silence_until
        state.window_temp_drop_recovered_at = window.recovered_at
        if state.window_alarm is not None:
            state.window_alarm_previous_known = state.window_alarm
        state.window_alarm = window_alarm_state(
            window_open=window.effective,
            window_open_since=state.window_open_since,
            now=now,
            open_after_minutes=setting_row.window_alarm_open_minutes,
            outdoor_status=outdoor.status,
            outdoor_temperature_c=outdoor.temperature_c,
            threshold_c=setting_row.window_alarm_outdoor_threshold_c,
        )
        state.updated_at = now


@dataclass(frozen=True)
class _WindowJudgement:
    effective: bool | None
    virtual_since: datetime | None = None
    silence_until: datetime | None = None
    recovered_at: datetime | None = None


def _window_open(
    session: Session,
    zone: Zone,
    contact: DeviceCapability | None,
    window_role: DeviceRole | None,
    temperature: DeviceCapability | None,
    sensor_ids: list[int],
    now: datetime,
    timeout_s: int,
    state: ZoneState,
    setting_row: Setting,
    *,
    room_temperature_usable: bool,
) -> _WindowJudgement:
    """A real contact governs exclusively, even if its reading is unknown."""
    if contact is not None and window_role is not None:
        device_ids = list(
            session.scalars(
                select(ZoneDevice.device_id).where(
                    ZoneDevice.zone_id == zone.id,
                    ZoneDevice.device_role_id == window_role.id,
                )
            )
        )
        if device_ids:
            _log_virtual_window_closed(zone, state, "Fensterkontakt zugeordnet")
            return _WindowJudgement(_contact_window_open(session, device_ids, contact, now, timeout_s))

    if not zone.window_temp_drop_detection_enabled:
        _log_virtual_window_closed(zone, state, "Temperaturerkennung ausgeschaltet")
        return _WindowJudgement(None)

    return _window_open_from_temperature(
        session, zone, temperature, sensor_ids, now, state, setting_row,
        room_temperature_usable=room_temperature_usable,
    )


def _contact_window_open(
    session: Session,
    device_ids: list[int],
    contact: DeviceCapability,
    now: datetime,
    timeout_s: int,
) -> bool | None:
    unknown = False
    for device_id in device_ids:
        measurement = session.scalar(
            select(Measurement)
            .where(
                Measurement.device_id == device_id,
                Measurement.capability_id == contact.id,
                not_in_future(now),
            )
            .order_by(Measurement.measured_at.desc(), Measurement.id.desc())
            .limit(1)
        )
        if (
            measurement is None
            or sensor_state(measurement.measured_at, now, timeout_s) != OK
            or measurement.value_text not in {"true", "false"}
        ):
            unknown = True
            continue
        # Zigbee2MQTT reports `contact=true` for closed and `false` for open. The
        # inversion deliberately stays here, so it isn't done again in every
        # consumer, possibly inconsistently.
        if measurement.value_text == "false":
            return True
    return None if unknown else False


def _log_virtual_window_closed(zone: Zone, state: ZoneState, reason: str) -> None:
    if state.window_virtual_since is not None:
        log.info(
            "Virtueller Fensterkontakt geschlossen",
            extra={"zone_id": zone.id, "grund": reason},
        )


def _window_temperature_samples(
    session: Session, device_id: int, capability_id: int, cutoff: datetime, now: datetime
) -> list[tuple[datetime, Decimal]]:
    return [
        (measured_at, value)
        for measured_at, value in session.execute(
            select(Measurement.measured_at, Measurement.value_numeric)
            .where(
                Measurement.device_id == device_id,
                Measurement.capability_id == capability_id,
                Measurement.measured_at >= cutoff,
                Measurement.measured_at <= now,
                Measurement.value_numeric.is_not(None),
            )
            .order_by(Measurement.measured_at, Measurement.id)
        )
        if value is not None
    ]


def _window_open_from_temperature(
    session: Session,
    zone: Zone,
    temperature: DeviceCapability | None,
    sensor_ids: list[int],
    now: datetime,
    state: ZoneState,
    setting: Setting,
    *,
    room_temperature_usable: bool,
) -> _WindowJudgement:
    """Track recovery, new falls since recovery and the independent timeouts."""
    window_minutes = setting.window_temp_drop_window_minutes
    recovered_at = state.window_temp_drop_recovered_at
    if recovered_at is not None and recovery_comparison_expired(recovered_at, now, window_minutes):
        recovered_at = None

    if temperature is None or not sensor_ids:
        _log_virtual_window_closed(zone, state, "Keine Temperaturquelle")
        return _WindowJudgement(False, recovered_at=recovered_at)

    opened_at = state.window_virtual_since
    max_duration = timedelta(minutes=setting.window_temp_drop_max_suspected_minutes)
    if opened_at is not None and now - opened_at >= max_duration:
        _log_virtual_window_closed(zone, state, "Höchstdauer erreicht")
        deadline = now + timedelta(minutes=setting.window_temp_drop_silence_minutes)
        return _WindowJudgement(False, silence_until=deadline)

    silence_until = state.window_temp_drop_silence_until
    if silence_until is not None and now < silence_until:
        return _WindowJudgement(False, silence_until=silence_until)

    threshold = setting.window_temp_drop_threshold_k
    cutoff = temperature_drop_history_cutoff(opened_at if opened_at is not None else now, window_minutes)
    # Judge each sensor separately: a dropping or returning member of the
    # room's sensor mean can never mimic a drop or rebound.
    for device_id in sensor_ids:
        samples = _window_temperature_samples(session, device_id, temperature.id, cutoff, now)
        if opened_at is not None:
            if temperature_recovered(
                samples, opened_at=opened_at, now=now, window_minutes=window_minutes,
                drop_threshold_k=threshold,
            ):
                _log_virtual_window_closed(zone, state, "Temperatur erholt")
                return _WindowJudgement(False, recovered_at=now)
        elif window_open_suspected(
            samples, now=now, window_minutes=window_minutes, drop_threshold_k=threshold
        ):
            if recovered_at is not None and not temperature_dropped_since(
                samples, closed_at=recovered_at, now=now, drop_threshold_k=threshold,
            ):
                continue
            log.info(
                "Virtueller Fensterkontakt durch Temperatursturz geöffnet",
                extra={
                    "zone_id": zone.id,
                    "device_id": device_id,
                    "sturz_k": str(temperature_drop_k(samples, now=now, window_minutes=window_minutes)),
                    "schwelle_k": str(threshold),
                    "zeitfenster_minuten": window_minutes,
                },
            )
            return _WindowJudgement(False, virtual_since=now)

    heating_delay = timedelta(minutes=setting.window_temp_drop_heating_off_minutes)
    effective = (
        room_temperature_usable
        and opened_at is not None
        and heating_delay <= now - opened_at < max_duration
    )
    if effective and state.window_open is not True:
        log.info(
            "Virtueller Fensterkontakt wird für die Regelung wirksam",
            extra={"zone_id": zone.id, "abschaltverzoegerung_minuten": setting.window_temp_drop_heating_off_minutes},
        )
    return _WindowJudgement(effective, virtual_since=opened_at, recovered_at=recovered_at)
