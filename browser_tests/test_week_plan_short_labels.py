"""UX U9 (Karte 24BC4191): Kurze Abschnitte im Wochenplan sind lesbar beschriftet, nie „N..“.

Gemessen wird im echten Browser: Keine Beschriftung ist abgeschnitten, der zweistündige Abschnitt
22–24 Uhr zeigt seine Temperatur, und Antippen nennt Zeit und Modus.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Literal

import pytest
from playwright.sync_api import Browser, expect

from browser_tests.live_server import LiveServer, _live_server
from browser_tests.seed import create_schedule_zone
from thermoctl.db.models.schedule import SchedulePoint

pytestmark = pytest.mark.browser

# Abgeschnitten: Der Inhalt oder ein sichtbarer Teil davon ist breiter als sein Platz.
_CLIPPED = """buttons => buttons.filter(b =>
    [b, ...b.querySelectorAll('span')].some(e => e.clientWidth > 0 && e.scrollWidth > e.clientWidth)
    || [...b.querySelectorAll('span')].some(e => e.getClientRects().length
        && e.getBoundingClientRect().right > b.getBoundingClientRect().right + 0.5)
).map(b => b.dataset.piece + ' ' + b.innerText)"""


@pytest.fixture(scope="module")
def live_server() -> Iterator[LiveServer]:
    yield from _live_server("")


@pytest.fixture(scope="module")
def zone_id(live_server: LiveServer) -> int:
    with live_server.session() as session:
        zone = create_schedule_zone(session, "Wohnzimmer")
        # Dienstag wie Montag: So endet Montags Nacht am Dienstag um 06:00 (Stück 22–24 Uhr).
        monday = session.query(SchedulePoint).filter_by(zone_id=zone.id).all()
        session.add_all([
            SchedulePoint(zone_id=zone.id, weekday=2, minute_of_day=p.minute_of_day,
                          setpoint_mode_id=p.setpoint_mode_id)
            for p in monday
        ])
        session.commit()
        return zone.id


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1280, 390])
def test_short_blocks_are_labelled_without_clipping(
    browser: Browser, live_server: LiveServer, zone_id: int,
    width: int, scheme: Literal["light", "dark"],
) -> None:
    phone = width < 1024
    context = browser.new_context(
        base_url=live_server.base_url, color_scheme=scheme,
        viewport={"width": width, "height": 844}, has_touch=phone, is_mobile=phone,
    )
    try:
        page = context.new_page()
        page.goto("/app/login")
        page.get_by_label("Benutzername").fill(live_server.admin_username)
        page.get_by_label("Passwort", exact=True).fill(live_server.admin_password)
        page.get_by_role("button", name="Anmelden", exact=True).click()
        page.wait_for_url(lambda url: "/login" not in url)
        page.goto(f"/app/zeit/wochenplaene?zone={zone_id}")
        short = page.locator('[data-track="1"] [data-piece="1-1320-1800"]')
        expect(short).to_be_visible()
        page.evaluate("document.fonts.ready")
        expect(short).to_contain_text("17")
        assert page.locator("[data-piece]").evaluate_all(_CLIPPED) == []
        expect(short).to_have_attribute(
            "title", "Montag, 22:00 bis Dienstag 06:00 · Nacht · 17,0 °C"
        )
        # Der Morgenblock 00–06 verliert auch schmal seine Temperatur nicht (Dienstag).
        expect(
            page.locator('[data-track="2"] [data-piece="1-1320-1800"]')
        ).to_contain_text("17,0 °C", use_inner_text=True)
        # Breite Abschnitte behalten Name und volle Temperatur.
        if not phone:
            expect(page.locator('[data-track="1"] [data-piece="1-360-1320"]')).to_have_text(
                "Tag 21,0 °C", use_inner_text=True
            )
        short.tap() if phone else short.click()
        panel = page.get_by_test_id("inspector-panel")
        expect(panel).to_contain_text("Nacht")
    finally:
        context.close()
