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
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from playwright.sync_api import Browser, Page, Route, expect

from browser_tests.live_server import LiveServer, _live_server
from browser_tests.seed import create_login_user, create_notbetrieb_zone, create_schedule_zone
from browser_tests.test_ux_states import READER_PASSWORD, empty_page, empty_server
from tests.helpers import sensor_status_of
from thermoctl.db.models.state import ZoneState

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
            wohnzimmer = create_schedule_zone(session, "Wohnzimmer")
            now = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
            session.add(
                ZoneState(
                    zone_id=wohnzimmer.id,
                    temperature_c=Decimal("20.5"),
                    measured_at=now,
                    sensor_status_id=sensor_status_of(session).id,
                    updated_at=now,
                )
            )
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


SHOTS_PHASES = {"u19-vorher", "b11-vorher", "nachher"}

# Kopf je Bild: Ansicht, Gerät, benannte Änderung. Phase aus THERMOCTL_SHOTS_PHASE.
CAPTIONS: dict[tuple[str, str], str] = {
    ("raumkarte", "u19-vorher"): (
        "Startseite „Deine Räume“, Raumkarte „Notbetrieb-Bad“ im Notbetrieb: "
        "VORHER (vor U19) steht ein alter Messwert (21,5 °C), obwohl der Fühler nichts meldet"
    ),
    ("raumkarte", "b11-vorher"): (
        "Startseite „Deine Räume“, Raumkarte „Notbetrieb-Bad“ im Notbetrieb: "
        "VORHER (nur U19) steht „— °C“, der Strich trägt noch eine Einheit"
    ),
    ("raumkarte", "nachher"): (
        "Startseite „Deine Räume“, Raumkarte „Notbetrieb-Bad“ im Notbetrieb: "
        "NACHHER steht „—“ ohne Einheit und „Kein aktueller Wert (Notbetrieb)“"
    ),
    ("raumliste", "b11-vorher"): (
        "Menü Übersicht › Räume, Raum „Notbetrieb-Bad“: VORHER sieht man nur „Ist —“, "
        "dass der Raum im Notbetrieb ist, steht nirgends"
    ),
    ("raumliste", "u19-vorher"): (
        "Menü Übersicht › Räume, Raum „Notbetrieb-Bad“: VORHER (vor U19) steht ein alter Wert, "
        "kein Hinweis auf den Notbetrieb"
    ),
    ("raumliste", "nachher"): (
        "Menü Übersicht › Räume, Raum „Notbetrieb-Bad“: NACHHER trägt die Zeile die Marke "
        "„Notbetrieb“, „Wohnzimmer“ (Ist 20,5 °C) bleibt ohne Marke"
    ),
    ("norooms-laden", "b11-vorher"): (
        "Menü Zeit › Wochenpläne, Konto mit Verwalterrechten: VORHER erscheint beim Laden der "
        "Raumliste kurz die falsche Karte „für dein Konto“"
    ),
    ("norooms-laden", "nachher"): (
        "Menü Zeit › Wochenpläne, Konto mit Verwalterrechten: NACHHER steht beim Laden neutral "
        "„Wird geladen …“, keine Aussage über Rechte"
    ),
    ("norooms-fehler", "b11-vorher"): (
        "Menü Zeit › Wochenpläne, Raumliste nicht erreichbar: VORHER erscheint die falsche Karte "
        "„Noch kein Raum für dein Konto sichtbar“ statt eines Fehlers"
    ),
    ("norooms-fehler", "nachher"): (
        "Menü Zeit › Wochenpläne, Raumliste nicht erreichbar: NACHHER eine Fehlermeldung, die "
        "sagt, was fehlschlug, und „Erneut versuchen“"
    ),
}


def _clip(page: Page, target, name: str, width: int, theme: str) -> None:  # type: ignore[no-untyped-def]
    """Ausschnitt mit Kopf „Hier prüfen: …“ (Ansicht, Gerät, Änderung), Phase aus THERMOCTL_SHOTS_PHASE.

    Nur das Betroffene als Bild; der Kopf ist Teil des Bildes, damit es ohne Karte und Dateiname lesbar ist.
    """
    shots = os.environ.get("THERMOCTL_SHOTS_DIR")
    if not shots:
        return
    phase = os.environ.get("THERMOCTL_SHOTS_PHASE", "nachher")
    assert phase in SHOTS_PHASES, phase
    caption = CAPTIONS.get((name, phase), f"{name}, {phase}")
    os.makedirs(shots, exist_ok=True)
    target.scroll_into_view_if_needed()
    page.wait_for_timeout(300)
    raw = target.screenshot()
    device = f"{'Handy 390 px' if width < 600 else 'Desktop 1280 px'}, {'dunkel' if theme == 'dark' else 'hell'}"
    dark = theme == "dark"
    import base64
    from html import escape

    frame = page.context.browser.new_context(  # type: ignore[union-attr]
        viewport={"width": max(width, 390), "height": 400}, device_scale_factor=2
    )
    try:
        fp = frame.new_page()
        bg, fg, muted = ("#111", "#f5f5f5", "#bbb") if dark else ("#fff", "#111", "#555")
        fp.set_content(
            f"<body style='margin:0;background:{bg};color:{fg};font:15px/1.4 system-ui,sans-serif'>"
            f"<div style='padding:12px 14px;border-bottom:3px solid #d97706'>"
            f"<b>Hier prüfen:</b> {escape(caption)}"
            f"<div style='color:{muted};font-size:13px;margin-top:4px'>{escape(device)}</div></div>"
            f"<div style='padding:12px 14px'><img style='max-width:100%;display:block' "
            f"src='data:image/png;base64,{base64.b64encode(raw).decode()}'></div></body>"
        )
        fp.wait_for_load_state()
        fp.screenshot(path=f"{shots}/{name}-{phase}-{width}-{theme}.png", full_page=True)
    finally:
        frame.close()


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
        section = card.locator("xpath=ancestor::section[1]")
        _clip(page, section if section.count() else card, "raumkarte", width, theme)
        page.goto("/app/uebersicht/raeume")
        expect(page.get_by_test_id("room-list")).to_be_visible()
        _clip(page, page.get_by_role("main"), "raumliste", width, theme)
    finally:
        page.context.close()


def test_room_list_marks_the_emergency_room_and_only_that_one(
    browser: Browser, two_rooms_server: LiveServer
) -> None:
    """Abnahme B3: In der Raumliste muss der Notbetrieb erkennbar sein, nicht nur „Ist —“."""
    page = _login(browser, two_rooms_server, 1280, 900, "light")
    try:
        page.goto("/app/uebersicht/raeume")
        bad = page.get_by_test_id("room-row").filter(has_text="Notbetrieb-Bad")
        wohn = page.get_by_test_id("room-row").filter(has_text="Wohnzimmer")
        expect(bad.get_by_test_id("room-status")).to_contain_text("Notbetrieb")
        expect(wohn).to_contain_text("Ist 20,5 °C")
        expect(wohn.get_by_test_id("room-status")).to_have_count(0)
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
        route.fulfill(status=500, content_type="text/plain", body="")

    empty_page.route("**/ui-api/rooms", fail)
    empty_page.goto("/app/auswertung/verlauf")
    main = empty_page.get_by_role("main")
    expect(main.get_by_role("alert")).to_contain_text("Die Räume konnten nicht geladen werden.")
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
@pytest.mark.parametrize("width,height", SIZES)
def test_shots_norooms_laden_fehler(
    browser: Browser, empty_server: LiveServer, width: int, height: int, theme: str
) -> None:
    """norooms-laden: Wochenpläne, solange die Raumliste lädt. norooms-fehler: Abruf scheitert
    wie hinter einem ausgefallenen Proxy (503 ohne Inhalt); die Meldung ist der echte Text der App."""
    page = _login(browser, empty_server, width, height, theme)
    try:
        held: list[Route] = []
        page.route("**/ui-api/rooms", lambda route: held.append(route))
        page.goto("/app/zeit/wochenplaene")
        main = page.get_by_role("main")
        page.wait_for_timeout(500)
        _clip(page, main, "norooms-laden", width, theme)
        held[0].continue_()
        page.unroute("**/ui-api/rooms")
        page.route(
            "**/ui-api/rooms",
            lambda route: route.fulfill(status=503, content_type="text/plain", body=""),
        )
        page.goto("/app/zeit/wochenplaene")
        page.wait_for_timeout(800)
        _clip(page, main, "norooms-fehler", width, theme)
    finally:
        page.context.close()


@pytest.fixture(scope="module")
def reader_user(empty_server: LiveServer) -> str:
    """Ein Konto, das Räume sehen, aber keine anlegen darf (einmal je Server angelegt)."""
    with empty_server.session() as session:
        create_login_user(session, "nur-lesen-2", READER_PASSWORD, [("zone.read", None)])
        session.commit()
    return "nur-lesen-2"


@pytest.fixture
def reader_page(browser: Browser, empty_server: LiveServer, reader_user: str) -> Iterator[Page]:
    context = browser.new_context(base_url=empty_server.base_url)
    page = context.new_page()
    page.goto("/app/login")
    page.get_by_label("Benutzername").fill(reader_user)
    page.get_by_label("Passwort", exact=True).fill(READER_PASSWORD)
    page.get_by_role("button", name="Anmelden", exact=True).click()
    page.wait_for_url(lambda url: "/login" not in url)
    yield page
    context.close()


# -- Konto ohne Anlegerecht: Laden und Fehler sagen nichts über Rechte ------------------------


def test_reader_loading_and_error_are_neutral_then_the_no_permission_card(
    reader_page: Page,
) -> None:
    held: list[Route] = []
    reader_page.route("**/ui-api/rooms", lambda route: held.append(route))
    reader_page.goto("/app/zeit/wochenplaene")
    main = reader_page.get_by_role("main")
    expect(main.get_by_role("status")).to_have_text("Wird geladen …")
    expect(main).not_to_contain_text("für dein Konto")
    held[0].continue_()
    expect(main).to_contain_text("Noch kein Raum für dein Konto sichtbar")
    reader_page.unroute("**/ui-api/rooms")
    reader_page.route(
        "**/ui-api/rooms",
        lambda route: route.fulfill(status=500, content_type="text/plain", body=""),
    )
    reader_page.goto("/app/auswertung/verlauf")
    expect(main.get_by_role("alert")).to_contain_text("Die Räume konnten nicht geladen werden.")
    expect(main).not_to_contain_text("für dein Konto")
    expect(main.get_by_role("link")).to_have_count(0)
    reader_page.unroute("**/ui-api/rooms")
    main.get_by_role("button", name="Erneut versuchen").click()
    expect(main).to_contain_text("Noch kein Raum für dein Konto sichtbar")


def test_reader_rooms_header_gives_the_button_space_back_once_the_list_answered(
    reader_page: Page,
) -> None:
    reader_page.set_viewport_size({"width": 390, "height": 844})
    reader_page.goto("/app/uebersicht/raeume")
    expect(reader_page.get_by_test_id("rooms-empty")).to_be_visible()
    expect(reader_page.get_by_test_id("room-create-slot")).to_have_count(1)
    expect(reader_page.get_by_test_id("room-create-slot")).to_be_hidden()


def test_admin_rooms_header_keeps_the_button_space(empty_page: Page) -> None:
    empty_page.goto("/app/uebersicht/raeume")
    expect(empty_page.get_by_test_id("room-create")).to_be_visible()
    expect(empty_page.get_by_test_id("room-create-slot")).to_be_visible()
