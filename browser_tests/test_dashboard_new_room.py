"""A room created after the overview was saved shows up on it (card 28CE5F73).

The whole way through the interface: remove one room tile, save, create a room on the rooms
page, open the overview again. Set `THERMOCTL_SHOTS` to a directory to keep screenshots.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect

from browser_tests.conftest import LiveServer
from browser_tests.live_server import _live_server
from tools.screenshot_seed import seed_demo

pytestmark = pytest.mark.browser

VIEWPORTS = {
    "desktop": {"width": 1280, "height": 900},
    "tablet": {"width": 820, "height": 1180},
    "phone": {"width": 390, "height": 844},
}
NEW_ROOM = "Gästezimmer"


@pytest.fixture
def demo_server() -> Iterator[LiveServer]:
    for server in _live_server(""):
        with server.session() as session:
            seed_demo(session, server.admin_password)
        yield server


def _rooms(page: Page):  # type: ignore[no-untyped-def]
    return page.locator("[data-testid='dash-section']", has=page.get_by_text("Deine Räume"))


def _shot(page: Page, name: str) -> None:
    directory = os.environ.get("THERMOCTL_SHOTS")
    if directory:
        section = _rooms(page)
        expect(section.get_by_text("Wird geladen")).to_have_count(0)
        page.wait_for_timeout(1000)  # tile data arrives after the frame
        # The fixed header and the skip link would lie across a tall element screenshot.
        page.evaluate(
            """() => document.querySelectorAll('body *').forEach((el) => {
                const fixed = ['fixed', 'sticky'].includes(getComputedStyle(el).position);
                if (fixed || el.textContent.trim() === 'Zum Inhalt') el.style.opacity = '0';
            })"""
        )
        section.screenshot(path=str(Path(directory) / f"{name}.png"))


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("device", ["desktop", "tablet", "phone"])
def test_a_new_room_appears_on_a_saved_overview(
    browser: Browser, demo_server: LiveServer, device: str, theme: str
) -> None:
    page = browser.new_page(
        base_url=demo_server.base_url,
        viewport=VIEWPORTS[device],  # type: ignore[arg-type]
        color_scheme=theme,  # type: ignore[arg-type]
    )
    page.goto("/login")
    page.get_by_label("Benutzername").fill(demo_server.admin_username)
    page.get_by_label("Passwort").fill(demo_server.admin_password)
    page.get_by_role("button", name="Anmelden").click()

    page.get_by_test_id("edit-layout").click()
    remove = _rooms(page).get_by_role("button", name="(der Raum bleibt bestehen)")
    expect(remove.first).to_be_visible()
    count = remove.count()
    removed = str(remove.first.get_attribute("aria-label")).split("„")[1].split("“")[0]
    remove.first.click()
    page.get_by_test_id("save").click()
    expect(page.get_by_test_id("edit-bar")).to_have_count(0)
    tiles = _rooms(page).locator("li.dash-tile")
    expect(tiles).to_have_count(count - 1)
    expect(_rooms(page)).not_to_contain_text(removed)
    _shot(page, f"{device}-{theme}-before")

    page.goto("/app/uebersicht/raeume")
    page.get_by_test_id("room-create").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Anzeigename").fill(NEW_ROOM)
    dialog.get_by_label("Technischer Name").fill("gaestezimmer")
    dialog.get_by_role("button", name="Raum anlegen").click()
    expect(dialog).to_have_count(0)

    page.goto("/app/")
    expect(tiles.first).to_be_visible()
    _shot(page, f"{device}-{theme}-after")
    expect(tiles).to_have_count(count)
    expect(tiles.last).to_contain_text(NEW_ROOM)
    expect(_rooms(page)).not_to_contain_text(removed)
    page.close()
