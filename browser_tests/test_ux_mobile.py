"""UX-Prüfung 2026-12-05: Fehler, die nur am Handy (390 px, grober Zeiger) sichtbar sind."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Locator, Page, expect
from sqlalchemy import select

from browser_tests.conftest import LiveServer
from browser_tests.seed import create_plant_zone
from thermoctl.db.models.zone import Zone

pytestmark = pytest.mark.browser


@pytest.fixture
def handy(browser: Browser, live_server: LiveServer) -> Iterator[Page]:
    context = browser.new_context(
        base_url=live_server.base_url,
        viewport={"width": 390, "height": 844},
        has_touch=True,
        is_mobile=True,
    )
    page = context.new_page()
    page.goto("/app/login")
    page.get_by_label("Benutzername").fill(live_server.admin_username)
    page.get_by_label("Passwort", exact=True).fill(live_server.admin_password)
    page.get_by_role("button", name="Anmelden", exact=True).click()
    page.wait_for_url(lambda url: "/login" not in url)
    yield page
    context.close()


def test_switches_keep_their_shape_on_touch_devices(handy: Page) -> None:
    handy.goto("/app/system/meldungen")
    expect(handy.get_by_role("switch").first).to_be_visible()
    box = handy.get_by_role("switch").first.bounding_box()
    assert box is not None
    # Ein Schalter ist liegend; die 44-px-Trefferfläche kommt vom ::after, nicht von der Kontur.
    assert box["width"] > box["height"], box
    hit = handy.get_by_role("switch").first.evaluate(
        "e => parseFloat(getComputedStyle(e, '::after').height)"
    )
    assert hit >= 44


def test_people_tabs_do_not_overlap_on_a_phone(handy: Page) -> None:
    handy.goto("/app/personen/rechte")
    tabs = handy.get_by_role("tab")
    expect(tabs).to_have_count(3)
    # Keine Beschriftung ragt aus ihrem Reiter, kein Reiter aus dem Bildschirm.
    overflow = tabs.evaluate_all(
        "els => els.filter(e => e.scrollWidth > e.clientWidth + 1 ||"
        " e.getBoundingClientRect().right > innerWidth).map(e => e.textContent.trim())"
    )
    assert overflow == []


def _open_plant(page: Page, live_server: LiveServer, name: str) -> Locator:
    with live_server.session() as session:
        if session.scalar(select(Zone).where(Zone.name == name)) is None:
            create_plant_zone(session, name)
            session.commit()
    page.goto("/app/geraete/anlagenbild")
    zone = page.get_by_test_id("plant-zone").filter(has=page.get_by_role("heading", name=name))
    expect(zone.get_by_test_id("flow-node")).to_have_count(4)
    return zone


def test_plant_diagram_is_fully_visible_on_a_phone(handy: Page, live_server: LiveServer) -> None:
    # U4: Bisher war nur die Fühlerspalte zu sehen, Raum und Aktor lagen rechts außerhalb.
    zone = _open_plant(handy, live_server, "Anlagenzimmer")
    region = zone.get_by_test_id("flow-diagram")
    frame = region.bounding_box()
    assert frame is not None
    for node in zone.get_by_test_id("flow-node").all():
        box = node.bounding_box()
        assert box is not None
        assert box["x"] >= frame["x"] and box["x"] + box["width"] <= frame["x"] + frame["width"]
        assert box["x"] + box["width"] <= 390, box
    assert region.evaluate("e => e.scrollWidth <= e.clientWidth")
    # Nicht klein gerechnet: Die Schrift bleibt in Originalgröße.
    assert region.locator("svg").evaluate(
        "e => e.getBoundingClientRect().width / e.viewBox.baseVal.width"
    ) == pytest.approx(1)
    # Beide Verbindungsarten bleiben beschriftet.
    expect(region).to_contain_text("Messwert")
    expect(region).to_contain_text("Heizbefehl")


def test_plant_diagram_is_not_cut_off_on_a_desktop(
    admin_page: Page, live_server: LiveServer
) -> None:
    # Bei 1280 px fehlten rechts rund 90 px: Der Aktor war angeschnitten.
    admin_page.set_viewport_size({"width": 1280, "height": 900})
    zone = _open_plant(admin_page, live_server, "Anlagenzimmer")
    assert zone.get_by_test_id("flow-diagram").evaluate("e => e.scrollWidth <= e.clientWidth")
    # Breit bleibt nebeneinander: drei Spalten.
    columns = zone.get_by_test_id("flow-node").locator("rect").evaluate_all(
        "els => new Set(els.map(e => e.getAttribute('x'))).size"
    )
    assert columns == 3


def test_plant_hint_is_not_a_button_and_the_active_switch_is_marked(
    handy: Page, live_server: LiveServer
) -> None:
    # U10: Der Brückenstatus sah wie ein Knopf aus; die Wahl war nur an der Füllung zu sehen.
    _open_plant(handy, live_server, "Anlagenzimmer")
    bridge = handy.get_by_test_id("bridge")
    expect(bridge.get_by_role("status")).to_contain_text("Brücke")
    expect(bridge.locator("svg")).to_have_count(1)
    border = "e => getComputedStyle(e).borderTopColor"
    for chosen, other in (("Diagramm", "Liste"), ("Liste", "Diagramm")):
        on = handy.get_by_role("button", name=chosen, exact=True)
        off = handy.get_by_role("button", name=other, exact=True)
        on.click()
        expect(on).to_have_attribute("aria-pressed", "true")
        expect(on.locator("svg")).to_have_count(1)
        expect(off.locator("svg")).to_have_count(0)
        assert on.evaluate(border) != off.evaluate(border)


def test_token_presets_keep_the_space_before_the_rights_count(handy: Page) -> None:
    """UX U12: „Nur lesen· 3 Rechte“ – das Leerzeichen vor dem Mittelpunkt ging verloren."""
    handy.goto("/app/personen/tokens")
    handy.get_by_role("button", name="Token ausstellen").first.click()
    dialog = handy.get_by_role("dialog")
    expect(dialog).to_be_visible()
    assert "Nur lesen · " in dialog.inner_text().replace(" ", " ")
