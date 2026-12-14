"""Herkunft des Empfängers: Startwert vom Server, hier gespeichert, hier gelöscht, ohne Recht.

Mit `UX_BILDER=<Verzeichnis>` legt der Lauf je Breite und Farbschema Bilder ab.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Literal

import pytest
from playwright.sync_api import Browser, Page, expect

from browser_tests.conftest import LiveServer, sign_in
from browser_tests.live_server import _live_server
from browser_tests.seed import create_login_user
from thermoctl.db.models.operations import Setting

pytestmark = pytest.mark.browser

START = "https://hausmeldungen.example.invalid/hooks/start"


@pytest.fixture(scope="module")
def live_server() -> Iterator[LiveServer]:
    yield from _live_server("", extra_env={"THERMOCTL_NOTIFY_WEBHOOK": START})


@pytest.fixture(scope="module")
def reader(live_server: LiveServer) -> str:
    with live_server.session() as session:
        create_login_user(session, "nur-lesen", "nur-lesen-passwort-1", [("zone.read", None)])
        session.commit()
    return "nur-lesen"


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [390, 1280])
def test_origin_of_the_recipient(
    browser: Browser,
    live_server: LiveServer,
    reader: str,
    scheme: Literal["light", "dark"],
    width: int,
) -> None:
    with live_server.session() as session:
        row = session.get(Setting, 1)
        assert row is not None
        row.notify_webhook = row.notify_webhook_token = None
        session.commit()

    def open_page(username: str, password: str) -> Page:
        context = browser.new_context(
            base_url=live_server.base_url,
            viewport={"width": 1280, "height": 900},
            color_scheme=scheme,
            locale="de-DE",
        )
        page = context.new_page()
        sign_in(page, "/login", username, password)
        page.set_viewport_size({"width": width, "height": 900})  # Anmeldung nur in Desktopbreite
        page.goto("/app/system/meldungen")
        return page

    def bild(page: Page, name: str) -> None:
        target = os.environ.get("UX_BILDER")
        if target:
            page.locator("section", has=page.get_by_test_id("webhook-state")).screenshot(
                path=str(Path(target) / f"{name}-{width}-{scheme}.png"),
                style="header, a[href^='#'] { visibility: hidden !important }",
                animations="disabled",
            )

    page = open_page(live_server.admin_username, live_server.admin_password)
    source = page.get_by_test_id("recipient-source")
    expect(source).to_contain_text("Vorgabe aus der Server-Einrichtung")
    bild(page, "6-startwert")

    page.get_by_label("Neue Adresse", exact=True).fill("https://meldungen.example.invalid/neu")
    page.get_by_role("button", name="Empfänger speichern").click()
    expect(source).to_contain_text("Auf dieser Seite gespeichert")
    bild(page, "7-hier-gespeichert")

    # Ohne Verwaltungsrecht gibt es die Seite nicht (`web/navigation.py`, `/interfaces`).
    viewer = open_page(reader, "nur-lesen-passwort-1")
    expect(viewer.get_by_role("heading", name="Nicht verfügbar")).to_be_visible()
    expect(viewer.get_by_test_id("webhook-state")).to_have_count(0)
    target = os.environ.get("UX_BILDER")
    if target:
        viewer.screenshot(path=str(Path(target) / f"8-ohne-recht-{width}-{scheme}.png"))
    viewer.context.close()

    page.get_by_role("button", name="Empfänger löschen").click()
    page.get_by_role("button", name="Löschen", exact=True).click()
    expect(source).to_contain_text("Auf dieser Seite gelöscht")
    bild(page, "9-hier-geloescht")
    page.context.close()
