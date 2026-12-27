# ruff: noqa: E501
"""Steuergeraete-Seite: Zonen-/Geraeteauswahl und Rechtepruefung -- geteilt von den /ui-api-Endpunkten."""
from collections.abc import Iterable

from fastapi import HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from thermoctl.db.models.device import (
    ControllerChannel,
    Device,
    DeviceCapabilityLink,
    DeviceProperty,
    DevicePropertyValue,
    ZoneDevice,
    ZoneTemperatureSource,
)
from thermoctl.db.models.lookup import (
    ChannelKind,
    ControllerCommand,
    DeviceCapability,
    DeviceRole,
)
from thermoctl.db.models.zone import Zone
from thermoctl.domain.authz import has_permission, require, visible_zones
from thermoctl.domain.principal import Principal
from thermoctl.domain.wall_controller import seen_actions
from thermoctl.domain.wall_controller_channels import (
    DISPLAY_KIND_BY_PROPERTY,
    NOT_SENT_EXTERNAL,
    SENSOR_KINDS,
    allowed_write_kinds,
    config_field_hint,
    display_inputs,
    may_be_written,
    offered_kinds,
    source_problem,
    write_block,
)


def zones_with_permission(session: Session, principal: Principal, permission: str) -> list[Zone]:
    return list(visible_zones(session, principal, permission))


def controller_devices(session: Session, zone_ids: list[int]) -> list[Device]:
    if not zone_ids:
        return []
    return list(session.scalars(select(Device).join(ZoneDevice).join(DeviceRole).where(
        ZoneDevice.zone_id.in_(zone_ids), DeviceRole.code == "controller"
    ).order_by(Device.display_name).distinct()))


def devices_in_zones(session: Session, zone_ids: list[int]) -> list[Device]:
    """Every device hanging in one of these zones, in any role -- plus each zone's
    temperature source.

    Deliberately not the whole device table: the source-device picker used to list
    every device in the installation, so a user with `device.read` for a single zone
    learned the names of all the others -- and device names in this project carry
    room, occupant and integration references.

    A plain room-temperature sensor never gets a `ZoneDevice` row: there is no
    `sensor` role for it (`DEVICE_ROLES` only holds `actuator`, `window_contact`,
    `controller`), and it hangs off a zone solely through
    `zone_temperature_source` (see `domain/device_assignment.py`'s
    `TEMPERATURE_SOURCE` and `add_temperature_source`). A join over `ZoneDevice`
    alone would show actuators and controllers here but never the sensor the
    'Temperaturquellen' pool exists for -- adding this second source instead of a
    new role, since the zone already names its temperature source unambiguously.
    """
    if not zone_ids:
        return []
    via_role = select(Device.id).join(ZoneDevice).where(ZoneDevice.zone_id.in_(zone_ids))
    via_temperature_source = select(ZoneTemperatureSource.device_id).where(
        ZoneTemperatureSource.zone_id.in_(zone_ids)
    )
    device_ids = via_role.union(via_temperature_source)
    return list(session.scalars(select(Device).where(
        Device.id.in_(device_ids)).order_by(Device.display_name).distinct()))


def _free_sensors(session: Session) -> list[Device]:
    """Temperature and humidity sensors that hang in no zone."""
    assigned = select(ZoneDevice.device_id).union(select(ZoneTemperatureSource.device_id))
    measuring = (
        select(DeviceCapabilityLink.device_id)
        .join(DeviceCapability, DeviceCapability.id == DeviceCapabilityLink.capability_id)
        .where(DeviceCapability.code.in_(SENSOR_KINDS.values()))
    )
    return list(session.scalars(select(Device).where(
        Device.id.in_(measuring), Device.id.not_in(assigned))))


def _source_devices(session: Session, principal: Principal, zone_ids: list[int]) -> list[Device]:
    """The source picker: zone devices, plus free sensors for plant-wide readers
    (`require_readable_device` accepts them)."""
    devices = devices_in_zones(session, zone_ids)
    if has_permission(principal, "device.read"):
        devices = sorted(devices + _free_sensors(session), key=lambda device: device.display_name)
    return devices


def display_devices(session: Session, principal: Principal, permission: str) -> list[Device]:
    """Devices with a display input the principal holds `permission` on: in one of their zones,
    without any zone only plant-wide. They need no controller role -- the device map only
    shows, so this page is the one place to feed them."""
    candidates = session.scalars(select(Device).where(Device.id.in_(
        select(DeviceProperty.device_id).where(
            DeviceProperty.is_writable.is_(True),
            DeviceProperty.name.in_(DISPLAY_KIND_BY_PROPERTY),
        ))).order_by(Device.display_name))
    actuators = set(session.scalars(
        select(ZoneDevice.device_id).join(DeviceRole).where(DeviceRole.code == "actuator")))
    found = []
    for device in candidates:
        if device.id in actuators or not display_inputs(session, device):
            continue
        zone_ids = _device_zone_ids(session, device.id)
        if (
            any(has_permission(principal, permission, zone_id) for zone_id in zone_ids)
            if zone_ids
            else has_permission(principal, permission)
        ):
            found.append(device)
    return found


def _with_displays(
    session: Session, principal: Principal, permission: str, zone_ids: list[int]
) -> list[Device]:
    devices = {device.id: device for device in controller_devices(session, zone_ids)}
    for device in display_devices(session, principal, permission):
        devices.setdefault(device.id, device)
    return sorted(devices.values(), key=lambda device: device.display_name)


def require_manageable_zone(session: Session, principal: Principal, zone_id: int) -> None:
    """The channel's target zone, checked against the principal -- not just the device.

    A read channel on `zone_setpoint` or `operating_mode` writes into whatever zone it
    names, so naming a zone here is control over that zone. Checking only that the
    *device* sits in a manageable zone let `device.manage` for zone A point a channel
    at zone B and switch B off from then on, on every turn of the dial.
    """
    require(principal, "device.manage", zone_id)


def require_readable_device(session: Session, principal: Principal, device_id: int) -> None:
    """A channel's source device must sit in a zone the principal may read.

    Same two sources as `devices_in_zones()`: a `ZoneDevice` role or a zone's temperature
    source. Checking only the former used to 404 a room sensor the page itself had
    just offered as a channel source.

    Plant-wide `device.read` reads every device, also one that hangs in no zone at all (a
    free sensor feeding a display, card 4214B981 hotfix 2): the zone check exists to keep
    zone-scoped principals out of other zones, not to hide unassigned devices from an admin,
    whose device list shows them anyway.
    """
    if ("device.read", None) in principal.grants and session.get(Device, device_id) is not None:
        return
    zone_ids = [zone.id for zone in zones_with_permission(session, principal, "device.read")]
    if zone_ids and device_id in {
        device.id for device in devices_in_zones(session, zone_ids)
    }:
        return
    raise HTTPException(status.HTTP_404_NOT_FOUND, "Quellgerät nicht gefunden")


def controllers_context(session: Session, principal: Principal, **extra: object) -> dict[str, object]:
    readable_zones = zones_with_permission(session, principal, "device.read")
    manageable_zones = zones_with_permission(session, principal, "device.manage")
    manageable_ids = {zone.id for zone in manageable_zones}
    controllers = _with_displays(
        session, principal, "device.read", [zone.id for zone in readable_zones]
    )
    # `manageable_ids` above holds *zone* ids -- `device.manage` is a zone-scoped
    # permission, a controller device carries none of its own. The edit form in
    # `controllers.html` is about a specific *device*, so it needs the set of
    # device ids the principal may in fact manage: exactly the controllers that
    # sit in one of those zones. This mirrors `managed_device()` below, which
    # both POST endpoints already check independently of anything the template
    # decides to show -- this only controls visibility, it does not widen what a
    # POST accepts.
    manageable_device_ids = {
        device.id for device in _with_displays(
            session, principal, "device.manage", [zone.id for zone in manageable_zones]
        )
    }
    properties: dict[int, list[DeviceProperty]] = {}
    values: dict[int, list[str]] = {}
    channels: dict[tuple[int, str], ControllerChannel] = {}
    for property_model in session.scalars(select(DeviceProperty).where(DeviceProperty.device_id.in_([d.id for d in controllers])).order_by(DeviceProperty.name)):
        properties.setdefault(property_model.device_id, []).append(property_model)
        values[property_model.id] = list(session.scalars(select(DevicePropertyValue.value).where(DevicePropertyValue.property_id == property_model.id).order_by(DevicePropertyValue.sort_order)))
    for channel in session.scalars(select(ControllerChannel).where(ControllerChannel.device_id.in_([d.id for d in controllers]))):
        channels[(channel.device_id, channel.property_name)] = channel
    return {
        "controllers": controllers, "properties": properties, "property_values": values,
        "channels": channels, "zones": readable_zones, "manageable_ids": manageable_ids,
        "manageable_device_ids": manageable_device_ids,
        "devices": _source_devices(session, principal, [zone.id for zone in readable_zones]),
        "kinds": {kind.id: kind for kind in session.scalars(select(ChannelKind))},
        "commands": session.scalars(select(ControllerCommand).order_by(ControllerCommand.id)).all(),
        "bindings": {device.id: seen_actions(session, device) for device in controllers},
        "errors": {}, **extra,
    }


def managed_device(session: Session, principal: Principal, device_id: int) -> Device:
    zones = zones_with_permission(session, principal, "device.manage")
    device = session.scalar(select(Device).join(ZoneDevice).join(DeviceRole).where(
        Device.id == device_id, ZoneDevice.zone_id.in_([z.id for z in zones]), DeviceRole.code == "controller"))
    if device is None:
        device = next(
            (d for d in display_devices(session, principal, "device.manage") if d.id == device_id),
            None,
        )
    if device is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Bediengerät nicht gefunden")
    return device


def channel_note(
    session: Session, principal: Principal, channel: ControllerChannel, device: Device, kind_code: str
) -> str | None:
    """Der Hinweis an einem gespeicherten Kanal, wenn er nicht tut, was er verspricht."""
    if channel.direction != "write":
        return None
    blocked = write_block(
        session, device, channel.property_name, kind_code, _visible_zone_ids(session, principal, device)
    )
    if blocked is None:
        return NOT_SENT_EXTERNAL if device.is_external_zigbee else None
    return _explained(session, principal, device, blocked)


def _actuator_zone_ids(session: Session, device: Device) -> list[int]:
    return list(session.scalars(
        select(ZoneDevice.zone_id).join(DeviceRole, DeviceRole.id == ZoneDevice.device_role_id)
        .where(ZoneDevice.device_id == device.id, DeviceRole.code == "actuator")
    ))


def _visible_zone_ids(session: Session, principal: Principal, device: Device) -> set[int]:
    """Die Aktor-Zonen des Geräts, die `principal` sehen darf -- nur sie nennt `write_block` beim Namen."""
    return {
        zone_id for zone_id in _actuator_zone_ids(session, device)
        if has_permission(principal, "device.read", zone_id)
    }


def _explained(session: Session, principal: Principal, device: Device, blocked: str) -> str:
    """Die Sperre mit dem nächsten Schritt. Beim Aktor nennt `write_block` Stelle und Ausweg
    selbst (Karte 4214B981, B4) -- ein zweiter, anders lautender Ausweg daneben verwirrte."""
    if _actuator_zone_ids(session, device):
        return blocked
    return f"{blocked} {_next_step(session, device)}"


ASSIGNMENT_PAGE = "„Geräte → Geräte & Zuordnung“, „Zuordnung je Raum“"


def _next_step(session: Session, device: Device) -> str:
    """Was man gegen die Sperre tun kann, und wo (der Aktor hat seinen Ausweg schon, `_explained`)."""
    if not may_be_written(session, device):
        return f"Ändern: unter {ASSIGNMENT_PAGE} das Gerät wieder als Bediengerät zuordnen."
    return "Wird das Feld so nicht mehr gebraucht, den Kanal entfernen."


def write_options(
    session: Session, principal: Principal, device: Device, prop: DeviceProperty,
    allowed_values: Iterable[str] = (),
) -> tuple[list[str], str | None]:
    """Die angebotenen Quellen eines Schreibfelds und, wenn welche fehlen, der Grund.

    Dieselbe Regel wie `configure_channel` (`offered_kinds`). Der Grund der Anzeige-Regel geht
    vor: An einem Anzeigegerät ist ein übriges Feld eine Einstellung (`config_field_hint`).
    """
    kinds = offered_kinds(session, device, prop)
    if not kinds:
        # Gesperrt ist dann schon der feste Wert: das Gerät selbst darf nichts bekommen.
        blocked = write_block(
            session, device, prop.name, "fixed", _visible_zone_ids(session, principal, device)
        ) or ""
        return kinds, _explained(session, principal, device, blocked)
    _allowed, reason = allowed_write_kinds(session, device, prop.name)
    if reason is not None:
        return kinds, config_field_hint(prop.name, allowed_values)
    if set(kinds) - {"fixed"}:
        return kinds, None
    # Nur noch der feste Wert: Eine Temperatur steht für alle Fühler- und Raumwerte.
    problem = source_problem(session, device, prop, "zone_temperature")
    return kinds, f"{problem} Möglich bleibt „Fester Wert“."


FIELD_LABELS = {
    "remote_temperature": "Anzeige: Temperatur",
    "remote_humidity": "Anzeige: Luftfeuchtigkeit",
    "external_temperature_input": "Raumtemperatur von außen",
    "external_temperature": "Raumtemperatur von außen",
    "external_measured_room_sensor": "Raumtemperatur von außen",
    "occupied_heating_setpoint": "Heiz-Sollwert",
    "current_heating_setpoint": "Heiz-Sollwert",
    "local_temperature": "Gemessene Temperatur",
    "local_temperature_calibration": "Temperatur-Korrektur",
    "system_mode": "Betriebsart",
    "child_lock": "Kindersicherung",
    # Felder eines Fühlers mit Anzeige (SONOFF SNZB-02UL und verwandte, Karte 4214B981, B4). Die
    # Namen sind die Feldnamen aus Zigbee2MQTT in Alltagssprache; was ein Gerät mit den
    # Komfortgrenzen und den Korrekturen im Einzelnen tut, ist hier nicht belegt und steht deshalb
    # nicht im Titel. Belegt ist nur `remote_sensors_state`: Erst `enable` zeigt die per
    # `remote_*` geschickten Werte an (`wall_controller_channels.REMOTE_DISPLAY_SWITCH`).
    "temperature": "Temperatur",
    "humidity": "Luftfeuchtigkeit",
    "battery": "Batterie",
    "linkquality": "Funkqualität",
    "comfort_temperature_min": "Komfortbereich: untere Temperatur",
    "comfort_temperature_max": "Komfortbereich: obere Temperatur",
    "comfort_humidity_min": "Komfortbereich: untere Luftfeuchtigkeit",
    "comfort_humidity_max": "Komfortbereich: obere Luftfeuchtigkeit",
    "temperature_calibration": "Korrektur der Temperatur",
    "humidity_calibration": "Korrektur der Luftfeuchtigkeit",
    "remote_sensors_state": "Fernwert anzeigen (ein/aus)",
}


def field_label(property_name: str) -> str:
    # Der technische Name steht auf der Seite nur unter „Technische Details“.
    return FIELD_LABELS.get(property_name, "Weiteres Gerätefeld")


def field_labels(property_names: list[str]) -> dict[str, str]:
    """Die Namen der Felder eines Geräts; mehrere unbekannte werden durchgezählt."""
    unknown = sorted(name for name in property_names if name not in FIELD_LABELS)
    labels = {name: field_label(name) for name in property_names}
    if len(unknown) > 1:
        labels.update({name: f"{labels[name]} {n}" for n, name in enumerate(unknown, 1)})
    return labels


def _device_zone_ids(session: Session, device_id: int) -> set[int]:
    return set(session.scalars(
        select(ZoneDevice.zone_id).where(ZoneDevice.device_id == device_id).union(
            select(ZoneTemperatureSource.zone_id).where(ZoneTemperatureSource.device_id == device_id))
    ))


def _channel_access(session: Session, principal: Principal, channel: ControllerChannel, permission: str) -> bool:
    """Ein Bediengerät: das Recht in einem seiner Bediengeräte-Räume (wie `managed_device`) --
    ein Raum, in dem es nur misst, genügt nicht. Sonst in einem seiner Räume, ohne Raum
    anlagenweit."""
    zone_ids = set(session.scalars(
        select(ZoneDevice.zone_id).join(DeviceRole).where(
            ZoneDevice.device_id == channel.device_id, DeviceRole.code == "controller")
    )) or _device_zone_ids(session, channel.device_id)
    if not zone_ids:
        return has_permission(principal, permission)
    return any(has_permission(principal, permission, zone_id) for zone_id in zone_ids)


def may_remove_channel(session: Session, principal: Principal, channel: ControllerChannel) -> bool:
    """`device.manage` am Gerät, und am Zielraum, falls der Kanal einen nennt."""
    return _channel_access(session, principal, channel, "device.manage") and (
        channel.zone_id is None or has_permission(principal, "device.manage", channel.zone_id)
    )


def orphaned_channels(session: Session, principal: Principal) -> list[tuple[ControllerChannel, Device, str, str]]:
    """Gespeicherte Kanäle, die die Seite an keinem Feld zeigt: (Kanal, Gerät, Art, Hinweis).

    Entweder ist das Gerät nirgends mehr Bediengerät, oder es meldet das Feld nicht mehr
    (bzw. nicht mehr in dieser Richtung). Melden statt löschen -- entfernt wird von Hand.
    """
    controller_ids = set(session.scalars(
        select(ZoneDevice.device_id).join(DeviceRole).where(DeviceRole.code == "controller")))
    controller_ids |= {d.id for d in display_devices(session, principal, "device.read")}
    listed = {
        (prop.device_id, prop.name, direction)
        for prop in session.scalars(select(DeviceProperty).where(
            or_(DeviceProperty.is_readable.is_(True), DeviceProperty.is_writable.is_(True))))
        for direction, ok in (("read", prop.is_readable), ("write", prop.is_writable))
        if ok and prop.device_id in controller_ids
    }
    rows = session.execute(
        select(ControllerChannel, Device, ChannelKind.code)
        .join(Device, Device.id == ControllerChannel.device_id)
        .join(ChannelKind, ChannelKind.id == ControllerChannel.kind_id)
        .order_by(Device.display_name, ControllerChannel.property_name)
    )
    found = []
    for channel, device, kind_code in rows:
        if (device.id, channel.property_name, channel.direction) in listed:
            continue
        if not _channel_access(session, principal, channel, "device.read"):
            continue
        if channel.direction == "read":
            # `apply_read_channels` fragt nicht nach der Rolle: Der Kanal ist nicht tot.
            note = (
                "Dieser Kanal wirkt wieder, sobald das Gerät den Wert erneut meldet. "
                "Ist das nicht gewünscht, den Kanal entfernen."
            )
        else:
            # Nie leer: Ein Schreibkanal ohne Platz ist immer gesperrt (`write_block`).
            note = channel_note(session, principal, channel, device, kind_code) or ""
        found.append((channel, device, kind_code, note))
    return found
