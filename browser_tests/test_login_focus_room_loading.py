"""Zwei Befunde der UX-Prüfung: U31 (Anmeldung) und U28 (Raumseite beim Laden).

U31: Nach einem falschen Passwort lag der Fokus auf ``body``; wer mit der Tastatur anmeldet, musste
von vorn durch die Seite tabben. U28: Bis der Raum geladen war, gab es keine Überschrift, und das
Menü markierte die Startseite „Übersicht“, obwohl man auf einer Raumseite steht.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from playwright.sync_api import Page, Route, ViewportSize, expect

from browser_tests.conftest import sign_in
from browser_tests.live_server import LiveServer, _live_server
from browser_tests.seed import create_login_tenant_user, create_schedule_zone

pytestmark = pytest.mark.browser

SIZES: list[ViewportSize] = [{"width": 390, "height": 844}, {"width": 1280, "height": 900}]
IDS = ["390", "1280"]
TENANT = ("mieterin", "Mieter-Passwort-1234")


@pytest.fixture(scope="module")
def server() -> Iterator[LiveServer]:
    generator = _live_server("")
    live = next(generator)
    try:
        with live.session() as session:
            create_schedule_zone(session, "Wohnzimmer")
            create_login_tenant_user(session, *TENANT, permissions=[])
            session.commit()
        yield live
    finally:
        next(generator, None)


@pytest.mark.parametrize("submit", ["enter", "button"])
@pytest.mark.parametrize("size", SIZES, ids=IDS)
def test_wrong_password_returns_focus_to_password_field(
    page: Page, server: LiveServer, size: ViewportSize, submit: str
) -> None:
    page.set_viewport_size(size)
    page.goto(f"{server.base_url}/app/login")
    page.get_by_label("Benutzername").fill(server.admin_username)
    password = page.get_by_label("Passwort")
    password.fill("falsches-passwort")
    if submit == "enter":
        password.press("Enter")
    else:
        page.get_by_role("button", name="Anmelden", exact=True).click()

    expect(page.get_by_role("alert")).to_be_visible()
    expect(password).to_be_focused()
    expect(password).to_have_value("")
    # Der rote Fehlerrahmen überdeckt den üblichen Fokusrahmen: es braucht einen eigenen Umriss.
    expect(password).to_have_css("outline-style", "solid")
    expect(password).to_have_css("outline-width", "2px")
    # Direkt weitertippen und mit Enter anmelden, ohne vorher irgendwohin zu klicken.
    page.keyboard.type(server.admin_password)
    page.keyboard.press("Enter")
    expect(password).to_have_count(0)


@pytest.mark.parametrize("size", SIZES, ids=IDS)
def test_room_page_has_heading_while_loading_and_does_not_mark_the_start_page(
    page: Page, server: LiveServer, size: ViewportSize
) -> None:
    # Anmeldung in Desktopbreite: am Handy liegt „Abmelden“ im geschlossenen Menü.
    sign_in(page, f"{server.base_url}/login", server.admin_username, server.admin_password)
    page.set_viewport_size(size)
    page.goto(f"{server.base_url}/app/")
    link = page.locator("main a[href*='/raeume/']").first
    expect(link).to_be_visible()
    href = link.get_attribute("href")
    assert href
    held: list[Route] = []
    page.route("**/ui-api/rooms/*", lambda route: held.append(route))

    page.goto(server.base_url + href[href.index("/app/") :])

    expect(page.get_by_text("Raum wird geladen …")).to_be_visible()
    heading = page.get_by_role("heading", level=1)
    expect(heading).to_have_text("Raum")
    # Auch im geschlossenen Handy-Menü darf nichts als „aktuelle Seite“ angesagt werden.
    current = page.locator("#app-sidebar [aria-current='page']")
    expect(current).to_have_count(0)
    top = heading.bounding_box()
    assert top

    for route in held:
        route.continue_()
    page.unroute("**/ui-api/rooms/*")

    expect(heading).to_have_text("Wohnzimmer")
    expect(current).to_have_count(0)
    loaded = heading.bounding_box()
    assert loaded and abs(loaded["y"] - top["y"]) <= 6, (top, loaded)


def test_account_without_rooms_has_no_current_menu_link_on_a_room_address(
    page: Page, server: LiveServer
) -> None:
    # Ohne Räume ist „Übersicht“ ein einzelner Link, nicht eine Gruppe: eigener Codepfad.
    sign_in(page, f"{server.base_url}/login", *TENANT)
    current = page.locator("#app-sidebar [aria-current='page']")
    expect(current).to_have_text("Übersicht")
    page.goto(f"{server.base_url}/app/raeume/1")
    expect(page.get_by_role("heading", level=1)).to_have_text("Raum nicht gefunden")
    expect(page.locator("#nav-sub-uebersicht")).to_have_count(0)
    expect(current).to_have_count(0)
