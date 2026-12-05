"""UX-Prüfung 2026-12-05, U5 und U6: Statuswörter und Daten stehen deutsch in der Oberfläche."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Page, expect

from browser_tests.conftest import LiveServer

pytestmark = pytest.mark.browser


def _login(page: Page, server: LiveServer) -> None:
    page.goto("/app/login")
    page.get_by_label("Benutzername").fill(server.admin_username)
    page.get_by_label("Passwort", exact=True).fill(server.admin_password)
    page.get_by_role("button", name="Anmelden", exact=True).click()
    page.wait_for_url(lambda url: "/login" not in url)


def test_connection_badges_are_german(page: Page, live_server: LiveServer) -> None:
    _login(page, live_server)
    page.goto("/app/system/verbindungen")
    badges = page.get_by_test_id("interface-state")
    expect(badges.first).to_be_visible()
    words = {"Läuft", "Eingerichtet", "Ausgeschaltet", "Nicht verbunden", "Startet",
             "Gestoppt", "Fehler"}
    assert {t.strip() for t in badges.all_inner_texts()} <= words


def test_vacation_dates_are_german(page: Page, live_server: LiveServer) -> None:
    _login(page, live_server)
    page.goto("/app/zeit/anlagenurlaub")
    panel = page.get_by_test_id("vacation")
    panel.get_by_label("Erster Urlaubstag").fill("2031-03-02")
    panel.get_by_label("Letzter Urlaubstag").fill("2031-03-09")
    panel.get_by_role("button", name="Urlaub eintragen").click()
    try:
        expect(panel).to_contain_text("Geplant: 02.03.2031 bis 09.03.2031")
        expect(panel).not_to_contain_text(re.compile(r"\d{4}-\d{2}-\d{2}"))
    finally:
        panel.get_by_role("button", name="Urlaub beenden").click()
