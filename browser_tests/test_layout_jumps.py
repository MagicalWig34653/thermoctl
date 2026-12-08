"""Zwei Layout-Sprünge der UX-Prüfung: U29 (Verlauf) und U30 (Verbindungen).

U29: Das Probebetrieb-Band erschien erst mit dem ersten geladenen Diagramm und schob Raumwahl,
Zeitraum und Karten nach unten. U30: Beim Laden stand eine Textzeile mit dem Matter-Kasten
darunter, die fertige Seite ist zweispaltig; der Kasten sprang weit nach unten (CLS 0,51).

Die Antwort, auf die die Seite wartet, wird festgehalten, bis der Ladezustand vermessen ist.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from playwright.sync_api import Page, Route, ViewportSize, expect

from browser_tests.conftest import sign_in
from browser_tests.live_server import LiveServer, _live_server
from browser_tests.seed import create_schedule_zone, seed_history

pytestmark = pytest.mark.browser

SIZES: list[ViewportSize] = [{"width": 390, "height": 844}, {"width": 1280, "height": 900}]
IDS = ["390", "1280"]
# Summe aller Verschiebungen ohne vorherige Eingabe, wie der Browser sie selbst zählt.
OBSERVE_SHIFTS = """
window.__cls = 0;
new PerformanceObserver((list) => {
  for (const e of list.getEntries()) if (!e.hadRecentInput) window.__cls += e.value;
}).observe({ type: 'layout-shift', buffered: true });
"""


@pytest.fixture(scope="module")
def server() -> Iterator[LiveServer]:
    generator = _live_server("")
    live = next(generator)
    try:
        with live.session() as session:
            for name in ("Wohnzimmer", "Bad"):
                seed_history(session, create_schedule_zone(session, name))
            session.commit()
        yield live
    finally:
        next(generator, None)


def _open(page: Page, server: LiveServer, size: ViewportSize) -> None:
    # Anmeldung in Desktopbreite: am Handy liegt „Abmelden“ im geschlossenen Menü.
    sign_in(page, f"{server.base_url}/login", server.admin_username, server.admin_password)
    page.set_viewport_size(size)


def _hold(page: Page, pattern: str) -> list[Route]:
    held: list[Route] = []
    page.route(pattern, lambda route: held.append(route))
    return held


def _tops(page: Page) -> dict[str, float]:
    targets = {
        "Raumwahl": page.get_by_test_id("history-room"),
        "Zeitraum": page.get_by_role("group", name="Zeitraum").first,
        "erste Karte": page.locator("main ul > li > section").first,
    }
    top = "e => e.getBoundingClientRect().top"
    return {name: locator.evaluate(top) for name, locator in targets.items()}


@pytest.mark.parametrize("size", SIZES, ids=IDS)
def test_history_dry_run_notice_moves_nothing(
    page: Page, server: LiveServer, size: ViewportSize
) -> None:
    _open(page, server, size)
    held = _hold(page, "**/ui-api/history?*")
    page.goto(f"{server.base_url}/app/auswertung/verlauf")
    expect(page.get_by_test_id("history-room")).to_be_visible()
    page.wait_for_timeout(300)
    assert held, "Der Verlauf wurde nicht abgefragt"
    before = _tops(page)

    for route in held:
        route.continue_()
    expect(page.get_by_test_id("chart-surface").first).to_be_visible()
    expect(page.get_by_test_id("history-dry-run")).to_be_visible()

    assert _tops(page) == before


@pytest.mark.parametrize("size", SIZES, ids=IDS)
def test_connections_loading_view_does_not_jump(
    page: Page, server: LiveServer, size: ViewportSize
) -> None:
    _open(page, server, size)
    page.add_init_script(OBSERVE_SHIFTS)
    held = _hold(page, "**/ui-api/interfaces")
    page.goto(f"{server.base_url}/app/system/verbindungen")
    expect(page.get_by_role("heading", name="Verbindungen")).to_be_visible()
    page.wait_for_timeout(500)  # die Matter-Abfrage ist in dieser Zeit beantwortet
    placeholders = page.get_by_test_id("loading-cards").locator("li")
    lefts = {
        placeholders.nth(i).evaluate("e => e.getBoundingClientRect().left")
        for i in range(placeholders.count())
    }
    page.evaluate("window.__cls = 0")

    held[0].continue_()
    expect(page.get_by_test_id("interfaces")).to_be_visible()
    expect(page.get_by_test_id("matter")).to_be_visible()
    page.wait_for_timeout(500)

    assert page.evaluate("window.__cls") < 0.1
    assert len(lefts) == (2 if size["width"] >= 1024 else 1)


def test_connections_failure_still_shows_matter(page: Page, server: LiveServer) -> None:
    _open(page, server, SIZES[1])
    page.route("**/ui-api/interfaces", lambda route: route.fulfill(status=500, body="{}"))
    page.goto(f"{server.base_url}/app/system/verbindungen")
    expect(page.get_by_role("button", name="Erneut versuchen")).to_be_visible()
    expect(page.get_by_test_id("matter")).to_be_visible()


def test_history_without_rooms_shows_no_dry_run_notice(page: Page, server: LiveServer) -> None:
    """Ohne Raum gibt es keine Sollwerte, über die das Band etwas sagen könnte."""
    _open(page, server, SIZES[1])

    def no_zones(route: Route) -> None:
        body = route.fetch().json()
        route.fulfill(json={**body, "zones": []})

    page.route("**/ui-api/bootstrap", no_zones)
    page.goto(f"{server.base_url}/app/auswertung/verlauf")
    expect(page.get_by_role("heading", name="Temperatur & Heizzeit")).to_be_visible()
    expect(page.get_by_text("Noch kein Raum").first).to_be_visible()
    expect(page.get_by_test_id("history-dry-run")).to_have_count(0)


def test_history_corrects_an_outdated_dry_run_notice_without_any_chart(
    page: Page, server: LiveServer
) -> None:
    """Wird scharf geschaltet, während die App offen ist, darf der Verlauf nicht weiter „steuert
    nichts“ behaupten, auch wenn kein Diagramm lädt."""
    _open(page, server, SIZES[1])
    calls: list[int] = []

    def armed_after_start(route: Route) -> None:
        body = route.fetch().json()
        calls.append(1)
        route.fulfill(json={**body, "control_armed": len(calls) > 1})

    page.route("**/ui-api/bootstrap", armed_after_start)
    _hold(page, "**/ui-api/history?*")
    page.goto(f"{server.base_url}/app/auswertung/verlauf")
    expect(page.get_by_test_id("history-room")).to_be_visible()
    expect(page.get_by_test_id("history-dry-run")).to_have_count(0)


# Oberkante und Höhe jeder Karte (Platzhalter oder fertig), von der Liste aus gemessen.
CARD_BOXES = "els => els.map((e) => [e.offsetTop, e.offsetHeight])"


def _loading_and_loaded(page: Page, server: LiveServer) -> tuple[list[list[int]], ...]:
    held = _hold(page, "**/ui-api/interfaces")
    page.goto(f"{server.base_url}/app/system/verbindungen")
    expect(page.get_by_test_id("loading-cards")).to_be_visible()
    page.wait_for_timeout(300)
    loading = page.locator("[data-testid=loading-cards] > li").evaluate_all(CARD_BOXES)
    held[0].fallback()
    expect(page.get_by_test_id("interfaces")).to_be_visible()
    page.wait_for_timeout(300)
    loaded = page.locator("[data-testid=interfaces] > li").evaluate_all(CARD_BOXES)
    page.unroute("**/ui-api/interfaces")
    return loading, loaded


def _assert_same_boxes(loading: list[list[int]], loaded: list[list[int]]) -> None:
    assert len(loading) == len(loaded)
    off = [(i, a, b) for i, (a, b) in enumerate(zip(loading, loaded, strict=True))
           if abs(a[0] - b[0]) > 2 or abs(a[1] - b[1]) > 2]
    assert not off, f"(Karte, [oben, hoch] beim Laden, fertig): {off}"


@pytest.mark.parametrize("size", SIZES, ids=IDS)
def test_connections_placeholders_have_card_size_on_first_visit(
    page: Page, server: LiveServer, size: ViewportSize
) -> None:
    _open(page, server, size)
    _assert_same_boxes(*_loading_and_loaded(page, server))


@pytest.mark.parametrize("size", SIZES, ids=IDS)
def test_connections_placeholders_follow_this_plant_on_the_next_visit(
    page: Page, server: LiveServer, size: ViewportSize
) -> None:
    """Andere Einrichtung, andere Kartenhöhen: ab dem zweiten Besuch passen die Platzhalter."""
    _open(page, server, size)

    def longer(route: Route) -> None:
        body = route.fetch().json()
        body["interfaces"][0]["hint"] = "Ein zusätzlicher Hinweis dieser Anlage. " * 6
        body["interfaces"] = body["interfaces"][:-1]
        route.fulfill(json=body)

    page.route("**/ui-api/interfaces", longer)
    page.goto(f"{server.base_url}/app/system/verbindungen")
    expect(page.get_by_test_id("interfaces")).to_be_visible()
    page.wait_for_timeout(300)
    page.unroute("**/ui-api/interfaces")
    page.route("**/ui-api/interfaces", longer)
    _assert_same_boxes(*_loading_and_loaded(page, server))
