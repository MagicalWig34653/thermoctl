"""U34: Am Handy springt beim Übergang Laden -> Inhalt auf keiner der genannten Seiten mehr als 0,1.

Alle `ui-api`-Antworten außer `bootstrap` werden festgehalten, die Seite steht im Ladezustand;
dann gibt der Test sie frei und zählt die Verschiebungen, die der Browser selbst meldet
(`layout-shift` ohne vorherige Eingabe, wie `tools/load_ux_evidence.py`).
"""

from __future__ import annotations

from collections.abc import Iterator
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import Browser, Route, StorageState

from browser_tests.conftest import sign_in
from browser_tests.live_server import LiveServer, _live_server
from tools.screenshot_seed import seed_demo

pytestmark = pytest.mark.browser

PAGES = [
    "/app/auswertung/verlauf",
    "/app/system/verbindungen",
    "/app/heizung/aussenfuehler",
    "/app/heizung/regelvorgaben",
    "/app/heizung/fenster",
    "/app/system/meldungen",
    "/app/system/betrieb",
    "/app/geraete/bediengeraete",
    "/app/geraete/karte",
    "/app/uebersicht/raeume",
    "/app/heizung/notbetrieb",
    "/app/geraete/anlagenbild",
]
OBSERVE_SHIFTS = """
window.__cls = 0;
new PerformanceObserver((list) => {
  for (const e of list.getEntries()) if (!e.hadRecentInput) window.__cls += e.value;
}).observe({ type: 'layout-shift', buffered: true });
"""
LIMIT = 0.1


@pytest.fixture(scope="module")
def server() -> Iterator[LiveServer]:
    # Dieselbe erfundene Anlage wie bei der Messung (`tools/load_ux_evidence.py`): Mit zwei Räumen
    # sind die Seiten zu kurz, um zu springen.
    generator = _live_server("", admin_username="demo-verwaltung")
    live = next(generator)
    try:
        with live.session() as session:
            seed_demo(session, live.admin_password)
            session.commit()
        yield live
    finally:
        next(generator, None)


@pytest.fixture(scope="module")
def signed_in(browser: Browser, server: LiveServer) -> StorageState:
    context = browser.new_context(base_url=server.base_url)
    sign_in(
        context.new_page(),
        f"{server.base_url}/login",
        server.admin_username,
        server.admin_password,
    )
    state = context.storage_state()
    context.close()
    return state


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("path", PAGES)
def test_mobile_page_does_not_jump_while_loading(
    browser: Browser, server: LiveServer, signed_in: StorageState, path: str, scheme: str
) -> None:
    # Frischer Aufruf in eigenem Handy-Fenster, nicht aus der laufenden App heraus.
    context = browser.new_context(
        base_url=server.base_url,
        viewport={"width": 390, "height": 844},
        has_touch=True,
        color_scheme="light" if scheme == "light" else "dark",
        locale="de-DE",
        reduced_motion="reduce",
        storage_state=signed_in,
    )
    context.add_init_script(OBSERVE_SHIFTS)
    page = context.new_page()
    held: list[Route] = []

    def hold(route: Route) -> None:
        if urlsplit(route.request.url).path.endswith("/bootstrap"):
            route.fallback()
        else:
            held.append(route)

    page.route("**/ui-api/**", hold)
    page.goto(path, wait_until="domcontentloaded")
    page.wait_for_timeout(1500)
    for route in held:
        route.fallback()
    page.unroute("**/ui-api/**")
    page.wait_for_load_state("networkidle")
    page.wait_for_function(
        "document.querySelectorAll('.animate-pulse,[aria-busy=\"true\"]').length === 0",
        timeout=10_000,
    )
    page.wait_for_timeout(400)

    cls = page.evaluate("window.__cls")
    context.close()
    print(f"CLS {path} {scheme}: {cls:.3f}")
    assert cls < LIMIT, f"{path} ({scheme}): CLS {cls:.3f}"
