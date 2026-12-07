"""UX U8: Die Räume-Liste zeigt je Zeile eine Hauptaktion, den Rest in einem Menü."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Locator, Page, expect

from browser_tests.conftest import LiveServer, sign_in
from browser_tests.contrast import OUTLINE_CONTRAST
from browser_tests.seed import create_login_user, create_schedule_zone

pytestmark = pytest.mark.browser

LIST = "/app/uebersicht/raeume"


def _room(live_server: LiveServer, name: str) -> int:
    """Der Testserver lebt die ganze Sitzung: jeder Test braucht seinen eigenen Raumnamen."""
    with live_server.session() as session:
        zone = create_schedule_zone(session, name)
        session.commit()
        return zone.id


def _row(page: Page, name: str) -> Locator:
    return page.get_by_test_id("room-row").filter(has_text=name)


def _visible_actions(row: Locator) -> list[str]:
    """Alles Bedienbare der Zeile außer dem Raumnamen (Überschrift der Zeile)."""
    return row.locator("a:not([data-testid=room-name]), button").evaluate_all(
        "els => els.filter(e => e.getClientRects().length)"
        ".map(e => e.getAttribute('aria-label') || e.textContent.trim())"
    )


def test_a_row_shows_one_main_action_and_no_sort_value(
    admin_page: Page, live_server: LiveServer
) -> None:
    _room(live_server, "Zeilenraum")
    admin_page.goto(LIST)
    row = _row(admin_page, "Zeilenraum")
    expect(row).to_contain_text("Soll")
    expect(row).not_to_contain_text("Sortierwert")
    assert _visible_actions(row) == [
        "Raum Zeilenraum bearbeiten",
        "Weitere Aktionen für Zeilenraum",
    ]


def test_the_remaining_actions_work_by_keyboard(admin_page: Page, live_server: LiveServer) -> None:
    zone_id = _room(live_server, "Tastenraum")
    admin_page.goto(LIST)
    trigger = _row(admin_page, "Tastenraum").get_by_role(
        "button", name="Weitere Aktionen für Tastenraum"
    )
    # Vom Hauptknopf einmal Tab, dann steht der Fokus auf dem Menü.
    _row(admin_page, "Tastenraum").get_by_role("button", name="Raum Tastenraum bearbeiten").focus()
    admin_page.keyboard.press("Tab")
    expect(trigger).to_be_focused()

    admin_page.keyboard.press("Enter")
    items = admin_page.get_by_role("menuitem")
    expect(items).to_have_text(["Zeitplan", "Geräte", "Datenfluss", "Löschen"])
    expect(items.nth(0)).to_be_focused()
    admin_page.keyboard.press("Escape")
    expect(admin_page.get_by_role("menu")).to_have_count(0)
    expect(trigger).to_be_focused()

    admin_page.keyboard.press("Enter")
    expect(items.nth(0)).to_be_focused()
    admin_page.keyboard.press("End")
    expect(items.nth(3)).to_be_focused()
    admin_page.keyboard.press("Enter")
    dialog = admin_page.get_by_role("dialog")
    expect(dialog).to_contain_text("Tastenraum")
    admin_page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    expect(trigger).to_be_focused()

    admin_page.keyboard.press("Enter")
    expect(items.nth(0)).to_be_focused()
    admin_page.keyboard.press("Enter")
    expect(admin_page).to_have_url(re.compile(rf"/app/zeit/wochenplaene\?zone={zone_id}$"))


def test_without_manage_rights_the_main_action_opens_the_room(
    page: Page, live_server: LiveServer
) -> None:
    zone_id = _room(live_server, "Leserraum")
    with live_server.session() as session:
        create_login_user(session, "leser", "leser-passwort-lang", [("zone.read", zone_id)])
        session.commit()
    sign_in(page, "/app/login", "leser", "leser-passwort-lang")
    page.goto(LIST)
    row = _row(page, "Leserraum")
    expect(row).to_contain_text("Soll")
    assert _visible_actions(row)[0] == "Raum Leserraum öffnen"
    trigger = row.get_by_role("button", name="Weitere Aktionen für Leserraum")
    if trigger.count():
        trigger.click()
        expect(page.get_by_role("menuitem", name="Löschen")).to_have_count(0)
        page.keyboard.press("Escape")
    row.get_by_role("link", name="Raum Leserraum öffnen").click()
    expect(page).to_have_url(re.compile(rf"/app/raeume/{zone_id}$"))


@pytest.mark.parametrize("accent", [None, "#92400e", "#eab308"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_keyboard_focus_on_the_row_buttons_is_clearly_visible(
    admin_page: Page, live_server: LiveServer, scheme: str, accent: str | None
) -> None:
    """WCAG 1.4.11: Fokusrahmen mindestens 3 : 1, auch mit dunkler oder heller Akzentfarbe."""
    name = f"Fokus{scheme}{(accent or 'standard').lstrip('#')}".capitalize()
    _room(live_server, name)
    admin_page.emulate_media(color_scheme=scheme)  # type: ignore[arg-type]
    if accent:
        admin_page.add_init_script(f"localStorage.setItem('thermoctl-accent', '{accent}')")
    admin_page.goto(LIST)
    row = _row(admin_page, name)
    main = row.get_by_role("button", name=f"Raum {name} bearbeiten")
    menu = row.get_by_role("button", name=f"Weitere Aktionen für {name}")
    # Per Tab dorthin, nur dann gilt :focus-visible so wie beim Menschen.
    row.get_by_test_id("room-name").focus()
    for button in (main, menu):
        admin_page.keyboard.press("Tab")
        expect(button).to_be_focused()
        admin_page.wait_for_timeout(400)  # Knöpfe blenden Farben über (transition-all)
        assert button.evaluate(OUTLINE_CONTRAST) >= 3
