"""Raumkarte im Notbetrieb („—“ ohne Einheit) und Leerzustand der Anlage (Karten 488418A4, 4306AC92).

Rest B9/B11 aus der Abnahme f-155c9fca und B14, B15, B16, B17, B18 aus f-ee034ed9.
Mit `THERMOCTL_SHOTS_DIR` entstehen Ausschnitte (nur das Betroffene, vorher und nachher im
selben Zustand: `THERMOCTL_SHOTS_PHASE=vorher|nachher`).
"""

# ruff: noqa: E501, F401, F811  (Bildunterschriften; Fixtures aus test_ux_states übernommen)

from __future__ import annotations

import os
import re
from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Page, Route, expect

from browser_tests.live_server import LiveServer, _live_server
from browser_tests.seed import create_notbetrieb_zone, create_schedule_zone
from browser_tests.test_ux_states import empty_page, empty_server

pytestmark = pytest.mark.browser

SIZES = [(1280, 900), (390, 844)]
THEMES = ["light", "dark"]


@pytest.fixture(scope="module")
def two_rooms_server() -> Iterator[LiveServer]:
    """Ein Raum im Notbetrieb und ein gewöhnlicher Raum zum Vergleich -- nichts sonst."""
    generator = _live_server("")
    server = next(generator)
    try:
        with server.session() as session:
            create_notbetrieb_zone(session, "Notbetrieb-Bad")
            create_schedule_zone(session, "Wohnzimmer")
            session.commit()
        yield server
    finally:
        next(generator, None)


def _login(browser: Browser, live: LiveServer, width: int, height: int, theme: str) -> Page:
    ctx = browser.new_context(
        base_url=live.base_url,
        viewport={"width": width, "height": height},
        color_scheme=theme,  # type: ignore[arg-type]
        has_touch=width < 600,
        is_mobile=width < 600,
    )
    page = ctx.new_page()
    page.add_init_script(f"try{{localStorage.setItem('thermoctl-theme','{theme}')}}catch(e){{}}")
    page.goto("/login")
    page.get_by_label("Benutzername").fill(live.admin_username)
    page.get_by_label("Passwort").fill(live.admin_password)
    page.get_by_role("button", name="Anmelden", exact=True).click()
    page.wait_for_url(lambda url: "/login" not in url)
    return page


def _clip(page: Page, target, name: str, width: int, theme: str) -> None:  # type: ignore[no-untyped-def]
    """Nur das Betroffene als Bild (Element-Ausschnitt), Phase aus THERMOCTL_SHOTS_PHASE."""
    shots = os.environ.get("THERMOCTL_SHOTS_DIR")
    if not shots:
        return
    phase = os.environ.get("THERMOCTL_SHOTS_PHASE", "nachher")
    os.makedirs(shots, exist_ok=True)
    target.scroll_into_view_if_needed()
    page.wait_for_timeout(300)
    target.screenshot(path=f"{shots}/{name}-{phase}-{width}-{theme}.png")


# -- B9/B11: Raumkarte und Raumliste im Notbetrieb ------------------------------------------


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("width,height", SIZES)
def test_b11_notbetrieb_card_and_list_show_dash_without_unit(
    browser: Browser, two_rooms_server: LiveServer, width: int, height: int, theme: str
) -> None:
    page = _login(browser, two_rooms_server, width, height, theme)
    try:
        page.goto("/app/")
        card = page.get_by_test_id("room-card").filter(has_text="Notbetrieb-Bad").first
        expect(card).to_be_visible()
        ist = card.get_by_label("Ist —")
        expect(ist).to_be_visible()
        expect(ist).to_have_text("—")  # keine Einheit hinter dem Strich
        expect(card).not_to_contain_text("21,5")
        page.goto("/app/uebersicht/raeume")
        expect(page.get_by_test_id("room-list")).to_be_visible()
        row = page.get_by_test_id("room-row").filter(has_text="Notbetrieb-Bad").first
        expect(row).to_contain_text("Ist —")
        expect(row).not_to_contain_text("Ist — °C")
    finally:
        page.context.close()


@pytest.mark.skipif(
    not os.environ.get("THERMOCTL_SHOTS_DIR"), reason="Bilder nur mit THERMOCTL_SHOTS_DIR"
)
@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("width,height", SIZES)
def test_shots_raumkarte_und_raumliste(
    browser: Browser, two_rooms_server: LiveServer, width: int, height: int, theme: str
) -> None:
    """Ausschnitte im selben Zustand (zwei Räume, einer im Notbetrieb); nur das Betroffene im Bild."""
    page = _login(browser, two_rooms_server, width, height, theme)
    try:
        page.goto("/app/")
        card = page.get_by_test_id("room-card").filter(has_text="Notbetrieb-Bad").first
        expect(card).to_be_visible()
        _clip(page, card, "raumkarte-notbetrieb", width, theme)
        page.goto("/app/uebersicht/raeume")
        rows = page.get_by_test_id("room-list")
        expect(rows).to_be_visible()
        _clip(page, rows, "raumliste", width, theme)
    finally:
        page.context.close()


def test_b11_open_room_shows_dash_without_unit(
    browser: Browser, two_rooms_server: LiveServer
) -> None:
    page = _login(browser, two_rooms_server, 1280, 900, "light")
    try:
        page.goto("/app/uebersicht/raeume")
        page.get_by_test_id("room-row").filter(has_text="Notbetrieb-Bad").get_by_test_id(
            "room-name"
        ).click()
        ist = page.get_by_test_id("ist")
        expect(ist).to_be_visible()
        expect(ist).to_have_text("—")
    finally:
        page.context.close()


# -- B14: NoRooms im Laden und im Fehlerfall ---------------------------------------------------


def test_b14_loading_is_neutral_not_the_no_permission_card(empty_page: Page) -> None:
    held: list[Route] = []
    empty_page.route("**/ui-api/rooms", lambda route: held.append(route))
    empty_page.goto("/app/zeit/wochenplaene")
    main = empty_page.get_by_role("main")
    expect(main.get_by_role("status")).to_have_text("Wird geladen …")
    expect(main).not_to_contain_text("für dein Konto")
    expect(empty_page.get_by_test_id("empty-state")).to_have_count(0)
    held[0].continue_()
    expect(
        empty_page.get_by_test_id("empty-state").get_by_role(
            "heading", name="Noch kein Raum eingerichtet"
        )
    ).to_be_visible()


def test_b14_failed_fetch_offers_retry_instead_of_a_wrong_card(empty_page: Page) -> None:
    def fail(route: Route) -> None:
        route.fulfill(status=500, content_type="application/json", body='{"detail":"kaputt"}')

    empty_page.route("**/ui-api/rooms", fail)
    empty_page.goto("/app/auswertung/verlauf")
    main = empty_page.get_by_role("main")
    expect(main.get_by_role("alert")).to_be_visible()
    expect(main).not_to_contain_text("für dein Konto")
    expect(empty_page.get_by_test_id("empty-state")).to_have_count(0)
    empty_page.unroute("**/ui-api/rooms")
    main.get_by_role("button", name="Erneut versuchen").click()
    expect(
        empty_page.get_by_test_id("empty-state").get_by_role(
            "heading", name="Noch kein Raum eingerichtet"
        )
    ).to_be_visible()


# -- B16: ein Titel, ein Ziel für „Ersten Raum anlegen“ ----------------------------------------


def test_b16_start_page_button_opens_the_create_dialog(empty_page: Page) -> None:
    empty_page.goto("/app/")
    box = empty_page.get_by_test_id("empty-zones")
    expect(box.get_by_text("Noch kein Raum eingerichtet", exact=True)).to_be_visible()
    empty_page.get_by_test_id("create-first-zone").click()
    expect(empty_page).to_have_url(re.compile(r"/app/uebersicht/raeume\?neu=1$"))
    expect(
        empty_page.get_by_role("dialog").get_by_role("heading", name="Raum anlegen")
    ).to_be_visible()


def test_b16_rooms_page_empty_text_uses_the_same_title(empty_page: Page) -> None:
    empty_page.goto("/app/uebersicht/raeume")
    expect(empty_page.get_by_test_id("rooms-empty")).to_contain_text("Noch kein Raum eingerichtet")


# -- B17: Fokus im ersten Feld -----------------------------------------------------------------


def test_b17_create_dialog_focuses_the_first_field(empty_page: Page) -> None:
    empty_page.goto("/app/uebersicht/raeume?neu=1")
    dialog = empty_page.get_by_role("dialog")
    expect(dialog.get_by_label("Anzeigename")).to_be_visible()
    expect(dialog.get_by_label("Anzeigename")).to_be_focused()


# -- B18: Raumliste, Kopfzeile bleibt beim Laden stehen ---------------------------------------


@pytest.mark.parametrize("width,height", SIZES)
def test_b18_rooms_header_does_not_jump_when_the_list_arrives(
    empty_page: Page, width: int, height: int
) -> None:
    empty_page.set_viewport_size({"width": width, "height": height})
    held: list[Route] = []
    empty_page.route("**/ui-api/rooms", lambda route: held.append(route))
    empty_page.goto("/app/uebersicht/raeume")
    header = empty_page.get_by_role("main").locator("header").first
    expect(header).to_be_visible()
    before = header.bounding_box()
    assert before is not None
    held[0].continue_()
    expect(empty_page.get_by_test_id("room-create")).to_be_visible()
    after = header.bounding_box()
    assert after is not None
    assert abs(after["height"] - before["height"]) < 1, (before, after)


# -- Bilder zu B14/B18 (Ausschnitt des Hauptbereichs mit Bildunterschrift im Dateinamen) -------


@pytest.mark.skipif(
    not os.environ.get("THERMOCTL_SHOTS_DIR"), reason="Bilder nur mit THERMOCTL_SHOTS_DIR"
)
@pytest.mark.parametrize("theme", THEMES)
def test_shots_norooms_laden_fehler(browser: Browser, empty_server: LiveServer, theme: str) -> None:
    """norooms-laden: Wochenpläne, solange die Raumliste lädt (neutral). norooms-fehler: Abruf
    gescheitert (Meldung und „Erneut versuchen“, keine Karte „für dein Konto“)."""
    page = _login(browser, empty_server, 1280, 900, theme)
    try:
        held: list[Route] = []
        page.route("**/ui-api/rooms", lambda route: held.append(route))
        page.goto("/app/zeit/wochenplaene")
        main = page.get_by_role("main")
        expect(main.get_by_role("status")).to_be_visible()
        _clip(page, main, "norooms-laden", 1280, theme)
        held[0].continue_()
        page.unroute("**/ui-api/rooms")
        page.route(
            "**/ui-api/rooms",
            lambda route: route.fulfill(
                status=500, content_type="application/json", body='{"detail":"kaputt"}'
            ),
        )
        page.goto("/app/zeit/wochenplaene")
        expect(main.get_by_role("alert")).to_be_visible()
        _clip(page, main, "norooms-fehler", 1280, theme)
    finally:
        page.context.close()
