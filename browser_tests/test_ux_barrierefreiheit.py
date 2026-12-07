"""U25/U26 (Barrierefreiheit) im echten Browser: Hilfe-Knopf neben der Überschrift, Aktionsnamen mit Ziel.

Mit `THERMOCTL_SHOTS_DIR` entstehen Bilder je Breite (390/1280) und Thema (hell/dunkel);
`THERMOCTL_SHOTS_PHASE` (vorher/nachher) steht in Bildunterschrift und Dateiname. Mit
`THERMOCTL_A11Y_DIR` wird zusätzlich der Accessibility-Snapshot (Namen) je Seite abgelegt.
"""

# ruff: noqa: E501  (Bildunterschriften bewusst in einer Zeile)

from __future__ import annotations

import os

import pytest
from playwright.sync_api import Browser, Page, expect

from browser_tests.live_server import LiveServer
from browser_tests.seed import create_login_user, create_schedule_zone
from thermoctl.db.models.zone import SetpointMode

pytestmark = pytest.mark.browser

SIZES = [(1280, 900), (390, 844)]
THEMES = ["light", "dark"]
PERSON = "kollegin-nord"
# Für die Vorher-Bilder läuft derselbe Gang gegen den alten Stand: nur Bilder, keine Zusicherungen.
VORHER = os.environ.get("THERMOCTL_SHOTS_PHASE") == "vorher"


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


def _shot(page: Page, name: str, width: int, theme: str, caption: str) -> None:
    a11y = os.environ.get("THERMOCTL_A11Y_DIR")
    phase = os.environ.get("THERMOCTL_SHOTS_PHASE", "nachher")
    if a11y:
        os.makedirs(a11y, exist_ok=True)
        with open(f"{a11y}/{name}-{phase}-{width}-{theme}.txt", "w", encoding="utf-8") as fh:
            fh.write(page.locator("main").aria_snapshot())
    shots = os.environ.get("THERMOCTL_SHOTS_DIR")
    if not shots:
        return
    os.makedirs(shots, exist_ok=True)
    page.evaluate(
        """(t) => { const d = document.createElement('div'); d.textContent = t;
        d.style.cssText = 'position:sticky;top:0;z-index:99999;background:#fff3b0;color:#000;'
          + 'padding:6px 10px;font:600 13px system-ui;border-bottom:2px solid #c9a400';
        document.body.prepend(d); }""",
        f"{phase.capitalize()} · {caption}",
    )
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(400)
    page.screenshot(path=f"{shots}/{name}-{phase}-{width}-{theme}.png", full_page=True)


def _crop(page: Page, heading_id: str, name: str, width: int, theme: str) -> None:
    """Ausschnitt um eine Überschrift samt Hilfe-Knopf, damit die Ausrichtung beurteilt werden kann."""
    shots = os.environ.get("THERMOCTL_SHOTS_DIR")
    if not shots:
        return
    phase = os.environ.get("THERMOCTL_SHOTS_PHASE", "nachher")
    card = page.locator(f"#{heading_id}").locator("xpath=ancestor::*[contains(@class,'rounded')][1]")
    card.scroll_into_view_if_needed()
    card.screenshot(path=f"{shots}/{name}-ausschnitt-{phase}-{width}-{theme}.png")


@pytest.fixture(scope="module")
def seeded(live_server: LiveServer) -> None:
    with live_server.session() as session:
        create_schedule_zone(session, "Anlagen-Bad")
        create_login_user(session, PERSON, "Passwort-fuer-Test-1", [])
        session.add(SetpointMode(code="gaeste", name="Gäste", sort_order=50, is_builtin=False))
        session.commit()


def _assert_help_beside_heading(page: Page) -> None:
    """Keine Überschrift trägt „Hilfe zu …“ im Namen, und jeder Hilfe-Knopf hat eine Überschrift als Nachbarn."""
    # Der zugängliche Name zählt (Rolle „heading“), nicht der sichtbare Text: das Symbol im Knopf trägt keinen.
    polluted = page.get_by_role("heading", name="Hilfe zu", exact=False).all_inner_texts()
    assert not polluted, polluted
    assert page.get_by_role("button", name="Hilfe zu", exact=False).count() > 0
    # Abnahme-Befund 3: Der Knopf sitzt mittig zur Überschrift, nicht tiefer (Außenabstand der Überschrift).
    off = page.evaluate(
        """() => [...document.querySelectorAll('h1,h2,h3')].flatMap((h) => {
          const b = h.nextElementSibling;
          if (!b || !b.matches('button[aria-label^="Hilfe zu"]')) return [];
          const hr = h.getBoundingClientRect(), br = b.getBoundingClientRect();
          const d = Math.abs((hr.top + hr.bottom) / 2 - (br.top + br.bottom) / 2);
          return d > 2 ? [h.textContent + ': ' + d.toFixed(1)] : [];
        })"""
    )
    assert off == [], off


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("width,height", SIZES)
@pytest.mark.parametrize(
    "path,slug,caption",
    [
        ("/app/system/betrieb", "u25-betrieb", "Hier prüfen: Hilfe-Knöpfe stehen neben den Karten-Überschriften (Betrieb)."),
        ("/app/auswertung/verschleiss", "u25-verschleiss", "Hier prüfen: Hilfe-Knopf neben der Seitenüberschrift (Relaisverschleiß)."),
        ("/app/system/verbund", "u25-verbund", "Hier prüfen: Hilfe-Knopf neben „Diese Instanz“."),
    ],
)
def test_u25_help_button_sits_beside_the_heading(
    browser: Browser, live_server: LiveServer, seeded: None, path: str, slug: str, caption: str, width: int, height: int, theme: str
) -> None:
    page = _login(browser, live_server, width, height, theme)
    try:
        page.goto(path)
        page.get_by_role("heading").first.wait_for()
        page.wait_for_load_state("networkidle")
        if not VORHER:
            _assert_help_beside_heading(page)
        _shot(page, slug, width, theme, caption)
        if slug == "u25-verbund":
            _crop(page, "cluster-title", "u25-verbund-instanz", width, theme)
    finally:
        page.context.close()


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("width,height", SIZES)
def test_u25_room_page_headings_have_no_help_text(
    browser: Browser, live_server: LiveServer, seeded: None, width: int, height: int, theme: str
) -> None:
    page = _login(browser, live_server, width, height, theme)
    try:
        page.goto("/app/uebersicht/raeume")
        page.get_by_role("link", name="Anlagen-Bad").first.click()
        page.locator("#rt-title").wait_for(state="attached")
        page.wait_for_load_state("networkidle")
        if not VORHER:
            _assert_help_beside_heading(page)
        _shot(page, "u25-raum", width, theme, "Hier prüfen: Hilfe-Knöpfe neben den Überschriften der Raumseite.")
        _crop(page, "next-title", "u25-raum-naechste-phase", width, theme)
        _crop(page, "opmode-title", "u25-raum-betriebsart", width, theme)
    finally:
        page.context.close()


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("width,height", SIZES)
def test_u26_people_actions_name_their_target(
    browser: Browser, live_server: LiveServer, seeded: None, width: int, height: int, theme: str
) -> None:
    page = _login(browser, live_server, width, height, theme)
    try:
        page.goto("/app/personen/rechte")
        row = page.locator(f'[data-testid="user-row"][data-username="{PERSON}"]')
        expect(row).to_be_visible()
        if not VORHER:
            expect(row.get_by_role("button", name=f"Vorschau für {PERSON}")).to_be_visible()
            expect(row.get_by_role("button", name=f"Passwort setzen für {PERSON}")).to_be_visible()
            expect(row.get_by_role("button", name=f"Sperren: {PERSON}")).to_be_visible()
            # Der sichtbare Text bleibt kurz.
            expect(row.get_by_role("button", name=f"Sperren: {PERSON}")).to_have_text("Sperren")
            expect(row.get_by_role("combobox", name=f"Gruppe: {PERSON}")).to_be_visible()
        _shot(page, "u26-personen", width, theme, "Hier prüfen: Knöpfe sehen gleich aus, heißen für Screenreader aber „… für <Person>“.")
        if not VORHER:
            row.get_by_role("button", name=f"Sperren: {PERSON}").click()
            dialog = page.get_by_role("dialog")
            expect(dialog.get_by_role("button", name=f"Sperren: {PERSON}")).to_have_text("Sperren")
    finally:
        page.context.close()


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("width,height", SIZES)
def test_u26_mode_actions_and_plant_link_name_their_target(
    browser: Browser, live_server: LiveServer, seeded: None, width: int, height: int, theme: str
) -> None:
    page = _login(browser, live_server, width, height, theme)
    try:
        page.goto("/app/heizung/modi")
        page.get_by_text("Wird geladen").first.wait_for(state="detached")
        if not VORHER:
            expect(page.get_by_role("button", name="Speichern: Modus Tag")).to_have_text("Speichern")
            expect(page.get_by_role("group", name="Modus Tag")).to_be_visible()
            for feld in ("Name", "Kürzel", "Reihenfolge"):
                expect(page.get_by_role("textbox", name=f"{feld}: Modus Gäste")).to_be_visible()
            expect(page.get_by_role("button", name="Löschen: Modus Gäste")).to_have_text("Löschen")
        _shot(page, "u26-modi", width, theme, "Hier prüfen: Speichern/Löschen je Modus nennen den Modus im Namen.")
        page.goto("/app/geraete/anlagenbild")
        page.get_by_text("Wird geladen").first.wait_for(state="detached")
        if not VORHER:
            expect(page.get_by_role("link", name="Zuordnung ändern: Anlagen-Bad")).to_have_text("Zuordnung ändern")
        _shot(page, "u26-anlagenbild", width, theme, "Hier prüfen: „Zuordnung ändern“ nennt den Raum im Namen.")
    finally:
        page.context.close()
