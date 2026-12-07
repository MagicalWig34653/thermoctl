"""UX-Prüfung 2026-12-05: Fehler, die nur am Handy (390 px, grober Zeiger) sichtbar sind."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Page, expect

from browser_tests.conftest import LiveServer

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


def test_token_presets_keep_the_space_before_the_rights_count(handy: Page) -> None:
    """UX U12: „Nur lesen· 3 Rechte“ – das Leerzeichen vor dem Mittelpunkt ging verloren."""
    handy.goto("/app/personen/tokens")
    handy.get_by_role("button", name="Token ausstellen").first.click()
    dialog = handy.get_by_role("dialog")
    expect(dialog).to_be_visible()
    assert "Nur lesen · " in dialog.inner_text().replace(" ", " ")
