"""Reihenfolge der Übersicht am Handy anpassen (Karte BED736B4).

Die Abschnitte ließen sich schon verschieben, am Handy aber nur an ihren Überschriften: „Deine
Räume“ lag im Anpassen-Modus rund 3 000 px tief, „Speichern“ wieder ganz oben. Der
Anpassen-Modus zeigt dort deshalb die Reihenfolge als kurze Liste neben „Speichern“.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Page, expect

from browser_tests.conftest import LiveServer
from browser_tests.live_server import _live_server
from browser_tests.seed import create_notbetrieb_zone, create_schedule_zone
from tools.screenshot_seed import seed_demo

pytestmark = pytest.mark.browser

PHONE = {"width": 390, "height": 844}


@pytest.fixture
def live_server() -> Iterator[LiveServer]:
    """Je Test ein eigener Server: Jeder Test speichert die Übersicht."""
    generator = _live_server("")
    server = next(generator)
    with server.session() as session:
        for name in ("Wohnzimmer", "Küche", "Bad"):
            create_schedule_zone(session, name)
        session.commit()
    yield server
    generator.close()


def _login(browser: Browser, live: LiveServer, viewport: dict[str, int], theme: str) -> Page:
    phone = viewport["width"] < 768
    page = browser.new_page(
        base_url=live.base_url,
        viewport=viewport,  # type: ignore[arg-type]
        color_scheme=theme,  # type: ignore[arg-type]
        has_touch=phone,
        is_mobile=phone,
    )
    page.goto("/login")
    page.get_by_label("Benutzername").fill(live.admin_username)
    page.get_by_label("Passwort").fill(live.admin_password)
    page.get_by_role("button", name="Anmelden").click()
    expect(page.get_by_test_id("edit-layout")).to_be_visible()
    return page


def _headings(page: Page) -> list[str]:
    return page.locator("[data-testid='dash-section'] > h2").all_inner_texts()


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_phone_moves_rooms_to_the_top_without_scrolling_and_keeps_it(
    browser: Browser, live_server: LiveServer, theme: str
) -> None:
    page = _login(browser, live_server, PHONE, theme)
    assert _headings(page) == ["Auf einen Blick", "Dein Tag", "Deine Räume"]
    page.get_by_test_id("edit-layout").tap()

    order = page.get_by_test_id("section-order")
    expect(order.get_by_role("listitem")).to_have_count(3)
    # Liste und „Speichern“ stehen zusammen im ersten Bildschirm, mit Fingerzielen.
    for target in (order, page.get_by_test_id("save")):
        box = target.bounding_box()
        assert box is not None and box["y"] + box["height"] <= PHONE["height"], box
    up = page.get_by_role("button", name="Nach oben: Deine Räume")
    box = up.bounding_box()
    assert box is not None and box["width"] >= 44 and box["height"] >= 44, box
    expect(page.get_by_role("button", name="Nach oben: Auf einen Blick")).to_be_disabled()
    expect(page.get_by_role("button", name="Nach unten: Deine Räume")).to_be_disabled()

    up.tap()
    expect(up).to_be_focused()
    up.tap()
    # Ganz oben ist „nach oben“ gesperrt: der Fokus bleibt an der Zeile.
    expect(up).to_be_disabled()
    expect(page.get_by_role("button", name="Nach unten: Deine Räume")).to_be_focused()
    expect(page.get_by_test_id("announcer")).to_contain_text("Position 1 von 3")
    # Am Handy gibt es die Pfeile nur in der Liste, nicht noch einmal an den Überschriften.
    expect(page.get_by_role("button", name="Abschnitt nach oben")).to_have_count(0)

    page.get_by_test_id("save").tap()
    expect(page.get_by_test_id("edit-bar")).to_have_count(0)

    page.reload()
    expect(page.get_by_test_id("edit-layout")).to_be_visible()
    assert _headings(page) == ["Deine Räume", "Auf einen Blick", "Dein Tag"]
    room = page.get_by_test_id("dash-section").first.locator("li.dash-tile").first
    box = room.bounding_box()
    assert box is not None and box["y"] < PHONE["height"] - 100, box
    overflow = page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )
    assert overflow <= 0, f"waagrechtes Scrollen um {overflow}px"
    page.close()


def test_phone_order_list_is_on_screen_below_many_notices(
    browser: Browser, live_server: LiveServer
) -> None:
    """Warnhinweise über der Übersicht dürfen Liste und „Speichern“ nicht wegschieben."""
    with live_server.session() as session:
        for name in ("Flur", "Keller", "Dachboden"):
            create_notbetrieb_zone(session, name)
        session.commit()
    page = _login(browser, live_server, PHONE, "light")
    expect(page.get_by_test_id("emergency-banner")).to_have_count(3)
    page.get_by_test_id("edit-layout").tap()
    expect(page.get_by_test_id("section-order")).to_be_visible()
    for target in (page.get_by_test_id("save"), page.get_by_test_id("section-order")):
        expect(target).to_be_in_viewport(ratio=1)
    # Unter der festen Kopfzeile, nicht dahinter.
    box = page.get_by_test_id("edit-bar").bounding_box()
    assert box is not None and box["y"] >= 60, box
    page.close()


def test_desktop_keeps_the_arrows_at_the_sections_only(
    browser: Browser, live_server: LiveServer
) -> None:
    """Am Rechner bleibt es beim Verschieben an den Überschriften; keine zweite Bedienung."""
    page = _login(browser, live_server, {"width": 1280, "height": 900}, "light")
    page.get_by_test_id("edit-layout").click()
    expect(page.get_by_test_id("edit-bar")).to_be_visible()
    expect(page.get_by_test_id("section-order")).to_be_hidden()
    page.get_by_role("button", name="Abschnitt nach oben").nth(2).click()
    page.get_by_test_id("save").click()
    expect(page.get_by_test_id("edit-bar")).to_have_count(0)
    page.reload()
    expect(page.get_by_test_id("edit-layout")).to_be_visible()
    assert _headings(page) == ["Auf einen Blick", "Deine Räume", "Dein Tag"]
    page.close()


@pytest.fixture
def demo_server() -> Iterator[LiveServer]:
    """Die Demodaten mit Trockenlauf, Urlaub und Notbetrieb über der Übersicht."""
    for server in _live_server(""):
        with server.session() as session:
            seed_demo(session, server.admin_password)
        yield server


def _move_rooms_up(page: Page) -> None:
    page.get_by_test_id("edit-layout").tap()
    page.get_by_role("button", name="Nach oben: Deine Räume").tap()


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_phone_shows_what_cancel_save_and_reset_answer(
    browser: Browser, demo_server: LiveServer, theme: str
) -> None:
    """Rückfragen und Fehler dürfen nicht unter dem Bildrand stehen, sonst wirkt der Knopf tot."""
    page = _login(browser, demo_server, PHONE, theme)
    _move_rooms_up(page)

    page.get_by_test_id("cancel").tap()
    for name in ("confirm-cancel", "cancel", "save"):
        expect(page.get_by_test_id(name)).to_be_in_viewport(ratio=1)
    page.get_by_role("button", name="Weiter bearbeiten").tap()

    page.route("**/ui-api/dashboard", lambda route: route.abort()
               if route.request.method == "PUT" else route.continue_())
    page.get_by_test_id("save").tap()
    expect(page.get_by_test_id("dash-failure")).to_be_in_viewport(ratio=1)
    expect(page.get_by_test_id("save")).to_be_in_viewport(ratio=1)
    page.unroute("**/ui-api/dashboard")

    page.get_by_test_id("save").tap()
    expect(page.get_by_test_id("edit-bar")).to_have_count(0)
    page.get_by_test_id("edit-layout").tap()
    page.get_by_test_id("reset").tap()
    expect(page.get_by_test_id("confirm-reset")).to_be_in_viewport(ratio=1)
    page.close()


def test_phone_list_says_that_the_order_counts_everywhere(
    browser: Browser, live_server: LiveServer
) -> None:
    page = _login(browser, live_server, PHONE, "light")
    page.get_by_test_id("edit-layout").tap()
    order = page.get_by_test_id("section-order")
    expect(order).to_contain_text("Gilt auf allen Geräten, auch am Rechner.")
    # Der Hinweis zum Entfernen gehört zur Leiste, nicht unter die Liste (dort gibt es keins).
    hint = page.get_by_text("Entfernen nimmt nur die Kachel").bounding_box()
    listing = order.bounding_box()
    assert hint is not None and listing is not None and hint["y"] < listing["y"], (hint, listing)
    page.close()


def test_discarding_after_a_conflict_leaves_no_old_question(
    browser: Browser, live_server: LiveServer
) -> None:
    page = _login(browser, live_server, PHONE, "light")
    _move_rooms_up(page)
    page.route("**/ui-api/dashboard", lambda route: route.fulfill(status=409, json={})
               if route.request.method == "PUT" else route.continue_())
    page.get_by_test_id("save").tap()
    page.get_by_test_id("cancel").tap()
    page.get_by_test_id("conflict-discard").tap()
    page.get_by_test_id("edit-layout").tap()
    expect(page.get_by_test_id("edit-bar")).to_be_visible()
    expect(page.get_by_test_id("confirm-cancel")).to_have_count(0)
    page.close()
