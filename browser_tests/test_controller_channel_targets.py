"""„Bediengeräte“: Fehlgriff abgelehnt, Altbestand gemeldet, Kanal ohne Platz sichtbar.

Karte 1EBA8B21. Ende zu Ende im echten Browser gegen den Live-Server.
Bilder entstehen nur mit `THERMOCTL_SHOT_DIR`.

Aufruf: `pytest -c browser_tests/pytest.ini browser_tests/test_controller_channel_targets.py`.
"""
# ruff: noqa: E501

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace

import pytest
from playwright.sync_api import Browser, expect
from sqlalchemy import delete, select

from browser_tests.live_server import LiveServer, _live_server
from browser_tests.seed import (
    create_login_user,
    create_schedule_zone,
    create_temperature_device,
)
from browser_tests.test_display_channel import _no_sideways_scroll, _open
from browser_tests.test_zigbee_map import Scheme, _shot
from tests.helpers import create_device, role, zone_mit_fuehler
from tests.test_ui_api_devices import _with
from thermoctl.db.models.device import ControllerChannel, DeviceProperty, ZoneDevice
from thermoctl.db.models.lookup import ChannelKind

pytestmark = pytest.mark.browser


READER = ("leserin", "nur-lesen-im-browsertest")


@dataclass(frozen=True)
class Seeded:
    server: LiveServer
    zone_id: int
    sensor_id: int
    valve_id: int
    former_id: int


@pytest.fixture(scope="module")
def seeded() -> Iterator[Seeded]:
    with contextmanager(_live_server)("") as server:
        with server.session() as db:
            zone = create_schedule_zone(db, "Bad")
            sensor = create_temperature_device(db, "Thermometer Flur")
            zone_mit_fuehler(db, zone, sensor)
            valve = _with(db, create_device(db, "Heizkörperthermostat Bad"), "thermostat")
            former = create_device(db, "Wandanzeige Flur (alt)")
            for device, name in ((valve, "external_measured_room_sensor"), (valve, "occupied_heating_setpoint"), (former, "remote_temperature")):
                db.add(DeviceProperty(
                    device_id=device.id, name=name, value_type="numeric", unit="°C",
                    is_readable=False, is_writable=True,
                ))
            for device, code in ((valve, "controller"), (former, "actuator")):
                db.add(ZoneDevice(zone_id=zone.id, device_id=device.id, device_role_id=role(db, code).id))
            create_login_user(db, READER[0], READER[1], [("device.read", None)])
            db.commit()
            yield Seeded(server, zone.id, sensor.id, valve.id, former.id)


def _reset(s: Seeded) -> None:
    """Der Bestand von früher: ein Fehlgriff am Thermostat und ein Kanal ohne Platz."""
    with s.server.session() as db:
        db.execute(delete(ControllerChannel))
        kinds = {code: i for code, i in db.execute(select(ChannelKind.code, ChannelKind.id))}
        db.add(ControllerChannel(
            device_id=s.valve_id, property_name="occupied_heating_setpoint", direction="write",
            kind_id=kinds["zone_setpoint"], zone_id=s.zone_id,
        ))
        db.add(ControllerChannel(
            device_id=s.former_id, property_name="remote_temperature", direction="write",
            kind_id=kinds["sensor_temperature"], source_device_id=s.sensor_id,
        ))
        db.commit()


@pytest.mark.parametrize(
    ("scheme", "width"), [("light", 1280), ("dark", 1280), ("light", 390), ("dark", 390)]
)
def test_wrong_channels_are_refused_reported_and_removable(
    browser: Browser, seeded: Seeded, scheme: Scheme, width: int
) -> None:
    _reset(seeded)
    page = _open(browser, seeded.server, scheme, width)
    page.goto("/app/geraete/bediengeraete")

    orphaned = page.get_by_test_id("orphaned")
    expect(orphaned).to_contain_text("Wandanzeige Flur (alt) · remote_temperature")
    expect(orphaned).to_contain_text("Nicht gesendet: Wandanzeige Flur (alt) ist in Zone „Bad“ als Aktor eingetragen")
    expect(orphaned).to_contain_text("Ausweg:")
    _no_sideways_scroll(page)
    _shot(page, scheme, width, "kanal-ohne-platz",
          "Seite „Bediengeräte“, oben – ein gespeicherter Kanal ohne Platz wird genannt, mit Grund und „Kanal entfernen“.", orphaned)

    fields = page.get_by_test_id("channel-write")
    old = fields.filter(has_text="occupied_heating_setpoint")
    expect(old.get_by_test_id("channel-note")).to_contain_text("Nicht gesendet: Das Gerät hat ein Ventil")
    _shot(page, scheme, width, "altbestand-gemeldet",
          "Thermostat auf „Bediengeräte“ – der früher angelegte Kanal bleibt, wird aber nicht gesendet und sagt warum.", old, block="center")

    new = fields.filter(has_text="external_measured_room_sensor")
    # Nur die Felder der gewählten Quelle stehen da (Runde 3 Karte 4214B981): kein Raum beim Fühler.
    selects = new.get_by_role("combobox")  # Quelle, dann Quellgerät (der Raum gehört nur zu Zonenwerten)
    selects.nth(0).select_option("sensor_temperature")
    expect(selects).to_have_count(2)
    selects.nth(1).select_option(str(seeded.sensor_id))
    new.get_by_role("button", name="Speichern").click()
    expect(new).to_contain_text("Das Gerät hat ein Ventil, einen Stellantrieb oder ein Relais")
    _no_sideways_scroll(page)
    _shot(page, scheme, width, "fehlgriff-abgelehnt",
          "Fühlerwert an ein Thermostat speichern – wird abgelehnt, mit Begründung unter dem Feld.", new, block="center")

    old.get_by_role("button", name="Kanal entfernen").click()
    expect(old).to_contain_text("Kanal entfernt.")
    expect(old.get_by_test_id("channel-note")).to_have_count(0)
    expect(old.get_by_role("combobox").nth(0)).to_have_value("")
    _shot(page, scheme, width, "altbestand-entfernt",
          "Nach „Kanal entfernen“ – Hinweis weg, Feld wieder „Nicht belegt“.", old, block="center")

    orphaned.get_by_role("button", name="Kanal entfernen").click()
    expect(page.get_by_text("Kanal entfernt.").first).to_be_visible()
    expect(page.get_by_test_id("orphaned")).to_have_count(0)
    with seeded.server.session() as db:
        assert db.scalar(select(ControllerChannel.id)) is None
    page.context.close()


@pytest.mark.parametrize(
    ("scheme", "width"), [("light", 1280), ("dark", 1280), ("light", 390), ("dark", 390)]
)
def test_without_the_right_to_manage_the_page_says_why_nothing_can_be_removed(
    browser: Browser, seeded: Seeded, scheme: Scheme, width: int
) -> None:
    _reset(seeded)
    reader = replace(seeded.server, admin_username=READER[0], admin_password=READER[1])
    page = _open(browser, reader, scheme, width)
    page.goto("/app/geraete/bediengeraete")

    orphaned = page.get_by_test_id("orphaned")
    expect(orphaned).to_contain_text("Nur Ansicht – zum Entfernen fehlt das Recht")
    expect(page.get_by_role("button", name="Kanal entfernen")).to_have_count(0)
    _no_sideways_scroll(page)
    _shot(page, scheme, width, "ohne-recht",
          "Konto ohne „Geräte verwalten“ – Kanal ohne Platz wird gezeigt, statt des Knopfs steht der Grund.", orphaned)
    page.context.close()
