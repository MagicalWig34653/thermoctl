"""Abnahme f-1aaaa7b3: gemerkte Positionen zwischen PC und Handy (B1), „Nicht belegt“ (B3).

Bilder entstehen nur mit `THERMOCTL_SHOTS_DIR` (Kopf „Hier prüfen: …“).
"""

from __future__ import annotations

import base64
import os
from collections.abc import Iterator
from html import escape

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from browser_tests.live_server import LiveServer, _live_server
from tools.screenshot_seed import seed_demo

OVERLAPS = """() => {
  const r = [...document.querySelectorAll('.dm-node')].map((n) => n.getBoundingClientRect());
  let hits = 0;
  r.forEach((a, i) => r.slice(i + 1).forEach((b) => {
    if (a.left < b.right - 1 && b.left < a.right - 1
        && a.top < b.bottom - 1 && b.top < a.bottom - 1) hits++;
  }));
  return { nodes: r.length, hits };
}"""


@pytest.fixture
def demo_server() -> Iterator[LiveServer]:
    for server in _live_server(""):
        with server.session() as session:
            seed_demo(session, server.admin_password)
        yield server


def _page(browser: Browser, server: LiveServer, width: int, theme: str = "light") -> Page:
    context = browser.new_context(
        base_url=server.base_url,
        viewport={"width": width, "height": 844 if width < 600 else 900},
        color_scheme=theme,  # type: ignore[arg-type]
        has_touch=width < 600,
        locale="de-DE",
        reduced_motion="reduce",
    )
    page = context.new_page()
    page.goto("/app/login")
    page.get_by_label("Benutzername").fill(server.admin_username)
    page.get_by_label("Passwort", exact=True).fill(server.admin_password)
    page.get_by_role("button", name="Anmelden", exact=True).click()
    page.wait_for_url(lambda url: not url.endswith("/login"))
    return page


def _shot(page: Page, target: Locator, name: str, width: int, theme: str, caption: str) -> None:
    shots = os.environ.get("THERMOCTL_SHOTS_DIR")
    if not shots:
        return
    os.makedirs(shots, exist_ok=True)
    target.scroll_into_view_if_needed()
    page.wait_for_timeout(400)
    raw = base64.b64encode(target.screenshot(animations="disabled")).decode()
    dark = theme == "dark"
    bg, fg, muted = ("#111", "#f5f5f5", "#bbb") if dark else ("#fff", "#111", "#555")
    device = f"{'Handy 390 px' if width < 600 else 'PC 1280 px'}, {'dunkel' if dark else 'hell'}"
    browser = page.context.browser
    assert browser
    frame = browser.new_context(viewport={"width": width, "height": 400}, device_scale_factor=2)
    sheet = frame.new_page()
    sheet.set_content(
        f"<body style='margin:0;background:{bg};color:{fg};font:15px/1.4 system-ui,sans-serif'>"
        f"<div style='padding:12px 14px;border-bottom:3px solid #d97706'>"
        f"<b>Hier prüfen:</b> {escape(caption)}"
        f"<div style='color:{muted};font-size:13px;margin-top:4px'>{escape(device)}</div></div>"
        f"<div style='padding:12px 14px'><img style='max-width:100%;display:block' "
        f"src='data:image/png;base64,{raw}'></div></body>"
    )
    sheet.screenshot(path=f"{shots}/{name}-{width}-{theme}.png", full_page=True)
    frame.close()


def _at(page: Page, name: str) -> str:
    """Weltposition der Karte (Stil des Knotens), unabhängig von Zoom und Verschiebung."""
    grip = page.get_by_role("button", name=f"{name} verschieben (Pfeiltasten)", exact=True)
    return str(grip.evaluate("g => g.closest('.dm-node').getAttribute('style')"))


def _open_map(page: Page) -> Locator:
    page.goto("/app/geraete/karte?tab=karte")
    surface = page.get_by_test_id("device-map")
    expect(page.locator(".dm-node").first).to_be_visible()
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(500)
    return surface


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize(
    "first,second,name,caption",
    [
        (1280, 390, "Küche", "Am PC den Raum „Küche“ verschoben, am Handy geöffnet: "
         "keine Karte liegt auf einer anderen"),
        (390, 1280, "Heizkreis Küche", "Am Handy „Heizkreis Küche“ verschoben, am PC geöffnet: "
         "keine Karte liegt auf einer anderen"),
    ],
)
def test_moved_node_never_covers_another_on_the_other_device(
    browser: Browser, demo_server: LiveServer, theme: str,
    first: int, second: int, name: str, caption: str,
) -> None:
    page = _page(browser, demo_server, first, theme)
    _open_map(page)
    grip = page.get_by_role("button", name=f"{name} verschieben (Pfeiltasten)", exact=True)
    before = _at(page, name)
    grip.focus()
    page.keyboard.press("ArrowRight")
    page.keyboard.press("ArrowDown")
    expect(page.get_by_test_id("layout-status")).to_have_attribute("data-state", "saved")
    moved = _at(page, name)
    assert moved != before
    page.context.close()

    other = _page(browser, demo_server, second, theme)
    surface = _open_map(other)
    other.get_by_role("button", name="Einpassen").click()
    other.wait_for_timeout(400)
    assert _at(other, name) == moved, "gemerkte Position gilt auch auf dem anderen Gerät"
    result = other.evaluate(OVERLAPS)
    assert result["nodes"] > 10
    assert result["hits"] == 0, result
    slug = "pc-verschoben" if first > 600 else "handy-verschoben"
    _shot(other, surface, f"geraetekarte-{slug}", second, theme, caption)
    other.context.close()


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("width", [390, 1280])
def test_stored_use_is_removed_by_choosing_nicht_belegt(
    browser: Browser, demo_server: LiveServer, width: int, theme: str
) -> None:
    page = _page(browser, demo_server, width, theme)
    page.goto("/app/geraete/bediengeraete")
    card = page.locator('[data-testid="channel-read"][data-property="occupied_heating_setpoint"]')
    use = card.get_by_label("Verwendung")
    expect(use).to_have_value("zone_setpoint")
    use.select_option("")
    expect(card.get_by_test_id("save-hint")).to_have_text(
        "„Speichern“ entfernt die gespeicherte Belegung. Du wirst vorher gefragt."
    )
    _shot(page, card, "bediengeraete-entfernen", width, theme,
          "Geräte › Bediengeräte, Wandregler Wohnzimmer, „Was ankommt › Heiz-Sollwert“: "
          "gespeicherte „Verwendung“ auf „Nicht belegt“, „Speichern“ geht und sagt, was passiert")
    card.get_by_role("button", name="Speichern").click()
    dialog = page.get_by_role("dialog").or_(page.get_by_role("alertdialog"))
    expect(dialog).to_contain_text("entfernen")
    dialog.get_by_role("button", name="Kanal entfernen").click()
    expect(card.get_by_text("Kanal entfernt.")).to_be_visible()
    expect(use).to_have_value("")
    expect(card.get_by_role("button", name="Speichern")).to_be_disabled()
    page.context.close()
