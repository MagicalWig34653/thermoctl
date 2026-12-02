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

Screenshots entstehen nur, wenn `THERMOCTL_SHOT_DIR` gesetzt ist (für `docs/bilder`); sie stammen
aus der Ende-zu-Ende-Kette.

Aufruf: `pytest -c browser_tests/pytest.ini browser_tests/test_zigbee_map.py`.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import pytest
from playwright.sync_api import Browser, Page, Route, expect

from browser_tests.fake_mqtt import FakeBroker
from browser_tests.live_server import REPO_ROOT, LiveServer, _live_server
from browser_tests.seed import create_login_user, create_schedule_zone
from tests.helpers import create_device, role
from thermoctl.config import Settings
from thermoctl.db.models.device import ZoneDevice
from thermoctl.integrations.mqtt.zigbee2mqtt import namespaced_device_id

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


def _shot(page: Page, scheme: Scheme, width: int) -> None:
    if not SHOT_DIR:
        return
    out = Path(SHOT_DIR)
    out.mkdir(parents=True, exist_ok=True)
    theme = "hell" if scheme == "light" else "dunkel"
    name = f"zigbee-netz-{theme}-{'desktop' if width > 500 else 'mobil'}.png"
    # Hohes Fenster statt `full_page`: Sonst legt sich die feste Seitenleiste mitten ins Bild.
    height = int(page.evaluate("document.documentElement.scrollHeight"))
    page.set_viewport_size({"width": width, "height": height})
    page.wait_for_function("h => window.innerHeight === h", arg=height)
    page.screenshot(path=str(out / name))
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
        expect(page.get_by_test_id("zg-notices")).to_contain_text(
            "Zigbee2MQTT meldet einen Fehler: Network map request failed"
        )
        expect(page.get_by_test_id("zg-state")).to_have_text("Fehler")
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
        expect(page.get_by_test_id("zg-state")).to_have_text("Veraltet – Abruf ohne Antwort")
        expect(page.get_by_test_id("zg-notices")).to_contain_text(
            "z2m hat auf den Abruf nicht geantwortet (Stand der Karte: vor 15 Minuten)"
        )
        expect(page.get_by_test_id("zg-refresh")).to_be_enabled()
        expect(page.locator("[data-node]")).to_have_count(12)
        gets = backend.gets
        page.wait_for_timeout(6500)  # länger als das Nachladeintervall: es wird nicht nachgeladen
        assert backend.gets == gets
        assert errors == []
    finally:
        page.context.close()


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


@pytest.fixture
def zigbee_e2e() -> Iterator[tuple[LiveServer, FakeBroker]]:
    """Frischer Server samt Broker je Test: Die Drosselung (300 s) lebt im Serverprozess."""
    load = lambda name: json.loads((NETWORKMAP / name).read_text("utf-8"))  # noqa: E731
    broker = FakeBroker(
        BASE_TOPIC, load("schwach_und_verwaist.json"), load("fehler.json")
    )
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
                        zone_id=zone.id, device_id=device.id,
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
        if width > 500:
            expect(page.get_by_role("link", name="Zigbee-Netz")).to_be_visible()
        # (a) leer -> Abruf -> läuft -> Karte
        expect(page.get_by_test_id("zg-state")).to_have_text("Keine Karte")
        expect(page.get_by_test_id("zg-stand")).to_have_text("Stand: noch keine Karte")
        refresh = page.get_by_test_id("zg-refresh")
        expect(refresh).to_be_enabled()
        refresh.click()
        expect(page.get_by_test_id("zg-state")).to_have_text("Wird abgerufen")
        expect(refresh).to_be_disabled()
        assert broker.wait_for(lambda: len(broker.requests()) == 1)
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
        # „Keller“, der Knoten „Keller Heizung“ -- die Spalte „Räume“ trägt nur den Raum.
        expect(keller.get_by_role("cell").nth(2)).to_have_text(re.compile(r"(Räume: )?Keller$"))
        expect(keller).to_contain_text("Repeater nötig?")
        rooms = lambda name: (  # noqa: E731
            page.locator("[data-row]").filter(has_text=name).get_by_role("cell").nth(2)
        )
        expect(rooms("Küche Heizung")).to_have_text(re.compile(r"(Räume: )?Küche$"))
        expect(rooms("Verwaist")).to_have_text(re.compile(r"—$"))
        # (b) gedrosselt: Knopf gesperrt mit Restzeit; ein erzwungener zweiter Abruf wird abgewiesen
        expect(refresh).to_be_disabled()
        expect(page.get_by_test_id("zg-wait")).to_contain_text(
            re.compile(r"Nächster Abruf in [45]:")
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
        _shot(page, scheme, width)
        assert errors == []
    finally:
        page.context.close()


def test_e2e_error_answer_from_z2m_is_shown_and_nothing_breaks(
    browser: Browser, zigbee_e2e: tuple[LiveServer, FakeBroker]
) -> None:
    server, broker = zigbee_e2e
    broker.mode = "error"
    page, errors = _open(browser, server, "dark", 390)
    try:
        page.get_by_test_id("zg-refresh").click()
        expect(page.get_by_test_id("zg-state")).to_have_text("Fehler", timeout=20_000)
        expect(page.get_by_test_id("zg-notices")).to_contain_text(
            "Zigbee2MQTT meldet einen Fehler: Failed to execute networkmap: Coordinator busy"
        )
        expect(page.locator("[data-node]")).to_have_count(0)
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


def test_server_without_mqtt_says_so_and_offers_no_request(
    browser: Browser, live_server: LiveServer
) -> None:
    page, errors = _open(browser, live_server, "light", 390)  # `live_server`: MQTT aus
    try:
        expect(page.get_by_test_id("zg-notices")).to_contain_text(
            "MQTT ist nicht eingerichtet oder nicht verbunden"
        )
        expect(page.get_by_test_id("zg-refresh")).to_be_disabled()
        assert errors == []
    finally:
        page.context.close()


# -- Ende zu Ende mit externer Zigbee2MQTT-Quelle (ohne primären Broker) --------------------------

EXTERNAL_BASE = "z2m-extern-e2e"


@pytest.fixture
def zigbee_e2e_external() -> Iterator[tuple[LiveServer, FakeBroker]]:
    """Zigbee2MQTT liegt auf einem eigenen Broker; der primäre MQTT-Zugang ist aus."""
    load = lambda name: json.loads((NETWORKMAP / name).read_text("utf-8"))  # noqa: E731
    broker = FakeBroker(
        EXTERNAL_BASE, load("schwach_und_verwaist.json"), load("fehler.json")
    )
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
                        zone_id=zone.id, device_id=device.id,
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


def test_e2e_external_source_request_goes_to_the_external_broker_and_shows_the_map(
    browser: Browser, zigbee_e2e_external: tuple[LiveServer, FakeBroker]
) -> None:
    server, broker = zigbee_e2e_external
    assert broker.client_ids == [f"thermoctl-ext-e2e-{broker.port}"]
    page, errors = _open(browser, server, "dark", 390)
    try:
        refresh = page.get_by_test_id("zg-refresh")
        expect(refresh).to_be_enabled()
        refresh.click()
        expect(page.get_by_test_id("zg-state")).to_have_text("Aktuell", timeout=20_000)
        assert page.locator("[data-node]").count() == 5
        keller = page.locator("[data-row]").filter(has_text="Keller Heizung")
        expect(keller.get_by_role("cell").nth(2)).to_have_text(re.compile(r"(Räume: )?Keller$"))
        _no_horizontal_scroll(page)
        ours = [t for t in broker.published_topics() if t.startswith(f"{EXTERNAL_BASE}/")]
        assert ours == [broker.request_topic]
        assert errors == []
    finally:
        page.context.close()
