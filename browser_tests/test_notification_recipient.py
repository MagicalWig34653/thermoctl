"""Empfänger der Meldungen in der Oberfläche: speichern, Testmeldung kommt an, löschen.

Mit `UX_BILDER=<Verzeichnis>` legt der Lauf je Breite und Farbschema Bilder ab.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import pytest
from playwright.sync_api import Browser, expect

from browser_tests.conftest import LiveServer, sign_in
from tests.test_notification_recipient import Empfaenger
from thermoctl.db.models.operations import Setting

pytestmark = pytest.mark.browser


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [390, 1280])
def test_recipient_round_trip(
    browser: Browser, live_server: LiveServer, scheme: Literal["light", "dark"], width: int
) -> None:
    with live_server.session() as session:
        row = session.get(Setting, 1)
        assert row is not None
        row.notify_webhook = row.notify_webhook_token = None
        row.notify_last_attempt_at = row.notify_last_ok = row.notify_last_error = None
        session.commit()
    empfaenger = Empfaenger()
    context = browser.new_context(
        base_url=live_server.base_url,
        viewport={"width": 1280, "height": 900},
        color_scheme=scheme,
        locale="de-DE",
    )
    page = context.new_page()

    def bild(name: str) -> None:
        target = os.environ.get("UX_BILDER")
        if target:
            card = page.locator("section", has=page.get_by_test_id("webhook-state"))
            # Die fixe Kopfzeile und der Sprunglink ragten sonst in den Ausschnitt.
            card.screenshot(
                path=str(Path(target) / f"{name}-{width}-{scheme}.png"),
                style="header, a[href^='#'] { visibility: hidden !important }",
                animations="disabled",
            )

    try:
        sign_in(page, "/login", live_server.admin_username, live_server.admin_password)
        page.set_viewport_size({"width": width, "height": 900})  # Anmeldung nur in Desktopbreite
        page.goto("/app/system/meldungen")
        state = page.get_by_test_id("webhook-state")
        expect(state).to_have_text("nicht hinterlegt")
        expect(page.get_by_test_id("send-test")).to_be_disabled()
        bild("1-leer")

        page.get_by_label("Adresse", exact=True).fill("hook.ohne.schema/GEHEIMPFAD")
        page.get_by_role("button", name="Empfänger speichern").click()
        expect(page.get_by_text("Bitte eine Adresse mit http://")).to_be_visible()
        bild("2-fehler")

        page.get_by_label("Adresse", exact=True).fill(f"{empfaenger.url}/hooks/GEHEIMPFAD")
        page.get_by_label("Token (freiwillig)").fill("geheim-token-1")
        page.get_by_role("button", name="Empfänger speichern").click()
        expect(state).to_have_text(f"hinterlegt · {empfaenger.url}/…")
        expect(page.get_by_test_id("token-state")).to_have_text("hinterlegt")
        expect(page.get_by_label("Neue Adresse", exact=True)).to_have_value("")
        page.get_by_test_id("send-test").click()
        expect(page.get_by_test_id("test-outcome")).to_contain_text("Testmeldung zugestellt")
        assert [(p, a) for p, a, _ in empfaenger.received] == [
            ("/hooks/GEHEIMPFAD", "Bearer geheim-token-1")
        ]
        assert "GEHEIMPFAD" not in page.content()
        assert "geheim-token" not in page.content()
        bild("3-gespeichert-und-getestet")

        page.get_by_role("button", name="Empfänger löschen").click()
        expect(page.get_by_role("dialog")).to_be_visible()
        target = os.environ.get("UX_BILDER")
        if target:
            page.wait_for_timeout(500)  # Einblendung des Dialogs abwarten
            page.screenshot(path=str(Path(target) / f"4-loeschen-{width}-{scheme}.png"))
        page.get_by_role("button", name="Löschen", exact=True).click()
        expect(state).to_have_text("nicht hinterlegt")
        expect(page.get_by_test_id("send-test")).to_be_disabled()
    finally:
        context.close()
        empfaenger.server.shutdown()
        empfaenger.server.server_close()
