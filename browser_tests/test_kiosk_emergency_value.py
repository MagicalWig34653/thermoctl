"""Card 0995CCA7: in emergency mode the wall tablet shows no stale reading as current.

Tiles, room dialog and board. Screenshots with `THERMOCTL_SHOTS_DIR` (and `THERMOCTL_SHOTS_PHASE`).
"""

from __future__ import annotations

import os
import re
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from playwright.sync_api import Browser, Page, expect
from sqlalchemy import select

from browser_tests import seed
from browser_tests.live_server import LiveServer
from tests.helpers import sensor_status_of
from thermoctl.db.models.identity import User
from thermoctl.db.models.state import ShadowDecision, ZoneState
from thermoctl.domain.kiosk import issue_kiosk_token

SIZES = [(1280, 800), (390, 844)]
THEMES = ["light", "dark"]


@pytest.fixture(scope="module")
def kiosk_link(live_server: LiveServer) -> str:
    now = datetime.now(UTC).replace(tzinfo=None, second=0, microsecond=0)
    with live_server.session() as session:
        bathroom = seed.create_notbetrieb_zone(session, "Bad")
        # The replacement source keeps measuring, so its value stays.
        hallway = seed.create_stage_zone(session, "Flur", "ersatzquelle", "Ersatzfühler")
        kitchen = seed.create_schedule_zone(session, "Küche")
        session.add(
            ZoneState(
                zone_id=kitchen.id,
                temperature_c=Decimal("19.5"),
                measured_at=now,
                sensor_status_id=sensor_status_of(session).id,
                updated_at=now,
            )
        )
        session.add(
            ShadowDecision(
                decided_at=now,
                zone_id=kitchen.id,
                setpoint_reason="Zeitplan",
                would_heat=False,
                outcome_code="aus",
                reason="Sollwert erreicht",
            )
        )
        admin = session.scalar(select(User).where(User.username == live_server.admin_username))
        assert admin is not None
        _token, plaintext = issue_kiosk_token(
            session,
            admin,
            "Browsertest-Notbetrieb",
            [bathroom.id, hallway.id, kitchen.id],
            control_allowed=True,
            expires_at=None,
        )
        session.commit()
    return plaintext


def _open(
    browser: Browser, live: LiveServer, token: str, view: str, size: tuple[int, int], theme: str
) -> Page:
    context = browser.new_context(
        base_url=live.base_url,
        viewport={"width": size[0], "height": size[1]},
        color_scheme=theme,  # type: ignore[arg-type]
        has_touch=size[0] < 600,
        is_mobile=size[0] < 600,
    )
    page = context.new_page()
    page.goto(f"/kiosk/{token}")
    page.goto(f"/app/kiosk?ansicht={view}")
    expect(page.get_by_role("heading", name="Zuhause")).to_be_visible()
    return page


def _shot(page: Page, name: str, size: tuple[int, int], theme: str, caption: str) -> None:
    shots = os.environ.get("THERMOCTL_SHOTS_DIR")
    if not shots:
        return
    phase = os.environ.get("THERMOCTL_SHOTS_PHASE", "nachher")
    os.makedirs(shots, exist_ok=True)
    # Pinned to the bottom so the room dialog (covers the page) does not hide the caption.
    page.evaluate(
        """(t) => { const d = document.createElement('div');
        d.id = 'shot-caption'; d.textContent = t;
        d.style.cssText = 'position:fixed;left:0;right:0;bottom:0;z-index:99999;background:#fff3b0;'
          + 'color:#000;padding:8px 12px;font:600 14px system-ui;border-top:2px solid #c9a400';
        document.body.append(d); }""",
        f"{phase.capitalize()} · Wandtablett, {caption}",
    )
    page.wait_for_timeout(400)
    page.screenshot(path=f"{shots}/{name}-{phase}-{size[0]}-{theme}.png")
    page.evaluate("document.getElementById('shot-caption').remove()")


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("size", SIZES, ids=["desktop", "phone"])
def test_tiles_and_room_dialog_show_no_value_in_emergency_mode(
    browser: Browser, live_server: LiveServer, kiosk_link: str, size: tuple[int, int], theme: str
) -> None:
    page = _open(browser, live_server, kiosk_link, "panel", size, theme)
    try:
        tiles = page.get_by_test_id("kiosk-tiles")
        bathroom = tiles.get_by_role("button", name=re.compile("^Bad:"))
        expect(bathroom).to_be_visible()
        _shot(
            page,
            "tiles",
            size,
            theme,
            "Kacheln. Hier prüfen: im Bad ist der Fühler ausgefallen, also keine Zahl.",
        )
        expect(bathroom).to_contain_text("—")
        expect(bathroom).to_contain_text("Kein aktueller Wert")
        expect(bathroom).not_to_contain_text("21,5")
        expect(bathroom).not_to_contain_text(re.compile(r"—\s*°C"))
        expect(bathroom).to_have_accessible_name(
            re.compile("^Bad: kein aktueller Wert, Soll ")
        )
        # Rooms with a reading stay unchanged, including the one on a replacement source.
        kitchen = tiles.get_by_role("button", name=re.compile("^Küche:"))
        expect(kitchen).to_contain_text(re.compile(r"19,5\s*°C"))
        hallway = tiles.get_by_role("button", name=re.compile("^Flur:"))
        expect(hallway).to_contain_text(re.compile(r"21,5\s*°C"))
        expect(hallway).not_to_contain_text("Kein aktueller Wert")

        bathroom.click()
        dialog = page.get_by_role("dialog")
        expect(dialog).to_be_visible()
        _shot(
            page,
            "room",
            size,
            theme,
            "Raum geöffnet. Hier prüfen: statt der alten Temperatur steht „Kein aktueller Wert“.",
        )
        expect(dialog.get_by_label("Ist-Temperatur: kein aktueller Wert")).to_have_text("—")
        expect(dialog.get_by_text("Kein aktueller Wert", exact=True)).to_be_visible()
        expect(dialog).not_to_contain_text("21,5")
        expect(dialog).not_to_contain_text("vor 2 Std.")
    finally:
        page.context.close()


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("size", SIZES, ids=["desktop", "phone"])
def test_board_shows_no_value_in_emergency_mode(
    browser: Browser, live_server: LiveServer, kiosk_link: str, size: tuple[int, int], theme: str
) -> None:
    page = _open(browser, live_server, kiosk_link, "tafel", size, theme)
    try:
        bathroom = page.get_by_role("region", name="Bad", exact=True)
        expect(bathroom).to_be_visible()
        if size[0] < 600:
            bathroom.scroll_into_view_if_needed()
        _shot(
            page,
            "board",
            size,
            theme,
            "Tafel. Hier prüfen: das Bad zeigt „—“ und „Kein aktueller Wert“.",
        )
        expect(bathroom.get_by_label("Ist-Temperatur: kein aktueller Wert")).to_have_text("—")
        expect(bathroom.get_by_text("Kein aktueller Wert", exact=True)).to_be_visible()
        expect(bathroom).not_to_contain_text("21,5")
        expect(bathroom).not_to_contain_text("vor 2 Std.")
        kitchen = page.get_by_role("region", name="Küche")
        expect(kitchen).to_contain_text(re.compile(r"19,5\s*°C"))
        expect(kitchen).to_contain_text("gerade eben")
        expect(page.get_by_role("region", name="Flur")).to_contain_text(re.compile(r"21,5\s*°C"))
    finally:
        page.context.close()


@pytest.fixture(scope="module")
def unmeasured_link(live_server: LiveServer) -> str:
    """A room whose sensor never reported, next to one with a reading."""
    now = datetime.now(UTC).replace(tzinfo=None, second=0, microsecond=0)
    with live_server.session() as session:
        cellar = seed.create_schedule_zone(session, "Keller")
        study = seed.create_schedule_zone(session, "Büro")
        session.add(
            ZoneState(
                zone_id=study.id,
                temperature_c=Decimal("21.0"),
                measured_at=now,
                sensor_status_id=sensor_status_of(session).id,
                updated_at=now,
            )
        )
        session.add(
            ShadowDecision(
                decided_at=now,
                zone_id=study.id,
                setpoint_reason="Zeitplan",
                would_heat=False,
                outcome_code="aus",
                reason="Sollwert erreicht",
            )
        )
        admin = session.scalar(select(User).where(User.username == live_server.admin_username))
        assert admin is not None
        _token, plaintext = issue_kiosk_token(
            session,
            admin,
            "Browsertest-Ohne-Messung",
            [cellar.id, study.id],
            control_allowed=True,
            expires_at=None,
        )
        session.commit()
    return plaintext


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("size", SIZES, ids=["desktop", "phone"])
def test_room_without_any_reading_shows_no_value(
    browser: Browser,
    live_server: LiveServer,
    unmeasured_link: str,
    size: tuple[int, int],
    theme: str,
) -> None:
    page = _open(browser, live_server, unmeasured_link, "panel", size, theme)
    try:
        tiles = page.get_by_test_id("kiosk-tiles")
        cellar = tiles.get_by_role("button", name=re.compile("^Keller:"))
        expect(cellar).to_be_visible()
        _shot(
            page,
            "unmeasured",
            size,
            theme,
            "Kacheln. Hier prüfen: der Keller hat noch nie gemessen, also keine Zahl.",
        )
        expect(cellar).to_contain_text("—")
        expect(cellar).to_contain_text("Kein aktueller Wert")
        expect(cellar).not_to_contain_text(re.compile(r"—\s*°C"))
        expect(cellar).to_have_accessible_name(re.compile("^Keller: kein aktueller Wert, "))
        study = tiles.get_by_role("button", name=re.compile("^Büro:"))
        expect(study).to_contain_text(re.compile(r"21,0\s*°C"))
    finally:
        page.context.close()
