"""UX-Prüfung 2026-12-05, U14/U16/U20/U22: Leer-, Lade- und Fehlerzustand mit nächstem Schritt."""

from __future__ import annotations

import re
from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Page, Route, expect

from browser_tests.conftest import LiveServer
from browser_tests.live_server import _live_server

pytestmark = pytest.mark.browser


@pytest.fixture(scope="module")
def empty_server() -> Iterator[LiveServer]:
    """Eine frische Anlage ohne einen einzigen Raum."""
    generator = _live_server("")
    server = next(generator)
    try:
        yield server
    finally:
        next(generator, None)


@pytest.fixture
def empty_page(browser: Browser, empty_server: LiveServer) -> Iterator[Page]:
    context = browser.new_context(base_url=empty_server.base_url)
    page = context.new_page()
    page.goto("/app/login")
    page.get_by_label("Benutzername").fill(empty_server.admin_username)
    page.get_by_label("Passwort", exact=True).fill(empty_server.admin_password)
    page.get_by_role("button", name="Anmelden", exact=True).click()
    page.wait_for_url(lambda url: "/login" not in url)
    yield page
    context.close()


def test_empty_plant_weekly_plans_name_the_next_step(empty_page: Page) -> None:
    empty_page.goto("/app/zeit/wochenplaene")
    state = empty_page.get_by_test_id("empty-state")
    expect(state.get_by_role("heading", name="Noch keine Räume angelegt")).to_be_visible()
    expect(state).to_contain_text("Ein Wochenplan gehört zu einem Raum")
    expect(state).not_to_contain_text("Keine Räume sichtbar")
    state.get_by_role("link", name="Ersten Raum anlegen").click()
    expect(empty_page).to_have_url(re.compile(r"/app/uebersicht/raeume$"))


def test_empty_plant_history_does_not_blame_the_account(empty_page: Page) -> None:
    empty_page.goto("/app/auswertung/verlauf")
    state = empty_page.get_by_test_id("empty-state")
    expect(state.get_by_role("heading", name="Noch keine Räume angelegt")).to_be_visible()
    expect(state).not_to_contain_text("Für dein Konto")
    expect(state.get_by_role("link", name="Ersten Raum anlegen")).to_be_visible()


def test_loading_state_has_a_page_frame(page: Page, live_server: LiveServer) -> None:
    release: list[Route] = []
    page.route("**/ui-api/bootstrap", lambda route: release.append(route))
    page.goto("/app/")
    frame = page.get_by_test_id("loading-frame")
    expect(frame).to_be_visible()
    expect(frame.get_by_role("banner")).to_contain_text("thermoctl")
    expect(frame.get_by_role("status")).to_have_text("Wird geladen …")
    assert frame.bounding_box() is not None
    release[0].continue_()
    expect(frame).to_have_count(0)


@pytest.mark.parametrize(
    ("path", "api"),
    [("/app/geraete/liste", "**/ui-api/devices"), ("/app/geraete/anlagenbild", "**/ui-api/plant")],
)
def test_server_error_on_devices_is_german_and_retryable(
    admin_page: Page, path: str, api: str
) -> None:
    admin_page.route(
        api,
        lambda route: route.fulfill(
            status=500, content_type="text/plain", body="Internal Server Error"
        ),
    )
    admin_page.goto(path)
    state = admin_page.get_by_test_id("error-state")
    expect(state).to_contain_text("noch einmal")
    expect(state).to_contain_text("Person, die die Anlage betreut")
    expect(state).not_to_contain_text("Internal Server Error")
    admin_page.unroute(api)
    state.get_by_role("button", name="Erneut versuchen").click()
    expect(admin_page.get_by_test_id("error-state")).to_have_count(0)
    expect(admin_page.get_by_role("heading", level=1)).to_be_visible()
