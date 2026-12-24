"""Water meters from the radio board "zaehlerfunk": its MQTT messages as `MeterReading`.

The board decrypts the radio telegrams itself; thermoctl only receives. Kind and unit of a
meter are not part of its value message, only of the Home Assistant announcement, so both
are read. The German texts of the board are translated here and nowhere else.

After a new connection, and after a meter was renamed, the board repeats its last value,
however old, as an ordinary message. It announces the meter right before, so the first
live value after an announcement is of unknown age. A retained announcement counts as well:
after a broker restart the board may announce before thermoctl listens. A value that happens
to be fresh is passed over too; the counter is cumulative and the next one follows.
"""

import json
import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from thermoctl.domain.metering import MeterReading

SOURCE = "mqtt"
# The announcements come first: a broker redelivers retained messages per subscription,
# so the kind of a meter is usually known before its value arrives.
SUBSCRIPTIONS = ("homeassistant/sensor/+/total/config", "zaehlerfunk/+")

_STATUS_TOPIC = "zaehlerfunk/status"
_VALUES = re.compile(r"zaehlerfunk/([0-9A-F]{8})")
_ANNOUNCEMENT = re.compile(r"homeassistant/sensor/zaehlerfunk_([0-9A-F]{8})/total/config")
# Water only; anything else the board knows is not offered.
_KINDS = {"Kaltwasser": "cold_water", "Warmwasser": "hot_water"}
_UNITS = {"m³": "m3"}
_FAULTS = {
    "Kein Durchfluss": "no_flow",
    "Batterie schwach": "battery_low",
    "Zähler meldet eine Störung": "meter_fault",
}
# What fits into the stored counter values.
_LIMIT = Decimal(10) ** 11
_MAX_KNOWN = 128


@dataclass(frozen=True)
class ReceiverStatus:
    online: bool


@dataclass(frozen=True)
class MeterGone:
    """The board no longer reports this meter."""

    external_id: str


def is_meter_topic(topic: str) -> bool:
    return topic.startswith("zaehlerfunk/") or (
        topic.startswith("homeassistant/sensor/") and topic.endswith("/total/config")
    )


def _object(payload: bytes) -> dict[str, Any]:
    try:
        data = json.loads(payload, parse_float=Decimal, parse_int=Decimal)
    except (ValueError, ArithmeticError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def _amount(value: Any) -> Decimal | None:
    # NaN and Infinity arrive as floats and are refused with everything else.
    if isinstance(value, Decimal) and 0 <= value < _LIMIT:
        return value
    return None


def _signal(value: Any) -> int | None:
    if isinstance(value, Decimal) and -200 <= value <= 100 and value == int(value):
        return int(value)
    return None


class MeterRadio:
    """Remembers what the board announced, in memory."""

    def __init__(self) -> None:
        self._kinds: dict[str, tuple[str, str]] = {}
        # Announced: the next live value may be a repetition.
        self._repeating: set[str] = set()

    def read(
        self, topic: str, payload: bytes, received_at: datetime | None
    ) -> MeterReading | ReceiverStatus | MeterGone | None:
        """`received_at` is None for a retained message. Unusable messages give None."""
        if topic == _STATUS_TOPIC:
            if payload in (b"online", b"offline"):
                return ReceiverStatus(online=payload == b"online")
            return None
        if match := _ANNOUNCEMENT.fullmatch(topic):
            self._announced(match[1], _object(payload))
            if match[1] in self._kinds:
                self._repeating.add(match[1])
            return None
        match = _VALUES.fullmatch(topic)
        if match is None:
            return None
        number = match[1]
        if number in self._repeating and received_at is not None:
            self._repeating.discard(number)
            received_at = None
        if not payload:
            self._kinds.pop(number, None)
            self._repeating.discard(number)
            return MeterGone(number)
        data = _object(payload)
        total = _amount(data.get("total"))
        known = self._kinds.get(number)
        if total is None or known is None:
            return None
        state = data.get("state")
        return MeterReading(
            source=SOURCE,
            external_id=number,
            kind=known[0],
            unit=known[1],
            value=total,
            received_at=received_at,
            month_end_value=_amount(data.get("month")),
            flow=_amount(data.get("flow")),
            fault=_FAULTS.get(state) if isinstance(state, str) else None,
            signal=_signal(data.get("signal")),
        )

    def _announced(self, number: str, data: dict[str, Any]) -> None:
        device = data.get("device")
        model = device.get("model") if isinstance(device, dict) else None
        unit = data.get("unit_of_measurement")
        if (
            isinstance(model, str)
            and isinstance(unit, str)
            and model in _KINDS
            and unit in _UNITS
            and (number in self._kinds or len(self._kinds) < _MAX_KNOWN)
        ):
            self._kinds[number] = (_KINDS[model], _UNITS[unit])
        else:
            self._kinds.pop(number, None)
            self._repeating.discard(number)
