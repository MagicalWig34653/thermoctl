"""The MQTT topic contract of thermoctl, as pure functions (Entflechten L3, B8).

The zone's stable database id lives in the topic; the changeable display name, which
may contain spaces or umlauts, stays in the payload. State and command sit in separate
subtrees. This way a subscription to ``zustand/#`` never catches a command, and state
topics need no ambiguous ``/get`` suffix.

Moved here unchanged from `integrations/mqtt/publication.py`, which keeps the Home
Assistant discovery payloads built on these topics. The production MQTT service, the
discovery and the Homebridge page (`domain/interfaces.py`) all read the topics from
here, so the page and the wire can never disagree -- and the domain no longer imports
the integration to know them.
"""

import re
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class StateTopics:
    """The individually subscribable state values of a zone."""

    current_temperature: str
    setpoint: str
    operating_mode: str
    sensor_state: str
    would_heat: str
    last_switch: str
    next_switch: str
    # Whether a running override currently applies -- a boost counts, since it is
    # one (`domain/remote_control.py::boost`). Without this, whoever sees the
    # "Übersteuerung aufheben" button in Home Assistant has no way to tell whether
    # there is anything for it to do before pressing it.
    override_active: str
    # Virtual contact, reported immediately on detection and independent
    # of the effective window state used by the controller.
    window_open_by_temperature: str


@dataclass(frozen=True)
class CommandTopics:
    """The commands of a zone, kept separate from state subscriptions."""

    setpoint: str
    # For bridges with a wheel (Matter): a temporary override, not the mode's
    # temperature. Deliberately absent from the Home Assistant discovery, which keeps
    # using `setpoint`.
    temporary_setpoint: str
    operating_mode: str
    boost: str
    cancel_override: str


@dataclass(frozen=True)
class FaultNoticeTopics:
    """State and attributes of the zone's persistent problem entity."""

    state: str
    attributes: str


def prefix_of(prefix: str) -> str:
    cleaned = prefix.strip("/")
    if not cleaned or any(character in cleaned for character in ("+", "#", "\0")):
        raise ValueError("Das MQTT-Präfix muss gültig sein und darf keine Wildcards enthalten")
    return cleaned


def zone_base(zone_id: int, prefix: str) -> str:
    if zone_id < 1:
        raise ValueError("Die Zonenkennung muss größer als null sein")
    return f"{prefix_of(prefix)}/zones/{zone_id}"


def states_topics(zone_id: int, prefix: str = "thermoctl") -> StateTopics:
    """Builds all state topics of a zone."""
    base = f"{zone_base(zone_id, prefix)}/state"
    return StateTopics(
        current_temperature=f"{base}/current_temperature",
        setpoint=f"{base}/setpoint",
        operating_mode=f"{base}/operating_mode",
        sensor_state=f"{base}/sensor_state",
        would_heat=f"{base}/would_heat",
        last_switch=f"{base}/last_switch",
        next_switch=f"{base}/next_switch",
        override_active=f"{base}/override_active",
        window_open_by_temperature=f"{base}/window_open_by_temperature",
    )


def command_topics(zone_id: int, prefix: str = "thermoctl") -> CommandTopics:
    """Builds the separate command topics of a zone."""
    base = f"{zone_base(zone_id, prefix)}/command"
    return CommandTopics(
        setpoint=f"{base}/setpoint",
        temporary_setpoint=f"{base}/temporary_setpoint",
        operating_mode=f"{base}/operating_mode",
        boost=f"{base}/boost",
        cancel_override=f"{base}/cancel_override",
    )


def fault_notice_topics(
    zone_id: int, prefix: str = "thermoctl"
) -> FaultNoticeTopics:
    """Builds the topics of a zone's sensor-fault notice."""
    base = f"{zone_base(zone_id, prefix)}/state/sensor_fault"
    return FaultNoticeTopics(state=base, attributes=f"{base}/attributes")


def window_alarm_topics(zone_id: int, prefix: str = "thermoctl") -> FaultNoticeTopics:
    """Builds the topics of a zone's window-forgotten notice.

    Its own topic (`window_alarm`, not `sensor_fault`), because unlike
    `sensor_stuck` this condition can hold at the same time as a perfectly good
    sensor reading -- the two must not share one Home Assistant entity.
    """
    base = f"{zone_base(zone_id, prefix)}/state/window_alarm"
    return FaultNoticeTopics(state=base, attributes=f"{base}/attributes")


def outdoor_topic(prefix: str = "thermoctl") -> str:
    """The plant-wide outdoor temperature -- one topic, not one per zone."""
    return f"{prefix_of(prefix)}/state/outdoor_temperature"


def mode_topics(zone_id: int, mode_id: int, prefix: str = "thermoctl") -> tuple[str, str]:
    """State and command for the setpoint of **one** mode of this zone."""
    if mode_id < 1:
        raise ValueError("Die Moduskennung muss größer als null sein")
    base = zone_base(zone_id, prefix)
    return (f"{base}/state/mode/{mode_id}", f"{base}/command/mode/{mode_id}")


def parameter_topics(zone_id: int, name: str, prefix: str = "thermoctl") -> tuple[str, str]:
    """State and command for **one** control parameter of this zone."""
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name):
        raise ValueError(f"Kein gültiger Parametername: {name!r}")
    base = zone_base(zone_id, prefix)
    return (f"{base}/state/parameter/{name}", f"{base}/command/parameter/{name}")


def armed_topic(prefix: str = "thermoctl") -> str:
    """The persisted first control latch -- not a statement about actuator output.

    Up until this point the dry run lived in the *name* of every zone. That was clearly
    visible and wrong for exactly that reason: Home Assistant derives the entity id
    from the name the first time it appears, and a zone that first showed up during the
    dry run was then called `climate.thermoctl_zone_1_trockenlauf` forever. The
    operating state belongs in its own entity, not in the name of a different one.
    """
    return f"{prefix_of(prefix)}/state/armed"


def availability_topic(prefix: str = "thermoctl") -> str:
    """Builds the service's shared last-will topic."""
    return f"{prefix_of(prefix)}/availability"


def alle_topics(zone_id: int, prefix: str = "thermoctl") -> tuple[str, ...]:
    """Returns all zone-related topics for contract checks."""
    state = asdict(states_topics(zone_id, prefix)).values()
    command = asdict(command_topics(zone_id, prefix)).values()
    notices = asdict(fault_notice_topics(zone_id, prefix)).values()
    window_alarm = asdict(window_alarm_topics(zone_id, prefix)).values()
    return (*state, *command, *notices, *window_alarm)
