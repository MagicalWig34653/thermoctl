"""„Bediengeräte“: Fehlgriff abgelehnt, Altbestand gemeldet, Kanal ohne Platz sichtbar.

Karte 1EBA8B21. Ende zu Ende im echten Browser gegen den Live-Server.
Bilder entstehen nur mit `THERMOCTL_SHOT_DIR`.

Aufruf: `pytest -c browser_tests/pytest.ini browser_tests/test_controller_channel_targets.py`.
"""
# ruff: noqa: E501

from __future__ import annotations

import re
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
            for device, name in (
                (valve, "external_measured_room_sensor"),
                (valve, "occupied_heating_setpoint"),
                (former, "remote_temperature"),
            ):
                db.add(
                    DeviceProperty(
                        device_id=device.id,
                        name=name,
                        value_type="numeric",
                        unit="°C",
                        is_readable=False,
                        is_writable=True,
                    )
                )
            db.add(
                DeviceProperty(
                    device_id=former.id,
                    name="local_setpoint",
                    value_type="numeric",
                    unit="°C",
                    is_readable=True,
                    is_writable=False,
                )
            )
            for device, code in ((valve, "controller"), (former, "actuator")):
                db.add(
                    ZoneDevice(
                        zone_id=zone.id, device_id=device.id, device_role_id=role(db, code).id
                    )
                )
            create_login_user(db, READER[0], READER[1], [("device.read", None)])
            db.commit()
            yield Seeded(server, zone.id, sensor.id, valve.id, former.id)


def _reset(s: Seeded) -> None:
    """Der Bestand von früher: ein Fehlgriff am Thermostat und ein Kanal ohne Platz."""
    with s.server.session() as db:
        db.execute(delete(ControllerChannel))
        kinds = {code: i for code, i in db.execute(select(ChannelKind.code, ChannelKind.id))}
        db.add(
            ControllerChannel(
                device_id=s.valve_id,
                property_name="occupied_heating_setpoint",
                direction="write",
                kind_id=kinds["zone_setpoint"],
                zone_id=s.zone_id,
            )
        )
        db.add(
            ControllerChannel(
                device_id=s.former_id,
                property_name="remote_temperature",
                direction="write",
                kind_id=kinds["sensor_temperature"],
                source_device_id=s.sensor_id,
            )
        )
        db.add(
            ControllerChannel(
                device_id=s.former_id,
                property_name="local_setpoint",
                direction="read",
                kind_id=kinds["zone_setpoint"],
                zone_id=s.zone_id,
            )
        )
        db.commit()


@pytest.mark.parametrize(
    ("scheme", "width"), [("light", 1280), ("dark", 1280), ("light", 390), ("dark", 390)]
)
def test_wrong_channels_are_refused_reported_and_removable(
    browser: Browser, seeded: Seeded, scheme: Scheme, width: int
) -> None:
    _reset(seeded)
    page = _open(browser, seeded.server, scheme, width)
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto("/app/geraete/bediengeraete")
    dialog = page.get_by_role("dialog")
    valve = "Bediengeräte → Heizkörperthermostat Bad: "

    orphaned = page.get_by_test_id("orphaned")
    expect(orphaned).to_contain_text("Wandanzeige Flur (alt) · Anzeige: Temperatur")
    expect(orphaned).to_contain_text("Feldname am Gerät: remote_temperature")
    # Stelle und Ausweg nennt der Grund selbst (Karte 4214B981, B4) -- ein Ausweg, nicht zwei.
    expect(orphaned).to_contain_text(
        "Nicht gesendet: Wandanzeige Flur (alt) ist in Zone „Bad“ als Aktor eingetragen"
    )
    expect(orphaned).to_contain_text(
        "Ausweg: Unter „Geräte & Zuordnung“ bei „Wandanzeige Flur (alt)“ die Rolle Aktor in Zone „Bad“ entfernen"
    )
    expect(orphaned).to_contain_text("wirkt wieder, sobald")
    _no_sideways_scroll(page)
    _shot(
        page,
        scheme,
        width,
        "kanal-ohne-platz",
        "Bediengeräte, oben – gespeicherte Kanäle ohne Gerätefeld (ein Schreib-, ein Lesekanal) mit deutschem Namen und nächstem Schritt.",
        orphaned,
    )

    fields = page.get_by_test_id("channel-write")
    old = fields.filter(has_text="occupied_heating_setpoint")
    expect(old.get_by_test_id("channel-note")).to_contain_text(
        "Nicht gesendet: Das Gerät hat ein Ventil"
    )
    expect(old.get_by_role("button", name="Speichern")).to_be_disabled()
    _shot(
        page,
        scheme,
        width,
        "altbestand-gemeldet",
        valve + "der alte Kanal wird nicht gesendet, sagt warum und was zu tun ist.",
        old,
        block="center",
    )

    new = fields.filter(has_text="external_measured_room_sensor")
    kind = new.locator("select").first  # bleibt derselbe, auch als Listenfeld dargestellt
    expect(kind.locator("option")).to_have_text(["Nicht belegt", re.compile("Fest")])
    expect(new.get_by_test_id("write-hint")).to_contain_text("Möglich bleibt „Fester Wert“")
    expect(new.get_by_test_id("unsaved")).to_have_count(0)
    # Die aufgeklappte Liste zeichnet das Betriebssystem, sie erscheint auf keinem Bild:
    # nur für die Aufnahme als Listenfeld darstellen.
    kind.evaluate("e => { e.size = e.options.length; e.style.height = 'auto'; }")
    _shot(
        page,
        scheme,
        width,
        "auswahl",
        valve
        + "alle Einträge unter „Quelle“ (für das Bild als Liste dargestellt), darunter der Grund.",
        new,
        block="center",
    )
    kind.evaluate("e => { e.removeAttribute('size'); e.style.height = ''; }")
    # Derselbe Feldname wie in der Liste oben.
    expect(new).to_contain_text("Raumtemperatur von außen")

    kind.select_option("fixed")
    # Ohne Zahl ist „Speichern“ gesperrt (Karte 4214B981, B5); die Sperre des Servers bleibt.
    save = new.get_by_role("button", name="Speichern")
    expect(save).to_be_disabled()
    expect(new.get_by_test_id("fixed-missing")).to_have_text(
        "Trage eine feste Zahl ein, dann lässt sich speichern."
    )
    # Was der Server ablehnt, zeigt die Seite weiter am Feld: hier keine Zahl.
    new.get_by_label("Feste Zahl").fill("warm")
    save.click()
    expect(new).to_contain_text("Bitte eine Zahl angeben.")
    expect(new.get_by_test_id("unsaved")).to_contain_text("Gespeichert ist: Nicht belegt")
    _no_sideways_scroll(page)
    _shot(
        page,
        scheme,
        width,
        "ablehnung",
        valve
        + "abgelehntes Speichern („warm“ ist keine Zahl) – Grund und „Noch nicht gespeichert“.",
        new,
        block="center",
    )

    old.get_by_role("button", name="Kanal entfernen").click()
    expect(dialog).to_contain_text("Kanal an „Heizkörperthermostat Bad“ entfernen?")
    _shot(page, scheme, width, "rueckfrage", valve + "„Kanal entfernen“ fragt zuerst nach.", dialog)
    dialog.get_by_role("button", name="Abbrechen").click()
    expect(old.get_by_test_id("channel-note")).to_have_count(1)
    old.get_by_role("button", name="Kanal entfernen").click()
    dialog.get_by_role("button", name="Kanal entfernen").click()
    expect(old).to_contain_text("Kanal entfernt.")
    expect(old.get_by_test_id("channel-note")).to_have_count(0)
    expect(old.get_by_role("combobox").nth(0)).to_have_value("")
    _shot(
        page,
        scheme,
        width,
        "altbestand-entfernt",
        valve + "nach der Bestätigung – Hinweis weg, Feld wieder „Nicht belegt“.",
        old,
        block="center",
    )
    # Befund 1: Die rote Meldung ist durch die andere Aktion weg, der Stand bleibt kenntlich.
    # (Die abgelehnte Zahl „warm“ löste weiter oben „Bitte eine Zahl angeben.“ aus.)
    expect(new).not_to_contain_text("Bitte eine Zahl angeben.")
    expect(new.get_by_test_id("unsaved")).to_be_visible()
    _shot(
        page,
        scheme,
        width,
        "danach-nicht-gespeichert",
        valve
        + "nach einer anderen Aktion bleibt sichtbar, dass diese Auswahl nicht gespeichert ist.",
        new,
        block="center",
    )

    reading = page.get_by_test_id("orphan").filter(has_text="local_setpoint")
    expect(reading).to_contain_text("Weiteres Gerätefeld")
    reading.get_by_role("button", name="Kanal entfernen").click()
    expect(dialog).to_contain_text("auch wenn es den Wert wieder meldet")
    _shot(
        page,
        scheme,
        width,
        "rueckfrage-lesekanal",
        "Bediengeräte → Wandanzeige Flur (alt): Rückfrage beim Lesekanal, der noch wirken könnte.",
        dialog,
    )
    dialog.get_by_role("button", name="Kanal entfernen").click()
    expect(page.get_by_test_id("orphan")).to_have_count(1)
    expect(page.get_by_text("Kanal entfernt.").first).to_be_visible()
    _shot(
        page,
        scheme,
        width,
        "ohne-platz-entfernt",
        "Bediengeräte, oben – Lesekanal von „Wandanzeige Flur (alt)“ entfernt, Erfolgsmeldung, ein Eintrag bleibt.",
        page.get_by_role("status").filter(has_text="Kanal entfernt.").first,
    )

    orphaned.get_by_role("button", name="Kanal entfernen").click()
    dialog.get_by_role("button", name="Kanal entfernen").click()
    expect(page.get_by_test_id("orphaned")).to_have_count(0)
    with seeded.server.session() as db:
        assert db.scalar(select(ControllerChannel.id)) is None

    new.get_by_label("Feste Zahl").fill("21")
    new.get_by_role("button", name="Speichern").click()
    expect(new).to_contain_text("Gespeichert.")
    expect(new.get_by_test_id("unsaved")).to_have_count(0)
    expect(new.get_by_role("button", name="Speichern")).to_be_disabled()
    _shot(
        page,
        scheme,
        width,
        "gespeichert",
        valve
        + "„Fester Wert“ mit Zahl gespeichert – Erfolgsmeldung, kein „Noch nicht gespeichert“.",
        new,
        block="center",
    )
    assert errors == []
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
    _shot(
        page,
        scheme,
        width,
        "ohne-recht",
        "Konto ohne „Geräte verwalten“ – Gespeicherte Kanäle ohne passendes Gerätefeld: statt „Kanal entfernen“ steht der Grund.",
        orphaned,
    )
    page.context.close()
