"""SNZB-02UL, Hotfix 2 (Karte 4214B981): Linos echte Belegung im echten Browser.

Das E-Ink-Display ist Messquelle seines Raums; der Fühler, dessen Wert es anzeigen soll, hängt
in keinem Raum. Als Admin endete die Linie mit „Quellgerät nicht gefunden.“, weil die Prüfung
der Quelle nur Geräte in einem Raum kannte. Dazu der Fall, dass weder Display noch Fühler in
einem Raum hängen: Die Meldung nennt beide und den nächsten Schritt.

Bilder entstehen nur mit `THERMOCTL_SHOT_DIR`.
Aufruf: `pytest -c browser_tests/pytest.ini browser_tests/test_display_hotfix2.py`.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import pytest
from playwright.sync_api import Browser, expect
from sqlalchemy import delete, select

from browser_tests.live_server import LiveServer, _live_server
from browser_tests.seed import create_schedule_zone, create_temperature_device
from browser_tests.test_display_channel import _no_errors, _no_sideways_scroll, _open
from browser_tests.test_zigbee_map import Scheme, _shot
from tests.helpers import zone_mit_fuehler
from tests.test_display_channel_snzb02ul import _snzb
from thermoctl.db.models.device import ControllerChannel
from thermoctl.domain.mapping_map import property_port_id, zone_port_id

pytestmark = pytest.mark.browser


@dataclass(frozen=True)
class Seeded:
    server: LiveServer
    free_sensor_id: int
    display_id: int
    loose_display_id: int
    other_sensor_id: int
    cellar_id: int


@pytest.fixture(scope="module")
def seeded() -> Iterator[Seeded]:
    with contextmanager(_live_server)("") as server:
        with server.session() as db:
            zone = create_schedule_zone(db, "Bad")
            display = _snzb(db, "Sonoff Display")
            zone_mit_fuehler(db, zone, display)  # Display ist Messquelle des Bads
            free = create_temperature_device(db, "Aqara Flur")  # in keinem Raum
            loose = _snzb(db, "Sonoff Display Küche")  # in keinem Raum
            # Eigener Fühler für die Ablehnung: Im Hintergrund soll keine Verbindung desselben
            # Fühlers stehen, die der Meldung zu widersprechen scheint (Abnahme, N3).
            other = create_temperature_device(db, "Hue Küche")  # in keinem Raum
            cellar = create_schedule_zone(db, "Keller")  # ohne Messquelle
            db.commit()
            yield Seeded(server, free.id, display.id, loose.id, other.id, cellar.id)


def _form(page):  # type: ignore[no-untyped-def]
    page.goto("/app/geraete/karte?tab=liste")
    form = page.locator("form").filter(has_text="Verbindung anlegen")
    return form, form.get_by_label("Erster Anschluss"), form.get_by_label("Zweiter Anschluss")


@pytest.mark.parametrize(
    ("scheme", "width"), [("light", 1280), ("dark", 1280), ("light", 390), ("dark", 390)]
)
def test_admin_docks_a_free_sensor_to_the_display_that_measures_the_room(
    browser: Browser, seeded: Seeded, scheme: Scheme, width: int
) -> None:
    server = seeded.server
    with server.session() as db:
        db.execute(
            delete(ControllerChannel).where(ControllerChannel.device_id == seeded.display_id)
        )
        db.commit()
    page = _open(browser, server, scheme, width)
    form, first, second = _form(page)
    first.select_option(f"dev-{seeded.free_sensor_id}-temperature")
    second.select_option(property_port_id(seeded.display_id, "remote_temperature"))
    form.get_by_role("button", name="Prüfen und verbinden").click()

    notice = page.get_by_text("Verbunden: Aqara Flur")
    expect(notice).to_be_visible()
    expect(page.get_by_text("Quellgerät nicht gefunden")).to_have_count(0)
    row = page.get_by_test_id("connection-row").filter(has_text="Anzeige: Temperatur")
    expect(row).to_contain_text("Aqara Flur")
    _no_sideways_scroll(page)
    _shot(
        page, scheme, width, "snzb02ul-h2-erfolg-freier-fuehler",
        "Gerätekarte (Liste), als Admin: „Aqara Flur“ (in keinem Raum) an „Sonoff Display – "
        "Anzeige: Temperatur“, das Display ist Messquelle im Bad – jetzt „Verbunden“ statt "
        "„Quellgerät nicht gefunden“",
        notice, block="center",
    )
    with server.session() as db:
        channels = db.scalars(
            select(ControllerChannel).where(ControllerChannel.device_id == seeded.display_id)
        ).all()
        assert [(c.property_name, c.source_device_id) for c in channels] == [
            ("remote_temperature", seeded.free_sensor_id)
        ]
    _no_errors(page)


@pytest.mark.parametrize(
    ("scheme", "width"), [("light", 1280), ("dark", 1280), ("light", 390), ("dark", 390)]
)
def test_display_and_sensor_in_no_room_name_both_and_the_next_step(
    browser: Browser, seeded: Seeded, scheme: Scheme, width: int
) -> None:
    with seeded.server.session() as db:
        db.execute(
            delete(ControllerChannel).where(ControllerChannel.device_id == seeded.display_id)
        )
        db.commit()
    page = _open(browser, seeded.server, scheme, width)
    form, first, second = _form(page)
    first.select_option(f"dev-{seeded.other_sensor_id}-temperature")
    second.select_option(property_port_id(seeded.loose_display_id, "remote_temperature"))
    form.get_by_role("button", name="Prüfen und verbinden").click()

    notice = page.get_by_text("„Sonoff Display Küche“ und „Hue Küche“ hängen beide in keinem Raum.")
    expect(notice).to_be_visible()
    # Admin: die tatsächliche Ursache, kein Hinweis auf Rechte (Abnahme, B2), Sie-Form (B1),
    # „Verbinden“ statt „Linie ziehen“ in der Listenansicht (N1).
    expect(notice).not_to_contain_text("dürfen")
    expect(notice).to_contain_text(
        "Verbinden Sie zuerst „Sonoff Display Küche“ (Temperaturmessung) mit der „Messquelle“ "
        "eines Raums oder wählen Sie statt des Fühlers die „Raumtemperatur“ eines Raums als Quelle."
    )
    _no_sideways_scroll(page)
    _shot(
        page, scheme, width, "snzb02ul-h2-abgelehnt-kein-raum",
        "Gerätekarte (Liste), als Admin: Display und Fühler hängen in keinem Raum – die Meldung "
        "nennt beide Geräte, die Ursache ohne Rechte-Hinweis und den nächsten Schritt, in Sie-Form",
        notice, block="center",
    )
    with seeded.server.session() as db:
        assert db.scalar(
            select(ControllerChannel.id)
            .where(ControllerChannel.device_id == seeded.loose_display_id)
        ) is None
    # Die Ablehnung ist ein erwarteter 422, kein Browserfehler.
    _no_errors(page)


@pytest.mark.parametrize(("scheme", "width"), [("light", 1280), ("dark", 1280)])
def test_a_zone_notice_on_the_same_page_uses_the_same_form_of_address(
    browser: Browser, seeded: Seeded, scheme: Scheme, width: int
) -> None:
    """Vergleichsbild: eine Zonenmeldung der Gerätekarte, die es schon vorher gab, spricht den
    Betrachter ebenfalls mit „Sie“ an."""
    page = _open(browser, seeded.server, scheme, width)
    form, first, second = _form(page)
    first.select_option(zone_port_id(seeded.cellar_id, "room_temperature"))
    second.select_option(property_port_id(seeded.loose_display_id, "remote_temperature"))
    form.get_by_role("button", name="Prüfen und verbinden").click()
    notice = page.get_by_text("Diese Zone hat keine Messquelle")
    expect(notice).to_be_visible()
    expect(notice).to_contain_text("Verbinden Sie zuerst eine Messquelle.")
    _shot(
        page, scheme, width, "snzb02ul-h2-vergleich-zonenmeldung",
        "Gerätekarte (Liste): ältere Zonenmeldung „… Verbinden Sie zuerst eine Messquelle.“ – "
        "dieselbe Sie-Anrede wie die neuen Display-Meldungen",
        notice, block="center",
    )
    _no_errors(page)
