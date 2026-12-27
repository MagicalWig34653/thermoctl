"""Wochenplan am Handy: „Neue Zeit anlegen“ steht unmittelbar unter dem Raster und öffnet
den einzigen Weg dorthin als Dialog."""

from __future__ import annotations

import os
import re

import pytest
from playwright.sync_api import Page, expect

from browser_tests.conftest import LiveServer
from browser_tests.contrast import TEXT_CONTRAST
from browser_tests.seed import create_schedule_zone

pytestmark = pytest.mark.browser

PHONE = {"width": 390, "height": 844}
SHOTS = os.environ.get("THERMOCTL_SHOT_DIR")


def _shot(page: Page, name: str) -> None:
    if SHOTS:
        os.makedirs(SHOTS, exist_ok=True)
        page.screenshot(path=os.path.join(SHOTS, name), full_page=False)


def _open_plan(page: Page, live_server: LiveServer, name: str) -> None:
    with live_server.session() as session:
        create_schedule_zone(session, name)
        session.commit()
    page.goto("/app/zeit/wochenplaene")
    expect(page.get_by_test_id("plan-card")).to_be_visible()


def test_form_link_is_visible_on_a_phone_without_scrolling_far_and_focuses_the_form(
    admin_page: Page, live_server: LiveServer
) -> None:
    admin_page.set_viewport_size(PHONE)
    _open_plan(admin_page, live_server, "Handy-Raum")
    link = admin_page.get_by_test_id("new-time-open")
    expect(link).to_be_visible()
    # Sichtbar innerhalb von höchstens anderthalb Bildschirmhöhen, nicht erst ~1500 px tiefer.
    top = link.evaluate("el => el.getBoundingClientRect().top + window.scrollY")
    assert top < 1.5 * PHONE["height"], f"Link liegt bei {top}px"
    grid_bottom = admin_page.get_by_test_id("week-grid").evaluate(
        "el => el.getBoundingClientRect().bottom + window.scrollY"
    )
    assert 0 <= top - grid_bottom <= 24, f"{top - grid_bottom}px zwischen Raster und Einstieg"
    expect(link).to_have_text("Neue Zeit anlegen")
    _shot(admin_page, "handy-plan.png")
    link.scroll_into_view_if_needed()
    _shot(admin_page, "handy-link.png")

    link.click()
    heading = admin_page.get_by_role("dialog").get_by_role("heading", name="Neue Zeit anlegen")
    expect(heading).to_be_in_viewport()
    expect(admin_page.get_by_test_id("new-point")).to_be_in_viewport()
    _shot(admin_page, "handy-formular.png")


def test_form_link_on_desktop(admin_page: Page, live_server: LiveServer) -> None:
    admin_page.set_viewport_size({"width": 1280, "height": 900})
    _open_plan(admin_page, live_server, "Desktop-Raum")
    expect(admin_page.get_by_test_id("new-time-open")).to_be_visible()
    _shot(admin_page, "desktop-plan.png")
    admin_page.get_by_test_id("new-time-open").click()
    expect(admin_page.get_by_role("dialog", name="Neue Zeit anlegen")).to_be_visible()
    _shot(admin_page, "desktop-formular.png")
    assert re.search(r"/app/", admin_page.url)


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_form_link_is_legible_in_light_and_dark(
    admin_page: Page, live_server: LiveServer, scheme: str
) -> None:
    """Der Einstieg muss hell wie dunkel lesbar sein."""
    admin_page.emulate_media(color_scheme=scheme)  # type: ignore[arg-type]
    admin_page.set_viewport_size(PHONE)
    _open_plan(admin_page, live_server, f"Kontrast-Raum {scheme}")
    link = admin_page.get_by_test_id("new-time-open")
    expect(link).to_be_visible()
    ratio = link.evaluate(TEXT_CONTRAST)
    assert ratio >= 4.5, f"Einstieg „Neue Zeit anlegen“ ({scheme}): {ratio:.2f}:1"
