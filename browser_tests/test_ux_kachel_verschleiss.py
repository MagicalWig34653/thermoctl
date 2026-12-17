"""UI-Kurzblick 17.12.: Pfeile in „Heute relevant“ und Relaisverschleiß am Handy
(Karten 1FDA35D0 und 1046F5F6).

Mit `UX_BILDER=<Verzeichnis>` legt der Lauf je Breite und Farbschema ein Bild ab (vor den
Zusicherungen, damit derselbe Lauf auch den Vorher-Stand bebildert).
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, Route, expect
from sqlalchemy import select

from browser_tests.conftest import LiveServer, sign_in
from tests.helpers import create_device, create_device_command
from thermoctl.db.base import utcnow
from thermoctl.db.models.operations import Setting
from thermoctl.db.models.zone import Zone
from tools.screenshot_seed import seed_demo

pytestmark = pytest.mark.browser

PASSWORT = "Demo-Passwort-123"
LANGER_RAUM = "Schlafzimmer mit Ankleide und Arbeitsecke unterm Dach"
GERAETE = (  # Raum, Gerät, Schaltwechsel je Tag: unauffällig, erhöht, über der Lebensdauer
    ("Bad", "Heizkreis Bad", 8),
    ("Küche", "Stellantrieb Küche am Heizkreisverteiler im Keller", 170),
    ("Büro", "Relais Büro", 300),
)


@pytest.fixture(scope="module")
def demo(live_server: LiveServer) -> LiveServer:
    now = utcnow().replace(microsecond=0)
    with live_server.session() as session:
        seed_demo(session, PASSWORT)
        settings = session.get(Setting, 1)
        assert settings is not None
        # Sonst bräuchte „Erhöht“ rund 700 Schaltwechsel am Tag (Vorgabe 500 000).
        settings.assumed_relay_lifetime_operations = 100_000
        for raum, name, je_tag in GERAETE:
            zone = session.scalar(select(Zone).where(Zone.display_name == raum))
            assert zone is not None, raum
            device = create_device(session, name)
            device.display_name = name
            for i in range(30 * je_tag):
                create_device_command(
                    session,
                    zone,
                    device,
                    at=now - timedelta(minutes=1 + i * 1440 / je_tag),
                    command="switch",
                    payload='{"state": "ON"}' if i % 2 else '{"state": "OFF"}',
                )
        # Ein langer Raumname: am Handy ist die Kachel breit, die Demo-Texte allein passten hinein.
        zone = session.scalar(select(Zone).where(Zone.display_name == "Schlafzimmer"))
        assert zone is not None
        zone.display_name = LANGER_RAUM
        session.commit()
    return live_server


@pytest.fixture(params=["light", "dark"])
def scheme(request: pytest.FixtureRequest) -> str:
    return request.param


@pytest.fixture(params=[390, 1280])
def width(request: pytest.FixtureRequest) -> int:
    return request.param


@pytest.fixture
def page_for(
    browser: Browser, demo: LiveServer, width: int, scheme: str
) -> Iterator:
    contexts = []

    def _open(path: str) -> Page:
        phone = width < 640
        context = browser.new_context(
            base_url=demo.base_url,
            viewport={"width": 1280, "height": 900},
            color_scheme=scheme,  # type: ignore[arg-type]
            locale="de-DE",
            has_touch=phone,
            is_mobile=phone,
        )
        contexts.append(context)
        page = context.new_page()
        sign_in(page, "/login", demo.admin_username, demo.admin_password)
        page.set_viewport_size({"width": width, "height": 844 if phone else 900})
        page.goto(path)
        return page

    yield _open
    for context in contexts:
        context.close()


def _shot_path(name: str, width: int, scheme: str) -> str | None:
    target = os.environ.get("UX_BILDER")
    return str(Path(target) / f"{name}-{width}-{scheme}.png") if target else None


def test_agenda_arrows_stay_inside_the_tile(page_for, width: int, scheme: str) -> None:
    page = page_for("/app")
    tile = page.get_by_test_id("tile-agenda")
    links = tile.get_by_role("link")
    links.first.wait_for()
    assert links.filter(has_text=LANGER_RAUM).count() >= 1
    assert links.filter(has_text="Notbetrieb:").count() >= 1
    page.wait_for_load_state("networkidle")
    if path := _shot_path("kachel", width, scheme):
        # Das Diagramm darüber lädt erst beim Hinscrollen und verschiebt die Kachel: zweimal.
        for _ in range(2):
            tile.evaluate("el => el.scrollIntoView({ block: 'center' })")
            page.wait_for_load_state("networkidle")
            page.wait_for_timeout(700)
        page.screenshot(path=path)
    edge = tile.bounding_box()
    assert edge is not None
    right = edge["x"] + edge["width"]
    for index in range(links.count()):
        arrow = links.nth(index).locator("svg.lucide-arrow-up-right")
        box = arrow.bounding_box()
        assert box is not None, index
        assert box["x"] + box["width"] <= right + 0.5, (index, box, right)
    # Gekürzt wird nur die Anzeige: der volle Text steht am Eintrag selbst.
    emergency = links.filter(has_text="Notbetrieb:").first
    title = emergency.get_attribute("title")
    assert title is not None and title.endswith("30 Min. aus"), title


def test_relay_wear_shows_lifetime_and_stage(page_for, width: int, scheme: str) -> None:
    page = page_for("/app/auswertung/verschleiss")
    main = page.locator("main, #tc-main").first
    main.get_by_text("Heizkreis Bad").first.wait_for()
    page.wait_for_load_state("networkidle")
    if path := _shot_path("verschleiss", width, scheme):
        page.wait_for_timeout(300)
        page.screenshot(path=path, full_page=True)
    for text in ("Lebensdauer", "Stufe", "Unauffällig", "Erhöht", "Über der Lebensdauer"):
        found = main.get_by_text(text, exact=True).first
        expect(found).to_be_visible()
        box = found.bounding_box()
        assert box is not None
        assert box["x"] >= 0 and box["x"] + box["width"] <= width, (text, box)
    if width >= 1280:
        headers = main.get_by_test_id("wear-table").get_by_role("columnheader")
        assert headers.all_inner_texts()[:7] == [
            "Gerät",
            "Raum",
            "Schaltwechsel",
            "Pro Jahr (geschätzt)",
            "% der Lebensdauer je Jahr",
            "Lebensdauer",
            "Stufe",
        ]
        percent = main.get_by_role("columnheader", name="% der Lebensdauer je Jahr")
        head = percent.bounding_box()
        assert head is not None and head["height"] <= 60, head  # höchstens zwei Zeilen
        return
    # Handy: je Gerät alle Werte, nichts seitwärts zu wischen, Tageswerte bleiben erreichbar.
    cards = main.get_by_test_id("wear-card")
    assert cards.count() == len(GERAETE)
    for index in range(cards.count()):
        card = cards.nth(index)
        assert card.locator("> dl > dt").all_inner_texts() == [
            "Schaltwechsel",
            "Pro Jahr (geschätzt)",
            "% der Lebensdauer je Jahr",
            "Lebensdauer",
            "Stufe",
        ]
        card.locator("summary").click()
        days = card.locator("details table")
        expect(days).to_be_visible()
        box = days.bounding_box()
        assert box is not None and box["x"] + box["width"] <= width, (index, box)
    if path := _shot_path("verschleiss-tageswerte", width, scheme):
        page.screenshot(path=path)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_relay_wear_loading_shows_placeholders_shaped_like_the_result(
    page_for, width: int, scheme: str
) -> None:
    page = page_for("/app")
    held: list[Route] = []
    page.route("**/ui-api/relay-wear*", lambda route: held.append(route))
    page.goto("/app/auswertung/verschleiss")
    shape = page.get_by_test_id("loading-table" if width >= 1280 else "loading-cards")
    expect(shape).to_be_visible()
    expect(shape.get_by_role("status")).to_have_text("Wird geladen …")
    blocks = shape.locator(".animate-pulse")
    assert blocks.count() >= 6, blocks.count()
    box = shape.bounding_box()
    assert box is not None and box["x"] >= 0 and box["x"] + box["width"] <= width, box
    if path := _shot_path("verschleiss-laden", width, scheme):
        page.wait_for_timeout(300)
        page.screenshot(path=path)
    held[0].continue_()
    expect(shape).to_have_count(0)
    page.get_by_text("Heizkreis Bad").first.wait_for()
