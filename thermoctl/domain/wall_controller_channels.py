# ruff: noqa: E501
"""Configurable values exchanged between thermoctl and controllers."""
import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from thermoctl import audit
from thermoctl.db.models.device import (
    ControllerChannel,
    Device,
    DeviceCapabilityLink,
    DeviceProperty,
    DevicePropertyValue,
    ZoneDevice,
)
from thermoctl.db.models.lookup import ChannelKind, DeviceCapability, DeviceRole
from thermoctl.db.models.measurement import Measurement
from thermoctl.db.models.state import ZoneState
from thermoctl.db.models.zone import Zone
from thermoctl.domain.measurement_clock import not_in_future
from thermoctl.domain.modes import DomainError
from thermoctl.domain.number_text import humidity_text, temperature_text
from thermoctl.domain.remote_control import set_setpoint
from thermoctl.domain.schedule import resolved_setpoint
from thermoctl.domain.time import local_time
from thermoctl.domain.zones import UnknownOperatingMode, set_operating_mode

# Kanalarten, deren Wert der letzte Messwert eines Quellgeräts ist -- mit der Fähigkeit, deren
# Messwert gilt. `sensor_humidity` speist die Feuchte-Anzeige (`remote_humidity`, Karte 4214B981).
SENSOR_KINDS = {"sensor_temperature": "temperature", "sensor_humidity": "humidity"}
# What a sensor channel delivers, in the unit the device reports for a matching field.
# Grundsatz 7: a humidity written into a temperature field (or the reverse) would show a
# plausible-looking but wrong number on the wall -- so a field that names its unit only
# takes a source of that unit. A field without a unit is left to the operator.
SENSOR_UNITS = {
    "sensor_temperature": ("°C", "eine Temperatur"),
    "sensor_humidity": ("%", "eine Luftfeuchtigkeit"),
}
# Alle Werte aus Fühlern und Räumen (alles außer „fester Wert“) mit ihrer Einheit.
SOURCE_UNITS = {
    **SENSOR_UNITS,
    "zone_temperature": ("°C", "eine Temperatur"),
    "zone_setpoint": ("°C", "eine Temperatur"),
}
WRITE_KINDS = {*SOURCE_UNITS, "fixed"}
READ_KINDS = {"zone_setpoint", "operating_mode"}
log = logging.getLogger(__name__)

# Fremdwert-Anzeige eines Fühlers mit E-Ink-Display (SONOFF SNZB-02UL, Karte 4214B981):
# Zigbee2MQTT nimmt dort `remote_temperature`, `remote_humidity` und `remote_pressure` an,
# angezeigt werden sie aber erst mit `remote_sensors_state: enable` (das Feld teilt sich die
# Anzeige mit dem Datum). Wer einen dieser Werte schreibt, will ihn sehen -- also geht der
# Schalter mit, solange der Betreiber ihn nicht selbst über einen eigenen Kanal belegt hat.
REMOTE_DISPLAY_PROPERTIES = frozenset({"remote_temperature", "remote_humidity", "remote_pressure"})
# Welche dieser Anzeigen thermoctl in der Gerätekarte anbietet, mit ihrer Wertart.
# `remote_pressure` (hPa) fehlt: thermoctl misst keinen Luftdruck.
DISPLAY_KIND_BY_PROPERTY = {"remote_temperature": "temperature", "remote_humidity": "humidity"}
REMOTE_DISPLAY_SWITCH = "remote_sensors_state"
REMOTE_DISPLAY_SWITCH_ON = "enable"

# Fähigkeiten, die etwas bewegen oder regeln. Ein Gerät mit einer davon bekommt in der
# Gerätekarte keine Anzeigelinie: Ein Wert, den thermoctl dorthin schreibt, wäre mehr als eine
# Anzeige. `setpoint`/`valve_position` decken Ventile ab, die `_is_thermostat` nicht erkennt
# (etwa nur `current_heating_setpoint`).
MOVING_CAPABILITIES = frozenset({"switch", "thermostat", "setpoint", "valve_position"})
# Einheit eines Anzeige-Eingangs je Wertart -- dieselbe, die ein Fühlerkanal dieser Wertart liefert.
DISPLAY_UNIT = {SENSOR_KINDS[code]: unit for code, (unit, _) in SENSOR_UNITS.items()}


def display_input_kind(property_name: str, unit: str | None, capability_codes: Iterable[str]) -> str | None:
    """Wertart eines Anzeige-Eingangs, sonst None -- eine Regel für Gerätekarte und Bediengeräte.

    Ein Anzeige-Eingang ist ein Feld aus `DISPLAY_KIND_BY_PROPERTY` mit der Einheit seiner Wertart
    an einem Gerät ohne Fähigkeit aus `MOVING_CAPABILITIES`. Beide Seiten brauchen eine Wertart:
    Ein beliebiges Feld ohne Einheit hätte links wie rechts „keine“, und „keine == keine“ macht
    noch keinen Anzeige-Eingang.
    """
    kind = DISPLAY_KIND_BY_PROPERTY.get(property_name)
    if kind is None or unit != DISPLAY_UNIT[kind] or MOVING_CAPABILITIES & set(capability_codes):
        return None
    return kind


def source_problem(
    session: Session, device: Device, property_model: DeviceProperty, kind_code: str
) -> str | None:
    """Warum dieses Feld keinen Wert aus einem Fühler oder Raum bekommt, sonst None.

    Karte 1EBA8B21 (Grundsatz 7): nie an ein Gerät mit Ventil, Stellantrieb oder Relais
    (`MOVING_CAPABILITIES`), und nur in ein Feld mit der Einheit der Quelle -- ein Feld ohne
    Einheit nimmt keine. Eine Prüfung für das Anlegen, den Versand und die Seite: Ein Kanal
    von früher bleibt gespeichert, wird aber nicht mehr gesendet. `fixed` ist nicht betroffen.
    """
    if kind_code not in SOURCE_UNITS:
        return None
    if MOVING_CAPABILITIES & set(_capability_codes(session, device)):
        return (
            "Das Gerät hat ein Ventil, einen Stellantrieb oder ein Relais – Werte aus Fühlern "
            "und Räumen schickt thermoctl nur an Geräte, die nichts bewegen."
        )
    unit, delivers = SOURCE_UNITS[kind_code]
    if property_model.unit != unit:
        expects = (
            f"erwartet aber einen Wert in {property_model.unit}"
            if property_model.unit else "hat aber keine Einheit"
        )
        return (
            f"Das passt nicht zusammen: Die Quelle liefert {delivers} in {unit}, "
            f"dieses Feld {expects}."
        )
    return None


def offered_kinds(session: Session, device: Device, property_model: DeviceProperty) -> list[str]:
    """Die Quellen, die `configure_channel` an diesem Feld annimmt -- nur diese bietet die Seite an."""
    humidity_display = display_input_kind(
        property_model.name, property_model.unit, _capability_codes(session, device)
    ) == "humidity"
    return [
        kind for kind in (*SOURCE_UNITS, "fixed")
        if write_block(session, device, property_model.name, kind) is None
        and (kind != "sensor_humidity" or humidity_display)
    ]


def write_block(session: Session, device: Device, property_name: str, kind_code: str) -> str | None:
    """Warum ein gespeicherter Schreibkanal nicht gesendet wird, sonst None."""
    # `may_be_written` zuerst: Ein Aktor ist der Grund, der bleibt, was immer das Feld sei.
    if not may_be_written(session, device):
        reason = NOT_SENT_ACTUATOR if _has_role(session, device, "actuator") else NOT_SENT_NO_CONTROLLER
        return reason
    property_model = session.scalar(select(DeviceProperty).where(
        DeviceProperty.device_id == device.id, DeviceProperty.name == property_name))
    # Auch ein fester Wert geht nur in ein Feld, das das Gerät noch als beschreibbar meldet.
    if property_model is None:
        problem: str | None = "Das Gerät meldet dieses Feld nicht mehr."
    elif not property_model.is_writable:
        problem = "Das Gerät meldet dieses Feld nicht mehr als beschreibbar."
    else:
        problem = source_problem(session, device, property_model, kind_code)
    return None if problem is None else f"Nicht gesendet: {problem}"


class ControllerChannelError(ValueError):
    """A channel is invalid on domain grounds or could bypass an actuator."""


def _has_role(session: Session, device: Device, code: str) -> bool:
    return session.scalar(
        select(ZoneDevice.id).join(DeviceRole, DeviceRole.id == ZoneDevice.device_role_id)
        .where(ZoneDevice.device_id == device.id, DeviceRole.code == code).limit(1)
    ) is not None


def _capability_codes(session: Session, device: Device) -> list[str]:
    return list(session.scalars(
        select(DeviceCapability.code)
        .join(DeviceCapabilityLink, DeviceCapabilityLink.capability_id == DeviceCapability.id)
        .where(DeviceCapabilityLink.device_id == device.id)
    ))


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
        raise ControllerChannelError("Für diese Kanalart ist eine Zone erforderlich. Wähle einen Raum.")
    # Eine falsche Einheit zuerst: Sie nennt Quelle und Feld beim Namen.
    if kind_code in SENSOR_UNITS and property_model.unit:
        unit, delivers = SENSOR_UNITS[kind_code]
        if property_model.unit != unit:
            raise ControllerChannelError(
                f"Das passt nicht zusammen: Die Quelle liefert {delivers} in {unit}, "
                f"dieses Feld erwartet aber einen Wert in {property_model.unit}."
            )
    # Grundsatz 7 (Nachbesserung S1b): Eine Luftfeuchtigkeit hat nur an der Feuchte-Anzeige
    # einen Sinn. Ohne diese Prüfung ginge sie an jedes beschreibbare %-Feld -- 55 % Feuchte
    # öffneten das Ventil eines Thermostats, das nur als Bediengerät eingetragen ist, auf 55 %.
    if kind_code == "sensor_humidity" and display_input_kind(
        property_name, property_model.unit, _capability_codes(session, device)
    ) != "humidity":
        raise ControllerChannelError(
            "Luftfeuchtigkeit eines Geräts lässt sich nur an einen Anzeige-Eingang "
            "für die Luftfeuchtigkeit schicken."
        )
    # Nur Schreibkanäle: Ein Drehrad, von dem thermoctl liest, bewegt dadurch nichts.
    if direction == "write":
        problem = source_problem(session, device, property_model, kind_code)
        if problem is not None:
            raise ControllerChannelError(
                f"{problem} Wähle eine andere Quelle, „Fester Wert“ oder ein anderes Feld."
            )
    if kind_code in SENSOR_KINDS and (
        source_device_id is None or session.get(Device, source_device_id) is None
    ):
        raise ControllerChannelError(
            "Für diese Kanalart ist ein Quellgerät erforderlich. Wähle ein Quellgerät."
        )
    if kind_code == "fixed":
        value: object = fixed_number if property_model.value_type == "numeric" else fixed_text
        if value is None:
            raise ControllerChannelError(
                "Der feste Wert fehlt. Trage ihn unter „Fester Text“ bzw. „Feste Zahl“ ein."
            )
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
    if kind_code not in SENSOR_KINDS:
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


def channel_value(session: Session, channel: ControllerChannel, kind: ChannelKind, now: datetime) -> object | None:
    """Der Wert, den dieser Schreibkanal jetzt schickt -- `None`, solange es keinen gibt.

    Eine Stelle für Regeltakt, Nachsenden beim Melden und den Stand in der Gerätekarte.
    """
    if kind.code == "fixed":
        return channel.fixed_number if channel.fixed_number is not None else channel.fixed_text
    if kind.code in SENSOR_KINDS and channel.source_device_id is not None:
        capability_id = session.scalar(
            select(DeviceCapability.id).where(DeviceCapability.code == SENSOR_KINDS[kind.code])
        )
        return session.scalar(select(Measurement.value_numeric).where(
            Measurement.device_id == channel.source_device_id,
            Measurement.capability_id == capability_id,
            Measurement.value_numeric.is_not(None),
            not_in_future(now),
        ).order_by(Measurement.measured_at.desc(), Measurement.id.desc()).limit(1))
    if channel.zone_id is None:  # pragma: no cover - configure_channel demands a zone
        # Guard, not a case: a zone kind without a zone is rejected at creation time.
        # It stays because the alternative is `session.get(Zone, None)`, a lookup on a
        # NULL primary key that SQLAlchemy rightly warns about.
        return None
    zone = session.get(Zone, channel.zone_id)
    if zone is None:  # pragma: no cover - the foreign key prevents this
        return None
    if kind.code == "zone_temperature":
        zone_state = session.get(ZoneState, zone.id)
        return zone_state.temperature_c if zone_state is not None else None
    if kind.code == "zone_setpoint":
        return resolved_setpoint(session, zone, now).temperature_c
    # pragma: no cover - every write kind is handled above; this catches a future one
    # that someone adds to WRITE_KINDS without handling it here. Sending nothing is
    # the safe direction: a display stays stale, no value is invented.
    return None  # pragma: no cover


# Abweichung, ab der ein zurückgemeldeter Zahlenwert nicht mehr als „angekommen“ gilt: für °C
# ein Zwanzigstel Grad, für die Feuchte ein halbes Prozent (das Gerät zeigt ganze Prozent).
ECHO_TOLERANCE = {"remote_humidity": Decimal("0.5")}
DEFAULT_ECHO_TOLERANCE = Decimal("0.05")


def echoed(session: Session, device_id: int, property_name: str, value: object) -> bool:
    """Ob Zigbee2MQTT diesen Wert als Zustand des Geräts zurückgemeldet hat.

    Die `remote_*`-Felder des SNZB-02UL sind nicht abfragbar; Zigbee2MQTT veröffentlicht den
    gesetzten Wert aber im Zustand, sobald das Gerät ihn angenommen hat. `ingest` legt jeden
    gemeldeten Eigenschaftswert in `DeviceProperty.last_value_*` ab -- das ist die Quittung.
    """
    prop = session.scalar(select(DeviceProperty).where(
        DeviceProperty.device_id == device_id, DeviceProperty.name == property_name))
    # Anzeigewerte sind Zahlen (`REMOTE_DISPLAY_PROPERTIES`). Im Zweifel gilt ein Wert als
    # nicht angekommen: dann geht er bei der nächsten Meldung noch einmal hinaus, gedrosselt.
    if prop is None or prop.last_value_at is None or prop.last_value_number is None:
        return False
    tolerance = ECHO_TOLERANCE.get(property_name, DEFAULT_ECHO_TOLERANCE)
    return isinstance(value, Decimal) and abs(prop.last_value_number - value) <= tolerance


NOT_SENT_ACTUATOR = (
    "Nicht gesendet: Das Gerät ist an anderer Stelle als Aktor eingetragen – auf einen Aktor "
    "schreibt thermoctl keine Anzeigewerte."
)
NOT_SENT_NO_CONTROLLER = (
    "Nicht gesendet: Das Gerät ist kein Bediengerät mehr – thermoctl schreibt nur "
    "Bediengeräten Anzeigewerte."
)
NOT_SENT_EXTERNAL = (
    "Nicht gesendet: ein externes Zigbee2MQTT nimmt von thermoctl nur Schaltbefehle an, "
    "keine Anzeigewerte."
)
PENDING_NOTE = (
    "vom Gerät noch nicht bestätigt – ein Batteriegerät übernimmt den Wert, "
    "wenn es sich das nächste Mal meldet."
)
NO_SOURCE_VALUE = "Noch kein Wert der Quelle."


@dataclass(frozen=True)
class DisplayState:
    """Ob ein Anzeigewert angekommen ist, in einem Satz für die Gerätekarte."""

    state: Literal["shown", "pending", "no_value", "not_sent"]
    text: str


def _display_value_text(property_name: str, value: object) -> str:
    if not isinstance(value, Decimal):  # pragma: no cover - fixed text on a display input
        # Eine Anzeige nimmt nur Zahlen an (`REMOTE_DISPLAY_PROPERTIES`); ein fester Text
        # dort wäre ein Konfigurationsfehler, der hier nicht noch umformatiert wird.
        return str(value)
    if DISPLAY_KIND_BY_PROPERTY.get(property_name) == "humidity":
        return humidity_text(value)
    return temperature_text(value)


def display_state(
    session: Session, channel: ControllerChannel, kind: ChannelKind, now: datetime, timezone_name: str | None
) -> DisplayState:
    """Stand einer Anzeige-Verbindung: angezeigt, gesendet aber unbestätigt, nichts zu senden
    oder nicht gesendet (Gerät ist Aktor, kein Bediengerät mehr, oder an einem externen
    Zigbee2MQTT).

    Dieselben zwei Prüfungen wie beim Senden (`channel_value`) und Nachsenden (`echoed`):
    Was hier „angezeigt“ heißt, schickt thermoctl auch nicht noch einmal.
    """
    device = session.get(Device, channel.device_id)
    if device is None:  # pragma: no cover - the foreign key (ON DELETE CASCADE) prevents this
        return DisplayState("not_sent", NOT_SENT_NO_CONTROLLER)
    # The send path asks the same question before every send and drops the value
    # otherwise -- "Gesendet" would then be a claim the plant never made good on.
    blocked = write_block(session, device, channel.property_name, kind.code)
    if blocked is not None:
        return DisplayState("not_sent", blocked)
    if device.is_external_zigbee:
        return DisplayState("not_sent", NOT_SENT_EXTERNAL)
    value = channel_value(session, channel, kind, now)
    if value is None:
        return DisplayState("no_value", NO_SOURCE_VALUE)
    if echoed(session, channel.device_id, channel.property_name, value):
        prop = session.scalar(select(DeviceProperty).where(
            DeviceProperty.device_id == channel.device_id, DeviceProperty.name == channel.property_name))
        assert prop is not None and prop.last_value_at is not None and prop.last_value_number is not None
        moment = local_time(prop.last_value_at, timezone_name)
        today = local_time(now, timezone_name).date()
        clock = moment.strftime("%H:%M") if moment.date() == today else moment.strftime("%d.%m. %H:%M")
        # Angezeigt ist, was das Gerät zurückgemeldet hat -- nicht, was gesendet wurde.
        shown = _display_value_text(channel.property_name, prop.last_value_number)
        return DisplayState("shown", f"Angezeigt: {shown} (Rückmeldung {clock})")
    return DisplayState("pending", f"Gesendet: {_display_value_text(channel.property_name, value)}, {PENDING_NOTE}")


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
