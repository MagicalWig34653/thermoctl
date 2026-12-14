"""Which Zigbee entries no longer stand for a device Zigbee2MQTT knows.

Devices are identified by their IEEE address (`services/ingest.py`). Rows from before
that, or rows whose name another device has taken over, are shown, never merged.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from thermoctl.db.models.device import Device
from thermoctl.db.models.lookup import Integration

_EXTERNAL_SUFFIX = " (extern)"


def identity_hints(session: Session) -> dict[int, str]:
    """Device id -> what an operator should know about this entry."""
    devices = list(session.scalars(
        select(Device)
        .join(Integration, Integration.id == Device.integration_id)
        .where(Integration.code == "zigbee2mqtt", Device.is_group.is_(False))
        .order_by(Device.id)
    ))
    by_address = {
        (d.is_external_zigbee, d.ieee_address): d for d in devices if d.ieee_address is not None
    }
    # No address at all: no device list yet since the update, so nothing can be said.
    listed = {external for external, _ in by_address}
    hints: dict[int, str] = {}
    for device in devices:
        moved = device.external_id.startswith(f"~{device.id}~")
        if device.is_external_zigbee not in listed or (device.ieee_address and not moved):
            continue
        name = device.display_name.removesuffix(_EXTERNAL_SUFFIX)
        # An entry named after its own address: that proves the two are one device.
        twin = by_address.get((device.is_external_zigbee, name))
        if twin is not None and twin is not device:
            hints[device.id] = (
                f"Doppeleintrag: Dasselbe Gerät steht jetzt als „{twin.display_name}“ in der "
                "Liste. Es wird nichts automatisch zusammengeführt."
            )
            hints[twin.id] = f"Doppeleintrag mit „{device.display_name}“ (alter Name)."
            continue
        hints[device.id] = (
            "Dieser Eintrag steht nicht mehr in der Geräteliste von Zigbee2MQTT (umbenannt oder "
            "entfernt); Befehle an ihn kommen nicht an. Falls umbenannt: Das Gerät in "
            f"Zigbee2MQTT einmal auf „{name}“ zurückbenennen und danach neu, dann bleiben Raum "
            "und Verlauf."
        )
    return hints
