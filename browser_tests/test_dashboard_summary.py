"""Startseite, Abschnitt „Auf einen Blick“ im Standardlayout (Karte E412DA46).

- Jede Kennzahl hat ihr eigenes Symbol; die Außentemperatur ohne Quelle zeigt kein
  Warndreieck (las sich wie ein Fehlalarm).
- Der Anlagenstatus steht allein unter den vier Kennzahlen und füllt die Zeile, statt
  eine halbe Breite mit leerem Platz daneben zu lassen; am Schreibtisch stehen seine drei
  Zustände nebeneinander, am Handy untereinander.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from playwright.sync_api import Page, expect

from browser_tests.conftest import LiveServer
from browser_tests.live_server import _live_server
from browser_tests.seed import create_schedule_zone

pytestmark = pytest.mark.browser


@pytest.fixture(scope="module")
def live_server() -> Iterator[LiveServer]:
    """Eigener Server: Das Standardlayout gilt nur, solange niemand die Übersicht gespeichert
    hat -- auf dem geteilten Server tut das `test_dashboard_admin.py`."""
    generator = _live_server("")
    server = next(generator)
    with server.session() as session:
        create_schedule_zone(session, "Wohnzimmer")
        session.commit()
    yield server
    generator.close()


def _box(page: Page, selector: str) -> dict[str, float]:
    box = page.locator(selector).first.bounding_box()
    assert box is not None, selector
    return box


def _metric(page: Page, title: str):  # noqa: ANN202 -- Playwright-Locator
    return page.get_by_test_id("tile-metric").filter(
        has=page.get_by_role("heading", name=title, exact=True)
    )


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_desktop_summary_icons_and_full_width_status(admin_page: Page, scheme: str) -> None:
    admin_page.emulate_media(color_scheme=scheme)  # type: ignore[arg-type]
    admin_page.set_viewport_size({"width": 1280, "height": 900})
    admin_page.goto("/app/")
    expect(admin_page.get_by_test_id("tile-system")).to_be_visible()

    # Symbole: je Kennzahl ein eigenes, kein Warndreieck bei fehlender Außentemperatur-Quelle.
    outdoor = _metric(admin_page, "Außentemperatur")
    expect(outdoor).to_contain_text("Keine Quelle gewählt")
    expect(outdoor.locator("svg[class*='lucide-thermometer']")).to_have_count(1)
    expect(outdoor.locator("svg[class*='triangle-alert']")).to_have_count(0)
    expect(
        _metric(admin_page, "Sichtbare Räume").locator("svg[class*='lucide-house']")
    ).to_have_count(1)
    expect(
        _metric(admin_page, "Heizanforderung").locator("svg[class*='lucide-flame']")
    ).to_have_count(1)

    # Kein leerer Bereich neben dem Anlagenstatus: Kachel so breit wie das Raster.
    grid = admin_page.locator("ul.dash-grid").filter(has=admin_page.get_by_test_id("tile-system"))
    grid_box = grid.bounding_box()
    tile_box = _box(admin_page, "li.dash-tile[data-kind='system']")
    assert grid_box is not None
    assert abs(tile_box["x"] - grid_box["x"]) < 2, (tile_box, grid_box)
    assert abs(tile_box["width"] - grid_box["width"]) < 2, (tile_box, grid_box)

    # Breite Kachel: die drei Zustände stehen in einer Zeile.
    tops = [
        round(_box(admin_page, f"[data-testid='tile-system-{row}']")["y"])
        for row in ("armed", "sending", "role")
    ]
    assert len(set(tops)) == 1, tops


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_phone_summary_stacks_without_horizontal_scroll(admin_page: Page, scheme: str) -> None:
    admin_page.emulate_media(color_scheme=scheme)  # type: ignore[arg-type]
    admin_page.set_viewport_size({"width": 390, "height": 844})
    admin_page.goto("/app/")
    expect(admin_page.get_by_test_id("tile-system")).to_be_visible()
    outdoor = _metric(admin_page, "Außentemperatur")
    expect(outdoor.locator("svg[class*='triangle-alert']")).to_have_count(0)
    tops = [
        _box(admin_page, f"[data-testid='tile-system-{row}']")["y"]
        for row in ("armed", "sending", "role")
    ]
    assert tops == sorted(tops) and len(set(tops)) == 3, tops
    overflow = admin_page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )
    assert overflow <= 0, f"waagrechtes Scrollen um {overflow}px"
