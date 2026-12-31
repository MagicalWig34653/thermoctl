"""Raumseite, Karte „Temperaturen je Modus“ (Karte 9FE0676D).

Ein Speichern-Knopf für den ganzen Block statt einem je Modus; „Entfernen“ ist ein
unaufdringlicher Link-Knopf. Geprüft im echten Browser mit echtem Server: zwei Felder
ändern, einmal speichern, nach dem Neuladen stehen beide Werte da.
"""

from __future__ import annotations

import os
import uuid
from decimal import Decimal

import pytest
from playwright.sync_api import Locator, Page, Route, expect
from sqlalchemy import delete, select

from browser_tests.conftest import LiveServer
from browser_tests.contrast import TEXT_CONTRAST
from browser_tests.seed import create_schedule_zone
from thermoctl.db.models.schedule import SchedulePoint
from thermoctl.db.models.zone import SetpointMode, ZoneSetpoint

pytestmark = pytest.mark.browser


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
        card.get_by_text("Das hat nicht geklappt", exact=False)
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


@pytest.mark.parametrize(
    ("scheme", "width", "height"),
    [("light", 1280, 900), ("dark", 1280, 900), ("light", 390, 844), ("dark", 390, 844)],
)
def test_zero_as_frost_setpoint_is_refused_and_a_stored_one_is_shown(
    admin_page: Page, live_server: LiveServer, room_id: int, scheme: str, width: int, height: int
) -> None:
    """Karte F4821F93: 0 °C beim Frostschutz geht nicht; eine alte 0 bleibt stehen und trägt
    einen Hinweis, bis jemand einen anderen Wert einträgt."""

    def store(value: str | None) -> Decimal | None:
        with live_server.session() as session:
            mode_id = session.scalars(
                select(SetpointMode.id).where(SetpointMode.code == "frostschutz")
            ).one()
            row = session.get(ZoneSetpoint, (room_id, mode_id))
            if value is not None:
                if row is None:
                    row = ZoneSetpoint(zone_id=room_id, setpoint_mode_id=mode_id)
                    session.add(row)
                row.temperature_c = Decimal(value)
                session.commit()
            return None if row is None else row.temperature_c

    store("5.0")
    admin_page.emulate_media(color_scheme=scheme)  # type: ignore[arg-type]
    admin_page.set_viewport_size({"width": width, "height": height})
    admin_page.goto(f"/app/raeume/{room_id}")
    card = _modes_card(admin_page)
    frost = card.get_by_label("Frostschutz", exact=False).first
    save = card.get_by_role("button", name="Speichern")

    frost.fill("0")
    save.click()
    expect(card.get_by_text("0 °C geht beim Frostschutz nicht")).to_be_visible()
    expect(frost).to_have_attribute("aria-invalid", "true")
    assert store(None) == Decimal("5.0")

    store("0.0")
    admin_page.reload()
    card = _modes_card(admin_page)
    stored = card.get_by_text("Hier sind 0 °C gespeichert")
    expect(stored).to_be_visible()
    assert store(None) == Decimal("0")

    frost = card.get_by_label("Frostschutz", exact=False).first
    frost.fill("5")
    card.get_by_role("button", name="Speichern").click()
    expect(card.get_by_text("Temperatur gespeichert.")).to_be_visible()
    expect(stored).to_have_count(0)
    assert store(None) == Decimal("5")


@pytest.mark.parametrize(
    ("scheme", "width", "height"), [("light", 1280, 900), ("dark", 390, 844)]
)
@pytest.mark.parametrize(
    ("direction", "button", "shown"),
    [("raise", "erhöhen", "16,5"), ("lower", "senken", "15,5")],
    ids=["raise", "lower"],
)
def test_a_step_from_a_stored_frost_zero_starts_at_the_shown_16(
    admin_page: Page,
    live_server: LiveServer,
    room_id: int,
    direction: str,
    button: str,
    shown: str,
    scheme: str,
    width: int,
    height: int,
) -> None:
    """Card D97A8012: the page shows 16.0°, 0 is stored; Plus/Minus steps from 16."""
    with live_server.session() as session:
        frost_id = session.scalars(
            select(SetpointMode.id).where(SetpointMode.code == "frostschutz")
        ).one()
        session.add(
            ZoneSetpoint(zone_id=room_id, setpoint_mode_id=frost_id, temperature_c=Decimal("0"))
        )
        # Without a schedule the frost protection applies, and Plus/Minus stay usable.
        session.execute(delete(SchedulePoint).where(SchedulePoint.zone_id == room_id))
        session.commit()

    admin_page.emulate_media(color_scheme=scheme)  # type: ignore[arg-type]
    admin_page.set_viewport_size({"width": width, "height": height})
    admin_page.goto(f"/app/raeume/{room_id}")
    step = admin_page.get_by_role("button", name=f"Sollwert um ein halbes Grad {button}")
    expect(admin_page.get_by_text("16,0").first).to_be_visible()
    step.scroll_into_view_if_needed()
    _picture(admin_page, f"{direction}-{scheme}-{width}-before")

    step.click()

    expect(admin_page.get_by_text("Sollwert geändert.").first).to_be_visible()
    expect(admin_page.get_by_text(shown).first).to_be_visible()
    _picture(admin_page, f"{direction}-{scheme}-{width}-after")
    with live_server.session() as session:
        row = session.get(ZoneSetpoint, (room_id, frost_id))
        assert row is not None
        assert row.temperature_c == Decimal(shown.replace(",", "."))


def _picture(page: Page, name: str) -> None:
    folder = os.environ.get("THERMOCTL_SCREENSHOT_DIR")
    if folder:
        page.screenshot(path=f"{folder}/frost-step-{name}.png")
