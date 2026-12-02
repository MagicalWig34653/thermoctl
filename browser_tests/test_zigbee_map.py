"""Seite „Zigbee-Netz“ im echten Browser (Karte 1E9E3185): Diagramm und Liste, schwache Stellen,
Abruf mit Drosselung und Nachladen -- hell, dunkel, 1100 und 390 px.

ABFANG: Das Backend (`/ui-api/zigbee-map`) entsteht parallel auf einem anderen Zweig. Hier
werden die beiden Endpunkte deshalb per Playwright-Routenabfang (`page.route`) mit den
nachgebildeten Fixtures aus `frontend/src/lib/devices/fixtures/` beantwortet.
Sobald das Backend gemerged ist, ersetzt der Hauptauftrag den Abfang durch den echten
Endpunkt. Die Fixtures sind nach dem Format von Zigbee2MQTT (`bridge/response/networkmap`,
Typ `raw`) nachgebildet, keine Aufzeichnung aus einer echten Anlage.

Screenshots entstehen nur, wenn `THERMOCTL_SHOT_DIR` gesetzt ist (für `docs/bilder`).

Aufruf: `pytest -c browser_tests/pytest.ini browser_tests/test_zigbee_map.py`.
"""

from __future__ import annotations

import copy
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import pytest
from playwright.sync_api import Browser, Page, Route, expect

from browser_tests.live_server import REPO_ROOT, LiveServer

pytestmark = pytest.mark.browser
Scheme = Literal["light", "dark"]

FIXTURES = REPO_ROOT / "frontend/src/lib/devices/fixtures"
SHOT_DIR = os.environ.get("THERMOCTL_SHOT_DIR")


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


def fixture(
    name: str, *, taken_ago_s: int | None = 180, next_in_s: int | None = 120
) -> dict[str, Any]:
    """Fixture mit Zeitstempeln relativ zu jetzt (sonst wären „Stand“ und Drosselung veraltet)."""
    data: dict[str, Any] = json.loads((FIXTURES / f"zigbee-map-{name}.json").read_text("utf-8"))
    now = datetime.now(UTC)
    # „Zuletzt gesehen“ der Knoten mitschieben: die Fixture ist auf 05:00 Uhr bezogen.
    shift = now - datetime(2026, 12, 2, 5, 0, tzinfo=UTC)
    for node in data["nodes"]:
        if node["last_seen"]:
            seen = datetime.fromisoformat(node["last_seen"].replace("Z", "+00:00"))
            node["last_seen"] = _iso(seen + shift)
    data["taken_at"] = (
        None
        if taken_ago_s is None or name in ("none", "mqtt-off")
        else _iso(now - timedelta(seconds=taken_ago_s))
    )
    data["next_request_at"] = (
        None if next_in_s is None else _iso(now + timedelta(seconds=next_in_s))
    )
    if name == "requested":
        data["requested_at"] = _iso(now - timedelta(seconds=10))
    return data


class Backend:
    """Nachbildung der beiden Endpunkte; Antworten stellt der Test pro Aufruf ein."""

    def __init__(self, get: dict[str, Any]) -> None:
        self.get_queue: list[dict[str, Any]] = [get]
        self.post: tuple[int, dict[str, Any], dict[str, str]] | None = None
        self.posts = 0

    def on_get(self, route: Route) -> None:
        body = self.get_queue[0] if len(self.get_queue) == 1 else self.get_queue.pop(0)
        route.fulfill(status=200, json=body, headers={"Cache-Control": "no-store"})

    def on_post(self, route: Route) -> None:
        self.posts += 1
        assert self.post is not None, "unerwarteter Abruf"
        status, body, headers = self.post
        route.fulfill(status=status, json=body, headers=headers)


def _with_zigbee_navigation(route: Route) -> None:
    """Der Server kennt `/zigbee` in `navigation.py` erst nach dem Merge des Backend-Zweigs; ohne
    den Eintrag zeigt die Oberfläche „Nicht verfügbar“. Wird mit dem Abfang oben entfernt."""
    response = route.fetch()
    body = response.json()
    nav = body.get("navigation")
    if isinstance(nav, list) and not any(item.get("path") == "/zigbee" for item in nav):
        nav.append({"path": "/zigbee", "label": "Zigbee-Netz", "section": "system"})
    route.fulfill(response=response, json=body)


def _open(
    browser: Browser, server: LiveServer, scheme: Scheme, width: int, backend: Backend
) -> tuple[Page, list[str]]:
    context = browser.new_context(
        base_url=server.base_url,
        color_scheme=scheme,
        viewport={"width": width, "height": 900},
        has_touch=width < 500,
        locale="de-DE",
    )
    errors: list[str] = []
    page = context.new_page()
    page.on("pageerror", lambda exc: errors.append(f"[pageerror] {exc}"))
    page.on(
        "console",
        lambda m: (
            errors.append(f"[console] {m.text}")
            if m.type == "error" and not m.text.startswith("Failed to load resource:")
            else None
        ),
    )
    page.route("**/ui-api/bootstrap", _with_zigbee_navigation)
    page.route("**/ui-api/zigbee-map", backend.on_get)
    page.route("**/ui-api/zigbee-map/refresh", backend.on_post)
    page.goto("/login")
    page.get_by_label("Benutzername").fill(server.admin_username)
    page.get_by_label("Passwort").fill(server.admin_password)
    page.get_by_role("button", name="Anmelden", exact=True).click()
    page.wait_for_url(lambda url: "/login" not in url)
    page.goto("/app/geraete/zigbee")
    return page, errors


def _no_horizontal_scroll(page: Page) -> None:
    overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    assert overflow <= 0, f"Seite scrollt waagerecht um {overflow} px"


def _shot(page: Page, scheme: Scheme, width: int) -> None:
    if not SHOT_DIR:
        return
    out = Path(SHOT_DIR)
    out.mkdir(parents=True, exist_ok=True)
    theme = "hell" if scheme == "light" else "dunkel"
    name = f"zigbee-netz-{theme}-{'desktop' if width > 500 else 'mobil'}.png"
    page.screenshot(path=str(out / name), full_page=True)
    if width < 500:  # Die Ganzseite ist auf dem Handy sehr hoch: Diagramm zusätzlich für sich.
        page.get_by_label("Netzdiagramm").first.screenshot(
            path=str(out / name.replace(".png", "-diagramm.png"))
        )


SCHEMES = [("light", 1100), ("dark", 1100), ("light", 390), ("dark", 390)]


@pytest.mark.parametrize(("scheme", "width"), SCHEMES)
def test_map_shows_diagram_list_and_weak_spots(
    browser: Browser, live_server: LiveServer, scheme: Scheme, width: int
) -> None:
    backend = Backend(fixture("ok"))
    page, errors = _open(browser, live_server, scheme, width, backend)
    try:
        expect(page.get_by_role("heading", name="Zigbee-Netz", level=1)).to_be_visible()
        expect(page.get_by_test_id("zg-state")).to_have_text("Aktuell")
        expect(page.get_by_test_id("zg-stand")).to_contain_text("Stand: vor 3 Minuten")
        expect(page.get_by_test_id("zg-note")).to_have_text(
            "Empfangsstärke als LQI (0–255). RSSI liefert Zigbee2MQTT in der Netzkarte nicht."
        )
        summary = page.get_by_test_id("zg-summary")
        expect(summary).to_contain_text("Schwache Verbindungen")

        diagram = page.get_by_test_id("zg-diagram")
        expect(diagram).to_be_visible()
        assert diagram.get_attribute("role") == "img"
        assert "12 Knoten" in (diagram.get_attribute("aria-label") or "")
        assert page.locator("[data-node]").count() == 12
        assert page.locator("[data-node][data-weak=true]").count() == 2
        # Drei Strichstärken/-arten, nicht nur Farben.
        dashes = {
            (line.get_attribute("data-quality"), line.get_attribute("stroke-dasharray"))
            for line in page.locator("line[data-quality]").all()
        }
        assert dashes == {("good", None), ("fair", "8 5"), ("weak", "2 6")}
        # Die schwache Stelle trägt den Hinweis im Diagramm UND in der Liste.
        expect(diagram.locator("text", has_text="Repeater nötig?").first).to_be_visible()

        # Liste: schwächste zuerst, per Tastatur erreichbar.
        rows = page.locator("[data-row]")
        assert rows.count() == 12
        assert "Gäste-WC Sensor" in (rows.first.inner_text())
        assert rows.nth(1).get_attribute("data-weak") == "true"
        rows.nth(1).get_by_role("button").focus()
        page.keyboard.press("Enter")
        detail = page.get_by_test_id("zg-detail")
        expect(detail).to_contain_text("Bad Heizung")
        expect(detail).to_contain_text("LQI 41 (schwach)")
        assert page.locator("[data-lqi-label]").count() == 1
        expect(page.locator("[data-lqi-label]")).to_contain_text("LQI 41")

        _no_horizontal_scroll(page)
        # Für das Bild: Router mit der schwachen 58er-Verbindung wählen (lange Linie).
        page.locator("[data-row]").filter(has_text="Keller Repeater").get_by_role("button").click()
        expect(page.locator("[data-lqi-label]")).to_have_count(2)
        _shot(page, scheme, width)
        assert errors == []
    finally:
        page.context.close()


@pytest.mark.parametrize(("scheme", "width"), [("light", 390), ("dark", 1100)])
def test_refresh_button_is_throttled_and_touch_sized(
    browser: Browser, live_server: LiveServer, scheme: Scheme, width: int
) -> None:
    backend = Backend(fixture("ok", next_in_s=125))
    page, errors = _open(browser, live_server, scheme, width, backend)
    try:
        button = page.get_by_test_id("zg-refresh")
        expect(button).to_be_disabled()
        expect(page.get_by_test_id("zg-wait")).to_contain_text("Nächster Abruf in 2:0")
        if width < 500:
            assert button.bounding_box()["height"] >= 44  # type: ignore[index]
        _no_horizontal_scroll(page)
        assert errors == []
    finally:
        page.context.close()


def test_refresh_requests_then_polls_until_the_map_arrives(
    browser: Browser, live_server: LiveServer
) -> None:
    backend = Backend(fixture("none", next_in_s=None))
    backend.post = (202, fixture("requested"), {})
    page, errors = _open(browser, live_server, "light", 1100, backend)
    try:
        expect(page.get_by_test_id("zg-state")).to_have_text("Keine Karte")
        expect(page.get_by_text("Es gibt noch keine Netzkarte.")).to_be_visible()
        backend.get_queue = [fixture("requested"), fixture("ok")]
        page.get_by_test_id("zg-refresh").click()
        expect(page.get_by_test_id("zg-state")).to_have_text("Wird abgerufen")
        expect(page.get_by_test_id("zg-refresh")).to_be_disabled()
        # Nachladen alle 5 s: erst „requested“, dann die Karte.
        expect(page.get_by_test_id("zg-state")).to_have_text("Aktuell", timeout=20_000)
        assert backend.posts == 1
        expect(page.locator("[data-node]")).to_have_count(12)
        assert errors == []
    finally:
        page.context.close()


def test_throttle_and_unavailable_answers_become_readable_messages(
    browser: Browser, live_server: LiveServer
) -> None:
    backend = Backend(fixture("ok", next_in_s=None))
    backend.post = (
        429,
        {"detail": {"code": "zigbee_map_throttled", "message": "zu früh", "retry_after_s": 123}},
        {"Retry-After": "123"},
    )
    page, errors = _open(browser, live_server, "light", 1100, backend)
    try:
        page.get_by_test_id("zg-refresh").click()
        expect(page.get_by_test_id("zg-notices")).to_contain_text("in 2:03 min möglich")
        expect(page.get_by_test_id("zg-refresh")).to_be_disabled()
        assert page.get_by_test_id("zg-notices").inner_text().count("[object") == 0
    finally:
        page.context.close()

    backend = Backend(fixture("ok", next_in_s=None))
    backend.post = (
        503,
        {"detail": {"code": "zigbee_map_unavailable", "message": "MQTT ist nicht verbunden."}},
        {},
    )
    page, errors = _open(browser, live_server, "light", 1100, backend)
    try:
        page.get_by_test_id("zg-refresh").click()
        expect(page.get_by_test_id("zg-notices")).to_contain_text("MQTT ist nicht verbunden.")
    finally:
        page.context.close()


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("none", "Es gibt noch keine Netzkarte."),
        ("mqtt-off", "MQTT ist nicht eingerichtet oder nicht verbunden"),
        ("error", "Zigbee2MQTT meldet einen Fehler: Network map request failed"),
        ("requested", "Die Anfrage läuft"),
    ],
)
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_empty_and_error_states_say_what_is_going_on(
    browser: Browser, live_server: LiveServer, name: str, text: str, scheme: Scheme
) -> None:
    data = fixture(name, taken_ago_s=None if name in ("none", "mqtt-off") else 600)
    backend = Backend(copy.deepcopy(data))
    page, errors = _open(browser, live_server, scheme, 390, backend)
    try:
        expect(page.get_by_test_id("zg-notices")).to_contain_text(text)
        if name == "mqtt-off":
            expect(page.get_by_test_id("zg-refresh")).to_be_disabled()
        if name == "error":
            expect(page.get_by_test_id("zg-state")).to_have_text("Fehler")
            expect(page.locator("[data-node]")).to_have_count(12)  # ältere Karte bleibt sichtbar
        _no_horizontal_scroll(page)
        assert errors == []
    finally:
        page.context.close()
