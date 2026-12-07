"""Matter auf „Verbindungen“ im echten Browser (Karte 9B82F340): QR und Code, Kopplungsfenster mit
Countdown, Entfernen nur nach Bestätigung -- hell, dunkel und auf 390 px.

Statt der echten Node-Bridge antwortet eine nachgebildete auf `control.sock` im Speicherverzeichnis,
nach dem Protokoll des Vertrags: eine Zeile Anfrage, eine JSON-Zeile Antwort, dann zu. Der Server
wird über `THERMOCTL_MATTER_BRIDGE=on` und `THERMOCTL_MATTER_BRIDGE_STORAGE_DIR` auf sie
ausgerichtet. Die Zustände ungekoppelt → gekoppelt (Apple) → Fenster offen stellt der Test an der
Nachbildung ein, so wie sie die echte Bridge durch das Koppeln in der Home-App erreicht.

Aufruf: `pytest -c browser_tests/pytest.ini browser_tests/test_matter_connections.py`.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import tempfile
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import pytest
from playwright.sync_api import Browser, Page, expect
from sqlalchemy import delete, select

from browser_tests.live_server import LiveServer, _live_server
from browser_tests.seed import create_schedule_zone
from tests.helpers import create_device, zone_mit_fuehler
from thermoctl.db.models.integration_function import IntegrationFunction, IntegrationFunctionZone
from thermoctl.db.models.zone import Zone

pytestmark = pytest.mark.browser
Scheme = Literal["light", "dark"]

SHOTS = Path(
    os.environ.get(
        "THERMOCTL_SHOT_DIR",
        "/private/tmp/claude-501/-Users-linolaske-Development-PycharmProjects-thermoctl/"
        "3cb3b450-7ecd-4a22-9dad-b1b248764197/scratchpad/shots",
    )
)
# Erstkopplung: Beispielwerte aus der Matter-Spezifikation (Testgerät), keine echten Kopplungsdaten.
INITIAL_QR = "MT:Y.K9042C00KA0648G00"
INITIAL_CODE = "34970112332"
# Zusätzliches Fenster: PLATZHALTER. Der QR-Inhalt ist keine gültige Matter-Kodierung, nur ein
# anderer Text als oben (die Seite rendert ihn bloß). Der Zahlencode trägt eine gültige
# Verhoeff-Prüfziffer, damit er wie ein echter aussieht
# (`test_fake_codes_carry_a_valid_check_digit`).
WINDOW_QR = "MT:-24J0AFN00KA0648G00"
WINDOW_CODE = "07494112333"

_VERHOEFF_D = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
    [1, 2, 3, 4, 0, 6, 7, 8, 9, 5],
    [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
    [3, 4, 0, 1, 2, 8, 9, 5, 6, 7],
    [4, 0, 1, 2, 3, 9, 5, 6, 7, 8],
    [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2],
    [7, 6, 5, 9, 8, 2, 1, 0, 4, 3],
    [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
    [9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]
_VERHOEFF_P = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
    [1, 5, 7, 6, 2, 8, 3, 0, 9, 4],
    [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
    [8, 9, 1, 6, 0, 4, 3, 5, 2, 7],
    [9, 4, 5, 3, 1, 2, 6, 8, 7, 0],
    [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5],
    [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
]


def _verhoeff_valid(number: str) -> bool:
    check = 0
    for position, digit in enumerate(reversed(number)):
        check = _VERHOEFF_D[check][_VERHOEFF_P[position % 8][int(digit)]]
    return check == 0


def test_fake_codes_carry_a_valid_check_digit() -> None:
    assert _verhoeff_valid(INITIAL_CODE)
    assert _verhoeff_valid(WINDOW_CODE)
    assert not _verhoeff_valid("07494112336")


def _in(seconds: float) -> str:
    moment = datetime.now(UTC) + timedelta(seconds=seconds)
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


class FakeBridge:
    """Nachbildung von `control.sock`: genau eine Zeile lesen, genau eine JSON-Zeile schreiben."""

    def __init__(self, socket_path: Path) -> None:
        self.socket_path = socket_path
        self.lock = threading.Lock()
        self.zones: list[dict[str, Any]] = []
        # None wie eine ältere Bridge ohne `entities` im Status.
        self.entities: list[dict[str, Any]] | None = None
        self.fabrics: list[dict[str, Any]] = []
        self.window: dict[str, Any] = {"open": True, "kind": "initial", "expiresAt": None}
        # Ein von Apple Home geöffnetes Fenster: offen, aber den Code kennt nur Apple.
        self.foreign = False
        self.window_seconds = 900
        self.commands: list[str] = []
        self._server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._server.bind(str(socket_path))
        self._server.listen(8)
        self._stopped = False
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    # -- Zustände, wie sie die echte Bridge durch Koppeln erreicht -----------------------------

    def set_uncommissioned(self) -> None:
        with self.lock:
            self.fabrics = []
            self.window = {"open": True, "kind": "initial", "expiresAt": None}
            self.foreign = False
            self.window_seconds = 900

    def set_commissioned_with_apple(self) -> None:
        with self.lock:
            self.fabrics = [{"index": 1, "label": "", "vendorId": 4937, "vendorName": "Apple"}]
            self.window = {"open": False, "kind": None, "expiresAt": None}
            self.foreign = False
            self.window_seconds = 900

    def set_window_opened_by_apple(self) -> None:
        self.set_commissioned_with_apple()
        with self.lock:
            self.window = {"open": True, "kind": "additional", "expiresAt": _in(600)}
            self.foreign = True

    # -- Protokoll ------------------------------------------------------------------------------

    def _status(self) -> dict[str, Any]:
        expires = self.window["expiresAt"]
        if expires is not None and datetime.fromisoformat(expires) <= datetime.now(UTC):
            # Wie die echte Bridge: ein abgelaufenes Fenster ist zu.
            self.window = {"open": False, "kind": None, "expiresAt": None}
            self.foreign = False
        pairing = None
        if self.window["open"] and not self.foreign:
            initial = self.window["kind"] == "initial"
            pairing = {
                "qrPairingCode": INITIAL_QR if initial else WINDOW_QR,
                "manualPairingCode": INITIAL_CODE if initial else WINDOW_CODE,
            }
        entities = {} if self.entities is None else {"entities": list(self.entities)}
        return {
            **entities,
            "ok": True,
            "version": 1,
            "online": True,
            "mqttConnected": True,
            "port": 5540,
            "zones": list(self.zones),
            "commissioned": bool(self.fabrics),
            "fabrics": list(self.fabrics),
            "window": dict(self.window),
            "pairing": pairing,
        }

    def _answer(self, line: str) -> dict[str, Any]:
        with self.lock:
            self.commands.append(line)
            parts = line.split(" ")
            if line == "status":
                return self._status()
            if line == "open-window" and self.fabrics:
                self.window = {
                    "open": True,
                    "kind": "additional",
                    "expiresAt": _in(self.window_seconds),
                }
                return self._status()
            if line == "open-window":
                return self._status()
            if line == "close-window":
                if self.window["kind"] == "additional":
                    self.window = {"open": False, "kind": None, "expiresAt": None}
                    self.foreign = False
                return self._status()
            if len(parts) == 2 and parts[0] == "remove-fabric" and parts[1].isdigit():
                index = int(parts[1])
                if not any(f["index"] == index for f in self.fabrics):
                    return {"ok": False, "error": "unknown_fabric"}
                self.fabrics = [f for f in self.fabrics if f["index"] != index]
                if not self.fabrics:
                    self.window = {"open": True, "kind": "initial", "expiresAt": None}
                return self._status()
            if line == "reset-pairing":
                self.fabrics = []
                self.window = {"open": True, "kind": "initial", "expiresAt": None}
                return self._status()
            return {"ok": False, "error": "unknown_command"}

    def _serve(self) -> None:
        while not self._stopped:
            try:
                conn, _ = self._server.accept()
            except OSError:
                return
            with conn:
                conn.settimeout(2)
                data = b""
                try:
                    while b"\n" not in data and len(data) <= 64:
                        chunk = conn.recv(64)
                        if not chunk:
                            break
                        data += chunk
                except TimeoutError:
                    continue
                line = data.split(b"\n", 1)[0].decode("utf-8", "replace").strip()
                too_long = len(data) > 64 and b"\n" not in data
                unknown = {"ok": False, "error": "unknown_command"}
                answer = unknown if too_long else self._answer(line)
                try:
                    conn.sendall(json.dumps(answer).encode() + b"\n")
                except OSError:
                    pass

    def close(self) -> None:
        self._stopped = True
        self._server.close()


@pytest.fixture(scope="module")
def storage_dir() -> Iterator[Path]:
    # Kurzer Pfad: ein Unix-Socket-Pfad darf höchstens rund 100 Bytes lang sein.
    path = Path(tempfile.mkdtemp(prefix="tcm-", dir="/tmp"))  # noqa: S108 -- Wegwerfverzeichnis
    yield path
    shutil.rmtree(path, ignore_errors=True)


@pytest.fixture(scope="module")
def bridge(storage_dir: Path) -> Iterator[FakeBridge]:
    fake = FakeBridge(storage_dir / "control.sock")
    yield fake
    fake.close()


@pytest.fixture(scope="module")
def matter_server(storage_dir: Path, bridge: FakeBridge) -> Iterator[LiveServer]:
    generator = _live_server(
        "",
        extra_env={
            "THERMOCTL_MATTER_BRIDGE": "on",
            "THERMOCTL_MATTER_BRIDGE_STORAGE_DIR": str(storage_dir),
        },
    )
    server = next(generator)
    with server.session() as session:
        zones = [create_schedule_zone(session, name) for name in ("Bad", "Wohnzimmer")]
        zone_mit_fuehler(session, zones[0], create_device(session, "bad-fuehler"))
        session.commit()
        bridge.zones = [{"id": zone.id, "name": zone.display_name} for zone in zones]
    try:
        yield server
    finally:
        next(generator, None)


def _open(
    browser: Browser, server: LiveServer, scheme: Scheme, width: int
) -> tuple[Page, list[str]]:
    context = browser.new_context(
        base_url=server.base_url, color_scheme=scheme, viewport={"width": width, "height": 900}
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
    # Nicht `conftest.sign_in`: das wartet auf „Abmelden“, das auf 390 px in der Schublade steckt.
    page.goto("/login")
    page.get_by_label("Benutzername").fill(server.admin_username)
    page.get_by_label("Passwort").fill(server.admin_password)
    page.get_by_role("button", name="Anmelden", exact=True).click()
    page.wait_for_url(lambda url: "/login" not in url)
    page.goto("/app/system/verbindungen")
    return page, errors


def _shot(page: Page, name: str) -> None:
    SHOTS.mkdir(parents=True, exist_ok=True)
    # Ganze Seite statt nur des Abschnitts: der feste Seitenkopf läge sonst über dem Ausschnitt.
    page.get_by_test_id("matter").scroll_into_view_if_needed()
    page.screenshot(path=str(SHOTS / f"matter-{name}.png"), full_page=True)


def _no_horizontal_scroll(page: Page) -> None:
    overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    assert overflow <= 0, f"Seite scrollt waagerecht um {overflow} px"


@pytest.mark.parametrize(
    ("scheme", "width"), [("light", 1100), ("dark", 1100), ("light", 390), ("dark", 390)]
)
def test_pair_open_window_and_remove_need_the_right_steps(
    browser: Browser, matter_server: LiveServer, bridge: FakeBridge, scheme: Scheme, width: int
) -> None:
    tag = f"{scheme}-{width}"
    bridge.set_uncommissioned()
    page, errors = _open(browser, matter_server, scheme, width)
    try:
        section = page.get_by_test_id("matter")
        expect(section).to_be_visible()
        expect(section.get_by_test_id("matter-state")).to_have_text("Läuft")

        # Ungekoppelt: QR (als SVG, schwarz auf weiß) und Code sofort sichtbar.
        qr = section.get_by_test_id("matter-qr")
        expect(qr).to_be_visible()
        assert qr.evaluate("e => e.tagName.toLowerCase()") == "svg"
        assert qr.locator("rect").get_attribute("fill") == "#ffffff"
        expect(section.get_by_test_id("matter-code")).to_have_text("3497-011-2332")
        expect(section.get_by_test_id("matter-guide")).to_contain_text("Trotzdem hinzufügen")
        expect(section.get_by_test_id("matter-entities")).to_contain_text("Wohnzimmer")
        expect(section.get_by_test_id("matter-entities")).to_contain_text("Thermostat (Aus/Heizen)")
        expect(section.get_by_test_id("matter-open-window")).to_have_count(0)
        _no_horizontal_scroll(page)
        _shot(page, f"{tag}-1-ungekoppelt")

        # Gekoppelt mit Apple: Liste, kein QR mehr, „Weiteres System koppeln“.
        bridge.set_commissioned_with_apple()
        page.reload()
        fabric = section.get_by_test_id("matter-fabric-1")
        expect(fabric).to_contain_text("Apple")
        expect(section.get_by_test_id("matter-qr")).to_have_count(0)
        expect(section.get_by_test_id("matter-reset")).to_be_visible()
        _shot(page, f"{tag}-2-gekoppelt")

        # Fenster öffnen: neuer Code, sichtbarer Countdown, „Fenster schließen“.
        section.get_by_test_id("matter-open-window").click()
        expect(section.get_by_test_id("matter-countdown")).to_contain_text(
            re.compile(r"noch 1[45]:\d\d min")
        )
        expect(section.get_by_test_id("matter-qr")).to_be_visible()
        expect(section.get_by_test_id("matter-code")).to_have_text("0749-411-2333")
        # Der Fokus springt in den Fensterbereich, nicht zurück an den Seitenanfang.
        expect(section.get_by_test_id("matter-window-title")).to_be_focused()
        expect(section.get_by_test_id("matter-close-window")).to_be_visible()
        _no_horizontal_scroll(page)
        _shot(page, f"{tag}-3-fenster-offen")
        section.get_by_test_id("matter-close-window").click()
        expect(section.get_by_test_id("matter-countdown")).to_have_count(0)
        expect(section.get_by_test_id("matter-open-window")).to_be_visible()

        # Entfernen fragt nach; Abbrechen lässt die Kopplung stehen.
        before = len(bridge.commands)
        fabric.get_by_role("button", name="Entfernen").click()
        dialog = page.get_by_role("dialog")
        expect(dialog).to_contain_text("„Apple“ entfernen?")
        page.screenshot(path=str(SHOTS / f"matter-{tag}-4-entfernen-bestaetigen.png"))
        dialog.get_by_role("button", name="Abbrechen").click()
        expect(dialog).to_have_count(0)
        expect(fabric).to_be_visible()
        assert not any(c.startswith("remove-fabric") for c in bridge.commands[before:])

        # Bestätigt: genau ein Aufruf, danach wieder ungekoppelt mit QR.
        fabric.get_by_role("button", name="Entfernen").click()
        page.get_by_role("dialog").get_by_role("button", name="Entfernen").click()
        expect(section.get_by_test_id("matter-fabric-1")).to_have_count(0)
        expect(section.get_by_test_id("matter-qr")).to_be_visible()
        removals = [c for c in bridge.commands[before:] if c.startswith("remove-fabric")]
        assert removals == ["remove-fabric 1"]
    finally:
        page.context.close()
    assert not errors, errors


@pytest.mark.parametrize(
    ("scheme", "width"), [("light", 1100), ("dark", 1100), ("light", 390), ("dark", 390)]
)
def test_functions_per_house_and_room_with_unavailable_ones_greyed_out(
    browser: Browser, matter_server: LiveServer, bridge: FakeBridge, scheme: Scheme, width: int
) -> None:
    tag = f"{scheme}-{width}"
    bridge.set_commissioned_with_apple()
    with matter_server.session() as session:
        session.execute(delete(IntegrationFunction))
        session.execute(delete(IntegrationFunctionZone))
        zones = {zone.display_name: zone for zone in session.scalars(select(Zone))}
        zones["Bad"].window_temp_drop_detection_enabled = True
        zones["Wohnzimmer"].window_temp_drop_detection_enabled = True
        session.commit()
        bad, living = zones["Bad"].id, zones["Wohnzimmer"].id
    bridge.entities = [
        {"function": "outdoor_temperature", "zoneId": None, "name": "Außentemperatur"},
        {"function": "thermostat", "zoneId": bad, "name": "Bad"},
        {"function": "window_contact", "zoneId": bad, "name": "Bad Fenster"},
        {"function": "thermostat", "zoneId": living, "name": "Wohnzimmer"},
    ]

    def stored() -> list[tuple[str, int | None, bool]]:
        with matter_server.session() as session:
            plant = session.scalars(select(IntegrationFunction))
            rows = [(r.function, None, r.enabled) for r in plant]
            return rows + [
                (r.function, r.zone_id, r.enabled)
                for r in session.scalars(select(IntegrationFunctionZone))
            ]

    page, errors = _open(browser, matter_server, scheme, width)
    try:
        section = page.get_by_test_id("matter")
        entities = section.get_by_test_id("matter-entities")
        expect(entities.get_by_test_id(f"matter-entity-group-zone-{bad}")).to_contain_text(
            "Fensterkontakt"
        )
        expect(entities.get_by_test_id("matter-entity-group-plant")).to_contain_text(
            "Außentemperatur"
        )
        functions = section.get_by_test_id("matter-functions")
        expect(functions).to_contain_text("ohne neues Koppeln")
        expect(functions).to_contain_text("verschwinden aus Apple Home")

        # Für alle Räume einschalten; der Wert übersteht das Neuladen.
        boost = functions.get_by_test_id("matter-switch-boost")
        expect(boost).to_have_attribute("aria-checked", "false")
        boost.click()
        expect(boost).to_have_attribute("aria-checked", "true")
        assert stored() == [("boost", None, True)]
        page.reload()
        expect(boost).to_have_attribute("aria-checked", "true")

        # Je Raum abweichen und zurücksetzen.
        row = functions.get_by_test_id("matter-function-boost")
        row.get_by_text("Je Raum anpassen").click()
        room = row.get_by_test_id(f"matter-switch-boost-{living}")
        expect(room).to_have_attribute("aria-checked", "true")
        room.click()
        expect(room).to_have_attribute("aria-checked", "false")
        expect(row).to_contain_text("1 Raum angepasst")
        assert ("boost", living, False) in stored()
        _shot(page, f"{tag}-5-funktion-je-raum")
        row.get_by_test_id(f"matter-default-boost-{living}").click()
        expect(room).to_have_attribute("aria-checked", "true")
        expect(row).not_to_contain_text("Raum angepasst")
        assert stored() == [("boost", None, True)]
        row.get_by_test_id("matter-default-boost").click()
        expect(boost).to_have_attribute("aria-checked", "false")
        assert stored() == []

        # Nicht Verfügbares ist ausgegraut und nennt den Grund.
        window = functions.get_by_test_id("matter-function-window_contact")
        window.get_by_text("Je Raum anpassen").click()
        expect(window.get_by_test_id(f"matter-switch-window_contact-{bad}")).to_be_enabled()
        expect(window.get_by_test_id(f"matter-switch-window_contact-{living}")).to_be_disabled()
        expect(window).to_contain_text("einen zugeordneten Temperaturfühler")
        expect(functions.get_by_test_id("matter-switch-outdoor_temperature")).to_be_disabled()
        expect(functions.get_by_test_id("matter-function-outdoor_temperature")).to_contain_text(
            "Keine Außentemperatur-Quelle"
        )
        vacation = functions.get_by_test_id("matter-fixed-vacation")
        expect(vacation.get_by_role("switch")).to_be_disabled()
        expect(vacation).to_contain_text("Zeitraum")
        _no_horizontal_scroll(page)
        _shot(page, f"{tag}-6-funktionen")
        functions.screenshot(path=str(SHOTS / f"matter-{tag}-7-funktionen-ausschnitt.png"))
    finally:
        bridge.entities = None
        page.context.close()
    assert not errors, errors


def test_reset_pairing_warns_before_it_removes_every_system(
    browser: Browser, matter_server: LiveServer, bridge: FakeBridge
) -> None:
    bridge.set_commissioned_with_apple()
    page, errors = _open(browser, matter_server, "light", 1100)
    try:
        section = page.get_by_test_id("matter")
        section.get_by_test_id("matter-reset").click()
        dialog = page.get_by_role("dialog")
        expect(dialog).to_contain_text("verlieren sofort die Thermostate")
        dialog.get_by_role("button", name="Alle Kopplungen entfernen").click()
        expect(section.get_by_test_id("matter-qr")).to_be_visible()
        expect(section.get_by_test_id("matter-code")).to_have_text("3497-011-2332")
        assert "reset-pairing" in bridge.commands
    finally:
        page.context.close()
    assert not errors, errors


def test_expired_window_hides_qr_and_code_at_once(
    browser: Browser, matter_server: LiveServer, bridge: FakeBridge
) -> None:
    bridge.set_commissioned_with_apple()
    bridge.window_seconds = 3
    page, errors = _open(browser, matter_server, "light", 1100)
    try:
        section = page.get_by_test_id("matter")
        section.get_by_test_id("matter-open-window").click()
        expect(section.get_by_test_id("matter-qr")).to_be_visible()
        expect(section.get_by_test_id("matter-countdown")).to_contain_text("noch 0:0")
        # Die Abfrage nach dem Ablauf scheitert (503). QR, Code und Kopierknopf müssen trotzdem
        # sofort weg sein, und der Fehler steht da.
        page.route(
            re.compile(r".*/ui-api/matter$"),
            lambda route: route.fulfill(
                status=503, content_type="application/json", body='{"detail":"Gerade nicht"}'
            ),
        )
        expect(section.get_by_test_id("matter-qr")).to_have_count(0, timeout=8000)
        expect(section.get_by_test_id("matter-code")).to_have_count(0)
        expect(section.get_by_role("button", name="Code kopieren")).to_have_count(0)
        expect(section.get_by_test_id("matter-expired")).to_be_visible()
        expect(section).to_contain_text("Gerade nicht")
        # Antwortet der Server wieder, holt der nächste Versuch den echten Stand.
        page.unroute(re.compile(r".*/ui-api/matter$"))
        expect(section.get_by_test_id("matter-open-window")).to_be_visible(timeout=10000)
        expect(section.get_by_test_id("matter-expired")).to_have_count(0)
    finally:
        page.context.close()
    assert not errors, errors


def test_window_opened_by_another_system_shows_no_code_but_can_be_closed(
    browser: Browser, matter_server: LiveServer, bridge: FakeBridge
) -> None:
    bridge.set_window_opened_by_apple()
    page, errors = _open(browser, matter_server, "light", 1100)
    try:
        section = page.get_by_test_id("matter")
        foreign = section.get_by_test_id("matter-foreign-window")
        expect(foreign).to_contain_text("von einem anderen System geöffnet")
        expect(section.get_by_test_id("matter-countdown")).to_contain_text(
            re.compile(r"noch \d+:\d\d min")
        )
        expect(section.get_by_test_id("matter-qr")).to_have_count(0)
        expect(section.get_by_test_id("matter-open-window")).to_have_count(0)
        _shot(page, "fremdes-fenster")
        section.get_by_test_id("matter-close-window").click()
        expect(foreign).to_have_count(0)
        expect(section.get_by_test_id("matter-open-window")).to_be_visible()
        assert bridge.commands[-1] == "close-window"
    finally:
        page.context.close()
    assert not errors, errors


def test_device_list_refreshes_when_bridge_applies_a_change_after_the_first_read(
    browser: Browser,
    matter_server: LiveServer,
    bridge: FakeBridge,
) -> None:
    bridge.set_commissioned_with_apple()
    bad = next(zone["id"] for zone in bridge.zones if zone["name"] == "Bad")
    thermostat = {"function": "thermostat", "zoneId": bad, "name": "Bad"}
    with bridge.lock:
        bridge.entities = [thermostat]
    with matter_server.session() as session:
        session.execute(delete(IntegrationFunction).where(IntegrationFunction.function == "boost"))
        session.commit()

    page, errors = _open(browser, matter_server, "light", 1100)
    try:
        section = page.get_by_test_id("matter")
        devices = section.get_by_test_id(f"matter-entity-group-zone-{bad}")
        expect(devices).to_contain_text("Thermostat")
        switch = section.get_by_test_id("matter-switch-boost")
        expect(switch).to_have_attribute("aria-checked", "false")
        # Erst die erste Statusantwort abwarten. Die Bridge meldet die neue Liste
        # absichtlich erst nach dieser Abfrage.
        with page.expect_response(re.compile(r".*/ui-api/matter$"), timeout=8000):
            switch.click()
        expect(devices).not_to_contain_text("Boost")
        with bridge.lock:
            bridge.entities = [
                thermostat,
                {"function": "boost", "zoneId": bad, "name": "Bad Boost"},
            ]
        expect(devices).to_contain_text("Boost", timeout=8000)
    finally:
        with bridge.lock:
            bridge.entities = None
        page.context.close()
    assert not errors, errors
