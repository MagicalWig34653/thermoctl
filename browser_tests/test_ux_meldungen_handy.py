"""UX-Prüfung 2026-12-16, F2 bis F8 (Karten C7EDD632 und 20BA19AC).

Mit `UX_BILDER=<Verzeichnis>` legt der Lauf je Befund, Breite und Farbschema ein Bild ab
(vor den Zusicherungen, damit derselbe Lauf auch den Vorher-Stand bebildert).
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Literal

import pytest
from playwright.sync_api import Browser, Page, expect

from browser_tests.conftest import LiveServer, sign_in
from thermoctl.db.models.operations import Setting
from tools.screenshot_seed import seed_demo

pytestmark = pytest.mark.browser

PASSWORT = "Demo-Passwort-123"
Scheme = Literal["light", "dark"]


@pytest.fixture(scope="module")
def demo(live_server: LiveServer) -> LiveServer:
    with live_server.session() as session:
        seed_demo(session, PASSWORT)
    return live_server


@pytest.fixture(params=["light", "dark"])
def scheme(request: pytest.FixtureRequest) -> Scheme:
    return request.param


@pytest.fixture(params=[390, 1280])
def width(request: pytest.FixtureRequest) -> int:
    return request.param


@pytest.fixture
def oeffne(browser: Browser, demo: LiveServer, width: int, scheme: Scheme) -> Iterator:
    contexts = []

    def _oeffne(path: str, user: str | None = None) -> Page:
        handy = width < 640
        context = browser.new_context(
            base_url=demo.base_url,
            viewport={"width": 1280, "height": 900},
            color_scheme=scheme,
            locale="de-DE",
            has_touch=handy,
            is_mobile=handy,
        )
        contexts.append(context)
        page = context.new_page()
        sign_in(
            page,
            "/login",
            user or demo.admin_username,
            PASSWORT if user else demo.admin_password,
        )
        page.set_viewport_size({"width": width, "height": 844 if handy else 900})
        page.goto(path)
        return page

    yield _oeffne
    for context in contexts:
        context.close()


def bild(page: Page, name: str, width: int, scheme: Scheme) -> None:
    target = os.environ.get("UX_BILDER")
    if target:
        page.wait_for_timeout(300)
        page.screenshot(path=str(Path(target) / f"{name}-{width}-{scheme}.png"))


def _empfaenger(demo: LiveServer) -> None:
    with demo.session() as session:
        row = session.get(Setting, 1)
        assert row is not None
        row.notify_webhook = "http://127.0.0.1:9/hook"
        row.notify_webhook_token = "geheim-token-1"  # noqa: S105
        row.notify_last_attempt_at = row.notify_last_ok = row.notify_last_error = None
        session.commit()


def _ans_ende(page: Page) -> None:
    page.get_by_test_id("send-test").evaluate("e => e.scrollIntoView({block: 'end'})")


def test_meldungen(oeffne, demo: LiveServer, width: int, scheme: Scheme) -> None:
    _empfaenger(demo)
    page = oeffne("/app/system/meldungen")
    page.get_by_test_id("send-test").click()
    expect(page.get_by_test_id("test-outcome")).to_be_visible()
    expect(page.get_by_test_id("last-attempt")).to_contain_text("fehlgeschlagen")
    _ans_ende(page)
    bild(page, "f2-meldung-fehler", width, scheme)
    page.get_by_test_id("webhook-state").evaluate(
        "e => e.closest('dl').scrollIntoView({block: 'center'})"
    )
    bild(page, "f6-ein-wort", width, scheme)

    # F2: deutsch, mit nächstem Schritt
    expect(page.get_by_test_id("test-outcome")).to_contain_text(
        "Adresse nicht erreichbar. Bitte prüfen."
    )
    expect(page.locator("main")).not_to_contain_text("Errno")
    # F6: ein Wort, Beschriftung und Wert auf einer Linie
    expect(page.locator("main")).not_to_contain_text(re.compile("Webhook|Empfänger"))
    page.get_by_role("button", name="Adresse löschen").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("Adresse löschen?")
    expect(dialog).not_to_contain_text("Empfänger")
    dialog.get_by_role("button", name="Abbrechen").click()
    versatz = page.get_by_test_id("webhook-state").evaluate(
        """dd => {
          const oben = node => {
            const r = document.createRange();
            const t = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
            let n;
            while ((n = t.nextNode()) && !n.textContent.trim()) {}
            r.selectNodeContents(n);
            return r.getClientRects()[0].top;
          };
          const dt = dd.previousElementSibling;
          return { wort: dt.textContent.trim(), px: Math.abs(oben(dt) - oben(dd)) };
        }"""
    )
    assert versatz["wort"].startswith("Adresse"), versatz
    assert versatz["px"] <= 2, versatz


def test_token_entfernen(oeffne, demo: LiveServer, width: int, scheme: Scheme) -> None:
    _empfaenger(demo)
    page = oeffne("/app/system/meldungen")
    knopf = page.get_by_role("button", name="Token entfernen")
    knopf.click()
    dialog = page.get_by_role("dialog")
    page.wait_for_timeout(500)
    bild(page, "f3-token-entfernen", width, scheme)

    # F3: erst fragen, Abbrechen ändert nichts
    expect(dialog).to_contain_text("Token entfernen?")
    expect(page.get_by_test_id("token-state")).to_have_text("hinterlegt")
    dialog.get_by_role("button", name="Abbrechen").click()
    expect(dialog).to_have_count(0)
    expect(page.get_by_test_id("token-state")).to_have_text("hinterlegt")
    knopf.click()
    dialog.get_by_role("button", name="Entfernen", exact=True).click()
    expect(page.get_by_test_id("token-state")).to_have_text("keiner")
    expect(page.get_by_text("Token entfernt.")).to_be_visible()
    page.wait_for_timeout(500)
    bild(page, "f3-token-entfernt", width, scheme)


def test_datenfluss(oeffne, width: int, scheme: Scheme) -> None:
    page = oeffne("/app/geraete/karte?tab=datenfluss")
    expect(page.get_by_test_id("flow-zone").first).to_be_visible()
    bild(page, "f4-datenfluss", width, scheme)

    # F4: am Handy zuerst die Liste, am Desktop wie bisher das Diagramm
    wahl = page.get_by_role("group", name="Darstellung des Datenflusses")
    liste = wahl.get_by_role("button", name="Liste", exact=True)
    expect(liste).to_have_attribute("aria-pressed", "true" if width < 640 else "false")
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    if width < 640:
        expect(page.get_by_label("Verbindungen").first).to_be_visible()
        wahl.get_by_role("button", name="Diagramm", exact=True).click()
        expect(page.get_by_test_id("flow-zone").first.locator("svg").first).to_be_visible()


def test_verlauf(oeffne, width: int, scheme: Scheme) -> None:
    page = oeffne("/app/auswertung/verlauf", "demo-mieter")
    hilfe = page.get_by_test_id("history-help")
    expect(hilfe).to_be_visible()
    expect(page.get_by_test_id("history-room")).to_be_visible()
    page.wait_for_load_state("networkidle")
    bild(page, "f5-verlauf", width, scheme)

    # F5: am Handy eingeklappt, Raumwahl im ersten Bildschirm
    punkt = hilfe.get_by_role("listitem").first
    if width < 640:
        expect(punkt).not_to_be_visible()
        box = page.get_by_test_id("history-room").bounding_box()
        assert box is not None and box["y"] + box["height"] <= 844, box
        hilfe.get_by_text("So liest du den Verlauf").click()
    expect(punkt).to_be_visible()


def test_geraeteliste(oeffne, width: int, scheme: Scheme) -> None:
    page = oeffne("/app/geraete/liste")
    zeile = page.get_by_text("Zigbee2MQTT").first
    expect(zeile).to_be_visible()
    bild(page, "f7-leerzeichen", width, scheme)
    assert " · Zigbee2MQTT" in zeile.inner_text(), zeile.inner_text()


def test_urlaub_knopf(oeffne, width: int, scheme: Scheme) -> None:
    page = oeffne("/app/")
    chip = page.get_by_test_id("chip-vacation")
    expect(chip).to_be_visible()
    bild(page, "f8-urlaub", width, scheme)

    # F8: klein wie am Desktop, die Trefferfläche bleibt
    form = chip.bounding_box()
    flaeche = chip.get_by_role("link").bounding_box()
    assert form is not None and flaeche is not None
    assert form["height"] <= 30, form
    if width < 640:
        assert flaeche["height"] >= 44, flaeche
