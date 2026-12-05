"""SONOFF SNZB-02UL (E-Ink) bekommt in der Gerätekarte einen Fühler als Anzeigequelle.

Karte 4214B981. Ende zu Ende im echten Browser: Anmeldung, Gerätekarte (Liste und Karte),
`check` und `connect` kommen echt vom Live-Server; gespeichert werden Schreibkanäle
`remote_temperature` und `remote_humidity` am E-Ink, keine Rolle als Aktor.
Runde 2: Alltagsnamen der Anzeige-Eingänge, ehrliche Ablehnungen (technisches Feld,
Luftfeuchtigkeit an der Temperatur-Anzeige), Stand je Anzeigelinie, Seite „Bediengeräte“.
Bilder entstehen nur mit `THERMOCTL_SHOT_DIR` (Leiste „Hier prüfen: …“, Ziel gerahmt).

Aufruf: `pytest -c browser_tests/pytest.ini browser_tests/test_display_channel.py`.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

import pytest
from playwright.sync_api import Browser, Page, expect
from sqlalchemy import delete, select

from browser_tests.live_server import LiveServer, _live_server
from browser_tests.seed import create_schedule_zone, create_temperature_device
from browser_tests.test_zigbee_map import Scheme, _shot
from tests.helpers import capability, zone_mit_fuehler
from tests.test_display_channel_snzb02ul import _snzb
from tests.test_ui_api_devices import _with
from thermoctl.db.base import utcnow
from thermoctl.db.models.device import ControllerChannel, DeviceProperty, ZoneDevice
from thermoctl.db.models.lookup import DeviceRole
from thermoctl.db.models.measurement import Measurement
from thermoctl.domain.mapping_map import property_port_id

pytestmark = pytest.mark.browser


@dataclass(frozen=True)
class Seeded:
    server: LiveServer
    sensor_id: int
    eink_id: int
    other_zone_id: int


@pytest.fixture(scope="module")
def seeded() -> Iterator[Seeded]:
    with contextmanager(_live_server)("") as server:
        with server.session() as db:
            zone = create_schedule_zone(db, "Bad")
            sensor = create_temperature_device(db, "Thermometer Flur")
            _with(db, sensor, "humidity")  # liefert auch Luftfeuchtigkeit, bisher ohne Messwert
            zone_mit_fuehler(db, zone, sensor)
            now = utcnow() - timedelta(minutes=2)
            db.add(Measurement(
                device_id=sensor.id, capability_id=capability(db, "temperature").id,
                value_numeric=Decimal("21.40"), measured_at=now, received_at=now,
            ))
            eink = _snzb(db, "E-Ink Bad")
            zone_mit_fuehler(db, zone, eink)
            other = create_schedule_zone(db, "Keller")
            db.commit()
            yield Seeded(server, sensor.id, eink.id, other.id)


def _open(browser: Browser, server: LiveServer, scheme: Scheme, width: int) -> Page:
    context = browser.new_context(
        base_url=server.base_url, color_scheme=scheme,
        viewport={"width": width, "height": 900 if width > 600 else 844},
    )
    page = context.new_page()
    # Nicht `conftest.sign_in`: das wartet auf „Abmelden“, das auf 390 px in der Schublade steckt.
    page.goto("/login")
    page.get_by_label("Benutzername").fill(server.admin_username)
    page.get_by_label("Passwort").fill(server.admin_password)
    page.get_by_role("button", name="Anmelden", exact=True).click()
    page.wait_for_url(lambda url: "/login" not in url)
    return page


def _reset(server: LiveServer, eink_id: int) -> None:
    """Jeder Durchlauf beginnt ohne Anzeigekanal, ohne Rückmeldung und ohne Aktor-Rolle."""
    with server.session() as db:
        db.execute(delete(ControllerChannel).where(ControllerChannel.device_id == eink_id))
        actuator = db.scalar(select(DeviceRole.id).where(DeviceRole.code == "actuator"))
        db.execute(delete(ZoneDevice).where(
            ZoneDevice.device_id == eink_id, ZoneDevice.device_role_id == actuator
        ))
        for prop in db.scalars(select(DeviceProperty).where(DeviceProperty.device_id == eink_id)):
            prop.last_value_number, prop.last_value_at = None, None
        db.commit()


def _no_sideways_scroll(page: Page) -> None:
    overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    assert overflow <= 0, f"Seite scrollt waagerecht um {overflow} px"


@pytest.mark.parametrize(
    ("scheme", "width"), [("light", 1280), ("dark", 1280), ("light", 390), ("dark", 390)]
)
def test_sensor_feeds_the_eink_display_from_the_device_map(
    browser: Browser, seeded: Seeded, scheme: Scheme, width: int
) -> None:
    server = seeded.server
    _reset(server, seeded.eink_id)
    page = _open(browser, server, scheme, width)
    temp_out = f"dev-{seeded.sensor_id}-temperature"
    hum_out = f"dev-{seeded.sensor_id}-humidity"
    temp_in = property_port_id(seeded.eink_id, "remote_temperature")
    hum_in = property_port_id(seeded.eink_id, "remote_humidity")
    comfort_in = property_port_id(seeded.eink_id, "comfort_temperature_min")

    # (a) Karte: der E-Ink-Knoten mit seinen Anzeige-Eingängen in Alltagssprache.
    page.goto("/app/geraete/karte?tab=karte")
    node = page.locator('[data-testid="map-node"]').filter(has_text="E-Ink Bad").first
    expect(node).to_contain_text("Anzeige: Temperatur")
    expect(node).to_contain_text("Anzeige: Luftfeuchtigkeit")
    expect(node).not_to_contain_text("remote_temperature")
    _no_sideways_scroll(page)
    _shot(
        page, scheme, width, "snzb02ul-r2-a-karte",
        "E-Ink „E-Ink Bad“ zeigt die Eingänge „Anzeige: Temperatur“ und "
        "„Anzeige: Luftfeuchtigkeit“, ohne Rohnamen", node, block="center",
    )

    page.goto("/app/geraete/karte?tab=liste")
    form = page.locator("form").filter(has_text="Verbindung anlegen")
    first = form.get_by_label("Erster Anschluss")
    second = form.get_by_label("Zweiter Anschluss")
    hint = form.get_by_role("status")

    # (a) Liste: Fühler gewählt, die Anzeige-Eingänge heißen wie im Alltag und passen.
    first.select_option(hum_out)
    expect(second.locator(f'option[value="{hum_in}"]')).to_have_text(
        "Eingang: Anzeige: Luftfeuchtigkeit"
    )
    expect(second.locator(f'option[value="{temp_in}"]')).to_contain_text("– passt nicht")
    second.select_option(hum_in)
    expect(hint).to_have_count(0)
    _no_sideways_scroll(page)
    _shot(
        page, scheme, width, "snzb02ul-r2-a-liste",
        "Luftfeuchtigkeit des Fühlers gewählt, "
        "Ziel „Eingang: Anzeige: Luftfeuchtigkeit“ ohne Sperre",
        form, block="center",
    )

    # (b) Ehrliche Ablehnungen: Luftfeuchtigkeit an die Temperatur-Anzeige ...
    second.select_option(temp_in)
    expect(hint).to_contain_text("zeigt Temperatur")
    expect(hint).to_contain_text("liefert Luftfeuchtigkeit")
    expect(hint).not_to_contain_text("nicht gespeichert")
    _no_sideways_scroll(page)
    _shot(
        page, scheme, width, "snzb02ul-r2-b-feuchte-an-temperatur",
        "Luftfeuchtigkeit an „Anzeige: Temperatur“ wird mit dem echten Grund abgelehnt "
        "(zeigt Temperatur, liefert Luftfeuchtigkeit)", form, block="center",
    )
    # ... und Temperatur an ein technisches Feld (nur mit „technische Werte zeigen“ wählbar).
    expect(second.locator(f'option[value="{comfort_in}"]')).to_have_count(0)
    form.get_by_label("technische Werte zeigen").check()
    first.select_option(temp_out)
    second.select_option(comfort_in)
    expect(second.locator(f'option[value="{comfort_in}"]')).to_contain_text("(technisch)")
    expect(hint).to_contain_text("Einstellung des Geräts, kein Anzeigewert")
    expect(hint).not_to_contain_text("nicht gespeichert")
    _no_sideways_scroll(page)
    _shot(
        page, scheme, width, "snzb02ul-r2-b-technisches-feld",
        "Temperatur an comfort_temperature_min: gesperrt mit „Einstellung des Geräts, "
        "kein Anzeigewert …“, nicht „nicht gespeichert“", form, block="center",
    )
    form.get_by_label("technische Werte zeigen").uncheck()
    # Erst wenn die Auswahl ohne technische Felder neu aufgebaut ist, wählen -- sonst setzt das
    # Neuzeichnen der Optionen die gerade gewählte zurück.
    expect(second.locator(f'option[value="{comfort_in}"]')).to_have_count(0)

    # (c) Beide Anzeigen verbinden; der Stand steht in einer eigenen Zeile.
    button = form.get_by_role("button", name="Prüfen und verbinden")
    for out_port, in_port, label in (
        (temp_out, temp_in, "Anzeige: Temperatur"), (hum_out, hum_in, "Anzeige: Luftfeuchtigkeit"),
    ):
        first.select_option(out_port)
        second.select_option(in_port)
        expect(first).to_have_value(out_port)
        expect(second).to_have_value(in_port)
        expect(button).to_be_enabled()
        button.click()
        expect(page.get_by_text("ein Batteriegerät bekommt ihn, sobald es sich")).to_be_visible()
        # Die Karte ist neu geladen, bevor die nächste Verbindung gewählt wird.
        expect(page.get_by_test_id("connection-row").filter(has_text=label)).to_be_visible()
    temp_row = page.get_by_test_id("connection-row").filter(has_text="Anzeige: Temperatur")
    hum_row = page.get_by_test_id("connection-row").filter(has_text="Anzeige: Luftfeuchtigkeit")
    expect(temp_row).to_contain_text("Thermometer Flur")
    expect(temp_row.get_by_test_id("display-status")).to_have_text(
        "Gesendet: 21,4 °C, vom Gerät noch nicht bestätigt – ein Batteriegerät übernimmt den Wert, "
        "wenn es sich das nächste Mal meldet."
    )
    expect(hum_row.get_by_test_id("display-status")).to_have_text("Noch kein Wert der Quelle.")
    _no_sideways_scroll(page)
    connections = page.locator("section[aria-labelledby=conn-title]")
    _shot(
        page, scheme, width, "snzb02ul-r2-c-stand-gesendet",
        "Je Anzeigelinie eine Standzeile: Temperatur „Gesendet … noch nicht bestätigt“, "
        "Luftfeuchtigkeit „Noch kein Wert der Quelle“", connections,
    )

    # Gespeichert sind zwei Schreibkanäle; das E-Ink ist Bediengerät, nie Aktor.
    with server.session() as db:
        channels = db.scalars(
            select(ControllerChannel).where(ControllerChannel.device_id == seeded.eink_id)
            .order_by(ControllerChannel.property_name)
        ).all()
        assert [(c.property_name, c.direction, c.source_device_id) for c in channels] == [
            ("remote_humidity", "write", seeded.sensor_id),
            ("remote_temperature", "write", seeded.sensor_id),
        ]
        roles = set(db.scalars(
            select(DeviceRole.code).join(ZoneDevice, ZoneDevice.device_role_id == DeviceRole.id)
            .where(ZoneDevice.device_id == seeded.eink_id)
        ))
        assert "actuator" not in roles
        # Das Gerät meldet den Wert zurück (wie Zigbee2MQTT nach dem Übernehmen).
        prop = db.scalar(select(DeviceProperty).where(
            DeviceProperty.device_id == seeded.eink_id,
            DeviceProperty.name == "remote_temperature",
        ))
        assert prop is not None
        prop.last_value_number, prop.last_value_at = Decimal("21.4"), utcnow()
        db.commit()

    page.reload()
    temp_row = page.get_by_test_id("connection-row").filter(has_text="Anzeige: Temperatur")
    expect(temp_row.get_by_test_id("display-status")).to_have_text(
        re.compile(r"^Angezeigt: 21,4 °C \(Rückmeldung \d\d:\d\d\)$")
    )
    _no_sideways_scroll(page)
    _shot(
        page, scheme, width, "snzb02ul-r2-c-stand-angezeigt",
        "Nach der Rückmeldung des Geräts: „Angezeigt: 21,4 °C (Rückmeldung HH:MM)“",
        page.locator("section[aria-labelledby=conn-title]"),
    )

    # Karte: die Linie trägt den Stand im Vorlesetext und im Tooltip (`<title>`).
    if width > 600:
        page.goto("/app/geraete/karte?tab=karte")
        hit = page.locator('path.dm-wire-hit[aria-label*="Anzeige: Temperatur"]')
        expect(hit).to_have_attribute("aria-label", re.compile(r"– Angezeigt: 21,4 °C"))
        expect(hit.locator("title")).to_have_text(re.compile(r"– Angezeigt: 21,4 °C"))
        hum_hit = page.locator('path.dm-wire-hit[aria-label*="Anzeige: Luftfeuchtigkeit"]')
        expect(hum_hit).to_have_attribute(
            "aria-label", re.compile(r"– Noch kein Wert der Quelle\.$")
        )

    # (d) Seite „Bediengeräte“: das angedockte E-Ink; je beschreibbarem Feld ein Block, die
    # beiden Anzeigen stehen auf ihrer Quelle (Temperatur bzw. Luftfeuchtigkeit des Fühlers).
    page.goto("/app/geraete/bediengeraete")
    # Über die Überschrift: „E-Ink Bad“ steht als Quellgerät auch in jedem anderen Abschnitt.
    controller = page.get_by_test_id("controller").filter(
        has=page.get_by_role("heading", name="E-Ink Bad", exact=True)
    )
    pairs = (("remote_temperature", "sensor_temperature"), ("remote_humidity", "sensor_humidity"))
    for name, kind in pairs:
        block = controller.get_by_test_id("channel-write").filter(has_text=name)
        # Rolle statt Label: der Text eines umschließenden <label> enthält auch die Optionen.
        expect(block.get_by_role("combobox", name="Quelle", exact=True)).to_have_value(kind)
        expect(block.get_by_role("combobox", name="Quellgerät", exact=True)).to_have_value(
            str(seeded.sensor_id)
        )
    humidity = controller.get_by_test_id("channel-write").filter(has_text="remote_humidity")
    source = humidity.get_by_role("combobox", name="Quelle", exact=True)
    expect(source.locator("option:checked")).to_have_text("Luftfeuchtigkeit eines Geräts")
    # Ein unbelegtes Feld steht auf „Nicht belegt“; ohne Wahl gibt es nichts zu speichern.
    writes = controller.get_by_test_id("channel-write")
    unassigned = writes.filter(has_text="comfort_temperature_min")
    unassigned_source = unassigned.get_by_role("combobox", name="Quelle", exact=True)
    expect(unassigned_source.locator("option:checked")).to_have_text("Nicht belegt")
    expect(unassigned.get_by_role("button", name="Speichern", exact=True)).to_be_disabled()
    _no_sideways_scroll(page)
    _shot(
        page, scheme, width, "snzb02ul-r2-d-bediengeraete",
        "„Bediengeräte“: remote_humidity des E-Ink steht auf „Luftfeuchtigkeit eines Geräts“, "
        "Quellgerät Thermometer Flur", humidity, block="center",
    )

    # (c) Nicht gesendet: Wird das E-Ink an anderer Stelle Aktor, verwirft der Versand jeden
    # Anzeigewert -- die Standzeile sagt das, statt „Gesendet“ zu behaupten.
    with server.session() as db:
        db.add(ZoneDevice(
            zone_id=seeded.other_zone_id, device_id=seeded.eink_id,
            device_role_id=db.scalar(select(DeviceRole.id).where(DeviceRole.code == "actuator")),
        ))
        db.commit()
    page.goto("/app/geraete/karte?tab=liste")
    temp_row = page.get_by_test_id("connection-row").filter(has_text="Anzeige: Temperatur")
    # Runde 3, B4: Die Zeile nennt die Zone und den Ausweg (die Linie, die zu trennen ist).
    expect(temp_row.get_by_test_id("display-status")).to_contain_text(
        " als Aktor eingetragen – auf einen Aktor schreibt thermoctl keine Anzeigewerte. Ausweg: "
    )
    expect(temp_row.get_by_test_id("display-status")).to_contain_text(": Heizbefehl → ")
    expect(temp_row.get_by_test_id("display-status")).to_have_attribute("data-state", "not_sent")
    _no_sideways_scroll(page)
    _shot(
        page, scheme, width, "snzb02ul-r2-c-stand-nicht-gesendet",
        "E-Ink an anderer Stelle als Aktor eingetragen: „Nicht gesendet: …“ mit Grund statt "
        "„Gesendet“", page.locator("section[aria-labelledby=conn-title]"),
    )
    page.context.close()
    _reset(server, seeded.eink_id)
