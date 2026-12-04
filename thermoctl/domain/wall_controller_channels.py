# ruff: noqa: E501
"""Configurable values exchanged between thermoctl and controllers."""
import logging
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from thermoctl import audit
from thermoctl.db.models.device import (
    ControllerChannel,
    Device,
    DeviceProperty,
    DevicePropertyValue,
    ZoneDevice,
)
from thermoctl.db.models.lookup import ChannelKind, DeviceRole
from thermoctl.db.models.zone import Zone
from thermoctl.domain.modes import DomainError
from thermoctl.domain.remote_control import set_setpoint
from thermoctl.domain.zones import UnknownOperatingMode, set_operating_mode

WRITE_KINDS = {"sensor_temperature", "zone_temperature", "zone_setpoint", "fixed"}
READ_KINDS = {"zone_setpoint", "operating_mode"}
log = logging.getLogger(__name__)

# Fremdwert-Anzeige eines Fühlers mit E-Ink-Display (SONOFF SNZB-02UL, Karte 4214B981):
# Zigbee2MQTT nimmt dort `remote_temperature`, `remote_humidity` und `remote_pressure` an,
# angezeigt werden sie aber erst mit `remote_sensors_state: enable` (das Feld teilt sich die
# Anzeige mit dem Datum). Wer einen dieser Werte schreibt, will ihn sehen -- also geht der
# Schalter mit, solange der Betreiber ihn nicht selbst über einen eigenen Kanal belegt hat.
REMOTE_DISPLAY_PROPERTIES = frozenset({"remote_temperature", "remote_humidity", "remote_pressure"})
REMOTE_DISPLAY_SWITCH = "remote_sensors_state"
REMOTE_DISPLAY_SWITCH_ON = "enable"

# Fähigkeiten, die etwas bewegen oder regeln. Ein Gerät mit einer davon bekommt in der
# Gerätekarte keine Anzeigelinie: Ein Wert, den thermoctl dorthin schreibt, wäre mehr als eine
# Anzeige. `setpoint`/`valve_position` decken Ventile ab, die `_is_thermostat` nicht erkennt
# (etwa nur `current_heating_setpoint`).
MOVING_CAPABILITIES = frozenset({"switch", "thermostat", "setpoint", "valve_position"})


class ControllerChannelError(ValueError):
    """A channel is invalid on domain grounds or could bypass an actuator."""


def _has_role(session: Session, device: Device, code: str) -> bool:
    return session.scalar(
        select(ZoneDevice.id).join(DeviceRole, DeviceRole.id == ZoneDevice.device_role_id)
        .where(ZoneDevice.device_id == device.id, DeviceRole.code == code).limit(1)
    ) is not None


def may_be_written(session: Session, device: Device) -> bool:
    """Whether a display value may be written to this device.

    Two conditions, not one. It is not enough that the device is a controller
    **somewhere**: a thermostat can be an actuator in one zone and hang as a
    controller in another -- after all, it does display a setpoint. A write channel
    onto its `occupied_heating_setpoint` would then be registered as a display value
    and would still move a valve, slipping past both of the dry run's bolts even with
    `switches=False`.

    Hence: controller yes, actuator nowhere. Whoever really wants a device to be both
    must remove the actuator role -- and sees what they are doing while doing it.
    """
    return _has_role(session, device, "controller") and not _has_role(
        session, device, "actuator"
    )


def display_companions(session: Session, device: Device, property_names: set[str]) -> dict[str, object]:
    """Was zusätzlich zu diesen Anzeigewerten mitgeht: `remote_sensors_state: enable`.

    Nur wenn einer der Werte ein Fremdwert der Anzeige ist, das Gerät den Schalter als
    beschreibbar meldet, er `enable` erlaubt (sofern Werte angegeben sind) und es keinen
    eigenen Kanal dafür gibt -- ein eigener Kanal (zum Beispiel fest `disable`) gewinnt.
    Mitgeschickt statt einmalig: Ein Batteriegerät, das schlief, hat auch den Schalter
    verpasst, und ein zurückgesetztes Gerät hat ihn vergessen.
    """
    if not property_names & REMOTE_DISPLAY_PROPERTIES or REMOTE_DISPLAY_SWITCH in property_names:
        return {}
    switch = session.scalar(select(DeviceProperty).where(
        DeviceProperty.device_id == device.id,
        DeviceProperty.name == REMOTE_DISPLAY_SWITCH,
        DeviceProperty.is_writable.is_(True),
    ))
    if switch is None:
        return {}
    own = session.scalar(select(ControllerChannel.id).where(
        ControllerChannel.device_id == device.id,
        ControllerChannel.property_name == REMOTE_DISPLAY_SWITCH,
        ControllerChannel.direction == "write",
    ))
    if own is not None:
        return {}
    allowed = set(session.scalars(
        select(DevicePropertyValue.value).where(DevicePropertyValue.property_id == switch.id)
    ))
    if allowed and REMOTE_DISPLAY_SWITCH_ON not in allowed:
        return {}
    return {REMOTE_DISPLAY_SWITCH: REMOTE_DISPLAY_SWITCH_ON}


def remove_channel(
    session: Session, channel: ControllerChannel, *, source: str,
    user_id: int | None = None, token_id: int | None = None,
) -> None:
    """Löscht einen Kanal, mit Eintrag im Änderungsprotokoll (alter Kanal -> kein Kanal)."""
    device = session.get(Device, channel.device_id)
    text = _channel_text(session, channel)
    channel_id = channel.id
    session.delete(channel)
    session.flush()
    audit.record(
        session, source=source, action="controller.channel_configured",
        object_type="controller_channel", object_id=str(channel_id),
        summary=(
            f"Kanal '{channel.property_name}' von "
            f"'{device.display_name if device is not None else channel.device_id}' "
            f"konfiguriert: {text} -> kein Kanal"
        ),
        user_id=user_id, token_id=token_id,
    )


def configure_channel(
    session: Session, device: Device, property_name: str, direction: str, kind_code: str,
    *, zone_id: int | None = None, source_device_id: int | None = None,
    fixed_text: str | None = None, fixed_number: Decimal | None = None,
    source: str | None = None, user_id: int | None = None, token_id: int | None = None,
) -> ControllerChannel:
    """Validates and saves a channel; write targets must be controllers.

    With `source`, the change is written to the audit log (old -> new channel). Every
    adapter passes it; only internal callers and tests leave it out.
    """
    property_model = session.scalar(select(DeviceProperty).where(
        DeviceProperty.device_id == device.id, DeviceProperty.name == property_name))
    if property_model is None:
        raise ControllerChannelError("Das Gerät bietet dieses Merkmal nicht an.")
    if direction not in {"read", "write"}:
        raise ControllerChannelError("Die Kanalrichtung ist ungültig.")
    if direction == "write" and (not property_model.is_writable or not may_be_written(session, device)):
        raise ControllerChannelError(
            "Schreibkanäle sind nur auf Bediengeräten erlaubt, die nirgends Aktor sind."
        )
    if direction == "read" and not property_model.is_readable:
        raise ControllerChannelError("Dieses Merkmal ist nicht lesbar.")
    kind = session.scalar(select(ChannelKind).where(ChannelKind.code == kind_code))
    if kind is None or kind_code not in (WRITE_KINDS if direction == "write" else READ_KINDS):
        raise ControllerChannelError("Diese Kanalart passt nicht zur Richtung.")
    if kind_code in {"zone_temperature", "zone_setpoint", "operating_mode"} and (
        # `zone_id is None` first: `session.get(Zone, None)` looks up a NULL primary
        # key and SQLAlchemy warns about it -- correct result, noisy way to get there.
        zone_id is None or session.get(Zone, zone_id) is None
    ):
        raise ControllerChannelError("Für diese Kanalart ist eine Zone erforderlich.")
    if kind_code == "sensor_temperature" and (
        source_device_id is None or session.get(Device, source_device_id) is None
    ):
        raise ControllerChannelError("Für diese Kanalart ist ein Quellgerät erforderlich.")
    if kind_code == "fixed":
        value: object = fixed_number if property_model.value_type == "numeric" else fixed_text
        if value is None:
            raise ControllerChannelError("Der feste Wert fehlt.")
        allowed = set(session.scalars(select(DevicePropertyValue.value).where(DevicePropertyValue.property_id == property_model.id)))
        if allowed and str(value) not in allowed:
            raise ControllerChannelError("Der feste Wert ist für dieses Merkmal nicht erlaubt.")
        if fixed_number is not None and ((property_model.min_value is not None and fixed_number < property_model.min_value) or (property_model.max_value is not None and fixed_number > property_model.max_value)):
            raise ControllerChannelError("Der feste Wert liegt außerhalb des Wertebereichs.")
    # The form always submits all four fields together, regardless of which `kind`
    # is selected -- a stale selection left over from a previous save (a zone still
    # picked in the dropdown after switching to "fixed", say) would otherwise be
    # stored right along with the new kind, even though nothing reads it for that
    # kind. Keeping only what the chosen kind actually uses is what lets the
    # persisted state and the form that re-renders it agree.
    if kind_code not in {"zone_temperature", "zone_setpoint", "operating_mode"}:
        zone_id = None
    if kind_code != "sensor_temperature":
        source_device_id = None
    if kind_code != "fixed":
        fixed_text, fixed_number = None, None
    channel = session.scalar(select(ControllerChannel).where(
        ControllerChannel.device_id == device.id, ControllerChannel.property_name == property_name))
    before = "kein Kanal" if channel is None else _channel_text(session, channel)
    if channel is None:
        channel = ControllerChannel(device_id=device.id, property_name=property_name, direction=direction, kind_id=kind.id)
        session.add(channel)
    channel.direction, channel.kind_id = direction, kind.id
    channel.zone_id, channel.source_device_id = zone_id, source_device_id
    channel.fixed_text, channel.fixed_number = fixed_text or None, fixed_number
    session.flush()
    if source is not None:
        audit.record(
            session, source=source, action="controller.channel_configured",
            object_type="controller_channel", object_id=str(channel.id),
            summary=(
                f"Kanal '{property_name}' von '{device.display_name}' konfiguriert: "
                f"{before} -> {_channel_text(session, channel)}"
            ),
            user_id=user_id, token_id=token_id,
        )
    return channel


def _channel_text(session: Session, channel: ControllerChannel) -> str:
    kind = session.get(ChannelKind, channel.kind_id)
    parts = [f"{channel.direction} {kind.code if kind is not None else '?'}"]
    if channel.zone_id is not None:
        zone = session.get(Zone, channel.zone_id)
        parts.append(f"Zone {zone.display_name if zone is not None else channel.zone_id}")
    if channel.source_device_id is not None:
        source_device = session.get(Device, channel.source_device_id)
        parts.append(
            f"Quelle {source_device.display_name if source_device is not None else channel.source_device_id}"
        )
    if channel.fixed_number is not None:
        parts.append(f"Wert {channel.fixed_number}")
    if channel.fixed_text:
        parts.append(f"Wert {channel.fixed_text}")
    return ", ".join(parts)


def apply_read_channels(session: Session, device: Device, values: dict[str, object], now: datetime) -> None:
    """Applies every read channel present in the message, once each."""
    for channel, kind in session.execute(select(ControllerChannel, ChannelKind).join(ChannelKind).where(
        ControllerChannel.device_id == device.id, ControllerChannel.direction == "read")):
        if channel.property_name not in values or channel.zone_id is None:
            continue
        zone = session.get(Zone, channel.zone_id)
        if zone is None:  # pragma: no cover - foreign key prevents this
            continue
        raw = values[channel.property_name]
        try:
            if kind.code == "zone_setpoint":
                set_setpoint(session, zone, Decimal(str(raw)), now, source="system")
            elif kind.code == "operating_mode":
                set_operating_mode(session, zone, str(raw), actor_id=None, source="system")
        except (ValueError, DomainError, UnknownOperatingMode) as exc:
            # `DomainError` and `UnknownOperatingMode` derive from `Exception`, not from
            # `ValueError` -- catching only the latter let a dial turned to 99 degrees
            # escape all the way out of the message handler. One rejected value would
            # then have aborted the whole payload, including the readings in it.
            log.warning("Wert aus Bediengeraetekanal abgewiesen", extra={"geraet": device.display_name, "merkmal": channel.property_name, "fehler": str(exc)})
