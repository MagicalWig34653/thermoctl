"""Zigbee-Geräte werden an der IEEE-Adresse erkannt, nicht am Z2M-Namen (Karte AFB93230).

Gemeldeter Fall: Sonoff-Display in Zigbee2MQTT umbenannt, thermoctl legte ein zweites Gerät
an; Raumrolle, Anzeigekanal und Verlauf blieben am alten, die Befehle gingen ins Leere.
"""

import json
from collections.abc import Iterator
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.helpers import capability, create_zone, integration, role
from thermoctl.db.models.device import (
    ControllerBinding,
    ControllerChannel,
    Device,
    ZoneDevice,
    ZoneTemperatureSource,
)
from thermoctl.db.models.measurement import Measurement
from thermoctl.domain.zigbee_identity import identity_hints
from thermoctl.integrations.mqtt.zigbee2mqtt import namespaced_device_id
from thermoctl.services.ingest import process_message

NOW = datetime(2026, 12, 14, 12, 0)
BASE = "z2m"
IEEE = "0x00124b0029a1b2c3"
OTHER = "0x00124b00ffffffff"

EXPOSES = [
    {"type": "numeric", "property": "temperature", "access": 1},
    {
        "type": "enum", "property": "remote_sensors_state", "access": 3,
        "values": ["enable", "disable"],
    },
    {"type": "numeric", "property": "remote_temperature", "access": 3},
]


@pytest.fixture(autouse=True)
def _lookups(session: Session) -> Iterator[None]:
    integration(session)
    capability(session, "temperature")
    capability(session, "sensor")
    yield


def _list(
    session: Session, *entries: tuple[str, str | None], minute: int = 0, **kwargs: object
) -> None:
    payload = [
        {
            "friendly_name": name,
            **({"ieee_address": ieee} if ieee else {}),
            "definition": {"model": "SNZB-02WD", "exposes": EXPOSES},
        }
        for name, ieee in entries
    ]
    process_message(
        session, f"{BASE}/bridge/devices", json.dumps(payload).encode(), base=BASE,
        received_at=NOW + timedelta(minutes=minute), **kwargs,  # type: ignore[arg-type]
    )
    session.flush()


def _report(session: Session, name: str, value: float = 21.0, minute: int = 1) -> None:
    process_message(
        session, f"{BASE}/{name}", json.dumps({"temperature": value}).encode(), base=BASE,
        received_at=NOW + timedelta(minutes=minute),
    )
    session.flush()


def _by_name(session: Session, external_id: str) -> Device:
    return session.scalars(select(Device).where(Device.external_id == external_id)).one()


def _count(session: Session) -> int:
    return len(session.scalars(select(Device)).all())


def _assign(session: Session, device: Device) -> int:
    zone = create_zone(session, f"raum-{device.id}")
    session.add(ZoneDevice(
        zone_id=zone.id, device_id=device.id, device_role_id=role(session, "controller").id,
    ))
    session.add(ZoneTemperatureSource(zone_id=zone.id, device_id=device.id, sort_order=0))
    session.flush()
    return zone.id


def _zones(session: Session, device_id: int) -> list[int]:
    return list(session.scalars(
        select(ZoneDevice.zone_id).where(ZoneDevice.device_id == device_id)
    ))


def _values(session: Session, device_id: int) -> list[Decimal | None]:
    return list(session.scalars(
        select(Measurement.value_numeric).where(Measurement.device_id == device_id)
        .order_by(Measurement.measured_at)
    ))


def test_the_address_is_stored(session: Session) -> None:
    _list(session, ("Display", IEEE))

    assert _by_name(session, "Display").ieee_address == IEEE


def test_a_rename_keeps_the_room_role_and_history(session: Session) -> None:
    _list(session, ("Display", IEEE))
    _report(session, "Display", 20.0)
    device = _by_name(session, "Display")
    zone_id = _assign(session, device)

    _list(session, ("Bad Display", IEEE), minute=2)
    _report(session, "Bad Display", 22.0, minute=3)

    assert _count(session) == 1
    assert device.external_id == "Bad Display"
    assert device.display_name == "Bad Display"
    assert _zones(session, device.id) == [zone_id]
    assert _values(session, device.id) == [Decimal("20"), Decimal("22")]
    assert identity_hints(session) == {}


def test_a_state_message_overtaking_the_device_list_does_not_split_the_device(
    session: Session,
) -> None:
    _list(session, ("Display", IEEE))
    device = _by_name(session, "Display")
    zone_id = _assign(session, device)

    _report(session, "Bad Display", 22.0)  # vor der neuen Geräteliste
    _list(session, ("Bad Display", IEEE), minute=2)

    assert _count(session) == 1
    assert _by_name(session, "Bad Display").id == device.id
    assert _zones(session, device.id) == [zone_id]
    assert _values(session, device.id) == [Decimal("22")]


def _before_the_update(session: Session) -> None:
    """Zeilen aus der Vorgängerversion: beschrieben, aber ohne gespeicherte Adresse."""
    for device in session.scalars(select(Device)):
        device.ieee_address = None
    session.flush()


def _existing_duplicate(session: Session) -> tuple[Device, Device, int]:
    """Stand vor dem Update: alter Eintrag mit Raum, neuer unter neuem Namen, beide ohne Adresse."""
    _list(session, ("Display", IEEE))
    old = _by_name(session, "Display")
    zone_id = _assign(session, old)
    _report(session, "Display", 19.0)
    _before_the_update(session)
    _list(session, ("Bad Display", IEEE), minute=2)
    _report(session, "Bad Display", 23.0, minute=3)
    _before_the_update(session)
    return old, _by_name(session, "Bad Display"), zone_id


def test_an_existing_duplicate_is_shown_and_not_merged(session: Session) -> None:
    old, new, zone_id = _existing_duplicate(session)

    _list(session, ("Bad Display", IEEE), minute=4)

    assert _count(session) == 2
    assert _zones(session, old.id) == [zone_id]
    assert _zones(session, new.id) == []
    assert _values(session, old.id) == [Decimal("19")]
    hints = identity_hints(session)
    assert set(hints) == {old.id}
    assert "nicht mehr in der Geräteliste" in hints[old.id]


def test_renaming_the_duplicate_back_to_the_old_name_keeps_the_old_entry(session: Session) -> None:
    old, _new, zone_id = _existing_duplicate(session)
    _list(session, ("Bad Display", IEEE), minute=4)

    _list(session, ("Display", IEEE), minute=5)

    assert _count(session) == 1
    assert _by_name(session, "Display").id == old.id
    assert old.ieee_address == IEEE
    assert _zones(session, old.id) == [zone_id]
    assert _values(session, old.id) == [Decimal("19"), Decimal("23")]
    assert identity_hints(session) == {}


def test_an_old_entry_named_by_its_address_is_shown_as_duplicate(session: Session) -> None:
    _list(session, (IEEE, IEEE))  # ohne Namen aufgenommen, dann vor dem Update benannt
    old = _by_name(session, IEEE)
    _before_the_update(session)
    _list(session, ("Display", IEEE), minute=1)
    new = _by_name(session, "Display")
    _before_the_update(session)

    _list(session, ("Display", IEEE), minute=2)

    hints = identity_hints(session)
    assert "Doppeleintrag" in hints[old.id] and "„Display“" in hints[old.id]
    assert "Doppeleintrag" in hints[new.id] and f"„{IEEE}“" in hints[new.id]


def test_replaced_hardware_under_the_same_name_keeps_the_assignment(session: Session) -> None:
    _list(session, ("Display", IEEE))
    device = _by_name(session, "Display")
    zone_id = _assign(session, device)

    _list(session, ("Display", OTHER), minute=1)

    assert _count(session) == 1
    assert device.ieee_address == OTHER
    assert _zones(session, device.id) == [zone_id]


def test_replacement_hardware_joined_first_and_renamed_takes_over_the_role(
    session: Session,
) -> None:
    _list(session, ("Display", IEEE))
    device = _by_name(session, "Display")
    zone_id = _assign(session, device)
    _list(session, ("Display", IEEE), (OTHER, OTHER), minute=1)

    _list(session, ("Display", OTHER), minute=2)

    assert _count(session) == 1
    assert (device.ieee_address, _zones(session, device.id)) == (OTHER, [zone_id])


def test_swapped_names_follow_the_hardware(session: Session) -> None:
    _list(session, ("A", IEEE), ("B", OTHER))
    a, b = _by_name(session, "A"), _by_name(session, "B")
    zone_a, zone_b = _assign(session, a), _assign(session, b)

    _list(session, ("B", IEEE), ("A", OTHER), minute=1)

    assert _count(session) == 2
    assert (a.external_id, b.external_id) == ("B", "A")
    assert (_zones(session, a.id), _zones(session, b.id)) == ([zone_a], [zone_b])


def test_a_name_taken_over_by_another_known_device_never_redirects_its_commands(
    session: Session,
) -> None:
    _list(session, ("A", IEEE), ("B", OTHER))
    a, b = _by_name(session, "A"), _by_name(session, "B")
    _assign(session, a)
    _assign(session, b)

    _list(session, ("B", IEEE), minute=1)  # das bisherige „B“ ist aus Zigbee2MQTT entfernt

    assert a.external_id == "B"
    assert b.external_id != "B"
    assert "nicht mehr in der Geräteliste" in identity_hints(session)[b.id]


def test_channels_and_buttons_count_as_configuration(session: Session) -> None:
    from thermoctl.db.models.lookup import ChannelKind, ControllerCommand

    _list(session, ("Display", None))
    old = _by_name(session, "Display")
    kind = ChannelKind(code="sensor_temperature", label="x")
    command = ControllerCommand(code="boost", label="x")
    session.add_all([kind, command])
    session.flush()
    session.add(ControllerChannel(
        device_id=old.id, property_name="remote_temperature", direction="write", kind_id=kind.id,
    ))
    session.add(ControllerBinding(device_id=old.id, action_code="single", command_id=command.id))
    session.flush()
    _list(session, ("Bad Display", IEEE), minute=1)

    _list(session, ("Display", IEEE), minute=2)

    assert _count(session) == 1
    assert _by_name(session, "Display").id == old.id


def test_the_external_bridge_follows_a_rename_too(session: Session) -> None:
    kwargs = {"device_names": ("Display", "Bad Display"), "device_prefix": "ext/"}
    _list(session, ("Display", IEEE), **kwargs)
    device = session.scalars(select(Device)).one()
    zone_id = _assign(session, device)

    _list(session, ("Bad Display", IEEE), minute=1, **kwargs)

    assert _count(session) == 1
    assert device.external_id == namespaced_device_id("ext/", "Bad Display")
    assert device.display_name == "Bad Display (extern)"
    assert _zones(session, device.id) == [zone_id]


def test_the_local_and_external_bridge_stay_apart(session: Session) -> None:
    _list(session, ("Display", IEEE))

    _list(session, ("Bad Display", IEEE), minute=1, device_prefix="ext/")

    assert _count(session) == 2


def test_a_listed_device_without_a_description_is_never_taken_for_a_placeholder(
    session: Session,
) -> None:
    """Von Zigbee2MQTT nicht unterstützte Geräte haben weder Modell noch Merkmale."""
    def plain(*entries: tuple[str, str], minute: int) -> None:
        payload = json.dumps([{"friendly_name": n, "ieee_address": a} for n, a in entries])
        process_message(
            session, f"{BASE}/bridge/devices", payload.encode(), base=BASE,
            received_at=NOW + timedelta(minutes=minute),
        )
        session.flush()

    plain(("A", IEEE), ("B", OTHER), minute=0)
    a, b = _by_name(session, "A"), _by_name(session, "B")
    _report(session, "B", 18.0)

    plain(("B", IEEE), ("A", OTHER), minute=2)

    assert _count(session) == 2
    assert (_by_name(session, "B").id, _by_name(session, "A").id) == (a.id, b.id)
    assert _values(session, b.id) == [Decimal("18")]


def test_new_hardware_on_the_name_of_a_renamed_device_gets_its_own_entry(session: Session) -> None:
    """In einer Liste: „A“ heißt jetzt „B“, und neue Hardware heißt „A“."""
    _list(session, ("A", IEEE))
    device = _by_name(session, "A")
    zone_id = _assign(session, device)

    _list(session, ("A", OTHER), ("B", IEEE), minute=1)

    assert _count(session) == 2
    assert (device.external_id, _zones(session, device.id)) == ("B", [zone_id])
    newcomer = _by_name(session, "A")
    assert (newcomer.ieee_address, _zones(session, newcomer.id)) == (OTHER, [])
