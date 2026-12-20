"""Set, change and delete a Meross account against a local HTTP double."""

from __future__ import annotations

import hashlib
import json
import os
import threading
from base64 import b64decode
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Queue
from typing import Literal

import pytest
from playwright.sync_api import Browser, Route, expect
from sqlalchemy import delete, select

from browser_tests.conftest import LiveServer, sign_in
from browser_tests.seed import create_login_user
from thermoctl.db.models.device import Device, DeviceProperty
from thermoctl.db.models.operations import Setting

pytestmark = pytest.mark.browser


@pytest.fixture
def cloud() -> Iterator[tuple[str, Queue[str], threading.Event]]:
    sign_ins: Queue[str] = Queue()
    respond = threading.Event()
    respond.set()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            request = self.rfile.read(int(self.headers["Content-Length"]))
            status = 0
            data: object = [{"uuid": "u-ux", "devName": "Steckdose Bad", "channels": [{}]}]
            if self.path.endswith("/signIn"):
                params = json.loads(b64decode(json.loads(request)["params"]))
                sign_ins.put(params["email"])
                respond.wait(timeout=15)
                data = {"token": "t", "key": "k", "userid": "1"}
                if params["password"] != hashlib.md5(b"test-only-password").hexdigest():  # noqa: S324
                    status, data = 1004, {}
            body = json.dumps({"apiStatus": status, "data": data}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", sign_ins, respond
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [390, 1280])
def test_meross_account_round_trip(
    browser: Browser,
    live_server: LiveServer,
    cloud: tuple[str, Queue[str], threading.Event],
    scheme: Literal["light", "dark"],
    width: int,
) -> None:
    address, sign_ins, respond = cloud

    def discovered() -> list[str]:
        with live_server.session() as session:
            return list(session.scalars(
                select(Device.display_name).where(Device.external_id == "u-ux")
            ))

    with live_server.session() as session:
        row = session.get(Setting, 1)
        assert row is not None
        row.meross_api_base = row.meross_email = row.meross_password = None
        ids = session.scalars(select(Device.id).where(Device.external_id == "u-ux")).all()
        session.execute(delete(DeviceProperty).where(DeviceProperty.device_id.in_(ids)))
        session.execute(delete(Device).where(Device.id.in_(ids)))
        session.commit()
    context = browser.new_context(
        base_url=live_server.base_url,
        viewport={"width": 1280, "height": 900},
        color_scheme=scheme,
        locale="de-DE",
    )
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def capture(name: str, target_testid: str = "meross-account") -> None:
        target = os.environ.get("UX_BILDER")
        if target:
            page.get_by_test_id(target_testid).screenshot(
                path=str(Path(target) / f"{name}-{width}-{scheme}.png"),
                style="header, a[href^='#'] { visibility: hidden !important }",
                animations="disabled",
            )

    try:
        sign_in(page, "/login", live_server.admin_username, live_server.admin_password)
        page.set_viewport_size({"width": width, "height": 900})
        pending: list[Route] = []
        page.route("**/ui-api/settings/meross", lambda route: pending.append(route), times=1)
        with page.expect_request("**/ui-api/settings/meross"):
            page.goto("/app/system/verbindungen")
        card = page.get_by_test_id("meross-account")
        expect(card.locator("[aria-busy=true]")).to_be_visible()
        page.evaluate("document.fonts.ready")
        target = os.environ.get("UX_BILDER")
        jump = page.get_by_role("button", name="Zum Meross-Konto", exact=True)
        expect(jump).to_have_count(1)
        expect(jump).to_be_enabled()
        expect(jump).to_be_in_viewport()
        if target:
            page.screenshot(
                path=str(Path(target) / f"entry-{width}-{scheme}.png"), animations="disabled"
            )
        jump.press("Enter")
        expect(card.get_by_role("heading")).to_be_in_viewport()
        capture("loading")
        pending.pop().abort()
        retry = card.get_by_role("button", name="Erneut versuchen")
        expect(retry).to_be_visible()
        expect(card.get_by_role("alert")).to_contain_text("Es wurde nichts geändert")
        expect(card.get_by_role("alert")).to_contain_text("erneut")
        expect(card.get_by_role("alert")).not_to_contain_text("neu laden")
        capture("retry")
        retry.click()
        email_state = page.get_by_test_id("meross-email")
        password_state = page.get_by_test_id("meross-password-state")
        expect(email_state).to_have_text("nicht hinterlegt")
        capture("empty")
        jump.press("Enter")
        page.keyboard.press("Tab")
        expect(card.get_by_label("E-Mail", exact=True)).to_be_focused()

        card.get_by_label("E-Mail", exact=True).fill("kein-at")
        card.get_by_role("button", name="Konto speichern").click()
        expect(card.get_by_text("Bitte eine gültige E-Mail-Adresse")).to_be_visible()
        capture("invalid")

        card.get_by_label("E-Mail", exact=True).fill("heizung@example.org")
        meross = page.get_by_test_id("interface-meross")

        def rejected(name: str) -> None:
            expect(card).to_contain_text("Meross hat die Anmeldung abgelehnt", timeout=10000)
            expect(card).to_contain_text("Prüfe E-Mail und Passwort")
            expect(card).to_contain_text("Letzter Versuch")
            expect(card).not_to_contain_text("Konto gespeichert")
            expect(meross.get_by_test_id("interface-state")).to_have_text("Fehler")
            expect(meross).to_contain_text("Meross hat die Anmeldung abgelehnt")
            location = "im Abschnitt „Meross-Konto“ unter den Verbindungen"
            expect(meross).to_contain_text(location)
            expect(card).not_to_contain_text(location)
            expect(card.get_by_label("Neues Passwort", exact=True)).to_have_value("")
            assert "Meross hat die Anmeldung abgelehnt" in card.aria_snapshot()
            assert card.evaluate("node => node.scrollWidth <= node.clientWidth")
            capture(name)

        card.get_by_label("Passwort", exact=True).fill("incorrect")
        card.get_by_label("Adresse der Meross-Wolke").fill(address)
        card.get_by_role("button", name="Konto speichern").click()
        rejected("rejected-first")
        assert sign_ins.get(timeout=10) == "heizung@example.org"
        assert not discovered()
        card.get_by_label("Neues Passwort", exact=True).fill("test-only-password")
        card.get_by_role("button", name="Konto speichern").click()
        expect(email_state).to_have_text("heizung@example.org")
        expect(password_state).to_have_text("hinterlegt")
        expect(card.get_by_label("Neues Passwort", exact=True)).to_have_value("")
        assert "test-only-password" not in page.content()
        expect(card).to_contain_text("Konto gespeichert. Anmeldung erfolgreich", timeout=10000)
        expect(meross.get_by_test_id("interface-state")).to_have_text("Läuft")
        capture("saved")
        assert sign_ins.get(timeout=10) == "heizung@example.org"
        for _ in range(100):
            if discovered():
                break
            page.wait_for_timeout(100)
        assert discovered() == ["Steckdose Bad"]

        card.get_by_label("Neue E-Mail", exact=True).fill("wohnung@example.org")
        expect(card).not_to_contain_text("Konto gespeichert")
        card.get_by_role("button", name="Konto speichern").click()
        expect(email_state).to_have_text("wohnung@example.org")
        expect(password_state).to_have_text("hinterlegt")
        expect(card).to_contain_text("Konto gespeichert. Anmeldung erfolgreich", timeout=10000)
        capture("changed")
        assert sign_ins.get(timeout=10) == "wohnung@example.org"
        page.reload()
        expect(meross).to_contain_text("Anmeldung erfolgreich")
        details = meross.get_by_text("Technische Details", exact=True)
        expect(meross.get_by_text("SETACK", exact=False)).not_to_be_visible()
        expect(jump).to_have_count(1)
        capture("connection", "interface-meross")
        details.click()
        expect(meross.get_by_text("SETACK", exact=False)).to_be_visible()
        details.click()
        respond.clear()
        card.get_by_label("Neues Passwort", exact=True).fill("incorrect")
        card.get_by_role("button", name="Konto speichern").click()
        expect(meross.get_by_test_id("interface-state")).to_have_text("Startet")
        expect(card).to_contain_text("Anmeldung steht noch aus")
        capture("pending")
        email_edit = card.get_by_label("Neue E-Mail", exact=True)
        email_edit.fill("draft@example.org")
        respond.set()
        expect(card).to_contain_text("Meross hat die Anmeldung abgelehnt", timeout=10000)
        expect(email_edit).to_have_value("draft@example.org")
        email_edit.clear()
        rejected("rejected-change")
        assert sign_ins.get(timeout=10) == "wohnung@example.org"
        assert discovered() == ["Steckdose Bad"]
        page.reload()
        rejected("rejected-reload")
        expect(jump).to_have_count(1)
        capture("rejected-tile", "interface-meross")
        expect(email_state).to_have_text("wohnung@example.org")
        card.get_by_role("button", name="Konto löschen").click()
        expect(page.get_by_role("dialog")).to_be_visible()
        page.keyboard.press("Escape")
        expect(page.get_by_role("dialog")).to_have_count(0)
        expect(email_state).to_have_text("wohnung@example.org")
        card.get_by_role("button", name="Konto löschen").click()
        expect(page.get_by_role("dialog")).to_be_visible()
        target = os.environ.get("UX_BILDER")
        if target:
            page.wait_for_timeout(500)
            page.screenshot(path=str(Path(target) / f"confirm-delete-{width}-{scheme}.png"))
        page.get_by_role("button", name="Löschen", exact=True).click()
        expect(email_state).to_have_text("nicht hinterlegt")
        expect(meross).to_contain_text("Keine Zugangsdaten hinterlegt")
        expect(card.get_by_role("status")).to_contain_text("Konto gelöscht")
        capture("deleted")
        page.reload()
        expect(email_state).to_have_text("nicht hinterlegt")
        expect(card.get_by_role("button", name="Konto löschen")).to_have_count(0)

        username = f"reader-{width}-{scheme}"
        with live_server.session() as session:
            create_login_user(session, username, "test-reader-only", [("zone.read", None)])
            session.commit()
        context.clear_cookies()
        page.set_viewport_size({"width": 1280, "height": 900})
        sign_in(page, "/login", username, "test-reader-only")
        page.set_viewport_size({"width": width, "height": 900})
        page.goto("/app/system/verbindungen")
        expect(page.get_by_role("heading", name="Nicht verfügbar")).to_be_visible()
        expect(card).to_have_count(0)
        assert page.request.get("/ui-api/settings/meross").status == 403
        assert not errors, errors
        if target:
            page.screenshot(path=str(Path(target) / f"reader-{width}-{scheme}.png"))
    finally:
        respond.set()
        context.close()
