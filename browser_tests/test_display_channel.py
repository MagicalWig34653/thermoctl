"""SONOFF SNZB-02UL (E-Ink) bekommt in der Gerätekarte einen Fühler als Anzeigequelle.

Karte 4214B981. Ende zu Ende im echten Browser: Anmeldung, Gerätekarte (Liste und Karte),
`check` und `connect` kommen echt vom Live-Server; gespeichert wird ein Schreibkanal
`remote_temperature` am E-Ink, keine Rolle als Aktor.
Bilder entstehen nur mit `THERMOCTL_SHOT_DIR` (Leiste „Hier prüfen: …“, Ziel gerahmt).

Aufruf: `pytest -c browser_tests/pytest.ini browser_tests/test_display_channel.py`.
"""

from __future__ import annotations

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
from thermoctl.db.base import utcnow
from thermoctl.db.models.device import ControllerChannel, ZoneDevice
from thermoctl.db.models.lookup import DeviceRole
from thermoctl.db.models.measurement import Measurement
from thermoctl.domain.mapping_map import property_port_id

pytestmark = pytest.mark.browser


@dataclass(frozen=True)
class Seeded:
    server: LiveServer
    sensor_id: int
    eink_id: int


@pytest.fixture(scope="module")
def seeded() -> Iterator[Seeded]:
    with contextmanager(_live_server)("") as server:
        with server.session() as db:
            zone = create_schedule_zone(db, "Bad")
            sensor = create_temperature_device(db, "Thermometer Flur")
            zone_mit_fuehler(db, zone, sensor)
            now = utcnow() - timedelta(minutes=2)
            db.add(Measurement(
                device_id=sensor.id, capability_id=capability(db, "temperature").id,
                value_numeric=Decimal("21.40"), measured_at=now, received_at=now,
            ))
            eink = _snzb(db, "E-Ink Bad")
            zone_mit_fuehler(db, zone, eink)
            db.commit()
            yield Seeded(server, sensor.id, eink.id)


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


@pytest.mark.parametrize(
    ("scheme", "width"), [("light", 1280), ("dark", 1280), ("light", 390), ("dark", 390)]
)
def test_sensor_feeds_the_eink_display_from_the_device_map(
    browser: Browser, seeded: Seeded, scheme: Scheme, width: int
) -> None:
    server = seeded.server
    with server.session() as db:
        db.execute(delete(ControllerChannel).where(ControllerChannel.device_id == seeded.eink_id))
        db.commit()
    page = _open(browser, server, scheme, width)
    page.goto("/app/geraete/karte?tab=liste")
    form = page.locator("form").filter(has_text="Verbindung anlegen")
    out_port = f"dev-{seeded.sensor_id}-temperature"
    in_port = property_port_id(seeded.eink_id, "remote_temperature")
    form.get_by_label("Erster Anschluss").select_option(out_port)
    target = form.get_by_label("Zweiter Anschluss")
    option = target.locator(f'option[value="{in_port}"]')
    expect(option).to_have_text("Eingang: remote_temperature")  # kein „– passt nicht“
    target.select_option(in_port)
    expect(form.get_by_role("status")).to_have_count(0)  # keine Sperre unter den Feldern
    form.get_by_role("button", name="Prüfen und verbinden").click()

    notice = page.get_by_text(
        "ein Batteriegerät bekommt ihn, sobald es sich das nächste Mal meldet"
    )
    expect(notice).to_be_visible()
    row = page.get_by_test_id("connection-row").filter(has_text="remote_temperature")
    expect(row).to_contain_text("Thermometer Flur")
    expect(row).to_contain_text("E-Ink Bad")
    expect(row.get_by_role("button", name="Trennen")).to_be_visible()
    overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    assert overflow <= 0, f"Seite scrollt waagerecht um {overflow} px"

    _shot(
        page, scheme, width, "snzb02ul-anzeige-liste",
        "Fühler „Thermometer Flur“ ist mit der Anzeige remote_temperature des E-Ink verbunden",
        page.get_by_test_id("map-list"),
    )

    # Gespeichert ist ein Schreibkanal; das E-Ink ist Bediengerät, nie Aktor.
    with server.session() as db:
        channels = db.scalars(
            select(ControllerChannel).where(ControllerChannel.device_id == seeded.eink_id)
        ).all()
        assert [(c.property_name, c.direction, c.source_device_id) for c in channels] == [
            ("remote_temperature", "write", seeded.sensor_id)
        ]
        roles = set(db.scalars(
            select(DeviceRole.code).join(ZoneDevice, ZoneDevice.device_role_id == DeviceRole.id)
            .where(ZoneDevice.device_id == seeded.eink_id)
        ))
        assert "actuator" not in roles

    if width > 600:
        page.goto("/app/geraete/karte?tab=karte")
        canvas = page.get_by_test_id("device-map")
        expect(canvas).to_be_visible()
        _shot(
            page, scheme, width, "snzb02ul-anzeige-karte",
            "Linie vom Fühler „Thermometer Flur“ zum Eingang remote_temperature des E-Ink",
            canvas,
        )
    page.context.close()
