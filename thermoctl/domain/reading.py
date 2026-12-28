import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Final

from thermoctl.domain.fault import FUTURE_TOLERANCE

log = logging.getLogger(__name__)


FIELD_TO_CAPABILITY: Final[dict[str, str]] = {
    # A controller's button press. It is stored as a reading like any other value --
    # and that is exactly how the interface later knows which buttons this device
    # even has, without anyone reading a datasheet.
    "action": "action",
    "battery": "battery",
    "contact": "contact",
    "current_heating_setpoint": "setpoint",
    "energy": "energy",
    "humidity": "humidity",
    "illuminance": "illuminance",
    "linkquality": "link_quality",
    "local_temperature": "temperature",
    "occupancy": "occupancy",
    "position": "valve_position",
    "power": "power",
    "running_state": "running_state",
    "soil_moisture": "soil_moisture",
    "state": "switch",
    "temperature": "temperature",
    "window_open": "window_open",
}


# What a sensor can really report, by capability. Anything outside is a transmission or
# sensor fault, not a measurement: as "no value" the sensor simply ages out, while a stored
# one would distort the mean of the room.
_PLAUSIBLE_RANGE: Final[dict[str, tuple[Decimal, Decimal]]] = {
    "temperature": (Decimal(-60), Decimal(125)),
    "battery": (Decimal(0), Decimal(100)),
    "link_quality": (Decimal(0), Decimal(10_000)),
}
# Every other number only has to fit the columns it is stored in.
_LARGEST_NUMBER: Final = Decimal(10) ** 8


def plausible_number(capability: str | None, number: Decimal) -> bool:
    """Whether `number` can be a real value of this capability (`None`: any other field)."""
    if not number.is_finite():
        return False
    if capability in _PLAUSIBLE_RANGE:
        low, high = _PLAUSIBLE_RANGE[capability]
        return low <= number <= high
    return abs(number) < _LARGEST_NUMBER


@dataclass(frozen=True)
class Reading:
    capability: str
    number: Decimal | None
    text: str | None
    measured_at: datetime


def _measured_at(value: object, received_at: datetime) -> datetime:
    if not isinstance(value, str):
        return received_at
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return received_at
    if moment.tzinfo is None:
        # Zigbee2MQTT can be configured to send local time without a timezone. Such a
        # value cannot be converted to UTC -- we do not know the zone. Interpreting it
        # as UTC would mean being off by two hours in summer, and a reading with a
        # wrong timestamp is worse than one with the imprecise but correct receipt
        # time: fault detection depends on it, and it decides based on exactly this
        # age.
        return received_at
    try:
        measured = moment.astimezone(UTC).replace(tzinfo=None)
    except OverflowError:
        # e.g. 9999-12-31T23:59:59-05:00 does not fit into UTC.
        return received_at
    if measured - received_at > FUTURE_TOLERANCE:
        # A timestamp from the future would outrank every later, correct reading.
        return received_at
    return measured


def _value(value: object) -> tuple[Decimal | None, str | None] | None:
    if value is None or isinstance(value, (dict, list)):
        return None
    if isinstance(value, bool):
        return None, "true" if value else "false"
    if isinstance(value, Decimal):
        return value, None
    if isinstance(value, str):
        return None, value
    # Practically unreachable: `json.loads(..., parse_float=Decimal, parse_int=Decimal)`
    # only ever produces the types handled above. This line stays as a fallback in
    # case the parsing is ever called without these parsers -- a test for it would
    # have to bypass the parser and would only be testing itself.
    return None  # pragma: no cover


def readings_from_payload(
    payload: str | bytes, received_at: datetime
) -> list[Reading]:
    """Tolerantly parses the known fields of a Zigbee2MQTT state message."""
    try:
        data = json.loads(payload, parse_float=Decimal, parse_int=Decimal)
    except (json.JSONDecodeError, UnicodeDecodeError, TypeError):
        log.warning("Zigbee2MQTT-Nutzlast ist kein gueltiges JSON")
        return []

    if not isinstance(data, dict):
        # Valid JSON, but not a state message -- e.g. a list or a bare value. This
        # happens on foreign topics and is not a fault of this device.
        return []

    measured_at = _measured_at(data.get("last_seen"), received_at)
    readings: list[Reading] = []
    for field, raw_value in data.items():
        capability = FIELD_TO_CAPABILITY.get(field)
        if capability is None:
            continue
        value = _value(raw_value)
        if value is None:
            continue
        number, text = value
        if number is not None and not plausible_number(capability, number):
            log.warning("Unplausibler Messwert verworfen", extra={"feld": field})
            continue
        readings.append(Reading(capability, number, text, measured_at))
    return readings
