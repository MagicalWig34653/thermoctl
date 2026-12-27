"""Seite „Zigbee-Netz“ im echten Browser (Karte 1E9E3185).

Zwei Arten von Tests, sauber getrennt:

* **Ende zu Ende** (`test_e2e_*`): Browser -> thermoctl (Live-Server-Subprozess mit
  `THERMOCTL_MQTT_ENABLED=true`, eigenes Basis-Topic und eigene Client-Kennung) -> Mini-MQTT-Broker
  (`browser_tests/fake_mqtt.py`) mit z2m-Nachbau, der mit den Fixtures aus
  `tests/fixtures/zigbee_networkmap/` im Zigbee2MQTT-Format antwortet. Anmeldung, Navigation, beide
  Endpunkte, Drosselung und Raumzuordnung kommen echt vom Server; nichts wird abgefangen. Der
  Broker zeichnet alles Veröffentlichte auf: Es geht genau eine Anfrage hinaus, und unter dem
  Basis-Topic wird nichts anderes beschrieben als `bridge/request/networkmap`.
* **Darstellung** (übrige Tests): Der Server ohne MQTT beantwortet die beiden Endpunkte nicht
  selbst mit dem gewünschten Zustand, deshalb ersetzt `page.route` nur diese zwei Antworten durch
  die Fixtures aus `frontend/src/lib/devices/fixtures/` (viele Knoten, Fehler neben älterer Karte,
  Fehlertexte). Anmeldung und `/ui-api/bootstrap` bleiben echt.

Screenshots entstehen nur, wenn `THERMOCTL_SHOT_DIR` gesetzt ist; sie stammen aus der
Ende-zu-Ende-Kette. Jedes Bild ist ein Fensterausschnitt mit einer Leiste „Hier prüfen: …“ und dem
geänderten Element magenta gestrichelt gerahmt; `THERMOCTL_SHOT_PLAIN=1` lässt beides weg (für
`docs/bilder`).

Aufruf: `pytest -c browser_tests/pytest.ini browser_tests/test_zigbee_map.py`.
"""

from __future__ import annotations

import base64
import json
import os
import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import pytest
from playwright.sync_api import Browser, Locator, Page, Route, expect

from browser_tests.fake_mqtt import FakeBroker
from browser_tests.live_server import REPO_ROOT, LiveServer, _live_server
from browser_tests.seed import create_login_user, create_schedule_zone
from tests.helpers import create_device, role
from thermoctl.config import Settings
from thermoctl.db.models.device import ZoneDevice
from thermoctl.db.models.identity import User
from thermoctl.integrations.mqtt.zigbee2mqtt import namespaced_device_id
from thermoctl.web import legacy_redirects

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
        self.gets = 0

    def on_get(self, route: Route) -> None:
        self.gets += 1
        body = self.get_queue[0] if len(self.get_queue) == 1 else self.get_queue.pop(0)
        route.fulfill(status=200, json=body, headers={"Cache-Control": "no-store"})

    def on_post(self, route: Route) -> None:
        self.posts += 1
        assert self.post is not None, "unerwarteter Abruf"
        status, body, headers = self.post
        route.fulfill(status=status, json=body, headers=headers)


def _open(
    browser: Browser,
    server: LiveServer,
    scheme: Scheme,
    width: int,
    backend: Backend | None = None,
    login: tuple[str, str] | None = None,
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
    if backend is not None:
        page.route("**/ui-api/zigbee-map", backend.on_get)
        page.route("**/ui-api/zigbee-map/refresh", backend.on_post)
    username, password = login or (server.admin_username, server.admin_password)
    page.goto("/login")
    page.get_by_label("Benutzername").fill(username)
    page.get_by_label("Passwort").fill(password)
    page.get_by_role("button", name="Anmelden", exact=True).click()
    page.wait_for_url(lambda url: "/login" not in url)
    page.goto("/app/geraete/zigbee")
    return page, errors


def _no_horizontal_scroll(page: Page) -> None:
    overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    assert overflow <= 0, f"Seite scrollt waagerecht um {overflow} px"


def _weak_row_text_contrast(page: Page) -> float:
    return float(
        page.locator("[data-row][data-weak=true] .text-muted-foreground").first.evaluate(
            """(text) => {
            const row = text.closest('[data-row]');
            const canvas = document.createElement('canvas');
            const ctx = canvas.getContext('2d', { willReadFrequently: true });
            function paint(color) {
                ctx.fillStyle = color;
                ctx.fillRect(0, 0, 1, 1);
            }
            function luminance() {
                const rgb = [...ctx.getImageData(0, 0, 1, 1).data].slice(0, 3).map(v => v / 255);
                const [r, g, b] = rgb.map(
                    v => v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4
                );
                return .2126 * r + .7152 * g + .0722 * b;
            }
            paint(getComputedStyle(document.documentElement).getPropertyValue('--background'));
            paint(getComputedStyle(row).backgroundColor);
            const background = luminance();
            paint(getComputedStyle(text).color);
            const foreground = luminance();
            return (Math.max(background, foreground) + .05)
                 / (Math.min(background, foreground) + .05);
        }"""
        )
    )


_MARK = """([el, plain, block]) => {
    const svgPart = el instanceof SVGGraphicsElement && !(el instanceof SVGSVGElement);
    if (!plain) {
        if (svgPart) {
            const b = el.getBBox();
            const scale = el.getScreenCTM()?.a || 1;
            const pad = 6 / scale;
            const frame = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
            frame.setAttribute('id', 'zg-shot-frame');
            frame.setAttribute('x', b.x - pad);
            frame.setAttribute('y', b.y - pad);
            frame.setAttribute('width', b.width + 2 * pad);
            frame.setAttribute('height', b.height + 2 * pad);
            frame.setAttribute('fill', 'none');
            frame.setAttribute('stroke', '#e00087');
            frame.setAttribute('stroke-width', 3 / scale);
            frame.setAttribute('stroke-dasharray', `${8 / scale} ${5 / scale}`);
            el.appendChild(frame);
        } else {
            el.dataset.shotOutline = el.style.outline;
            el.style.outline = '3px dashed #e00087';
            el.style.outlineOffset = '4px';
        }
    }
    el.scrollIntoView({ block, inline: 'nearest' });
    // Die Kopfleiste der Anwendung (Brotkrumen) klebt oben: das Ziel nicht darunter schieben.
    const top = document.querySelector('.app-topbar')?.getBoundingClientRect().height ?? 0;
    if (block === 'start') window.scrollBy(0, -(top + 16));
}"""

_UNMARK = """(el) => {
    document.getElementById('zg-shot-frame')?.remove();
    if (el.dataset.shotOutline !== undefined) {
        el.style.outline = el.dataset.shotOutline;
        el.style.outlineOffset = '';
        delete el.dataset.shotOutline;
    }
}"""

_CAPTION_PAGE = """<!doctype html><meta charset="utf-8"><style>
    html, body { margin: 0; background: #111827; }
    p { margin: 0; color: #fff; font: 600 15px/1.35 system-ui, sans-serif; padding: 10px 14px;
        border-bottom: 4px solid #e00087; }
    img { display: block; width: 100%; }
</style><p></p><img alt="">"""


def _shot(
    page: Page,
    scheme: Scheme,
    width: int,
    state: str,
    check: str,
    target: Locator,
    *,
    block: Literal["start", "center"] = "start",
) -> None:
    """Abnahmebild: Leiste „Hier prüfen: …“ als eigener Block ÜBER dem Fensterausschnitt (sie
    verdeckt weder Titel noch Brotkrumen), das geänderte Element magenta gestrichelt gerahmt.

    `THERMOCTL_SHOT_PLAIN=1` lässt Leiste und Rahmen weg (für `docs/bilder`)."""
    if not SHOT_DIR:
        return
    out = Path(SHOT_DIR)
    out.mkdir(parents=True, exist_ok=True)
    theme = "hell" if scheme == "light" else "dunkel"
    name = f"thermoctl-{state}-{theme}-{width}.png"
    plain = os.environ.get("THERMOCTL_SHOT_PLAIN") == "1"
    handle = target.element_handle()
    page.evaluate(_MARK, [handle, plain, block])
    # Die Maus steht sonst, wo der Test zuletzt geklickt hat (etwa „Karte neu abrufen“); nach dem
    # Verschieben der Seite liegt dort womöglich eine Verbindung, und das Bild zeigt deren
    # LQI-Hover. Oben links liegt die feste Kopfleiste, nie das Diagramm. Eine Auswahl (Klick)
    # bleibt bestehen und wird in der Bildunterschrift genannt.
    page.mouse.move(0, 0)
    page.wait_for_timeout(150)
    image = page.screenshot()
    page.evaluate(_UNMARK, handle)
    if plain:
        (out / name).write_bytes(image)
        return
    # Leiste und Fensterbild in einer eigenen Seite untereinander setzen.
    sheet = page.context.new_page()
    try:
        sheet.set_content(_CAPTION_PAGE)
        sheet.evaluate(
            """([text, src]) => {
                document.querySelector('p').textContent = text;
                const img = document.querySelector('img');
                img.src = src;
                return img.decode();
            }""",
            [f"Hier prüfen: {check}", "data:image/png;base64," + base64.b64encode(image).decode()],
        )
        sheet.screenshot(path=str(out / name), full_page=True)
    finally:
        sheet.close()


SCHEMES = [(scheme, width) for width in (390, 768, 1280) for scheme in ("light", "dark")]

# WCAG-Kontrast eines Textelements aus den berechneten Stilen: Hintergründe aller Vorfahren (auch
# halbdurchsichtige wie `bg-destructive/10`) werden auf einer Canvas übereinandergelegt, darauf die
# Textfarbe; der Browser rechnet dabei oklch/color-mix selbst in sRGB um.
_TEXT_CONTRAST = """(e) => {
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = 1;
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    const chain = [];
    for (let n = e; n; n = n.parentElement) chain.unshift(n);
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, 1, 1);
    for (const n of chain) {
        ctx.fillStyle = getComputedStyle(n).backgroundColor;
        ctx.fillRect(0, 0, 1, 1);
    }
    const px = () => [...ctx.getImageData(0, 0, 1, 1).data].slice(0, 3);
    const bg = px();
    ctx.fillStyle = getComputedStyle(e).color;
    ctx.fillRect(0, 0, 1, 1);
    const fg = px();
    const lum = (rgb) => {
        const [r, g, b] = rgb.map((v) => v / 255)
            .map((v) => (v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4));
        return .2126 * r + .7152 * g + .0722 * b;
    };
    const a = lum(fg);
    const b = lum(bg);
    return {
        contrast: (Math.max(a, b) + .05) / (Math.min(a, b) + .05),
        fg: fg.join(','), bg: bg.join(','), size: getComputedStyle(e).fontSize,
    };
}"""


def _assert_readable(target: Locator, minimum: float = 4.5) -> None:
    """Text erfüllt WCAG 1.4.3 (AA, normaler Text: 4,5:1)."""
    result = target.evaluate(_TEXT_CONTRAST)
    assert result["contrast"] >= minimum, result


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
            "Zigbee2MQTT liefert für die Netzkarte LQI, aber keinen RSSI-Wert."
        )
        summary = page.get_by_test_id("zg-summary")
        expect(summary).to_contain_text("Schwache Verbindungen")
        # Punkt D: Geräte ohne Pfad zählen als schwach (Referenz für Fleet) -- das steht da.
        expect(page.get_by_test_id("zg-legend")).to_contain_text("kein Pfad zählt als schwach")

        diagram = page.get_by_test_id("zg-diagram")
        expect(diagram).to_be_visible()
        assert diagram.get_attribute("role") == "img"
        assert "12 Geräte" in (diagram.get_attribute("aria-label") or "")
        assert page.locator("[data-node]").count() == 12
        assert page.locator("[data-node][data-weak=true]").count() == 2
        # Drei Strichstärken/-arten, nicht nur Farben.
        dashes = {
            (line.get_attribute("data-quality"), line.get_attribute("stroke-dasharray"))
            for line in page.locator("[data-link][data-quality]").all()
        }
        assert dashes == {("good", None), ("fair", "8 5"), ("weak", "2 6")}
        # Die schwache Stelle trägt den Hinweis im Diagramm UND in der Liste.
        expect(diagram.locator("text", has_text="Repeater nötig?").first).to_be_visible()

        # Liste: schwächste zuerst, per Tastatur erreichbar.
        rows = page.locator("[data-row]")
        assert rows.count() == 12
        assert _weak_row_text_contrast(page) >= 4.5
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
        # Runde 4, Punkt 3: keine Verbindung (auch Router↔Router) läuft durch ein fremdes Symbol.
        assert page.locator("[data-link]").count() == 14
        assert diagram.evaluate(_LINKS_THROUGH_NODES) == []
        # Für das Bild: Router mit der schwachen 58er-Verbindung wählen (lange Linie).
        page.locator("[data-row]").filter(has_text="Keller Repeater").get_by_role("button").click()
        expect(page.locator("[data-lqi-label]")).to_have_count(2)
        assert errors == []
    finally:
        page.context.close()


# Alle sichtbaren Texte und alle Namen für Hilfstechnik im Inhaltsbereich (aria-label, title,
# SVG-<title>/<desc>), damit auch die Vorlese-Beschreibung des Diagramms erfasst ist.
_PAGE_WORDING = """() => {
    const main = document.querySelector('main');
    const parts = [main.innerText];
    for (const e of main.querySelectorAll('[aria-label], [title], [aria-description]')) {
        for (const a of ['aria-label', 'title', 'aria-description']) {
            if (e.getAttribute(a)) parts.push(e.getAttribute(a));
        }
    }
    for (const e of main.querySelectorAll('svg title, svg desc')) parts.push(e.textContent);
    return parts.join('\\n');
}"""


@pytest.mark.parametrize("width", [390, 1280])
def test_page_says_device_not_node(browser: Browser, live_server: LiveServer, width: int) -> None:
    """Abnahme Runde 6, Punkt 5: Wo die Seite ein Gerät meint, steht „Gerät“, nicht das Fachwort
    „Knoten“ -- im Hinweis unter dem Diagramm, in den Kennzahlen, in der Liste und in dem, was
    ein Bildschirmleser zum Diagramm und zur Tabelle vorliest."""
    backend = Backend(fixture("ok"))
    page, errors = _open(browser, live_server, "light", width, backend)
    try:
        expect(page.get_by_test_id("zg-state")).to_have_text("Aktuell")
        expect(page.get_by_test_id("zg-detail")).to_contain_text(
            "Gerät oder Verbindung antippen oder in der Liste wählen, um den LQI-Wert zu sehen."
        )
        summary = page.get_by_test_id("zg-summary")
        expect(summary).to_contain_text("Geräte")
        expect(summary).to_contain_text("Schwache Geräte")
        label = page.get_by_test_id("zg-diagram").get_attribute("aria-label") or ""
        assert "12 Geräte" in label and "Alle Geräte stehen in der Liste darunter." in label, label
        assert page.get_by_test_id("zg-table").get_attribute("aria-label") == (
            "Geräte des Zigbee-Netzes"
        )
        wording = page.evaluate(_PAGE_WORDING)
        assert "Knoten" not in wording, [ln for ln in wording.splitlines() if "Knoten" in ln]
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


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_error_answer_keeps_the_older_map_visible(
    browser: Browser, live_server: LiveServer, scheme: Scheme
) -> None:
    backend = Backend(fixture("error", taken_ago_s=600))
    page, errors = _open(browser, live_server, scheme, 390, backend)
    try:
        notices = page.get_by_test_id("zg-notices")
        expect(notices).to_contain_text(
            "Zigbee2MQTT konnte die Netzkarte nicht erstellen: Bei der Abfrage kam eine Antwort "
            "nicht rechtzeitig."
        )
        expect(notices).to_contain_text("Angezeigt wird die ältere Karte.")
        expect(page.get_by_test_id("zg-notice-detail")).to_have_text(
            "Meldung von Zigbee2MQTT: Network map request failed: coordinator did not respond"
        )
        expect(page.get_by_test_id("zg-state")).to_have_text("Fehler")
        _assert_readable(notices.locator("[role=alert] > div"))
        _assert_readable(page.get_by_test_id("zg-notice-detail"))
        expect(page.locator("[data-node]")).to_have_count(12)  # ältere Karte bleibt sichtbar
        _no_horizontal_scroll(page)
        assert errors == []
    finally:
        page.context.close()


def test_unanswered_request_is_not_shown_as_current(
    browser: Browser, live_server: LiveServer
) -> None:
    backend = Backend(fixture("timeout", taken_ago_s=900, next_in_s=None))
    page, errors = _open(browser, live_server, "light", 1100, backend)
    try:
        expect(page.get_by_test_id("zg-state")).to_have_text("Abruf ohne Ergebnis")
        expect(page.get_by_test_id("zg-notices")).to_contain_text(
            f"{TIMEOUT_DO} {TIMEOUT_OLDER_MAP}"
        )
        _assert_red_like_the_badge(page)
        expect(page.get_by_test_id("zg-refresh")).to_be_enabled()
        expect(page.locator("[data-node]")).to_have_count(12)
        # Review PR #24: Eine späte Karte nimmt der Server noch an. Die Seite lädt nach Ablauf
        # seltener (15 s statt 5 s), aber weiter nach und zeigt sie von selbst, ohne Neuladen.
        # Der Knopf dreht sich dabei nicht: Es läuft keine Anfrage mehr, nur das späte Nachladen.
        expect(page.get_by_test_id("zg-refresh").locator("svg")).not_to_have_class(
            re.compile(r"\banimate-spin\b")
        )
        gets = backend.gets
        backend.get_queue = [fixture("ok", taken_ago_s=0, next_in_s=None)]
        page.wait_for_timeout(6500)  # länger als das Intervall eines laufenden Abrufs
        assert backend.gets == gets, "nach Ablauf nicht im 5-s-Takt"
        expect(page.get_by_test_id("zg-state")).to_have_text("Aktuell", timeout=12_000)
        assert backend.gets == gets + 1
        expect(page.get_by_test_id("zg-notices").get_by_role("alert")).to_have_count(0)
        assert errors == []
    finally:
        page.context.close()


# Abruf ohne Ergebnis (Abnahme Runde 8): kurz, die Handlung zuerst. Was passiert ist, in einem
# Satz; dann, was zu prüfen ist und wo; zuletzt, welche Karte zu sehen ist. Keine Ursache wird
# behauptet. Vorher waren es 509 bis 592 Zeichen, die Handlung am Ende.
TIMEOUT_DO = (
    "Kein Ergebnis nach drei Minuten. Prüfen, ob Zigbee2MQTT läuft und Broker und "
    "Sammelname der Meldungen wie thermoctl nutzt (System & Betrieb › Verbindungen, "
    "Abschnitt "
    "„Zigbee2MQTT“), dann erneut abrufen. Kommt die Karte später, erscheint sie hier von selbst."
)
# Wie bei „Fehler“ ohne Stand: den nennt die Zeile „Stand: …“ über dem Hinweis.
TIMEOUT_OLDER_MAP = "Angezeigt wird die ältere Karte."


def _assert_red_like_the_badge(page: Page) -> None:
    """Abnahme Runde 8: Abzeichen und Hinweis der Zeitüberschreitung in derselben Signalfarbe wie
    bei „Fehler“: das Abzeichen rot, der Hinweis ein roter Fehlerhinweis (`role=alert`), kein
    gelber Warnhinweis daneben."""
    expect(page.get_by_test_id("zg-state")).to_have_class(re.compile(r"\btext-destructive\b"))
    notices = page.get_by_test_id("zg-notices")
    expect(notices.get_by_role("alert")).to_have_count(1)
    expect(notices.get_by_role("status")).to_have_count(0)


def _assert_timeout_link_leads_to_broker_and_topic(page: Page, base_topic: str) -> None:
    """Der Link im Hinweis führt zu „Verbindungen“, und dort stehen Broker und Basis-Topic."""
    link = page.get_by_test_id("zg-notices").get_by_role(
        "link", name="System & Betrieb › Verbindungen"
    )
    expect(link).to_have_attribute("href", "/app/system/verbindungen")
    link.click()
    section = page.get_by_test_id("interface-mqtt")
    expect(section.get_by_role("heading", name="Zigbee2MQTT", exact=True)).to_be_visible()
    expect(section).to_contain_text("Verbindung")
    expect(section).to_contain_text("Sammelname der Meldungen")
    expect(section).to_contain_text(base_topic)


@pytest.mark.parametrize(
    ("scheme", "width"), [(scheme, width) for width in (390, 1280) for scheme in ("light", "dark")]
)
def test_unanswered_request_says_why_it_may_be_and_what_to_do(
    browser: Browser, live_server: LiveServer, scheme: Scheme, width: int
) -> None:
    """Zeitüberschreitung neben einer älteren Karte, wie sie 180 s nach dem Abruf aussieht: Der
    Abruf ist noch 120 s gedrosselt. Die Antworten kommen aus der Fixture (`page.route`): Ein echter
    Ablauf bräuchte eine erste Karte und danach 300 s Drosselung plus 180 s Wartezeit."""
    backend = Backend(fixture("timeout", taken_ago_s=900, next_in_s=120))
    page, errors = _open(browser, live_server, scheme, width, backend)
    try:
        expect(page.get_by_test_id("zg-state")).to_have_text("Abruf ohne Ergebnis")
        notices = page.get_by_test_id("zg-notices")
        expect(notices).to_have_text(f"{TIMEOUT_DO} {TIMEOUT_OLDER_MAP}")
        _assert_red_like_the_badge(page)
        expect(page.get_by_test_id("zg-wait")).to_contain_text("Erneut abrufbar in")
        expect(page.get_by_test_id("zg-refresh")).to_be_disabled()
        expect(page.locator("[data-node]")).to_have_count(12)
        _no_horizontal_scroll(page)
        _assert_readable(notices.locator("p").first)
        _shot(
            page,
            scheme,
            width,
            "zeitueberschreitung-aeltere-karte",
            "Runde 8: Der Hinweis nennt die Handlung zuerst („Kein Ergebnis nach drei Minuten. "
            "Prüfen, ob …, dann erneut abrufen.“), dann „Kommt die Karte später, erscheint sie "
            "hier von selbst.“ (die Seite lädt weiter nach), zuletzt „Angezeigt wird die ältere "
            "Karte.“ (der Stand steht darüber); „System & Betrieb › Verbindungen“ ist ein Link. "
            "Abzeichen und Hinweis beide rot wie bei „Fehler“. Daneben „Erneut abrufbar in …“ "
            "beim gesperrten Knopf. (Zustand aus der Fixture, nicht live.)",
            notices,
            block="center",
        )
        _assert_timeout_link_leads_to_broker_and_topic(page, "zigbee2mqtt")
        assert errors == []
    finally:
        page.context.close()


_REFRESH_OFFSET = """(head) => {
    const h = head.getBoundingClientRect();
    const b = head.querySelector('[data-testid=zg-refresh]').getBoundingClientRect();
    return { top: Math.round(b.top - h.top), right: Math.round(h.right - b.right) };
}"""


def _empty_map() -> dict[str, Any]:
    data = fixture("ok", taken_ago_s=180)
    data["nodes"], data["links"] = [], []
    data["summary"] = {k: 0 for k in data["summary"]}
    return data


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_refresh_button_keeps_its_place_in_every_state(
    browser: Browser, live_server: LiveServer, scheme: Scheme
) -> None:
    """Abnahme Runde 6, Befund 6: Bei 1280 px steht „Karte neu abrufen“ (samt „Erneut abrufbar
    in …“) in jedem Zustand an derselben Stelle des Kopfes, auch wenn der Stand mit Datum lang
    ist (leere Karte, Aktuell) oder kurz („noch keine Karte“)."""
    states = {
        "Fehler": fixture("error", taken_ago_s=None),
        "MQTT aus": fixture("mqtt-off", next_in_s=None),
        "leer": _empty_map(),
        "Aktuell": fixture("ok"),
        "Zeitüberschreitung": fixture("timeout", taken_ago_s=900),
    }
    offsets: dict[str, dict[str, int]] = {}
    for state, body in states.items():
        page, errors = _open(browser, live_server, scheme, 1280, Backend(body))
        try:
            head = page.get_by_test_id("zg-head")
            expect(head.get_by_test_id("zg-refresh")).to_be_visible()
            offsets[state] = head.evaluate(_REFRESH_OFFSET)
            assert errors == []
        finally:
            page.context.close()
    assert len({(o["top"], o["right"]) for o in offsets.values()}) == 1, offsets
    # Oben rechts im Kopf, nicht in einer eigenen Zeile darunter.
    assert offsets["Aktuell"]["right"] == 0, offsets
    assert offsets["Aktuell"]["top"] <= 4, offsets


def test_refresh_button_points_only_to_an_existing_wait_hint(
    browser: Browser, live_server: LiveServer
) -> None:
    backend = Backend(fixture("requested", next_in_s=120))
    page, errors = _open(browser, live_server, "light", 1100, backend)
    try:
        expect(page.get_by_test_id("zg-state")).to_have_text("Wird abgerufen")
        expect(page.get_by_test_id("zg-wait")).to_have_count(0)
        refresh = page.get_by_test_id("zg-refresh")
        expect(refresh).not_to_have_attribute("aria-describedby", "zg-wait")
    finally:
        page.context.close()

    page, errors = _open(browser, live_server, "light", 1100, Backend(fixture("ok", next_in_s=120)))
    try:
        expect(page.get_by_test_id("zg-wait")).to_have_count(1)
        expect(page.get_by_test_id("zg-refresh")).to_have_attribute("aria-describedby", "zg-wait")
    finally:
        page.context.close()


# -- Ende zu Ende: Browser -> thermoctl -> Mini-Broker mit z2m-Nachbau --------------------------

NETWORKMAP = REPO_ROOT / "tests/fixtures/zigbee_networkmap"
BASE_TOPIC = "z2m-e2e"  # absichtlich nicht der Standard: das Topic kommt aus der Konfiguration
READER = ("nur-lesen", "Klein-Kennwort-123")
LONG_NAMES = [
    "Heizkörperthermostat Kinderzimmer",
    "Bad Heizkörper Handtuchhalter",
    "Temperaturfühler Wohnzimmer im Nebengebäude",
    "Fensterkontakt Schlafzimmer Nord",
    "Fensterkontakt Schlafzimmer Süd",
]


@pytest.fixture
def zigbee_e2e(request: pytest.FixtureRequest) -> Iterator[tuple[LiveServer, FakeBroker]]:
    """Frischer Server samt Broker je Test: Die Drosselung (300 s) lebt im Serverprozess."""
    load = lambda name: json.loads((NETWORKMAP / name).read_text("utf-8"))  # noqa: E731
    payload = load("schwach_und_verwaist.json")
    if getattr(request, "param", None) == "many":
        graph = payload["data"]["value"]
        router = graph["nodes"][1]["ieeeAddr"]
        for i in range(25):
            address = f"0xa00000000000{i:04x}"
            graph["nodes"].append(
                {
                    "type": "EndDevice",
                    "ieeeAddr": address,
                    "friendlyName": f"Temperaturfühler im Nebengebäude, Gerät {i + 1}",
                }
            )
            graph["links"].append(
                {
                    "sourceIeeeAddr": address,
                    "targetIeeeAddr": router,
                    "linkquality": 100 + i,
                }
            )
    if getattr(request, "param", None) == "long":
        # Runde 4: realistische lange Namen, zwei davon nur am Ende verschieden, dazu ein
        # zweiter Router mit einer Router↔Router-Verbindung (keine Baumkante).
        graph = payload["data"]["value"]
        coordinator, router = (graph["nodes"][i]["ieeeAddr"] for i in (0, 1))
        second = "0xb000000000000001"
        graph["nodes"].append(
            {
                "type": "Router",
                "ieeeAddr": second,
                "friendlyName": "Zwischenstecker Arbeitszimmer Obergeschoss",
            }
        )
        graph["links"] += [
            {"sourceIeeeAddr": second, "targetIeeeAddr": coordinator, "linkquality": 160},
            {"sourceIeeeAddr": second, "targetIeeeAddr": router, "linkquality": 95},
        ]
        for i, name in enumerate(LONG_NAMES):
            address = f"0xb10000000000{i:04x}"
            graph["nodes"].append({"type": "EndDevice", "ieeeAddr": address, "friendlyName": name})
            graph["links"].append(
                {
                    "sourceIeeeAddr": address,
                    "targetIeeeAddr": second if i % 2 else router,
                    "linkquality": 110 + 5 * i,
                }
            )
    if getattr(request, "param", None) == "empty":
        payload["data"]["value"] = {"nodes": [], "links": []}
    broker = FakeBroker(BASE_TOPIC, payload, load("fehler.json"))
    generator = _live_server(
        "",
        extra_env={
            "THERMOCTL_MQTT_ENABLED": "true",
            "THERMOCTL_MQTT_HOST": "127.0.0.1",
            "THERMOCTL_MQTT_PORT": str(broker.port),
            "THERMOCTL_MQTT_CLIENT_ID": f"thermoctl-e2e-{broker.port}",
            "THERMOCTL_MQTT_BASE_TOPIC": BASE_TOPIC,
        },
    )
    try:
        server = next(generator)
        with server.session() as session:
            # Knoten der Fixture <-> Gerät über den friendlyName (`Device.external_id`).
            for room, node in (("Keller", "Keller Heizung"), ("Küche", "Küche Heizung")):
                zone = create_schedule_zone(session, room)
                device = create_device(session, node)
                session.add(
                    ZoneDevice(
                        zone_id=zone.id,
                        device_id=device.id,
                        device_role_id=role(session, "actuator").id,
                    )
                )
            create_login_user(session, READER[0], READER[1], [("device.read", None)])
            session.commit()
        # Erst wenn das Antwort-Abo steht, kann der Nachbau jemanden erreichen.
        assert broker.wait_for(lambda: broker.response_topic in broker.subscriptions), (
            f"thermoctl hat {broker.response_topic} nicht abonniert: {broker.subscriptions}"
        )
        yield server, broker
    finally:
        next(generator, None)
        broker.close()


def _assert_cell_text(cell: Locator, text: str) -> None:
    """Textinhalt einer Zelle der Geräteliste genau so, mit genau einem Leerzeichen nach der
    Beschriftung („Raum: Keller“, nicht „Raum:Keller“ mit Abstand nur per CSS; Review PR #24).
    Die Beschriftung ist breit ausgeblendet, steht aber im Text."""
    expect(cell).to_contain_text(text.split(": ", 1)[1])
    assert cell.evaluate("(e) => e.textContent") == text


# Abnahme Runde 8: dieselbe Zeitangabe wie die feste Wartezeit des Servers (180 s).
NO_MAP_NOTICE = (
    "Es gibt noch keine Netzkarte. „Karte neu abrufen“ fragt sie bei Zigbee2MQTT an; thermoctl "
    "wartet bis zu drei Minuten auf die Antwort."
)
REQUESTED_NOTICE = (
    "Die Anfrage läuft: Zigbee2MQTT fragt das Netz ab, thermoctl wartet bis zu drei Minuten. Die "
    "Seite lädt selbst nach."
)


def _assert_only_the_request_was_written(broker: FakeBroker, count: int) -> None:
    ours = [t for t in broker.published_topics() if t.startswith(f"{BASE_TOPIC}/")]
    assert ours == [broker.request_topic] * count, f"unerwartet beschrieben: {ours}"
    assert all(p == b'{"type":"raw","routes":false}' for p in broker.requests())


@pytest.mark.parametrize(("scheme", "width"), SCHEMES)
def test_e2e_request_shows_the_real_map_then_throttles(
    browser: Browser, zigbee_e2e: tuple[LiveServer, FakeBroker], scheme: Scheme, width: int
) -> None:
    server, broker = zigbee_e2e
    assert broker.client_ids == [f"thermoctl-e2e-{broker.port}"]
    broker.gate.clear()  # die Antwort des Nachbaus wartet, bis der Test sie freigibt
    page, errors = _open(browser, server, scheme, width)
    try:
        # Navigation kommt vom Server (auf 390 px steckt sie in der Schublade: nur Desktop).
        if width >= 1024:
            expect(page.get_by_role("link", name="Zigbee-Netz")).to_be_visible()
        # (a) leer -> Abruf -> läuft -> Karte
        expect(page.get_by_test_id("zg-state")).to_have_text("Keine Karte")
        expect(page.get_by_test_id("zg-stand")).to_have_text("Stand: noch keine Karte")
        expect(page.get_by_test_id("zg-source")).to_have_text("Quelle: Zigbee2MQTT dieser Anlage")
        expect(page.get_by_test_id("zg-notices")).to_have_text(NO_MAP_NOTICE)
        _shot(
            page,
            scheme,
            width,
            "keine-karte",
            "Runde 8: Der Hinweis sagt „thermoctl wartet bis zu drei Minuten auf die Antwort“ "
            "(vorher „etwa eine Minute“), die feste Wartezeit von thermoctl, keine Zusage, wie "
            "lange das Netz braucht. Ohne Karte zeigt die Seite nur den Abrufknopf.",
            page.get_by_test_id("zg-notices"),
        )
        refresh = page.get_by_test_id("zg-refresh")
        expect(refresh).to_be_enabled()
        refresh.click()
        expect(page.get_by_test_id("zg-state")).to_have_text("Wird abgerufen")
        expect(refresh).to_be_disabled()
        assert broker.wait_for(lambda: len(broker.requests()) == 1)
        expect(page.get_by_test_id("zg-notices")).to_have_text(REQUESTED_NOTICE)
        _shot(
            page,
            scheme,
            width,
            "abruf-laeuft",
            "Runde 8: Der Hinweis sagt „thermoctl wartet bis zu drei Minuten“ (vorher „einige "
            "Minuten“), die feste Wartezeit von thermoctl, keine Zusage, wie lange das Netz "
            "braucht. Der Zustand „Wird abgerufen“ ist erkennbar.",
            page.get_by_test_id("zg-notices"),
        )
        broker.gate.set()
        expect(page.get_by_test_id("zg-state")).to_have_text("Aktuell", timeout=20_000)
        expect(page.get_by_test_id("zg-stand")).to_contain_text(
            re.compile(r"Stand: (gerade eben|vor .+) \(\d\d\.\d\d\.\d{4}, \d\d:\d\d\)")
        )
        assert page.locator("[data-node]").count() == 5
        assert page.locator("[data-node][data-weak=true]").count() == 2
        diagram = page.get_by_test_id("zg-diagram")
        expect(diagram.locator("text", has_text="Repeater nötig?").first).to_be_visible()
        keller = page.locator("[data-row]").filter(has_text="Keller Heizung")
        # Raumname aus der Datenbank des Servers, nicht aus dem Knotennamen: Der Raum heißt
        # „Keller“, der Knoten „Keller Heizung“ -- die Spalte „Räume“ trägt nur den Raum. Die
        # Beschriftung in der schmalen Ansicht (breit ausgeblendet, im Text aber vorhanden) steht
        # bei einem Raum in der Einzahl (Abnahme Runde 8).
        _assert_cell_text(keller.get_by_role("cell").nth(2), "Raum: Keller")
        _assert_cell_text(keller.get_by_role("cell").nth(1), "Art: Endgerät")
        _assert_cell_text(keller.get_by_role("cell").nth(4), "Abstand: 2")
        seen = keller.get_by_role("cell").nth(5).evaluate("(e) => e.textContent")
        assert re.fullmatch(r"Zuletzt gesehen: (gerade eben|vor .+)", seen), seen
        expect(keller).to_contain_text("Repeater nötig?")
        rooms = lambda name: (  # noqa: E731
            page.locator("[data-row]").filter(has_text=name).get_by_role("cell").nth(2)
        )
        _assert_cell_text(rooms("Küche Heizung"), "Raum: Küche")
        _assert_cell_text(rooms("Verwaist"), "Raum: —")
        expect(page.get_by_text("Die Karte erscheint", exact=False)).to_have_count(0)
        expect(page.get_by_text("Abstand zum Koordinator", exact=False).first).to_be_visible()
        expect(page.get_by_text("Keller Heizung", exact=True).first).to_be_visible()
        if width == 390:
            container = page.get_by_test_id("zg-scroll")
            assert container.evaluate("(e) => e.scrollWidth === e.clientWidth")
        # Punkt B: Der gestrichelte Warnring schneidet die Beschriftung nicht.
        assert _ring_label_overlaps(page, "Keller Heizung") == []
        # Runde 4, Punkt 7: Eigene Linien eines Endgeräts laufen nicht durch seine Beschriftung.
        for name in ("Keller Heizung", "Küche Heizung"):
            assert _own_links_through_label(page, name) == [], name
        # Runde 4, Punkt 4: Der Koordinator steht anfangs mittig.
        assert abs(_coordinator_offset(page)) <= 8, _coordinator_offset(page)
        page.get_by_role("button", name="Nach Räumen gruppieren").click()
        room = page.locator("[data-room-group]").get_by_text("Keller", exact=True).first
        expect(room).to_be_visible()
        if width < 1024:  # Beschriftung nur in der schmalen Ansicht sichtbar
            expect(keller.get_by_text("Raum:", exact=True)).to_be_visible()
        _shot(
            page,
            scheme,
            width,
            "gruppiert",
            "Runde 8: In der schmalen Ansicht heißt die Beschriftung bei einem Raum „Raum:“ und "
            "ohne Raum „Raum: —“; „Räume:“ nur bei mehreren (breit steht nur die "
            "Spaltenüberschrift „Räume“). Die Liste ist nach Räumen gruppiert (Keller, Küche, "
            "Ohne Raum), jede Gruppe mit eigener Überschrift.",
            page.get_by_test_id("zg-table"),
        )
        page.get_by_role("button", name="Schwächste zuerst").click()
        # (b) gedrosselt: Knopf gesperrt mit Restzeit; ein erzwungener zweiter Abruf wird abgewiesen
        expect(refresh).to_be_disabled()
        expect(page.get_by_test_id("zg-wait")).to_contain_text(
            re.compile(r"Erneut abrufbar in [45]:")
        )
        if width < 500:
            assert refresh.bounding_box()["height"] >= 44  # type: ignore[index]
        token = next(c["value"] for c in page.context.cookies() if c["name"] == "thermoctl_csrf")
        forced = page.request.post(
            f"{server.base_url}/ui-api/zigbee-map/refresh", headers={"X-CSRF-Token": token}
        )
        assert forced.status == 429, forced.text()
        assert int(forced.headers["retry-after"]) > 240
        _assert_only_the_request_was_written(broker, 1)
        # Für das Bild: die schwache Stelle anwählen, damit ihre LQI-Werte im Diagramm stehen.
        keller.get_by_role("button").first.click()
        expect(page.locator("[data-lqi-label]")).to_have_count(1)
        _no_horizontal_scroll(page)
        side = (
            page.locator("[data-node]")
            .filter(has_text="Keller Heizung")
            .locator("[data-label-side]")
            .get_attribute("data-label-side")
        )
        where = {"above": "darüber", "below": "darunter", "left": "links", "right": "rechts"}[side]
        _shot(
            page,
            scheme,
            width,
            "netzkarte",
            f"Name, Raum und Hinweis von „Keller Heizung“ stehen {where}, abgewandt von der roten "
            "Verbindung; der rote gestrichelte Warnring berührt sie nicht. „Keller Heizung“ ist in "
            "der Liste angewählt, deshalb steht der LQI-Wert seiner Verbindung im Diagramm.",
            page.locator("[data-node][data-weak=true]").filter(has_text="Keller Heizung"),
            block="center",
        )
        assert errors == []
    finally:
        page.context.close()


@pytest.mark.parametrize(("scheme", "width"), SCHEMES)
def test_e2e_error_answer_from_z2m_is_shown_and_nothing_breaks(
    browser: Browser, zigbee_e2e: tuple[LiveServer, FakeBroker], scheme: Scheme, width: int
) -> None:
    server, broker = zigbee_e2e
    broker.mode = "error"
    page, errors = _open(browser, server, scheme, width)
    try:
        page.get_by_test_id("zg-refresh").click()
        expect(page.get_by_test_id("zg-state")).to_have_text("Fehler", timeout=20_000)
        notices = page.get_by_test_id("zg-notices")
        expect(notices).to_contain_text(
            "Zigbee2MQTT konnte die Netzkarte nicht erstellen: Der Koordinator ist gerade "
            "beschäftigt. In ein paar Minuten erneut abrufen. Bleibt der Fehler, das Protokoll "
            "von Zigbee2MQTT prüfen."
        )
        # Der englische Rohtext steht nur noch als kleines Detail, nicht als einzige Aussage.
        detail = page.get_by_test_id("zg-notice-detail")
        expect(detail).to_have_text(
            "Meldung von Zigbee2MQTT: Failed to execute networkmap: Coordinator busy"
        )
        assert float(detail.evaluate("(e) => parseFloat(getComputedStyle(e).fontSize)")) < float(
            notices.locator("[role=alert]").evaluate(
                "(e) => parseFloat(getComputedStyle(e).fontSize)"
            )
        )
        expect(notices).not_to_contain_text("ältere Karte")  # es gibt keine
        # axe „color-contrast“ (Abnahme Runde 6): Fehlertext auf getöntem Grund, beide Schemata.
        _assert_readable(notices.locator("[role=alert] > div"))
        _assert_readable(detail)
        expect(page.locator("[data-node]")).to_have_count(0)
        _shot(
            page,
            scheme,
            width,
            "fehler",
            "Der rote Hinweis sagt auf Deutsch, dass Zigbee2MQTT die Netzkarte nicht erstellen "
            "konnte, weil der Koordinator gerade beschäftigt ist, und was zu tun ist (in ein paar "
            "Minuten erneut abrufen, sonst das Protokoll von Zigbee2MQTT prüfen). Der englische "
            "Rohtext steht nur klein darunter als „Meldung von Zigbee2MQTT: …“.",
            page.get_by_test_id("zg-notices"),
        )
        _no_horizontal_scroll(page)
        _assert_only_the_request_was_written(broker, 1)
        assert errors == []
    finally:
        page.context.close()


def test_e2e_silent_z2m_leaves_the_request_pending(
    browser: Browser, zigbee_e2e: tuple[LiveServer, FakeBroker]
) -> None:
    server, broker = zigbee_e2e
    broker.mode = "silent"
    page, errors = _open(browser, server, "light", 1100)
    try:
        page.get_by_test_id("zg-refresh").click()
        expect(page.get_by_test_id("zg-state")).to_have_text("Wird abgerufen")
        assert broker.wait_for(lambda: len(broker.requests()) == 1)
        page.reload()  # der Serverzustand, nicht nur die Seite, kennt die laufende Anfrage
        expect(page.get_by_test_id("zg-state")).to_have_text("Wird abgerufen")
        expect(page.get_by_test_id("zg-refresh")).to_be_disabled()
        _assert_only_the_request_was_written(broker, 1)
        if os.environ.get("THERMOCTL_CAPTURE_ZIGBEE_TIMEOUT"):
            # Echte Zeitüberschreitung: Der Server wartet fest 180 s (`REQUEST_WINDOW_S`), es gibt
            # keine Einstellung dafür. Deshalb nur auf Wunsch (Abnahmebilder), sonst übernimmt der
            # Fixture-Test oben den Text.
            expect(page.get_by_test_id("zg-state")).to_have_text(
                "Abruf ohne Ergebnis",
                timeout=195_000,
            )
            for scheme, width in SCHEMES:
                timed_out, shot_errors = _open(browser, server, scheme, width)
                try:
                    expect(timed_out.get_by_test_id("zg-state")).to_have_text("Abruf ohne Ergebnis")
                    notices = timed_out.get_by_test_id("zg-notices")
                    expect(notices).to_have_text(f"{TIMEOUT_DO} Es liegt noch keine Karte vor.")
                    _assert_red_like_the_badge(timed_out)
                    _no_horizontal_scroll(timed_out)
                    _shot(
                        timed_out,
                        scheme,
                        width,
                        "zeitueberschreitung",
                        "Runde 8: Der Hinweis nennt die Handlung zuerst („Kein Ergebnis nach drei "
                        "Minuten. Prüfen, ob …, dann erneut abrufen.“), dann „Kommt die Karte "
                        "später, erscheint sie hier von selbst.“, zuletzt „Es liegt noch keine "
                        "Karte vor.“; „System & Betrieb › Verbindungen“ ist ein Link. Abzeichen "
                        "und Hinweis beide rot wie bei „Fehler“ (echter Ablauf: thermoctl hat 180 "
                        "s gewartet). Daneben „Erneut abrufbar in …“ beim gesperrten Knopf.",
                        notices,
                        block="center",
                    )
                    _assert_timeout_link_leads_to_broker_and_topic(timed_out, BASE_TOPIC)
                    assert shot_errors == []
                finally:
                    timed_out.context.close()
            # Review PR #24: Die Karte kommt nach Ablauf doch noch. Der Server nimmt sie an, die
            # offene Seite lädt seltener, aber weiter nach und zeigt sie ohne Neuladen.
            expect(page.get_by_test_id("zg-state")).to_have_text("Abruf ohne Ergebnis")
            broker.answer_late("ok")
            expect(page.get_by_test_id("zg-state")).to_have_text("Aktuell", timeout=20_000)
            expect(page.locator("[data-node]")).to_have_count(5)
            expect(page.get_by_test_id("zg-notices").get_by_role("alert")).to_have_count(0)
        assert errors == []
    finally:
        page.context.close()


def test_e2e_reader_sees_the_map_but_the_server_refuses_the_request(
    browser: Browser, zigbee_e2e: tuple[LiveServer, FakeBroker]
) -> None:
    server, broker = zigbee_e2e
    reader, errors = _open(browser, server, "light", 1100, login=READER)
    admin, _ = _open(browser, server, "light", 1100)
    try:
        expect(reader.get_by_test_id("zg-state")).to_have_text("Keine Karte")
        # Abweichung vom Wunsch „Knopf fehlt“: Das Frontend blendet den Knopf nicht aus; der
        # Server lehnt ab und die Seite sagt es. Genau das wird hier festgehalten.
        reader.get_by_test_id("zg-refresh").click()
        expect(reader.get_by_test_id("zg-notices")).to_contain_text(
            "Zum Abrufen der Karte fehlt die Berechtigung."
        )
        assert broker.requests() == []
        # Die Verwaltung ruft ab; der Lesende sieht die Karte danach (Seite neu laden).
        admin.get_by_test_id("zg-refresh").click()
        expect(admin.get_by_test_id("zg-state")).to_have_text("Aktuell", timeout=20_000)
        reader.reload()
        expect(reader.locator("[data-node]")).to_have_count(5)
        _assert_only_the_request_was_written(broker, 1)
        assert errors == []
    finally:
        reader.context.close()
        admin.context.close()


@pytest.mark.parametrize(("scheme", "width"), SCHEMES)
def test_server_without_mqtt_says_so_and_offers_no_request(
    browser: Browser, live_server: LiveServer, scheme: Scheme, width: int
) -> None:
    page, errors = _open(browser, live_server, scheme, width)  # `live_server`: MQTT aus
    try:
        notices = page.get_by_test_id("zg-notices")
        expect(notices).to_contain_text(
            "MQTT ist nicht eingerichtet oder nicht verbunden. Ohne MQTT kann thermoctl die "
            "Netzkarte nicht bei Zigbee2MQTT anfragen. MQTT wird in den Einstellungen des Servers "
            "eingetragen; was eingeschaltet ist und was fehlt, steht unter System & Betrieb › "
            "Verbindungen im Abschnitt „Zigbee2MQTT“."
        )
        link = notices.get_by_role("link", name="System & Betrieb › Verbindungen")
        expect(link).to_have_attribute("href", "/app/system/verbindungen")
        # Der Link steht im Fließtext (auch auf Touch-Geräten keine 44-px-Insel mit Leerraum).
        rects = link.evaluate("(e) => [...e.getClientRects()].map((r) => r.height)")
        assert rects and all(h < 30 for h in rects), rects
        expect(page.get_by_test_id("zg-refresh")).to_be_disabled()
        _shot(
            page,
            scheme,
            width,
            "mqtt-aus",
            "Der Hinweis sagt, dass MQTT fehlt und deshalb keine Netzkarte abgerufen werden kann, "
            "und nennt den Weg: „System & Betrieb › Verbindungen“ ist ein unterstrichener Link, "
            "dort steht im Abschnitt „Zigbee2MQTT“, was eingeschaltet ist und was fehlt. "
            "„Karte neu abrufen“ ist ausgegraut.",
            page.get_by_test_id("zg-notices"),
        )
        # Der Link führt wirklich auf die Seite, und dort steht der genannte Abschnitt.
        link.click()
        expect(page.get_by_role("heading", name="Verbindungen", level=1)).to_be_visible()
        expect(page.get_by_test_id("interface-mqtt")).to_contain_text("Zigbee2MQTT")
        expect(page.get_by_test_id("interface-mqtt")).to_contain_text("Ausgeschaltet.")
        assert errors == []
    finally:
        page.context.close()


MQTT_READER = ("zigbee-nur-lesen", "Klein-Kennwort-123")
# Alle Pfade, die auf „Verbindungen“ führen: die Seite selbst und jeder alte Pfad, den
# `legacy_redirects` dorthin umleitet (aus den Tabellen gelesen, damit neue Aliase mitzählen).
_CONNECTIONS_TARGET = "/system/verbindungen"
CONNECTIONS_PATHS = sorted(
    {
        legacy_redirects.APP_ROOT + _CONNECTIONS_TARGET,
        *(
            old
            for table in (legacy_redirects.EXACT_TARGETS, legacy_redirects.PARAM_TARGETS)
            for old, target in table.items()
            if target == _CONNECTIONS_TARGET
        ),
    }
)
# Ein Bereichs-Rückfall leitet auch jeden Unterpfad um.
CONNECTIONS_PATH_PREFIXES = sorted(
    f"{old}/"
    for old, target in legacy_redirects.SECTION_FALLBACKS.items()
    if target == _CONNECTIONS_TARGET
)
_LINKS_TO = """([paths, prefixes]) => [...document.querySelectorAll('a[href]')]
    .map((a) => ({ href: a.getAttribute('href'), url: new URL(a.href, location.href) }))
    .filter(({ url }) => url.origin === location.origin)
    .filter(({ url }) => {
        const path = url.pathname.length > 1 ? url.pathname.replace(/\\/+$/, '') : url.pathname;
        return paths.includes(path) || prefixes.some((p) => path.startsWith(p));
    })
    .map(({ href }) => href)"""
WITHOUT_RIGHTS = [(scheme, width) for width in (390, 1280) for scheme in ("light", "dark")]


def _login_without_setting_manage(server: LiveServer) -> tuple[str, str]:
    """Konto nur mit `device.read`, also ohne `setting.manage`: „Verbindungen“ (Navigation
    `/interfaces`) darf es nicht öffnen."""
    with server.session() as session:
        if session.query(User).filter_by(username=MQTT_READER[0]).first() is None:
            create_login_user(session, MQTT_READER[0], MQTT_READER[1], [("device.read", None)])
            session.commit()
    return MQTT_READER


def _assert_way_as_text_without_link(page: Page) -> None:
    """Der Weg steht als Text da: kein Link im Hinweis und nirgends auf der Seite ein `<a>` zu
    „Verbindungen“ (auch nicht in der Navigation)."""
    notices = page.get_by_test_id("zg-notices")
    expect(notices).to_contain_text("System & Betrieb › Verbindungen")
    expect(notices.get_by_role("link")).to_have_count(0)
    expect(notices.locator("a")).to_have_count(0)
    # Die Liste muss die Seite und den alten Pfad `/interfaces` enthalten, sonst prüft sie nichts.
    assert {"/app/system/verbindungen", "/interfaces"} <= set(CONNECTIONS_PATHS), CONNECTIONS_PATHS
    links = page.evaluate(_LINKS_TO, [CONNECTIONS_PATHS, CONNECTIONS_PATH_PREFIXES])
    assert links == [], links


@pytest.mark.parametrize(("scheme", "width"), WITHOUT_RIGHTS)
def test_server_without_mqtt_tells_a_reader_who_sets_it_up(
    browser: Browser, live_server: LiveServer, scheme: Scheme, width: int
) -> None:
    """Wer „Verbindungen“ nicht öffnen darf (ohne `setting.manage`), bekommt keinen Link dorthin,
    sondern den Weg in Worten und wer ihn gehen kann (wie die Seite „Nicht verfügbar“)."""
    login = _login_without_setting_manage(live_server)
    page, errors = _open(browser, live_server, scheme, width, login=login)
    try:
        notices = page.get_by_test_id("zg-notices")
        expect(notices).to_have_text(
            "MQTT ist nicht eingerichtet oder nicht verbunden. Ohne MQTT kann thermoctl die "
            "Netzkarte nicht bei Zigbee2MQTT anfragen. Eingerichtet wird MQTT in den "
            "Einstellungen des Servers, unter System & Betrieb › Verbindungen; diese Seite öffnet "
            "nur die Person, die die Anlage verwaltet."
        )
        _assert_way_as_text_without_link(page)
        expect(page.get_by_test_id("zg-refresh")).to_be_disabled()
        _no_horizontal_scroll(page)
        _assert_readable(notices.locator("p").first)
        _shot(
            page,
            scheme,
            width,
            "mqtt-aus-ohne-rechte",
            "Angemeldet ohne das Recht, die Anlage zu verwalten (nur Geräte lesen): Der Hinweis "
            "nennt den Weg „System & Betrieb › Verbindungen“ als Text, nicht als Link, und sagt, "
            "dass diese Seite nur die Person öffnet, die die Anlage verwaltet. „Karte neu "
            "abrufen“ ist ausgegraut.",
            notices,
        )
        assert errors == []
    finally:
        page.context.close()


TIMEOUT_DO_WITHOUT_RIGHTS = (
    "Kein Ergebnis nach drei Minuten. Prüfen, ob Zigbee2MQTT läuft und Broker und "
    "Sammelname der Meldungen wie thermoctl nutzt (System & Betrieb › Verbindungen, "
    "Abschnitt "
    "„Zigbee2MQTT“; öffnet nur, wer die Anlage verwaltet), dann erneut abrufen. Kommt die Karte "
    "später, erscheint sie hier von selbst."
)


@pytest.mark.parametrize(("scheme", "width"), WITHOUT_RIGHTS)
def test_unanswered_request_tells_a_reader_the_way_without_link(
    browser: Browser, live_server: LiveServer, scheme: Scheme, width: int
) -> None:
    """Zeitüberschreitung für ein Konto ohne `setting.manage`: derselbe Zustand wie im Bild
    „zeitueberschreitung-aeltere-karte“ (aus der Fixture über `page.route`, nicht live), der Weg zu
    Broker und Basis-Topic aber als Text mit „öffnet nur, wer die Anlage verwaltet“."""
    login = _login_without_setting_manage(live_server)
    backend = Backend(fixture("timeout", taken_ago_s=900, next_in_s=120))
    page, errors = _open(browser, live_server, scheme, width, backend, login=login)
    try:
        expect(page.get_by_test_id("zg-state")).to_have_text("Abruf ohne Ergebnis")
        notices = page.get_by_test_id("zg-notices")
        expect(notices).to_have_text(f"{TIMEOUT_DO_WITHOUT_RIGHTS} {TIMEOUT_OLDER_MAP}")
        _assert_way_as_text_without_link(page)
        _assert_red_like_the_badge(page)
        expect(page.locator("[data-node]")).to_have_count(12)
        _no_horizontal_scroll(page)
        _assert_readable(notices.locator("p").first)
        _shot(
            page,
            scheme,
            width,
            "zeitueberschreitung-ohne-rechte",
            "Runde 8: Der Hinweis nennt die Handlung zuerst („Prüfen, ob …, dann erneut "
            "abrufen.“), dann „Kommt die Karte später, erscheint sie hier von selbst.“, zuletzt "
            "„Angezeigt wird die ältere Karte.“ Angemeldet ohne das Recht, die Anlage zu "
            "verwalten (nur Geräte lesen): „System & Betrieb › Verbindungen“ steht als Text, "
            "nicht als Link, mit „öffnet nur, wer die Anlage verwaltet“. Abzeichen und Hinweis "
            "beide rot wie bei „Fehler“. (Zustand aus der Fixture, nicht live.)",
            notices,
            block="center",
        )
        assert errors == []
    finally:
        page.context.close()


@pytest.mark.parametrize(("scheme", "width"), SCHEMES)
@pytest.mark.parametrize(
    ("zigbee_e2e", "count", "state"),
    [
        ("many", 30, "viele-knoten"),
        ("empty", 0, "leer"),
    ],
    indirect=["zigbee_e2e"],
)
def test_e2e_handles_empty_and_large_networks(
    browser: Browser,
    zigbee_e2e: tuple[LiveServer, FakeBroker],
    count: int,
    state: str,
    scheme: Scheme,
    width: int,
) -> None:
    server, _ = zigbee_e2e
    page, errors = _open(browser, server, scheme, width)
    try:
        page.get_by_test_id("zg-refresh").click()
        expect(page.get_by_test_id("zg-state")).to_have_text("Aktuell", timeout=20_000)
        expect(page.locator("[data-node]")).to_have_count(count)
        if count:
            expect(
                page.locator("[data-row]").get_by_text(
                    "Temperaturfühler im Nebengebäude, Gerät 1", exact=True
                )
            ).to_be_visible()
        else:
            expect(page.get_by_test_id("zg-empty")).to_have_text(
                "Zigbee2MQTT hat eine Karte ohne Geräte geliefert. Meist sind noch keine Geräte "
                "gekoppelt: Geräte in Zigbee2MQTT koppeln und die Karte danach neu abrufen."
            )
        _no_horizontal_scroll(page)
        if not count:
            _shot(
                page,
                scheme,
                width,
                state,
                "Unter dem Kopf steht statt eines Diagramms ein Satz ohne Fachwort „Knoten“: "
                "Zigbee2MQTT hat eine Karte ohne Geräte geliefert, vermutlich sind noch keine "
                "Geräte gekoppelt; nächster Schritt: in Zigbee2MQTT koppeln und neu abrufen.",
                page.get_by_test_id("zg-empty"),
            )
        assert errors == []
    finally:
        page.context.close()


_RING_LABEL_OVERLAPS = """(g) => {
    const ring = g.querySelector(':scope > circle[stroke-dasharray="5 3"]');
    if (!ring) return ['kein Warnring'];
    const scale = g.ownerSVGElement.getScreenCTM().a;
    const half = (parseFloat(ring.getAttribute('stroke-width')) / 2) * scale;
    const r = ring.getBoundingClientRect();
    const box = { l: r.left - half, r: r.right + half, t: r.top - half, b: r.bottom + half };
    const found = [];
    for (const text of g.querySelectorAll(':scope > text')) {
        const t = text.getBoundingClientRect();
        if (Math.min(box.r, t.right) > Math.max(box.l, t.left)
            && Math.min(box.b, t.bottom) > Math.max(box.t, t.top)) {
            const where = `Ring unten ${box.b.toFixed(1)}, Text oben ${t.top.toFixed(1)}`;
            found.push(`${text.textContent}: ${where}`);
        }
    }
    return found;
}"""


def _ring_label_overlaps(page: Page, name: str) -> list[str]:
    node = page.locator("[data-node][data-weak=true]").filter(has_text=name)
    return list(node.evaluate(_RING_LABEL_OVERLAPS))


_LABEL_REPORT = """(svg) => {
    const scale = svg.getScreenCTM().a;
    const nodes = [...svg.querySelectorAll('[data-node]')];
    const texts = nodes.flatMap((g) => [...g.querySelectorAll(':scope > text')].map((t) => [g, t]));
    const boxes = texts.map(([g, t]) => [g.dataset.node, t.textContent, t.getBoundingClientRect()]);
    const overlaps = [];
    for (let i = 0; i < boxes.length; i++) {
        for (let j = i + 1; j < boxes.length; j++) {
            const [, ta, a] = boxes[i];
            const [, tb, b] = boxes[j];
            const w = Math.min(a.right, b.right) - Math.max(a.left, b.left);
            const h = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
            if (w > 0.5 && h > 0.5) overlaps.push(`${ta} ~ ${tb}`);
        }
    }
    const fonts = [...svg.querySelectorAll('text')]
        .filter((t) => t.textContent.trim().length > 1)
        .map((t) => [t.textContent, parseFloat(getComputedStyle(t).fontSize) * scale]);
    const halo = texts.map(([, t]) => {
        const s = getComputedStyle(t);
        return s.paintOrder.startsWith('stroke') && parseFloat(s.strokeWidth) >= 3
            && s.stroke !== 'none';
    });
    return {
        named: nodes.filter((g) => g.querySelector(':scope > text')).length,
        overlaps,
        smallest: fonts.reduce((m, [, px]) => Math.min(m, px), Infinity),
        small: fonts.filter(([, px]) => px < 11).map(([t, px]) => `${t}: ${px.toFixed(1)} px`),
        halo: halo.every(Boolean),
    };
}"""

MANY = [(scheme, width) for width in (390, 1280) for scheme in ("light", "dark")]


@pytest.mark.parametrize(("scheme", "width"), MANY)
@pytest.mark.parametrize("zigbee_e2e", ["many"], indirect=True)
def test_e2e_many_nodes_are_all_named_readable_and_free_of_overlap(
    browser: Browser, zigbee_e2e: tuple[LiveServer, FakeBroker], scheme: Scheme, width: int
) -> None:
    """Punkt A der Abnahme: 30 Knoten, jeder mit Namen, nichts überlappt, ab 11 px lesbar."""
    server, _ = zigbee_e2e
    page, errors = _open(browser, server, scheme, width)
    try:
        page.get_by_test_id("zg-refresh").click()
        expect(page.get_by_test_id("zg-state")).to_have_text("Aktuell", timeout=20_000)
        expect(page.locator("[data-node]")).to_have_count(30)
        diagram = page.get_by_test_id("zg-diagram")
        report = diagram.evaluate(_LABEL_REPORT)
        assert report["named"] == 30, report
        assert report["overlaps"] == [], report["overlaps"]
        assert report["small"] == [], report["small"]
        assert report["halo"], "Beschriftungen ohne Halo"
        shown = [" ".join(lines) for _, lines in diagram.evaluate(_SHOWN_NAMES)]
        assert shown.count("Temperaturfühler im Nebengebäude, Gerät 17") == 1, shown
        _no_horizontal_scroll(page)
        container = page.get_by_test_id("zg-scroll")
        # Runde 4, Punkt 4: anfangs auf den Koordinator zentriert. Auf dem Telefon gehen seit
        # Runde 5 die schwachen Geräte vor (`initialScrollLeft`): Der Ausschnitt rückt so wenig
        # wie nötig von der Mitte ab, damit sie ganz zu sehen sind; die Raute bleibt ganz im Bild.
        if width >= 500:
            assert abs(_coordinator_offset(page)) <= 8, _coordinator_offset(page)
        if width < 500:
            # Abnahme Runde 5: der Anfangsausschnitt, so wie er sich öffnet (nicht verschoben).
            start = container.evaluate("(e) => e.scrollLeft")
            if SHOT_DIR:
                page.set_viewport_size({"width": width, "height": 1250})  # ganzes Diagramm
            assert container.evaluate("(e) => e.scrollLeft") == start
            # Was die Bildunterschrift behauptet, wird hier gemessen: Koordinator ganz im
            # Ausschnitt; jeder schwache Knoten ganz im Bild oder zusammen mit dem Koordinator
            # breiter als der Ausschnitt (passt dann gar nicht mit hinein).
            view = container.evaluate(_INITIAL_VIEW)
            assert view["coordinator"], view
            shown = [w["name"] for w in view["weak"] if w["inside"]]
            # Abnahme Runde 6: beide schwachen Geräte samt Namen, ohne Verschieben.
            assert sorted(shown) == ["Keller Heizung", "Verwaist Fühler"], view
            _shot(
                page,
                scheme,
                width,
                "viele-knoten-start",
                "So öffnet sich die Karte auf dem Telefon, ohne Verschieben: oben der Hinweis "
                "„Diagramm seitlich verschiebbar“, die Raute des Koordinators ganz sichtbar, und "
                "beide schwachen Geräte stehen samt Namen ganz im Bild: „Keller Heizung“ mit Raum "
                "und „Repeater nötig?“ oben links, „Verwaist Fühler“ unten (je rot gestrichelter "
                "Ring und Warndreieck). Keine Schrift ist kleiner als 11 px. „Flur Router“ steht "
                "auf einer Fläche im Seitengrund: Keine Linie des Fächers läuft durch den Namen.",
                page.locator("section[aria-labelledby=zg-diagram-title]"),
            )
            # Runde 4, Punkt 5: wirklich verschiebbar, nicht nur breiter als der Bereich.
            state = container.evaluate(_SCROLL_STATE)
            assert state["overflowX"] in ("auto", "scroll"), state
            assert state["scrollWidth"] > state["clientWidth"] + 1, state
            expect(page.get_by_test_id("zg-scroll-hint")).to_have_text(
                "Diagramm seitlich verschiebbar"
            )
            handle = container.element_handle()
            container.hover()
            page.mouse.wheel(160, 0)  # Wischen/Rad waagerecht: nur ein echter Scrollbereich folgt
            page.wait_for_function(
                "([e, x]) => e.scrollLeft > x + 20", arg=[handle, state["scrollLeft"]]
            )
            moved = container.evaluate("(e) => e.scrollLeft")
            container.evaluate("(e) => e.scrollBy({ left: -60, behavior: 'instant' })")
            assert container.evaluate("(e) => e.scrollLeft") < moved
            # Für das Bild an den linken Rand geschoben: dort stehen die meisten Namen.
            container.evaluate("(e) => { e.scrollLeft = 0; }")
        wide = container.evaluate("(e) => e.scrollWidth > e.clientWidth + 1")
        if SHOT_DIR:
            page.set_viewport_size({"width": width, "height": 1250})  # ganzes Diagramm im Bild
        _shot(
            page,
            scheme,
            width,
            "viele-knoten",
            "Jeder Name im Bild steht ungekürzt, an Wortgrenzen umbrochen („Temperaturfühler im "
            "Nebengebäude, Gerät 7“); keine Beschriftung überdeckt eine andere"
            + (
                ". Das Diagramm ist seitlich verschiebbar"
                + (", hier an den linken Rand geschoben" if width < 500 else ", mittig")
                + "; am Rand Abgeschnittenes erscheint beim Verschieben ganz."
                if wide
                else ". Alle 30 Geräte stehen samt Namen ganz im Rahmen, nichts ist angeschnitten "
                "und es gibt nichts zu verschieben (kein Hinweis „seitlich verschiebbar“)."
            ),
            container,
        )
        assert errors == []
    finally:
        page.context.close()


# Abnahme Runde 6: Jede Beschriftung liegt auf einer Fläche in der Farbe des Seitengrunds, die
# Linien darunter abdeckt. Je Knoten: Fläche vorhanden, deckend, Farbe gleich dem Grund der Karte,
# und sie umschließt alle Zeilen der Beschriftung.
_LABEL_BACKGROUNDS = """(svg) => {
    const found = [];
    const paint = (c) => {
        const ctx = document.createElement('canvas').getContext('2d');
        ctx.fillStyle = c;
        return ctx.fillStyle;
    };
    const card = paint(getComputedStyle(svg.closest('section')).backgroundColor);
    for (const g of svg.querySelectorAll('[data-node]')) {
        const id = g.dataset.node;
        const bg = svg.querySelector(`[data-label-bg="${CSS.escape(id)}"]`);
        if (!bg) { found.push(`${id}: keine Fläche`); continue; }
        const s = getComputedStyle(bg);
        if (paint(s.fill) !== card || parseFloat(s.fillOpacity) < 1 || parseFloat(s.opacity) < 1) {
            found.push(`${id}: Fläche ${s.fill} (${s.fillOpacity}) statt ${card}`);
        }
        const b = bg.getBoundingClientRect();
        for (const t of g.querySelectorAll(':scope > text')) {
            const r = t.getBoundingClientRect();
            if (r.left < b.left - 0.5 || r.right > b.right + 0.5
                || r.top < b.top - 0.5 || r.bottom > b.bottom + 0.5) {
                found.push(`${id}: „${t.textContent}“ ragt aus der Fläche`);
            }
        }
    }
    return found;
}"""

# Farbige (gesättigte) Bildpunkte in einem Bildausschnitt: Linien sind grün, orange oder rot,
# Schrift und Grund sind grau, schwarz oder weiß.
_COLOURED_PIXELS = """async (src) => {
    const img = new Image();
    img.src = src;
    await img.decode();
    const canvas = document.createElement('canvas');
    canvas.width = img.width;
    canvas.height = img.height;
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    ctx.drawImage(img, 0, 0);
    const data = ctx.getImageData(0, 0, img.width, img.height).data;
    let n = 0;
    for (let i = 0; i < data.length; i += 4) {
        const [r, g, b] = [data[i], data[i + 1], data[i + 2]];
        if (Math.max(r, g, b) - Math.min(r, g, b) > 60) n += 1;
    }
    return n;
}"""


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("zigbee_e2e", ["many"], indirect=True)
def test_e2e_labels_stay_readable_over_the_fan_of_lines(
    browser: Browser, zigbee_e2e: tuple[LiveServer, FakeBroker], scheme: Scheme
) -> None:
    """Abnahme Runde 6, Befund 3b: „Flur Router“ wurde vom Linienfächer seiner 27 Verbindungen
    gekreuzt. Jede Beschriftung hat jetzt eine deckende Fläche im Seitengrund; im Ausschnitt des
    Namens „Flur Router“ ist kein farbiger Bildpunkt einer Linie mehr zu sehen."""
    server, _ = zigbee_e2e
    page, errors = _open(browser, server, scheme, 390)
    try:
        page.get_by_test_id("zg-refresh").click()
        expect(page.get_by_test_id("zg-state")).to_have_text("Aktuell", timeout=20_000)
        expect(page.locator("[data-node]")).to_have_count(30)
        diagram = page.get_by_test_id("zg-diagram")
        assert diagram.evaluate(_LABEL_BACKGROUNDS) == []
        report = diagram.evaluate(_LABEL_REPORT)
        assert report["halo"], "Beschriftungen ohne Halo"
        name = page.locator("[data-node][data-kind=router]").filter(has_text="Flur Router")
        text = name.locator(":scope > text").first
        text.scroll_into_view_if_needed()
        page.mouse.move(0, 0)
        # Fläche der Schrift selbst (`getBoundingClientRect`); Playwrights `bounding_box` zählt den
        # Halo-Strich mit und ragt damit über die Fläche hinaus.
        box = text.evaluate(
            "(t) => { const r = t.getBoundingClientRect();"
            " return { x: r.x, y: r.y, width: r.width, height: r.height }; }"
        )
        image = page.screenshot(clip=box)
        sheet = page.context.new_page()
        try:
            sheet.set_content("<!doctype html><meta charset=utf-8>")
            coloured = sheet.evaluate(
                _COLOURED_PIXELS, "data:image/png;base64," + base64.b64encode(image).decode()
            )
        finally:
            sheet.close()
        assert coloured == 0, f"{coloured} farbige Bildpunkte im Namen „Flur Router“"
        assert errors == []
    finally:
        page.context.close()


# -- Runde 4: ganze Namen, echte Breiten, alle Verbindungen, Mitte, Tastatur ----------------------

# Anfangsausschnitt: Koordinatorsymbol und jeder schwache Knoten (Gruppe samt Name und Hinweis)
# ganz im sichtbaren Bereich? `span`: Breite von Koordinator bis Knoten zusammen.
_INITIAL_VIEW = """(e) => {
    const box = e.getBoundingClientRect();
    const inside = (r) => r.left >= box.left - 0.5 && r.right <= box.right + 0.5;
    const c = e.querySelector('[data-node][data-kind=coordinator] > rect').getBoundingClientRect();
    const weak = [...e.querySelectorAll('[data-node][data-weak=true]')].map((g) => {
        const r = g.getBoundingClientRect();
        return {
            name: g.querySelector(':scope > title').textContent.split(' · ')[0],
            inside: inside(r),
            span: Math.max(r.right, c.right) - Math.min(r.left, c.left),
        };
    });
    return { width: box.width, coordinator: inside(c), weak };
}"""

_SCROLL_STATE = """(e) => ({
    overflowX: getComputedStyle(e).overflowX, scrollWidth: e.scrollWidth,
    clientWidth: e.clientWidth, scrollLeft: e.scrollLeft,
})"""

# Gemessen wird nur das Symbol (Raute), nicht die Gruppe samt Name: Gemeint ist die Lage des
# Knotens, und sein Name darf wie bei jedem Knoten links oder rechts stehen, wo keine Linie läuft.
_COORDINATOR_OFFSET = """(e) => {
    const box = e.getBoundingClientRect();
    const c = e.querySelector('[data-node][data-kind=coordinator] > rect').getBoundingClientRect();
    return (c.left + c.width / 2) - (box.left + box.width / 2);
}"""


def _coordinator_offset(page: Page) -> float:
    """Abstand der Koordinatormitte von der Mitte des sichtbaren Diagrammbereichs (px)."""
    return float(page.get_by_test_id("zg-scroll").evaluate(_COORDINATOR_OFFSET))


_LINKS_THROUGH_NODES = """(svg) => {
    const symbols = [...svg.querySelectorAll('[data-node]')].map((g) => {
        const shape = [...g.querySelectorAll(':scope > rect, :scope > circle')]
            .find((e) => e.getAttribute('fill') !== 'none');
        const r = shape.getBoundingClientRect();
        return {
            id: g.dataset.node, name: g.querySelector(':scope > title').textContent.split(' · ')[0],
            x: r.left + r.width / 2, y: r.top + r.height / 2, rad: Math.max(r.width, r.height) / 2,
        };
    });
    const found = [];
    for (const el of svg.querySelectorAll('[data-link]')) {
        const [s, t] = el.dataset.link.split('|');
        const m = el.getScreenCTM();
        const len = el.getTotalLength();
        const pts = Array.from({ length: 241 }, (_, i) => {
            const p = el.getPointAtLength((len * i) / 240);
            return new DOMPoint(p.x, p.y).matrixTransform(m);
        });
        for (const n of symbols) {
            if (n.id === s || n.id === t) continue;
            const d = Math.min(...pts.map((p) => Math.hypot(p.x - n.x, p.y - n.y)));
            if (d <= n.rad + 4 * m.a) {
                found.push(`${el.dataset.link} durch ${n.name} (${d.toFixed(1)})`);
            }
        }
    }
    return found;
}"""

_OWN_LINKS_THROUGH_LABEL = """(g) => {
    const svg = g.ownerSVGElement;
    const id = g.dataset.node;
    const boxes = [...g.querySelectorAll(':scope > text')]
        .map((t) => [t.textContent, t.getBoundingClientRect()]);
    const found = [];
    for (const el of svg.querySelectorAll('[data-link]')) {
        if (!el.dataset.link.split('|').includes(id)) continue;
        const m = el.getScreenCTM();
        const len = el.getTotalLength();
        for (let i = 0; i <= 200; i++) {
            const p = el.getPointAtLength((len * i) / 200);
            const q = new DOMPoint(p.x, p.y).matrixTransform(m);
            for (const [text, b] of boxes) {
                if (q.x > b.left + 1 && q.x < b.right - 1
                    && q.y > b.top + 1 && q.y < b.bottom - 1) {
                    found.push(`${el.dataset.link} durch „${text}“`);
                    break;
                }
            }
        }
    }
    return [...new Set(found)];
}"""


def _own_links_through_label(page: Page, name: str) -> list[str]:
    node = page.locator("[data-node]").filter(has_text=name).first
    return list(node.evaluate(_OWN_LINKS_THROUGH_LABEL))


_SHOWN_NAMES = """(svg) => [...svg.querySelectorAll('[data-node]')].map((g) => [
    g.querySelector(':scope > title').textContent.split(' · ')[0],
    [...g.querySelector(':scope > text').querySelectorAll('tspan')].map((t) => t.textContent),
])"""


def _assert_names_complete(diagram: Locator) -> None:
    """Jeder Name steht ganz im Diagramm, Zeilen enden nur an Wortgrenzen."""
    shown = diagram.evaluate(_SHOWN_NAMES)
    for name, lines in shown:
        assert " ".join(lines) == name, f"{name!r} erscheint als {lines!r}"
        assert all(line == line.strip() and line for line in lines), lines
    assert len({" ".join(lines) for _, lines in shown}) == len(shown)


RENAMED = {
    "lang": {
        "Flur Router": "Zwischenstecker Flur Erdgeschoss",
        "Küche Heizung": "Heizkörperthermostat Kinderzimmer",
        "Küche Fenster": "Fensterkontakt Schlafzimmer Nord",
        "Wohnzimmer Thermostat": "Fensterkontakt Schlafzimmer Süd",
        "Schlafzimmer Thermostat": "Bad Heizkörper Handtuchhalter",
        "Bad Heizung": "Temperaturfühler Wohnzimmer im Nebengebäude",
    },
    "breit": {
        "Flur Router": "ＷＷＷＷＷＷ Steckdose",
        "Küche Steckdose": "WWWW MMMM Wohnzimmer",
        "Keller Repeater": "温度センサー 地下室",
        "Küche Heizung": "ＷＷＷＷＷＷＷＷ",
        "Küche Fenster": "ＭＭＭＭ Fenster",
        "Wohnzimmer Thermostat": "WWWWWWWWWWWW",
        "Bad Heizung": "温度センサー 浴室 ＷＷ",
    },
}


@pytest.mark.parametrize(("scheme", "width"), MANY)
@pytest.mark.parametrize("variant", ["lang", "breit"])
def test_long_and_wide_names_are_complete_and_do_not_overlap(
    browser: Browser, live_server: LiveServer, scheme: Scheme, width: int, variant: str
) -> None:
    """Punkte 1 und 2: ganze Namen, Umbruch an Wortgrenzen, gemessene Breite (auch Vollbreite)."""
    data = fixture("ok")
    for node in data["nodes"]:
        node["name"] = RENAMED[variant].get(node["name"], node["name"])
    page, errors = _open(browser, live_server, scheme, width, Backend(data))
    try:
        diagram = page.get_by_test_id("zg-diagram")
        expect(page.locator("[data-node]")).to_have_count(12)
        _assert_names_complete(diagram)
        report = diagram.evaluate(_LABEL_REPORT)
        assert report["overlaps"] == [], report["overlaps"]
        assert report["small"] == [], report["small"]
        assert diagram.evaluate(_LINKS_THROUGH_NODES) == []
        _no_horizontal_scroll(page)
        assert errors == []
    finally:
        page.context.close()


@pytest.mark.parametrize(("scheme", "width"), MANY)
@pytest.mark.parametrize("zigbee_e2e", ["long"], indirect=True)
def test_e2e_long_names_wrap_at_word_boundaries(
    browser: Browser, zigbee_e2e: tuple[LiveServer, FakeBroker], scheme: Scheme, width: int
) -> None:
    """Ganze Namen, Umbruch an Wortgrenzen, keine Linie durch fremde Symbole.

    Erster Ausschnitt: Nachforderung Runde 5, Befund 1 ersetzt die Runde-4-Regel „anfangs auf den
    Koordinator zentriert, in jeder Breite“. Bei 1280 px passt beides zusammen, dort bleibt die
    Zentrierung. Auf 390 px liegen beide schwachen Geräte links und sind mit Beschriftung
    breiter, als der zentrierte Ausschnitt links vom Koordinator zeigt; dort gilt: das
    Koordinatorsymbol und jedes schwache Gerät (Symbol, Name, „Repeater nötig?“) stehen ganz im
    ersten Ausschnitt. (Im 30-Knoten-Netz auf 390 px passt die Zentrierung weiter, siehe
    `test_e2e_many_nodes_are_all_named_readable_and_free_of_overlap`.)"""
    server, _ = zigbee_e2e
    page, errors = _open(browser, server, scheme, width)
    try:
        page.get_by_test_id("zg-refresh").click()
        expect(page.get_by_test_id("zg-state")).to_have_text("Aktuell", timeout=20_000)
        expect(page.locator("[data-node]")).to_have_count(11)
        diagram = page.get_by_test_id("zg-diagram")
        _assert_names_complete(diagram)
        report = diagram.evaluate(_LABEL_REPORT)
        assert report["overlaps"] == [], report["overlaps"]
        assert diagram.evaluate(_LINKS_THROUGH_NODES) == []
        if width < 500:
            assert _clipped(page, "[data-node][data-kind=coordinator]", with_text=False) == []
            weak = page.locator("[data-node][data-weak=true]")
            expect(weak).to_have_count(2)
            expect(weak.get_by_text("Repeater nötig?", exact=True)).to_have_count(1)
            assert _clipped(page, "[data-node][data-weak=true]") == []
        else:
            assert abs(_coordinator_offset(page)) <= 8, _coordinator_offset(page)
        _no_horizontal_scroll(page)
        container = page.get_by_test_id("zg-scroll")
        _shot(
            page,
            scheme,
            width,
            "lange-namen",
            "Namen über 24 Zeichen stehen vollständig und brechen nur an Wortgrenzen um "
            + (
                "(„Zwischenstecker Arbeitszimmer Obergeschoss“). Erster Ausschnitt: beide "
                "schwachen Geräte stehen ganz darin, „Keller Heizung“ mit Raum und „Repeater "
                "nötig?“, dazu „Verwaist Fühler“ und der Koordinator. Der Bereich ist seitlich "
                "verschiebbar; rechts Abgeschnittenes erscheint beim Verschieben ganz."
                if width < 500
                else "(„Fensterkontakt Schlafzimmer Nord“ und „… Süd“ sind unterscheidbar)."
            ),
            container,
            block="center",
        )
        assert errors == []
    finally:
        page.context.close()


# -- Runde 5: im Anfangszustand nichts angeschnitten -----------------------------------------------

# Was von Symbol und Beschriftungen der gewählten Knoten außerhalb des sichtbaren Rahmens des
# Scrollbereichs liegt (getBoundingClientRect gegen den Bereich, 0,5 px Rundung).
_CLIPPED = """(e, [selector, withText]) => {
    const view = e.getBoundingClientRect();
    const found = [];
    for (const g of e.querySelectorAll(selector)) {
        const name = g.querySelector(':scope > title').textContent.split(' · ')[0];
        const shape = [...g.querySelectorAll(':scope > rect, :scope > circle')]
            .find((s) => s.getAttribute('fill') !== 'none');
        // Schwache Knoten: Warnring und Warndreieck gehören zum Symbol.
        const warn = [['Warnring', g.querySelector(':scope > [data-warn-ring]')],
            ['Warndreieck', g.querySelector(':scope > g > polygon')]].filter(([, el]) => el);
        const texts = withText ? [...g.querySelectorAll(':scope > text')]
            .map((t) => [`„${t.textContent}“`, t]) : [];
        const parts = [['Symbol', shape], ...warn, ...texts];
        for (const [what, el] of parts) {
            const r = el.getBoundingClientRect();
            if (r.left < view.left - 0.5 || r.right > view.right + 0.5
                || r.top < view.top - 0.5 || r.bottom > view.bottom + 0.5) {
                found.push(`${name}: ${what} ${r.left.toFixed(0)}–${r.right.toFixed(0)} `
                    + `außerhalb ${view.left.toFixed(0)}–${view.right.toFixed(0)}`);
            }
        }
    }
    return found;
}"""


def _clipped(page: Page, selector: str, *, with_text: bool = True) -> list[str]:
    """Was von Symbol (und Beschriftungen) der Knoten außerhalb des sichtbaren Ausschnitts liegt."""
    return list(page.get_by_test_id("zg-scroll").evaluate(_CLIPPED, [selector, with_text]))


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("zigbee_e2e", ["many"], indirect=True)
def test_e2e_many_nodes_fit_the_frame_at_1280_without_scrolling(
    browser: Browser, zigbee_e2e: tuple[LiveServer, FakeBroker], scheme: Scheme
) -> None:
    """Runde 5, Befund 1: Bei 1280 px passen 30 Knoten samt ganzer Namen in den Rahmen; im
    Anfangszustand ist kein Symbol und keine Beschriftung angeschnitten, nichts zu verschieben."""
    server, _ = zigbee_e2e
    page, errors = _open(browser, server, scheme, 1280)
    try:
        page.get_by_test_id("zg-refresh").click()
        expect(page.get_by_test_id("zg-state")).to_have_text("Aktuell", timeout=20_000)
        expect(page.locator("[data-node]")).to_have_count(30)
        container = page.get_by_test_id("zg-scroll")
        state = container.evaluate(_SCROLL_STATE)
        assert state["scrollWidth"] <= state["clientWidth"], state
        assert _clipped(page, "[data-node]") == []
        expect(page.get_by_test_id("zg-scroll-hint")).to_have_count(0)
        report = page.get_by_test_id("zg-diagram").evaluate(_LABEL_REPORT)
        assert report["overlaps"] == [], report["overlaps"]
        assert report["small"] == [], report["small"]
        assert errors == []
    finally:
        page.context.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize(
    ("zigbee_e2e", "count"), [("long", 11), ("many", 30)], indirect=["zigbee_e2e"]
)
def test_e2e_first_view_on_a_phone_shows_the_weak_devices_whole(
    browser: Browser, zigbee_e2e: tuple[LiveServer, FakeBroker], scheme: Scheme, count: int
) -> None:
    """Runde 5, Befund 1, und Abnahme Runde 6 (30 Geräte): Auf 390 px zeigt der erste Ausschnitt,
    ohne Verschieben, jedes schwache Gerät ganz, mit Symbol, Warnring, Warndreieck, Namen und
    „Repeater nötig?“, dazu das Koordinatorsymbol; keine Schrift unter 11 px. Verschieben lässt
    sich weiterhin."""
    server, _ = zigbee_e2e
    page, errors = _open(browser, server, scheme, 390)
    try:
        page.get_by_test_id("zg-refresh").click()
        expect(page.get_by_test_id("zg-state")).to_have_text("Aktuell", timeout=20_000)
        expect(page.locator("[data-node]")).to_have_count(count)
        weak = page.locator("[data-node][data-weak=true]")
        expect(weak).to_have_count(2)
        expect(weak.get_by_text("Repeater nötig?", exact=True)).to_have_count(1)
        if count == 30:
            expect(weak.filter(has_text="Keller Heizung")).to_have_count(1)
            expect(weak.filter(has_text="Verwaist Fühler")).to_have_count(1)
        assert _clipped(page, "[data-node][data-weak=true]") == []
        assert _clipped(page, "[data-node][data-kind=coordinator]", with_text=False) == []
        report = page.get_by_test_id("zg-diagram").evaluate(_LABEL_REPORT)
        assert report["smallest"] >= 11, report["smallest"]
        assert report["small"] == [], report["small"]
        container = page.get_by_test_id("zg-scroll")
        state = container.evaluate(_SCROLL_STATE)
        if state["scrollWidth"] > state["clientWidth"] + 1:
            expect(page.get_by_test_id("zg-scroll-hint")).to_have_text(
                "Diagramm seitlich verschiebbar"
            )
        else:
            expect(page.get_by_test_id("zg-scroll-hint")).to_have_count(0)
        assert errors == []
    finally:
        page.context.close()


# Lage jedes Geräts im Diagramm (SVG-Einheiten, aus `transform` der Gruppe), Art, schwach, und
# waagrechte Ausdehnung der Gruppe samt Beschriftung und Warnzeichen.
_NODE_POSITIONS = r"""(svg) => Object.fromEntries(
    [...svg.querySelectorAll('[data-node]')].map((g) => {
    const m = /translate\(([-\d.e]+)[ ,]+([-\d.e]+)\)/.exec(g.getAttribute('transform'));
    const b = g.getBBox();
    return [g.dataset.node, [Number(m[1]), Number(m[2]), g.dataset.kind, g.dataset.weak,
        Number(m[1]) + b.x, Number(m[1]) + b.x + b.width]];
}))"""


@pytest.mark.parametrize("zigbee_e2e", ["many"], indirect=True)
def test_e2e_layout_is_the_same_at_390_and_1280(
    browser: Browser, zigbee_e2e: tuple[LiveServer, FakeBroker]
) -> None:
    """Codex-Kreuzreview Runde 7: Die Anordnung hängt nicht von der Fensterbreite ab. Ob die
    schwachen Geräte an die Senkrechte durch den Koordinator rücken, entscheidet das Layout an
    der Breite der schwachen Geräte selbst, gemessen an der Telefonbreite -- bei 390 und 1280 px
    also gleich. Im Netz mit 30 Geräten ist diese kompakte Anordnung aktiv: Koordinator und
    schwache Geräte liegen zusammen in 420 Einheiten (`PHONE_VIEW_UNITS`, 356 px bei 11/13)."""
    server, _ = zigbee_e2e
    seen: dict[int, dict[str, list]] = {}
    for width in (390, 1280):
        page, errors = _open(browser, server, "light", width)
        try:
            if width == 390:
                page.get_by_test_id("zg-refresh").click()
            expect(page.get_by_test_id("zg-state")).to_have_text("Aktuell", timeout=20_000)
            expect(page.locator("[data-node]")).to_have_count(30)
            seen[width] = page.get_by_test_id("zg-diagram").evaluate(_NODE_POSITIONS)
            assert errors == []
        finally:
            page.context.close()
    # Gleiche Lage, Art und Schwäche je Gerät. Die gemessene Textbreite (getBBox) weicht je nach
    # Maßstab der Darstellung um Hundertstel ab und gehört deshalb nicht in den Vergleich.
    assert {k: v[:4] for k, v in seen[390].items()} == {k: v[:4] for k, v in seen[1280].items()}
    nodes = list(seen[390].values())
    coordinator = next(n for n in nodes if n[2] == "coordinator")
    weak = [n for n in nodes if n[3] == "true"]
    assert len(weak) == 2
    # Symbol des Koordinators: Radius 21 Einheiten (`nodeRadius('coordinator')`).
    left = min([coordinator[0] - 21] + [n[4] for n in weak])
    right = max([coordinator[0] + 21] + [n[5] for n in weak])
    assert right - left <= 420, (left, right, weak)


@pytest.mark.parametrize(
    ("zigbee_e2e", "count"), [("long", 11), ("many", 30)], indirect=["zigbee_e2e"]
)
def test_e2e_first_view_is_set_when_the_area_becomes_scrollable_only_after_a_resize(
    browser: Browser, zigbee_e2e: tuple[LiveServer, FakeBroker], count: int
) -> None:
    """Codex-Review zu Runde 5: Bei 1280 px passt das Netz, nichts ist verschiebbar. Wird das
    Fenster danach auf 390 px verkleinert, kommt der erste Ausschnitt genau dann — derselbe wie
    beim Öffnen direkt auf 390 px, Koordinatorsymbol und schwache Geräte ganz zu sehen —, nicht
    nur der Hinweis. Hat der Nutzer danach selbst verschoben, springt der Ausschnitt bei weiteren
    Größenänderungen nicht mehr."""
    server, _ = zigbee_e2e
    phone, errors_phone = _open(browser, server, "light", 390)
    try:
        phone.get_by_test_id("zg-refresh").click()
        expect(phone.get_by_test_id("zg-state")).to_have_text("Aktuell", timeout=20_000)
        expect(phone.locator("[data-node]")).to_have_count(count)
        expect(phone.get_by_test_id("zg-scroll-hint")).to_have_text(
            "Diagramm seitlich verschiebbar"
        )
        wanted = phone.get_by_test_id("zg-scroll").evaluate(_SCROLL_STATE)["scrollLeft"]
        assert errors_phone == []
    finally:
        phone.context.close()

    page, errors = _open(browser, server, "light", 1280)
    try:
        expect(page.locator("[data-node]")).to_have_count(count, timeout=20_000)
        container = page.get_by_test_id("zg-scroll")
        state = container.evaluate(_SCROLL_STATE)
        assert state["scrollWidth"] <= state["clientWidth"] + 1, state
        expect(page.get_by_test_id("zg-scroll-hint")).to_have_count(0)

        page.set_viewport_size({"width": 390, "height": 844})
        expect(page.get_by_test_id("zg-scroll-hint")).to_have_text("Diagramm seitlich verschiebbar")
        page.wait_for_timeout(300)
        assert container.evaluate(_SCROLL_STATE)["scrollLeft"] == wanted
        assert _clipped(page, "[data-node][data-kind=coordinator]", with_text=False) == []
        assert _clipped(page, "[data-node][data-weak=true]") == []

        # Der Nutzer verschiebt selbst; weitere Größenänderungen setzen den Ausschnitt nicht neu.
        target = 0 if wanted > 0 else 40
        container.evaluate("(e, x) => { e.scrollLeft = x; }", target)
        page.wait_for_timeout(100)
        page.set_viewport_size({"width": 380, "height": 844})
        page.wait_for_timeout(300)
        assert container.evaluate(_SCROLL_STATE)["scrollLeft"] == target
        assert errors == []
    finally:
        page.context.close()


@pytest.mark.parametrize("fast", [False, True], ids=["mit-pause", "ohne-pause"])
@pytest.mark.parametrize(
    ("zigbee_e2e", "count"), [("long", 11), ("many", 30)], indirect=["zigbee_e2e"]
)
def test_e2e_first_view_returns_after_the_window_was_wide_in_between(
    browser: Browser, zigbee_e2e: tuple[LiveServer, FakeBroker], count: int, fast: bool
) -> None:
    """Codex-Kreuzreview Runde 7: 390 → 1280 → 390. Bei 1280 px passt das Diagramm, der Browser
    setzt den Ausschnitt dabei auf 0. Wird das Fenster wieder schmal, steht der erste Ausschnitt
    wieder da wie beim Öffnen auf 390 px (Koordinatorsymbol und alle schwachen Geräte ganz zu
    sehen), statt am linken Rand. `ohne-pause` (Codex-Nachprüfung): beide Größenänderungen
    unmittelbar nacheinander; das Scroll-Ereignis des Zurücksetzens kann dann erst nach dem
    erneuten Verkleinern kommen und darf nicht als eigenes Verschieben zählen."""
    server, _ = zigbee_e2e
    page, errors = _open(browser, server, "light", 390)
    try:
        page.get_by_test_id("zg-refresh").click()
        expect(page.get_by_test_id("zg-state")).to_have_text("Aktuell", timeout=20_000)
        expect(page.locator("[data-node]")).to_have_count(count)
        container = page.get_by_test_id("zg-scroll")
        expect(page.get_by_test_id("zg-scroll-hint")).to_have_text("Diagramm seitlich verschiebbar")
        page.wait_for_timeout(300)
        wanted = container.evaluate(_SCROLL_STATE)["scrollLeft"]
        assert wanted > 0

        page.set_viewport_size({"width": 1280, "height": 900})
        if fast:
            # Ein Bild abwarten, damit die Messung „passt“ überhaupt stattfindet, sonst nichts.
            page.evaluate("() => new Promise((r) => requestAnimationFrame(() => r(null)))")
        else:
            expect(page.get_by_test_id("zg-scroll-hint")).to_have_count(0)
            page.wait_for_timeout(300)
            assert container.evaluate(_SCROLL_STATE)["scrollLeft"] == 0

        page.set_viewport_size({"width": 390, "height": 844})
        expect(page.get_by_test_id("zg-scroll-hint")).to_have_text("Diagramm seitlich verschiebbar")
        page.wait_for_timeout(300)
        assert container.evaluate(_SCROLL_STATE)["scrollLeft"] == wanted
        assert _clipped(page, "[data-node][data-kind=coordinator]", with_text=False) == []
        assert _clipped(page, "[data-node][data-weak=true]") == []
        assert errors == []
    finally:
        page.context.close()


# Erzwingt die Reihenfolge, die Chromium bei schnellem 390 → breit → 390 liefern kann (Codex-
# Nachprüfung Runde 7): Im requestAnimationFrame von Bild N (nach dessen Scroll-Schritt) wird der
# Bereich so breit, dass alles passt; das erzwungene Layout setzt scrollLeft auf 0, das
# Scroll-Ereignis dazu kommt erst in Bild N+1. Die Seite misst in Bild N „passt“. Unser
# ResizeObserver entsteht nach dem der Seite und läuft nach ihr; per setTimeout, also zwischen den
# Bildern, wird der Bereich wieder schmal. In Bild N+1 kommt dann zuerst das Scroll-Ereignis (der
# Bereich ist schon wieder verschiebbar), danach die Messung.
_CLAMP_SCROLL_AFTER_THE_SHRINK = """async (el) => {
    const svg = el.querySelector('svg');
    const wide = parseFloat(getComputedStyle(svg).minWidth) + 80;
    let clamps = 0;
    el.addEventListener('scroll', () => { if (el.scrollLeft === 0) clamps += 1; });
    await new Promise((resolve) => {
        const ro = new ResizeObserver(() => {
            ro.disconnect();
            setTimeout(() => { el.style.width = ''; resolve(null); });
        });
        requestAnimationFrame(() => {
            el.style.width = `${wide}px`;
            void el.scrollLeft;  // Layout jetzt: Zurücksetzen auf 0, Ereignis erst im nächsten Bild
            ro.observe(el);
        });
    });
    for (let i = 0; i < 3; i += 1) await new Promise((r) => requestAnimationFrame(r));
    return { clamps, scrollLeft: el.scrollLeft };
}"""


@pytest.mark.parametrize("zigbee_e2e", ["many"], indirect=True)
def test_e2e_first_view_returns_when_the_reset_scroll_comes_after_the_shrink(
    browser: Browser, zigbee_e2e: tuple[LiveServer, FakeBroker]
) -> None:
    """Codex-Nachprüfung Runde 7: Kommt das Scroll-Ereignis des Zurücksetzens auf 0 erst, wenn
    der Bereich schon wieder verschiebbar ist, zählt es trotzdem nicht als eigenes Verschieben:
    Der erste Ausschnitt steht wieder da (Koordinatorsymbol und schwache Geräte ganz zu sehen)."""
    server, _ = zigbee_e2e
    page, errors = _open(browser, server, "light", 390)
    try:
        page.get_by_test_id("zg-refresh").click()
        expect(page.get_by_test_id("zg-state")).to_have_text("Aktuell", timeout=20_000)
        expect(page.locator("[data-node]")).to_have_count(30)
        container = page.get_by_test_id("zg-scroll")
        expect(page.get_by_test_id("zg-scroll-hint")).to_have_text("Diagramm seitlich verschiebbar")
        page.wait_for_timeout(300)
        wanted = container.evaluate(_SCROLL_STATE)["scrollLeft"]
        assert wanted > 0

        result = container.evaluate(_CLAMP_SCROLL_AFTER_THE_SHRINK)
        assert result["clamps"] >= 1, result  # das Zurücksetzen fand wirklich statt
        page.wait_for_timeout(300)
        assert container.evaluate(_SCROLL_STATE)["scrollLeft"] == wanted
        assert _clipped(page, "[data-node][data-kind=coordinator]", with_text=False) == []
        assert _clipped(page, "[data-node][data-weak=true]") == []
        assert errors == []
    finally:
        page.context.close()


@pytest.mark.parametrize("key", ["ArrowDown", "ArrowRight"])
@pytest.mark.parametrize("zigbee_e2e", ["many"], indirect=True)
def test_e2e_first_view_returns_when_the_area_is_resized_right_after_a_key(
    browser: Browser, zigbee_e2e: tuple[LiveServer, FakeBroker], key: str
) -> None:
    """Codex-Nachprüfung zu 69407f26: Eine Taste kurz vor einem schnellen Breit–Schmal-Wechsel
    macht das Zurücksetzen des Browsers nicht zu eigenem Verschieben. ArrowDown verschiebt
    seitlich gar nicht; ArrowRight verschiebt, doch eine Größenänderung ist nie Verschieben durch
    den Nutzer. Danach steht wieder der erste Ausschnitt da."""
    server, _ = zigbee_e2e
    page, errors = _open(browser, server, "light", 390)
    try:
        page.get_by_test_id("zg-refresh").click()
        expect(page.get_by_test_id("zg-state")).to_have_text("Aktuell", timeout=20_000)
        expect(page.locator("[data-node]")).to_have_count(30)
        container = page.get_by_test_id("zg-scroll")
        expect(page.get_by_test_id("zg-scroll-hint")).to_have_text("Diagramm seitlich verschiebbar")
        page.wait_for_timeout(300)
        wanted = container.evaluate(_SCROLL_STATE)["scrollLeft"]
        assert wanted > 0

        container.focus()
        page.keyboard.press(key)
        page.wait_for_timeout(300)  # noch innerhalb einer Sekunde nach der Taste
        moved = container.evaluate(_SCROLL_STATE)["scrollLeft"]
        assert (moved == wanted) == (key == "ArrowDown"), moved
        result = container.evaluate(_CLAMP_SCROLL_AFTER_THE_SHRINK)
        assert result["clamps"] >= 1, result  # das Zurücksetzen fand wirklich statt
        page.wait_for_timeout(300)
        assert container.evaluate(_SCROLL_STATE)["scrollLeft"] == wanted
        assert _clipped(page, "[data-node][data-kind=coordinator]", with_text=False) == []
        assert _clipped(page, "[data-node][data-weak=true]") == []
        assert errors == []
    finally:
        page.context.close()


_SCROLLABLE_REGIONS_WITHOUT_KEYBOARD = """() => {
    // Nachbau der axe-Regel „scrollable-region-focusable“: Jeder Bereich, der sich verschieben
    // lässt, ist selbst fokussierbar oder enthält etwas Fokussierbares.
    const focusable = 'a[href], button:not([disabled]), input, select, textarea, '
        + '[tabindex]:not([tabindex="-1"])';
    const found = [];
    for (const el of document.querySelectorAll('body *')) {
        const s = getComputedStyle(el);
        const x = ['auto', 'scroll'].includes(s.overflowX) && el.scrollWidth > el.clientWidth + 1;
        const y = ['auto', 'scroll'].includes(s.overflowY) && el.scrollHeight > el.clientHeight + 1;
        if (!x && !y) continue;
        if (el.matches(focusable) || el.querySelector(focusable)) continue;
        found.push(el.dataset.testid || el.className || el.tagName);
    }
    return found;
}"""

_FOCUS_RING = """(e) => {
    const s = getComputedStyle(e);
    const canvas = document.createElement('canvas');
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    const lum = (color) => {
        ctx.clearRect(0, 0, 1, 1);
        ctx.fillStyle = color;
        ctx.fillRect(0, 0, 1, 1);
        const [r, g, b] = [...ctx.getImageData(0, 0, 1, 1).data].slice(0, 3).map((v) => v / 255)
            .map((v) => (v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4));
        return .2126 * r + .7152 * g + .0722 * b;
    };
    const a = lum(s.outlineColor);
    const b = lum(getComputedStyle(document.body).backgroundColor);
    return {
        style: s.outlineStyle, width: parseFloat(s.outlineWidth),
        contrast: (Math.max(a, b) + .05) / (Math.min(a, b) + .05),
    };
}"""


@pytest.mark.parametrize(("scheme", "width"), MANY)
@pytest.mark.parametrize("zigbee_e2e", ["many"], indirect=True)
def test_e2e_diagram_region_is_reachable_and_scrollable_by_keyboard(
    browser: Browser, zigbee_e2e: tuple[LiveServer, FakeBroker], scheme: Scheme, width: int
) -> None:
    """Punkt 6 (WCAG 2.1.1): Der Diagrammbereich ist per Tab erreichbar, zeigt einen Fokusring
    und lässt sich mit den Pfeiltasten verschieben."""
    server, _ = zigbee_e2e
    page, errors = _open(browser, server, scheme, width)
    try:
        page.get_by_test_id("zg-refresh").click()
        expect(page.get_by_test_id("zg-state")).to_have_text("Aktuell", timeout=20_000)
        expect(page.locator("[data-node]")).to_have_count(30)
        assert page.evaluate(_SCROLLABLE_REGIONS_WITHOUT_KEYBOARD) == []
        container = page.get_by_test_id("zg-scroll")
        scrollable = container.evaluate("(e) => e.scrollWidth > e.clientWidth + 1")
        if not scrollable:
            # Abnahme Runde 6 (axe „landmark-unique“): Passt das Diagramm ganz hinein, ist der
            # Bereich kein eigener Abschnitt und kein Tab-Halt (es gibt nichts zu verschieben).
            assert width > 500, "bei 390 px muss das Diagramm verschiebbar sein"
            assert container.get_attribute("role") is None
            assert container.get_attribute("tabindex") is None
            assert container.get_attribute("aria-label") is None
            assert errors == []
            return
        expect(container).to_have_attribute("role", "region")
        expect(container).to_have_attribute("tabindex", "0")
        page.locator("body").focus()
        page.evaluate("window.scrollTo(0, 0); document.activeElement?.blur()")
        for _ in range(80):
            page.keyboard.press("Tab")
            if page.evaluate("document.activeElement?.dataset?.testid") == "zg-scroll":
                break
        else:
            pytest.fail("Diagrammbereich per Tab nicht erreichbar")
        ring = container.evaluate(_FOCUS_RING)
        assert ring["style"] != "none" and ring["width"] >= 2, ring
        assert ring["contrast"] >= 3, ring
        expect(container).to_have_attribute(
            "aria-label", "Netzdiagramm, mit Pfeiltasten verschieben"
        )
        before = container.evaluate("(e) => e.scrollLeft")
        for _ in range(3):
            page.keyboard.press("ArrowRight")
        page.wait_for_function(
            "([e, x]) => e.scrollLeft > x", arg=[container.element_handle(), before]
        )
        _shot(
            page,
            scheme,
            width,
            "tastatur",
            "Der Diagrammbereich ist per Tab fokussiert und trägt einen sichtbaren Fokusring; "
            "nach dreimal Pfeil rechts ist der Ausschnitt nach rechts verschoben, der "
            "Koordinator steht deshalb links der Mitte.",
            # Rahmen um den Abschnitt, nicht um den Bereich: dessen Fokusring soll zu sehen sein.
            page.locator("section[aria-labelledby=zg-diagram-title]"),
        )
        assert errors == []
    finally:
        page.context.close()


@pytest.mark.parametrize("zigbee_e2e", ["many"], indirect=True)
def test_e2e_focus_stays_on_the_diagram_when_the_window_grows_until_it_fits(
    browser: Browser, zigbee_e2e: tuple[LiveServer, FakeBroker]
) -> None:
    """Kreuzreview Runde 6, Befund 2: Der Diagrammbereich ist nur verschiebbar ein Tab-Halt. Hat
    er den Fokus und wird das Fenster so breit, dass alles passt, darf der Fokus nicht auf `body`
    fallen (Chromium nimmt ihn einem Element, dessen `tabindex` verschwindet). Er bleibt auf dem
    Bereich; Tab führt von dort zum nächsten Bedienelement, danach ist der Bereich kein Tab-Halt
    und kein eigener Abschnitt mehr."""
    server, _ = zigbee_e2e
    page, errors = _open(browser, server, "light", 390)
    try:
        page.get_by_test_id("zg-refresh").click()
        expect(page.get_by_test_id("zg-state")).to_have_text("Aktuell", timeout=20_000)
        expect(page.locator("[data-node]")).to_have_count(30)
        container = page.get_by_test_id("zg-scroll")
        expect(container).to_have_attribute("tabindex", "0")
        container.focus()
        assert page.evaluate("document.activeElement?.dataset?.testid") == "zg-scroll"

        page.set_viewport_size({"width": 1280, "height": 900})
        expect(page.get_by_test_id("zg-scroll-hint")).to_have_count(0)
        page.wait_for_timeout(300)
        state = container.evaluate(_SCROLL_STATE)
        assert state["scrollWidth"] <= state["clientWidth"] + 1, state
        focused = page.evaluate(
            "document.activeElement === document.body ? 'body'"
            " : document.activeElement?.dataset?.testid ?? document.activeElement?.tagName"
        )
        assert focused == "zg-scroll", f"Fokus nach dem Vergrößern auf {focused!r}"

        page.keyboard.press("Tab")
        after = page.evaluate(
            """(area) => {
                const e = document.activeElement;
                return {
                    body: e === document.body || e === null,
                    following: !!(area.compareDocumentPosition(e)
                        & Node.DOCUMENT_POSITION_FOLLOWING),
                    text: (e?.textContent || '').trim().slice(0, 40),
                };
            }""",
            container.element_handle(),
        )
        assert not after["body"] and after["following"], after
        # Ohne Fokus und ohne etwas zu verschieben: kein Tab-Halt, kein eigener Abschnitt.
        assert container.get_attribute("tabindex") is None
        assert container.get_attribute("role") is None
        assert container.get_attribute("aria-label") is None
        assert errors == []
    finally:
        page.context.close()


_LANDMARKS = """() => {
    // Nachbau der axe-Regel „landmark-unique“: Rolle und zugänglicher Name jeder sichtbaren
    // Landmarke (auch `section` mit Namen = region) sind zusammen eindeutig.
    const implicit = { MAIN: 'main', NAV: 'navigation', ASIDE: 'complementary', HEADER: 'banner',
        FOOTER: 'contentinfo', SECTION: 'region', FORM: 'form', SEARCH: 'search' };
    const landmarks = ['banner', 'complementary', 'contentinfo', 'form', 'main', 'navigation',
        'region', 'search'];
    const name = (e) => {
        const ids = e.getAttribute('aria-labelledby');
        if (ids) {
            return ids.split(/\\s+/)
                .map((i) => document.getElementById(i)?.textContent.trim() ?? '').join(' ').trim();
        }
        return (e.getAttribute('aria-label') || e.getAttribute('title') || '').trim();
    };
    const found = [];
    for (const e of document.querySelectorAll('body *')) {
        if (!e.getClientRects().length || getComputedStyle(e).visibility === 'hidden') continue;
        if (e.closest('[aria-hidden=true], [hidden], [inert]')) continue;
        const explicit = e.getAttribute('role');
        const role = explicit || implicit[e.tagName];
        if (!landmarks.includes(role)) continue;
        const n = name(e);
        if ((role === 'region' || role === 'form') && !n) continue;
        if (!explicit && ['HEADER', 'FOOTER'].includes(e.tagName)
            && e.parentElement.closest('main, article, aside, nav, section')) continue;
        found.push(`${role}: ${n}`);
    }
    return found;
}"""


@pytest.mark.parametrize("width", [390, 1280])
@pytest.mark.parametrize("zigbee_e2e", ["many"], indirect=True)
def test_e2e_landmarks_have_unique_names(
    browser: Browser, zigbee_e2e: tuple[LiveServer, FakeBroker], width: int
) -> None:
    """Abnahme Runde 6 (axe „landmark-unique“): Bei 1280 px hießen Abschnitt und Diagrammbereich
    beide „Netzdiagramm“. Jede Landmarke der Seite ist nach Rolle und Name eindeutig."""
    server, _ = zigbee_e2e
    page, errors = _open(browser, server, "light", width)
    try:
        page.get_by_test_id("zg-refresh").click()
        expect(page.get_by_test_id("zg-state")).to_have_text("Aktuell", timeout=20_000)
        expect(page.locator("[data-node]")).to_have_count(30)
        found = page.evaluate(_LANDMARKS)
        assert "region: Netzdiagramm" in found, found  # der Abschnitt selbst
        duplicates = sorted({f for f in found if found.count(f) > 1})
        assert duplicates == [], found
        assert errors == []
    finally:
        page.context.close()


# -- Ende zu Ende mit externer Zigbee2MQTT-Quelle (ohne primären Broker) --------------------------

EXTERNAL_BASE = "z2m-extern-e2e"


@pytest.fixture
def zigbee_e2e_external() -> Iterator[tuple[LiveServer, FakeBroker]]:
    """Zigbee2MQTT liegt auf einem eigenen Broker; der primäre MQTT-Zugang ist aus."""
    load = lambda name: json.loads((NETWORKMAP / name).read_text("utf-8"))  # noqa: E731
    broker = FakeBroker(EXTERNAL_BASE, load("schwach_und_verwaist.json"), load("fehler.json"))
    generator = _live_server(
        "",
        extra_env={
            "THERMOCTL_Z2M_EXTERNAL_HOST": "127.0.0.1",
            "THERMOCTL_Z2M_EXTERNAL_PORT": str(broker.port),
            "THERMOCTL_Z2M_EXTERNAL_CLIENT_ID": f"thermoctl-ext-e2e-{broker.port}",
            "THERMOCTL_Z2M_EXTERNAL_BASE_TOPIC": EXTERNAL_BASE,
            "THERMOCTL_Z2M_EXTERNAL_DEVICES": '["Keller Heizung","Küche Heizung"]',
        },
    )
    try:
        server = next(generator)
        prefix = Settings.model_construct(
            z2m_external_host="127.0.0.1",
            z2m_external_port=broker.port,
            z2m_external_base_topic=EXTERNAL_BASE,
        ).external_zigbee_device_prefix()
        with server.session() as session:
            for room, node in (("Keller", "Keller Heizung"), ("Küche", "Küche Heizung")):
                zone = create_schedule_zone(session, room)
                device = create_device(session, node)
                device.external_id = namespaced_device_id(prefix, node)
                device.is_external_zigbee = True
                session.add(
                    ZoneDevice(
                        zone_id=zone.id,
                        device_id=device.id,
                        device_role_id=role(session, "actuator").id,
                    )
                )
            session.commit()
        assert broker.wait_for(lambda: broker.response_topic in broker.subscriptions), (
            f"externer Client hat {broker.response_topic} nicht abonniert: {broker.subscriptions}"
        )
        yield server, broker
    finally:
        next(generator, None)
        broker.close()


@pytest.mark.parametrize(("scheme", "width"), SCHEMES)
def test_e2e_external_source_request_goes_to_the_external_broker_and_shows_the_map(
    browser: Browser, zigbee_e2e_external: tuple[LiveServer, FakeBroker], scheme: Scheme, width: int
) -> None:
    server, broker = zigbee_e2e_external
    assert broker.client_ids == [f"thermoctl-ext-e2e-{broker.port}"]
    page, errors = _open(browser, server, scheme, width)
    try:
        refresh = page.get_by_test_id("zg-refresh")
        expect(refresh).to_be_enabled()
        refresh.click()
        expect(page.get_by_test_id("zg-state")).to_have_text("Aktuell", timeout=20_000)
        assert page.locator("[data-node]").count() == 5
        keller = page.locator("[data-row]").filter(has_text="Keller Heizung")
        _assert_cell_text(keller.get_by_role("cell").nth(2), "Raum: Keller")
        _no_horizontal_scroll(page)
        ours = [t for t in broker.published_topics() if t.startswith(f"{EXTERNAL_BASE}/")]
        assert ours == [broker.request_topic]
        # Punkt C: Der Kopf sagt, woher die Karte kommt.
        source = page.get_by_test_id("zg-source")
        expect(source).to_have_text("Quelle: externes Zigbee2MQTT (127.0.0.1)")
        expect(source).to_be_visible()
        page.evaluate("window.scrollTo(0, 0)")
        _shot(
            page,
            scheme,
            width,
            "externe-quelle",
            "Im Kopf steht „Quelle: externes Zigbee2MQTT (127.0.0.1)“: Die Karte stammt "
            "vom externen Broker.",
            source,
        )
        assert errors == []
    finally:
        page.context.close()


def test_e2e_external_gateway_writes_anonymous_snapshot(tmp_path: Path) -> None:
    snapshot = Path(os.environ.get("THERMOCTL_FLEET_E2E_SNAPSHOT", tmp_path / "zigbee.json"))
    assert not snapshot.exists(), "Das E2E-Ziel muss eine neue Datei sein."
    broker = FakeBroker(
        EXTERNAL_BASE,
        json.loads((NETWORKMAP / "schwach_und_verwaist.json").read_text()),
        json.loads((NETWORKMAP / "fehler.json").read_text()),
    )
    generator = _live_server(
        "",
        extra_env={
            "THERMOCTL_Z2M_EXTERNAL_HOST": "127.0.0.1",
            "THERMOCTL_Z2M_EXTERNAL_PORT": str(broker.port),
            "THERMOCTL_Z2M_EXTERNAL_BASE_TOPIC": EXTERNAL_BASE,
            "THERMOCTL_FLEET_ZIGBEE_SNAPSHOT": str(snapshot),
        },
    )
    try:
        next(generator)
        assert broker.wait_for(snapshot.is_file, timeout=30)
        report = json.loads(snapshot.read_text())
        assert set(report) == {"taken_at", "nodes", "links"}
        assert datetime.fromisoformat(report["taken_at"]).tzinfo is UTC
        assert all(set(node) == {"role", "depth", "lqi"} for node in report["nodes"])
        assert min(node["lqi"] for node in report["nodes"] if node["lqi"] is not None) == 40
        assert broker.requests() == [b'{"type":"raw","routes":false}']
    finally:
        next(generator, None)
        broker.close()
