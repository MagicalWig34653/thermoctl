"""SONOFF SNZB-02UL (E-Ink) shows a sensor value (card 4214B981), end to end in the browser.

The device map only shows. The role is given under "Geräte & Zuordnung", the sources are chosen
under "Bediengeräte"; stored are write channels for `remote_temperature` and `remote_humidity`,
never an actuator role (card 404D31D2: one way instead of two).
Pictures only with `THERMOCTL_SHOT_DIR`.

Run: `pytest -c browser_tests/pytest.ini browser_tests/test_display_channel.py`.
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
from thermoctl.db.models.device import (
    ControllerChannel,
    DeviceProperty,
    DevicePropertyValue,
    ZoneDevice,
)
from thermoctl.db.models.lookup import DeviceRole
from thermoctl.db.models.measurement import Measurement
from thermoctl.db.models.zone import Zone
from thermoctl.domain.mapping_map import property_port_id
from thermoctl.domain.wall_controller_channels import (
    CONFIG_FIELD_REASON,
    REMOTE_DISPLAY_SWITCH_NOTE,
)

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
            db.add(
                Measurement(
                    device_id=sensor.id,
                    capability_id=capability(db, "temperature").id,
                    value_numeric=Decimal("21.40"),
                    measured_at=now,
                    received_at=now,
                )
            )
            eink = _snzb(db, "E-Ink Bad")
            # Wie Zigbee2MQTT es meldet: der Schalter der Anzeige mit seinen Auswahlwerten.
            switch = db.scalar(
                select(DeviceProperty).where(
                    DeviceProperty.device_id == eink.id,
                    DeviceProperty.name == "remote_sensors_state",
                )
            )
            assert switch is not None
            for order, value in enumerate(("enable", "disable")):
                db.add(DevicePropertyValue(property_id=switch.id, value=value, sort_order=order))
            zone_mit_fuehler(db, zone, eink)
            other = create_schedule_zone(db, "Keller")
            db.commit()
            yield Seeded(server, sensor.id, eink.id, other.id)


def _open(
    browser: Browser, server: LiveServer, scheme: Scheme, width: int, scale: float = 1
) -> Page:
    context = browser.new_context(
        base_url=server.base_url,
        color_scheme=scheme,
        viewport={"width": width, "height": 900 if width > 600 else 844},
        device_scale_factor=scale,
    )
    page = context.new_page()
    # Fehler im Browser (etwa beim Zeichnen einer neuen Zeile) sollen den Test rot machen, nicht
    # nur eine fehlende Zeile hinterlassen.
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on(
        "response",
        lambda r: errors.append(f"{r.status} {r.url}") if r.status >= 500 else None,
    )
    _ERRORS[id(page)] = errors
    # Nicht `conftest.sign_in`: das wartet auf „Abmelden“, das auf 390 px in der Schublade steckt.
    page.goto("/login")
    page.get_by_label("Benutzername").fill(server.admin_username)
    page.get_by_label("Passwort").fill(server.admin_password)
    page.get_by_role("button", name="Anmelden", exact=True).click()
    page.wait_for_url(lambda url: "/login" not in url)
    return page


_ERRORS: dict[int, list[str]] = {}


def _no_errors(page: Page) -> None:
    errors = _ERRORS.pop(id(page), [])
    assert not errors, f"Fehler im Browser: {errors}"


def _reset(server: LiveServer, eink_id: int) -> None:
    """Jeder Durchlauf beginnt without display channel, report, actuator or controller role."""
    with server.session() as db:
        db.execute(delete(ControllerChannel).where(ControllerChannel.device_id == eink_id))
        roles = select(DeviceRole.id).where(DeviceRole.code.in_(("actuator", "controller")))
        db.execute(
            delete(ZoneDevice).where(
                ZoneDevice.device_id == eink_id, ZoneDevice.device_role_id.in_(roles)
            )
        )
        for prop in db.scalars(select(DeviceProperty).where(DeviceProperty.device_id == eink_id)):
            prop.last_value_number, prop.last_value_at = None, None
        db.commit()


# Die Mitte einer Linie in Bildschirmkoordinaten und welche Kachel dort über ihr liegt (der Strich
# selbst nimmt keine Zeiger an, die Trefferfläche `.dm-wire-hit` liegt im selben SVG darüber).
_WIRE_MIDDLE = """(path) => {
    const len = path.getTotalLength();
    const m = path.getScreenCTM();
    const p = path.getPointAtLength(len / 2);
    const x = m.a * p.x + m.c * p.y + m.e, y = m.b * p.x + m.d * p.y + m.f;
    const stack = document.elementsFromPoint(x, y);
    const body = stack.findIndex((e) => e.classList.contains('dm-node-body'));
    const hit = stack.findIndex((e) => e.classList.contains('dm-wire-hit'));
    const ghost = [...document.querySelectorAll('path.dm-wire-ghost')].some(
        (g) => g.getAttribute('d') === path.getAttribute('d'));
    return { covered: body !== -1 && (hit === -1 || body < hit), ghost };
}"""

# Eine native Auswahl lässt sich headless nicht aufgeklappt fotografieren: für das Bild kurz als
# Liste mit allen Optionen zeigen (`size`), danach zurück.
_OPEN_SELECT = """(el) => {
    el.size = el.options.length + el.querySelectorAll('optgroup').length;
    el.style.height = 'auto';
}"""
_CLOSE_SELECT = """(el) => { el.removeAttribute('size'); el.style.height = ''; }"""


def _no_sideways_scroll(page: Page) -> None:
    overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    assert overflow <= 0, f"Seite scrollt waagerecht um {overflow} px"


@pytest.mark.parametrize(
    ("scheme", "width"), [("light", 1280), ("dark", 1280), ("light", 390), ("dark", 390)]
)
def test_sensor_feeds_the_eink_display_from_the_controller_page(
    browser: Browser, seeded: Seeded, scheme: Scheme, width: int
) -> None:
    server = seeded.server
    _reset(server, seeded.eink_id)
    page = _open(browser, server, scheme, width)
    temp_out = f"dev-{seeded.sensor_id}-temperature"
    temp_in = property_port_id(seeded.eink_id, "remote_temperature")

    # The map only shows: the display inputs carry everyday names, nothing can be connected there.
    page.goto("/app/geraete/karte?tab=karte")
    node = page.locator('[data-testid="map-node"]').filter(has_text="E-Ink Bad").first
    expect(node).to_contain_text("Anzeige: Temperatur")
    expect(node).to_contain_text("Anzeige: Luftfeuchtigkeit")
    expect(node).not_to_contain_text("remote_temperature")
    _no_sideways_scroll(page)
    page.goto("/app/geraete/karte?tab=liste")
    expect(page.get_by_test_id("map-status")).to_contain_text("Nur zum Ansehen.")
    expect(page.get_by_role("button", name="Prüfen und verbinden")).to_have_count(0)
    expect(page.get_by_role("button", name="Trennen")).to_have_count(0)

    # The one way: give the E-Ink the role, then choose its sources under "Bediengeräte".
    with server.session() as db:
        zone_id = db.scalar(select(Zone.id).where(Zone.display_name == "Bad"))
    page.goto(f"/app/geraete/liste?zone={zone_id}")
    assign = page.locator("form").filter(has=page.get_by_role("heading", name="Gerät zuordnen"))
    assign.get_by_role("combobox", name="Gerät", exact=True).select_option(str(seeded.eink_id))
    assign.get_by_role("combobox", name="Rolle").select_option("controller")
    assign.get_by_role("button", name="Zuordnen").click()
    expect(page.get_by_text("Gerät zugeordnet.")).to_be_visible()

    page.goto("/app/geraete/bediengeraete")
    controller = page.get_by_test_id("controller").filter(
        has=page.get_by_role("heading", name="E-Ink Bad", exact=True)
    )
    for name, kind in (
        ("remote_temperature", "sensor_temperature"),
        ("remote_humidity", "sensor_humidity"),
    ):
        block = controller.locator(f'[data-testid="channel-write"][data-property="{name}"]')
        block.get_by_role("combobox", name="Quelle", exact=True).select_option(kind)
        block.get_by_role("combobox", name="Quellgerät", exact=True).select_option(
            str(seeded.sensor_id)
        )
        block.get_by_role("button", name="Speichern", exact=True).click()
        expect(block.get_by_test_id("display-status")).to_have_count(1, timeout=20_000)

    # Two write channels are stored; the E-Ink is a control device, never an actuator.
    with server.session() as db:
        channels = db.scalars(
            select(ControllerChannel)
            .where(ControllerChannel.device_id == seeded.eink_id)
            .order_by(ControllerChannel.property_name)
        ).all()
        assert [(c.property_name, c.direction, c.source_device_id) for c in channels] == [
            ("remote_humidity", "write", seeded.sensor_id),
            ("remote_temperature", "write", seeded.sensor_id),
        ]
        roles = set(
            db.scalars(
                select(DeviceRole.code)
                .join(ZoneDevice, ZoneDevice.device_role_id == DeviceRole.id)
                .where(ZoneDevice.device_id == seeded.eink_id)
            )
        )
        assert "actuator" not in roles
        # The device reports the value back (as Zigbee2MQTT does once it took it over).
        prop = db.scalar(
            select(DeviceProperty).where(
                DeviceProperty.device_id == seeded.eink_id,
                DeviceProperty.name == "remote_temperature",
            )
        )
        assert prop is not None
        prop.last_value_number, prop.last_value_at = Decimal("21.4"), utcnow()
        db.commit()

    # The map draws the display line and reads out its state.
    page.goto("/app/geraete/karte?tab=karte")
    wire = page.locator(f'path.dm-wire[data-out="{temp_out}"][data-in="{temp_in}"]')
    expect(wire).to_have_count(1)
    middle = wire.evaluate(_WIRE_MIDDLE)
    assert not middle["covered"] or middle["ghost"], "display line hidden behind a tile"
    if width > 600:
        hit = page.locator('path.dm-wire-hit[aria-label*="Anzeige: Temperatur"]')
        expect(hit).to_have_attribute("aria-label", re.compile(r"– Angezeigt: 21,4 °C"))
    _no_sideways_scroll(page)

    # (a) Seite „Bediengeräte“: dieselben Namen, Regeln und Standzeilen wie die Gerätekarte.
    page.goto("/app/geraete/bediengeraete")
    # Über die Überschrift: „E-Ink Bad“ steht als Quellgerät auch in jedem anderen Abschnitt.
    controller = page.get_by_test_id("controller").filter(
        has=page.get_by_role("heading", name="E-Ink Bad", exact=True)
    )
    writes = controller.get_by_test_id("channel-write")
    triples = (
        ("remote_temperature", "Anzeige: Temperatur", "sensor_temperature"),
        ("remote_humidity", "Anzeige: Luftfeuchtigkeit", "sensor_humidity"),
    )
    for name, label, kind in triples:
        block = controller.locator(f'[data-testid="channel-write"][data-property="{name}"]')
        expect(block.get_by_test_id("field-title")).to_have_text(label)
        expect(block.get_by_test_id("raw-name")).to_have_text(f"Feldname am Gerät: {name}")
        # Rolle statt Label: der Text eines umschließenden <label> enthält auch die Optionen.
        expect(block.get_by_role("combobox", name="Quelle", exact=True)).to_have_value(kind)
        expect(block.get_by_role("combobox", name="Quellgerät", exact=True)).to_have_value(
            str(seeded.sensor_id)
        )
        # Nur die Felder der gewählten Quelle: kein Raum, kein fester Wert.
        expect(block.get_by_role("combobox", name="Raum", exact=True)).to_have_count(0)
        expect(block.get_by_label("Fester Text")).to_have_count(0)
        expect(block.get_by_test_id("display-status")).to_have_count(1)
    humidity = controller.locator('[data-testid="channel-write"][data-property="remote_humidity"]')
    expect(humidity.get_by_test_id("range")).to_have_text("erlaubt: 5 bis 95\u00a0%")
    # Geschütztes Leerzeichen: „%“ bricht nie allein um (Playwright vergleicht normalisiert).
    assert "95\u00a0%" in (humidity.get_by_test_id("range").text_content() or "")
    expect(humidity.get_by_test_id("display-status")).to_have_text("Noch kein Wert der Quelle.")
    temperature = controller.locator(
        '[data-testid="channel-write"][data-property="remote_temperature"]'
    )
    expect(temperature.get_by_test_id("display-status")).to_have_text(
        re.compile(r"^Angezeigt: 21,4 °C \(Rückmeldung \d\d:\d\d\)$")
    )
    # Die Temperatur-Anzeige bietet Fühler und Zonenwerte, nie Luftfeuchtigkeit oder festen Wert.
    temp_source = temperature.get_by_role("combobox", name="Quelle", exact=True)
    expect(temp_source.locator("option")).to_have_text(
        ["Temperatur eines Geräts", "Ist-Temperatur der Zone", "Sollwert der Zone"]
    )
    expect(controller).not_to_contain_text("erlaubt: enum")
    # Einstellungsfeld: nur „Fester Wert“, Hinweis sichtbar (derselbe Text wie in der Gerätekarte).
    comfort = controller.locator(
        '[data-testid="channel-write"][data-property="comfort_temperature_min"]'
    )
    comfort_source = comfort.get_by_role("combobox", name="Quelle", exact=True)
    expect(comfort_source.locator("option")).to_have_text(["Nicht belegt", "Fester Wert"])
    expect(comfort_source).to_have_value("")
    # Ortsneutral: Der Hinweis steht auf „Bediengeräte“ selbst, ohne dorthin zu verweisen.
    expect(comfort.get_by_test_id("write-hint")).to_have_text(CONFIG_FIELD_REASON)
    expect(comfort.get_by_test_id("write-hint")).not_to_contain_text("Bediengeräte")
    expect(comfort.get_by_role("button", name="Speichern", exact=True)).to_be_disabled()
    expect(comfort.get_by_label("Feste Zahl")).to_have_count(0)
    # Runde 4 (B4): Alltagsnamen auch für die Einstellungen, der Rohname klein darunter.
    expect(comfort.get_by_test_id("field-title")).to_have_text("Komfortbereich: untere Temperatur")
    expect(comfort.get_by_test_id("raw-name")).to_have_text(
        "Feldname am Gerät: comfort_temperature_min"
    )
    expect(
        controller.locator(
            '[data-testid="channel-write"][data-property="remote_sensors_state"]'
        ).get_by_test_id("field-title")
    ).to_have_text("Fernwert anzeigen (ein/aus)")
    # Was ankommt: nur der Alltagsname (U7), der Rohname unter „Technische Details“.
    reading = controller.locator('[data-testid="channel-read"][data-property="temperature"]')
    expect(reading.get_by_test_id("field-title")).to_have_text("Temperatur")
    expect(reading.get_by_test_id("raw-name")).to_have_text("Feldname am Gerät: temperature")
    expect(controller).not_to_contain_text("numeric")
    expect(controller).not_to_contain_text("Gerätefeld „")
    expect(writes.first).to_be_visible()
    _no_sideways_scroll(page)
    _shot(
        page,
        scheme,
        width,
        "snzb02ul-r4-a-bediengeraete-anzeigen",
        "„Bediengeräte“, E-Ink Bad: Feldtitel „Anzeige: Temperatur“ (Rohname unter "
        "„Technische Details“), „erlaubt: −20 bis 60 °C“ ohne Umbruch "
        "vor „°C“, nur das Feld „Quellgerät“, darunter die Standzeile „Angezeigt: …“",
        temperature,
        block="start",
    )
    _shot(
        page,
        scheme,
        width,
        "snzb02ul-r4-a-bediengeraete-ankommt",
        "„Bediengeräte“, Was ankommt: Titel „Temperatur“ (kein "
        "„numeric“), Feldname unter „Technische Details“ (zugeklappt)",
        reading,
        block="center",
    )
    _shot(
        page,
        scheme,
        width,
        "snzb02ul-r4-a-bediengeraete",
        "„Bediengeräte“: Titel „Komfortbereich: untere Temperatur“ statt „Gerätefeld "
        "„comfort_temperature_min““, Rohname klein darunter; unbelegt, Auswahl nur „Fester Wert“, "
        "Speichern gesperrt",
        comfort,
        block="center",
    )
    # Fester Wert gewählt: Das Zahlenfeld fragt nur nach einer Zahl.
    comfort_source.select_option("fixed")
    expect(comfort.get_by_label("Feste Zahl")).to_be_visible()
    expect(comfort.get_by_label("Fester Text")).to_have_count(0)
    expect(comfort.get_by_role("combobox", name="Quellgerät", exact=True)).to_have_count(0)
    # Runde 4 (B5): Ohne Zahl bleibt Speichern gesperrt, ein grauer Hinweis sagt, was fehlt.
    save = comfort.get_by_role("button", name="Speichern", exact=True)
    missing = comfort.get_by_test_id("fixed-missing")
    expect(save).to_be_disabled()
    expect(missing).to_have_text("Trage eine feste Zahl ein, dann lässt sich speichern.")
    _no_sideways_scroll(page)
    _shot(
        page,
        scheme,
        width,
        "snzb02ul-r4-a-bediengeraete-fest",
        "„Bediengeräte“: „Komfortbereich: untere Temperatur“ mit „Fester Wert“, „Feste Zahl“ "
        "leer – „Speichern“ gesperrt, darüber grau „Trage eine feste Zahl ein, dann lässt sich "
        "speichern.“",
        comfort,
        block="center",
    )
    comfort.get_by_label("Feste Zahl").fill("18")
    expect(save).to_be_enabled()
    expect(missing).to_have_count(0)
    comfort.get_by_label("Feste Zahl").fill("")
    expect(save).to_be_disabled()
    # Schalter der Anzeige: Auswahl statt Freitext; der Hinweis sagt, was von selbst mitgeht.
    switch = controller.locator(
        '[data-testid="channel-write"][data-property="remote_sensors_state"]'
    )
    expect(switch.get_by_test_id("write-hint")).to_have_text(
        f"{CONFIG_FIELD_REASON} {REMOTE_DISPLAY_SWITCH_NOTE}"
    )
    switch.get_by_role("combobox", name="Quelle", exact=True).select_option("fixed")
    switch_value = switch.get_by_role("combobox", name="Fester Wert", exact=True)
    expect(switch_value.locator("option")).to_have_text(["Bitte wählen", "enable", "disable"])
    expect(switch.get_by_label("Fester Text")).to_have_count(0)
    expect(switch.get_by_label("Feste Zahl")).to_have_count(0)

    # (c) Nicht gesendet: Wird das E-Ink an anderer Stelle Aktor, verwirft der Versand jeden
    # Anzeigewert -- die Standzeile sagt das, statt „Gesendet“ zu behaupten.
    with server.session() as db:
        db.add(
            ZoneDevice(
                zone_id=seeded.other_zone_id,
                device_id=seeded.eink_id,
                device_role_id=db.scalar(
                    select(DeviceRole.id).where(DeviceRole.code == "actuator")
                ),
            )
        )
        db.commit()
    page.goto("/app/geraete/karte?tab=liste")
    temp_row = page.get_by_test_id("connection-row").filter(has_text="Anzeige: Temperatur")
    status = temp_row.get_by_test_id("display-status")
    expect(status).to_contain_text(
        "Nicht gesendet: E-Ink Bad ist in Zone „Keller“ als Aktor eingetragen"
    )
    expect(status).to_contain_text(
        "Unter „Geräte & Zuordnung“ bei „E-Ink Bad“ die Rolle Aktor in Zone „Keller“ entfernen"
    )
    expect(status).to_have_attribute("data-state", "not_sent")
    _no_sideways_scroll(page)

    # Dieselbe Standzeile auf „Bediengeräte“.
    page.goto("/app/geraete/bediengeraete")
    eink = page.get_by_test_id("controller").filter(
        has=page.get_by_role("heading", name="E-Ink Bad", exact=True)
    )
    expect(
        eink.locator(
            '[data-testid="channel-write"][data-property="remote_temperature"] '
            '[data-testid="display-status"]'
        )
    ).to_have_attribute("data-state", "not_sent")
    # Derselbe Grund steht nicht noch einmal im Hinweis darunter (Merge mit Karte 1EBA8B21).
    field = eink.locator('[data-testid="channel-write"][data-property="remote_temperature"]')
    expect(field.get_by_text("Nicht gesendet:")).to_have_count(1)
    _no_errors(page)
    page.context.close()
    _reset(server, seeded.eink_id)
