"""Raumseite, Karte „Temperaturen je Modus“ (Karte 9FE0676D).

Ein Speichern-Knopf für den ganzen Block statt einem je Modus; „Entfernen“ ist ein
unaufdringlicher Link-Knopf. Geprüft im echten Browser mit echtem Server: zwei Felder
ändern, einmal speichern, nach dem Neuladen stehen beide Werte da.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from playwright.sync_api import Locator, Page, Route, expect

from browser_tests.conftest import LiveServer
from browser_tests.contrast import TEXT_CONTRAST
from browser_tests.live_server import _live_server
from browser_tests.seed import create_schedule_zone

pytestmark = pytest.mark.browser


@pytest.fixture(scope="module")
def live_server() -> Iterator[LiveServer]:
    yield from _live_server("")


@pytest.fixture
def room_id(live_server: LiveServer) -> int:
    """Je Test ein eigener Raum: die Tests ändern Werte und dürfen einander nicht stören."""
    with live_server.session() as session:
        zone = create_schedule_zone(session, f"Modusraum {uuid.uuid4().hex[:6]}")
        session.commit()
        return int(zone.id)


def _modes_card(page: Page) -> Locator:
    expect(page.get_by_role("heading", level=1)).to_contain_text("Modusraum")
    summary = page.locator("summary", has_text="Temperaturen je Modus")
    technik = page.get_by_role("tab", name="Technik")
    if technik.is_visible():  # am Handy liegt die Karte hinter dem Reiter „Technik“
        technik.click()
    expect(summary).to_be_visible()
    return summary.locator("xpath=..")


@pytest.mark.parametrize(
    ("scheme", "width", "height"),
    [("light", 1280, 900), ("dark", 1280, 900), ("light", 390, 844), ("dark", 390, 844)],
)
def test_one_save_for_the_block_and_remove_as_link(
    admin_page: Page, room_id: int, scheme: str, width: int, height: int
) -> None:
    admin_page.emulate_media(color_scheme=scheme)  # type: ignore[arg-type]
    admin_page.set_viewport_size({"width": width, "height": height})
    admin_page.goto(f"/app/raeume/{room_id}")
    card = _modes_card(admin_page)

    save = card.get_by_role("button", name="Speichern")
    expect(save).to_have_count(1)
    expect(save).to_be_disabled()

    remove = card.get_by_role("button", name="Entfernen")
    expect(remove.first).to_be_visible()
    for i in range(remove.count()):
        style = remove.nth(i).evaluate(
            "el => { const s = getComputedStyle(el);"
            " return { bg: s.backgroundColor, offset: s.textUnderlineOffset }; }"
        )
        # Link-Knopf: keine Fläche, Unterstreichung beim Überfahren (text-underline-offset 4px).
        assert style["bg"] in ("rgba(0, 0, 0, 0)", "transparent"), style
        assert style["offset"] == "4px", style
        # Lesbar wie Fließtext (WCAG AA 4,5:1) gegen die Kartenfläche, hell wie dunkel.
        ratio = remove.nth(i).evaluate(TEXT_CONTRAST)
        assert ratio >= 4.5, f"Entfernen {scheme}: {ratio:.2f}:1"

    tag = card.get_by_label("Tag", exact=False).first
    nacht = card.get_by_label("Nacht", exact=False).first
    tag.fill("22,5")
    nacht.fill("16,5")
    expect(save).to_be_enabled()
    # Offene Felder sind am Feld und neben „Speichern“ zu erkennen (Abnahme B3).
    expect(tag).to_have_attribute("data-changed", "true")
    expect(card.get_by_test_id("modes-open")).to_have_text("2 Änderungen noch nicht gespeichert")
    save.click()
    expect(card.get_by_text("2 Temperaturen gespeichert.")).to_be_visible()
    expect(save).to_be_disabled()
    expect(tag).to_have_attribute("data-changed", "false")
    expect(card.get_by_test_id("modes-open")).to_have_count(0)

    admin_page.reload()
    card = _modes_card(admin_page)
    expect(card.get_by_label("Tag", exact=False).first).to_have_value("22,5")
    expect(card.get_by_label("Nacht", exact=False).first).to_have_value("16,5")


def test_invalid_entry_saves_nothing_and_marks_the_field(admin_page: Page, room_id: int) -> None:
    admin_page.set_viewport_size({"width": 1280, "height": 900})
    admin_page.goto(f"/app/raeume/{room_id}")
    card = _modes_card(admin_page)
    tag = card.get_by_label("Tag", exact=False).first
    nacht = card.get_by_label("Nacht", exact=False).first
    tag.fill("23")
    nacht.fill("warm")
    card.get_by_role("button", name="Speichern").click()
    expect(card.get_by_text("Bitte eine Temperatur wie 21,5 eingeben.")).to_be_visible()
    expect(nacht).to_have_attribute("aria-invalid", "true")
    # Der Fehlerrahmen gewinnt gegen die Markierung „geändert“: „Nacht“ ist ungültig und
    # darf nicht denselben Rahmen tragen wie das nur geänderte, gültige „Tag“.
    border = "el => getComputedStyle(el).borderTopColor"
    assert nacht.evaluate(border) != tag.evaluate(border)
    # Er ist mindestens so kräftig wie „geändert“ (Karte D783E1E4, B7).
    width = "el => parseFloat(getComputedStyle(el).borderTopWidth)"
    assert nacht.evaluate(width) >= tag.evaluate(width) >= 2

    admin_page.reload()
    card = _modes_card(admin_page)
    # Nichts gespeichert, auch nicht das gültige Feld.
    expect(card.get_by_label("Tag", exact=False).first).to_have_value("21,0")


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [390, 1280])
def test_partial_failure_names_saved_and_unsaved_modes(
    admin_page: Page, room_id: int, scheme: str, width: int
) -> None:
    """Karte D783E1E4, B8: Der erste Wert kommt an, der zweite endet roh mit 500."""
    admin_page.emulate_media(color_scheme=scheme)  # type: ignore[arg-type]
    admin_page.set_viewport_size({"width": width, "height": 900})
    admin_page.goto(f"/app/raeume/{room_id}")
    card = _modes_card(admin_page)
    puts: list[str] = []

    def second_fails(route: Route) -> None:
        puts.append(route.request.url)
        if len(puts) == 1:
            route.continue_()
        else:
            route.fulfill(status=500, content_type="text/plain", body="Internal Server Error")

    admin_page.route("**/modes/*/setpoint", second_fails)
    card.get_by_label("Tag", exact=False).first.fill("22,5")
    card.get_by_label("Nacht", exact=False).first.fill("16,5")
    card.get_by_role("button", name="Speichern").click()

    expect(card.get_by_text("Tag gespeichert, Nacht nicht.")).to_be_visible()
    expect(
        card.get_by_text("Auf dem Server ist etwas schiefgegangen (Fehler 500).")
    ).to_be_visible()
    expect(admin_page.get_by_text("Internal Server Error")).to_have_count(0)
    expect(card.get_by_text("Temperatur gespeichert.")).to_have_count(0)


def test_remove_clears_one_mode(admin_page: Page, room_id: int) -> None:
    admin_page.set_viewport_size({"width": 1280, "height": 900})
    admin_page.goto(f"/app/raeume/{room_id}")
    card = _modes_card(admin_page)
    card.get_by_role("button", name="Entfernen").first.click()
    expect(card.get_by_text("Temperatur entfernt.")).to_be_visible()
    admin_page.reload()
    card = _modes_card(admin_page)
    expect(card.get_by_label("Tag", exact=False).first).to_have_value("")


def test_retyping_the_stored_value_leaves_nothing_open(admin_page: Page, room_id: int) -> None:
    admin_page.set_viewport_size({"width": 1280, "height": 900})
    admin_page.goto(f"/app/raeume/{room_id}")
    card = _modes_card(admin_page)
    tag = card.get_by_label("Tag", exact=False).first
    save = card.get_by_role("button", name="Speichern")
    tag.fill("22")
    expect(tag).to_have_attribute("data-changed", "true")
    expect(card.get_by_test_id("modes-open")).to_have_text("1 Änderung noch nicht gespeichert")
    tag.fill("21,0")  # gespeicherter Wert: nichts mehr offen
    expect(tag).to_have_attribute("data-changed", "false")
    expect(card.get_by_test_id("modes-open")).to_have_count(0)
    expect(save).to_be_disabled()
