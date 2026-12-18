"""Meross-Konto in der Oberfläche: speichern, Geräteabgleich läuft, ändern, löschen.

Die Wolke ist ein HTTP-Server auf 127.0.0.1; der Dienst läuft als eigener Prozess und meldet
sich über seinen echten Weg an. Mit `UX_BILDER=<Verzeichnis>` entstehen Bilder.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Literal

import pytest
from playwright.sync_api import Browser, expect
from sqlalchemy import delete, select

from browser_tests.conftest import LiveServer, sign_in
from thermoctl.db.models.device import Device, DeviceProperty
from thermoctl.db.models.operations import Setting

pytestmark = pytest.mark.browser


@pytest.fixture
def wolke() -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            data: object = [{"uuid": "u-ux", "devName": "Steckdose Bad", "channels": [{}]}]
            if self.path.endswith("/signIn"):
                data = {"token": "t", "key": "k", "userid": "1"}
            body = json.dumps({"apiStatus": 0, "data": data}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [390, 1280])
def test_meross_account_round_trip(
    browser: Browser,
    live_server: LiveServer,
    wolke: str,
    scheme: Literal["light", "dark"],
    width: int,
) -> None:
    def gefunden() -> list[str]:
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

    def bild(name: str, target_testid: str = "meross-account") -> None:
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
        page.goto("/app/system/verbindungen")
        card = page.get_by_test_id("meross-account")
        email_state = page.get_by_test_id("meross-email")
        password_state = page.get_by_test_id("meross-password-state")
        expect(email_state).to_have_text("nicht hinterlegt")
        bild("1-leer")

        card.get_by_label("E-Mail", exact=True).fill("kein-at")
        card.get_by_role("button", name="Konto speichern").click()
        expect(card.get_by_text("Bitte eine gültige E-Mail-Adresse")).to_be_visible()
        bild("2-fehler")

        card.get_by_label("E-Mail", exact=True).fill("heizung@example.org")
        card.get_by_label("Passwort", exact=True).fill("geheim-passwort-ux")
        card.get_by_label("Adresse der Meross-Wolke").fill(wolke)
        card.get_by_role("button", name="Konto speichern").click()
        expect(email_state).to_have_text("heizung@example.org")
        expect(password_state).to_have_text("hinterlegt")
        expect(card.get_by_label("Neues Passwort", exact=True)).to_have_value("")
        assert "geheim-passwort-ux" not in page.content()
        expect(card.get_by_text("Konto gespeichert.")).to_be_visible()
        bild("3-nach-speichern")
        for _ in range(100):
            if gefunden():
                break
            page.wait_for_timeout(100)
        assert gefunden() == ["Steckdose Bad"]
        page.reload()
        meross = page.get_by_test_id("interface-meross")
        expect(meross).to_contain_text("mindestens ein Gerät wurde schon gefunden")
        bild("4-verbindung", "interface-meross")

        card.get_by_role("button", name="Konto löschen").click()
        expect(page.get_by_role("dialog")).to_be_visible()
        target = os.environ.get("UX_BILDER")
        if target:
            page.wait_for_timeout(500)
            page.screenshot(path=str(Path(target) / f"5-loeschen-{width}-{scheme}.png"))
        page.get_by_role("button", name="Löschen", exact=True).click()
        expect(email_state).to_have_text("nicht hinterlegt")
        expect(meross).to_contain_text("Keine Zugangsdaten hinterlegt")
    finally:
        context.close()
