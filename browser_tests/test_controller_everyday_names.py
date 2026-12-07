"""„Bediengeräte“: Alltagsnamen und Grenzen ohne Nachkommamüll (UX U7, Karte 7E3874A8).

Ende zu Ende im echten Browser gegen den Live-Server. Bilder entstehen nur mit `THERMOCTL_SHOT_DIR`.

Aufruf: `pytest -c browser_tests/pytest.ini browser_tests/test_controller_everyday_names.py`.
"""
# ruff: noqa: E501

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal

import pytest
from playwright.sync_api import Browser, Route, expect

from browser_tests.live_server import LiveServer, _live_server
from browser_tests.seed import create_schedule_zone
from browser_tests.test_display_channel import _no_sideways_scroll, _open
from browser_tests.test_zigbee_map import Scheme, _shot
from tests.helpers import create_device, role
from thermoctl.db.base import utcnow
from thermoctl.db.models.device import DeviceProperty, ZoneDevice
from thermoctl.domain.wall_controller import set_binding

pytestmark = pytest.mark.browser

# Nur für die Bildunterschrift: Die Vorher-Bilder entstehen mit demselben Test am alten Stand.
STAGE = os.environ.get("THERMOCTL_SHOT_STAGE", "Nachher")


@pytest.fixture(scope="module")
def server() -> Iterator[LiveServer]:
    with contextmanager(_live_server)("") as live:
        with live.session() as db:
            zone = create_schedule_zone(db, "Wohnzimmer")
            controller = create_device(db, "Wandregler Wohnzimmer")
            db.add(ZoneDevice(zone_id=zone.id, device_id=controller.id, device_role_id=role(db, "controller").id))
            for name, unit, low, high, last in (
                ("local_temperature_calibration", "K", "-2.5", "2.5", "0"),
                ("occupied_heating_setpoint", "°C", "5", "30", "21"),
                ("zz_unbekannt", "", "0", "1", "0"),
            ):
                db.add(DeviceProperty(
                    device_id=controller.id, name=name, value_type="numeric", unit=unit or None,
                    is_readable=True, is_writable=True,
                    min_value=Decimal(low), max_value=Decimal(high),
                    last_value_number=Decimal(last), last_value_at=utcnow() - timedelta(minutes=2),
                ))
            db.flush()
            set_binding(db, controller, "plus", "setpoint_up", Decimal("0.5"))
            db.commit()
        yield live


@pytest.mark.parametrize(
    ("scheme", "width"), [("light", 1280), ("dark", 1280), ("light", 390), ("dark", 390)]
)
def test_the_page_speaks_everyday_german(
    browser: Browser, server: LiveServer, scheme: Scheme, width: int
) -> None:
    page = _open(browser, server, scheme, width)
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto("/app/geraete/bediengeraete")

    card = page.get_by_test_id("controller")
    expect(card).to_contain_text("Heiz-Sollwert")
    setpoint = page.get_by_test_id("channel-write").filter(has_text="Heiz-Sollwert")
    _shot(
        page, scheme, width, "bediengeraete",
        f"{STAGE}: Geräte → Bediengeräte, „Was hingeschickt wird“, Heiz-Sollwert – erlaubter Bereich.",
        setpoint, block="center",
    )
    # Beide Überschriften in einem Bild (auch auf dem Handy), beide im Rahmen.
    both = page.get_by_role("heading", name="Was ankommt").locator("..")
    _shot(
        page, scheme, width, "bediengeraete-ankommt",
        f"{STAGE}: Geräte → Bediengeräte, „Was ankommt“ – die Überschriften „Temperatur-Korrektur“ und „Heiz-Sollwert“.",
        both,
    )
    for title in ("Temperatur-Korrektur", "Heiz-Sollwert", "Weiteres Gerätefeld"):
        expect(both.get_by_text(title, exact=True)).to_be_visible()
    # Der technische Name steht nur unter „Technische Details“, zugeklappt.
    raw = setpoint.get_by_test_id("raw-name")
    expect(raw).to_be_hidden()
    expect(setpoint).to_contain_text("erlaubt: 5 bis 30 °C")
    expect(card).to_contain_text("Temperatur-Korrektur")
    expect(card).to_contain_text("erlaubt: −2,5 bis 2,5 K")
    for junk in ("numeric", "0000", "Gerätefeld „"):
        expect(card).not_to_contain_text(junk)
    calibration = page.get_by_test_id("channel-write").filter(has_text="Temperatur-Korrektur")
    expect(calibration.get_by_test_id("range")).to_contain_text("1 K = 1 °C Unterschied")
    expect(page.get_by_test_id("binding")).to_contain_text("1 K = 1 °C Unterschied")
    # Die Schrittweite steht im Formular so da, wie man sie eintippt.
    expect(page.get_by_test_id("binding").get_by_label("Schrittweite (K)")).to_have_value("0,5")
    _no_sideways_scroll(page)
    setpoint.get_by_text("Technische Details").focus()
    page.keyboard.press("Enter")
    expect(raw).to_be_visible()
    expect(raw).to_have_text("Feldname am Gerät: occupied_heating_setpoint")
    _shot(
        page, scheme, width, "bediengeraete-details",
        f"{STAGE}: „Technische Details“ aufgeklappt – nur hier steht der technische Feldname.",
        setpoint, block="center",
    )
    _no_sideways_scroll(page)
    assert errors == []
    page.context.close()


@pytest.mark.parametrize(("scheme", "width"), [("light", 1280), ("dark", 390)])
def test_empty_loading_error_and_read_only(
    browser: Browser, server: LiveServer, scheme: Scheme, width: int
) -> None:
    """Die übrigen Zustände der Seite; die Antwort der Schnittstelle wird dafür ersetzt."""
    page = _open(browser, server, scheme, width)
    url = "**/ui-api/controllers"

    def read_only(route: Route) -> None:
        body = route.fetch().json()
        for controller in body["controllers"]:
            controller["manageable"] = False
        route.fulfill(json=body)

    def empty(route: Route) -> None:
        body = route.fetch().json()
        route.fulfill(json={**body, "controllers": [], "orphaned": []})

    held: list[Route] = []
    for state, handler, text, caption in (
        ("laden", lambda r: held.append(r), "Wird geladen …", "solange die Antwort aussteht"),
        ("fehler", lambda r: r.fulfill(status=503, body="kaputt"), None, "Server antwortet nicht"),
        ("leer", empty, "Noch kein Bediengerät", "ohne Bediengerät"),
        ("nur-ansicht", read_only, "nur Ansicht", "ohne Recht, Geräte zu verwalten"),
    ):
        page.route(url, handler)
        page.goto("/app/geraete/bediengeraete")
        target = page.get_by_role("main")
        if text:
            expect(target).to_contain_text(text)
        else:
            expect(target.get_by_role("alert").or_(target.get_by_role("status")).first).to_be_visible()
        if state == "nur-ansicht":
            expect(page.get_by_test_id("binding")).to_contain_text("0,5\u00a0K")
            expect(page.get_by_test_id("binding")).to_contain_text("1 K = 1 °C Unterschied")
        _shot(page, scheme, width, f"bediengeraete-{state}", f"{STAGE}: Geräte → Bediengeräte, {caption}.", target)
        page.unroute(url)
    page.context.close()
