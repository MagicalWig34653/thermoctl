"""Konto sperren, Gerät eines anderen Raums, Ende einer Übersteuerung -- im echten Browser.

Screenshots with `THERMOCTL_SHOTS_DIR`.
"""

from __future__ import annotations

import os
from decimal import Decimal

import pytest
from playwright.sync_api import Browser, Locator, Page, expect
from sqlalchemy import select

from browser_tests import seed
from browser_tests.conftest import LiveServer, sign_in
from tests.helpers import zone_mit_fuehler
from thermoctl.db.models.device import Device
from thermoctl.db.models.identity import User
from thermoctl.db.models.zone import Zone
from thermoctl.domain.kiosk import issue_kiosk_token
from thermoctl.domain.mapping_map import zone_port_id
from thermoctl.domain.schedule import create_override

pytestmark = pytest.mark.browser

PASSWORD = "Ziel-Kennwort-123"  # noqa: S105 - Testkonto der eigenen, frischen Datenbank


def _shot(page: Page, name: str, mark: Locator) -> None:
    """Every state in light and dark, on a desktop and on a 390 px phone; `mark` is outlined."""
    shots = os.environ.get("THERMOCTL_SHOTS_DIR")
    if not shots:
        return
    os.makedirs(shots, exist_ok=True)
    before = page.viewport_size
    assert before is not None
    outline = "(node, value) => { node.style.outline = value; node.style.outlineOffset = '3px'; }"
    mark.evaluate(outline, "3px solid #e8590c")
    for width, height in ((1280, 720), (390, 844)):
        page.set_viewport_size({"width": width, "height": height})
        for scheme in ("light", "dark"):
            page.emulate_media(color_scheme=scheme)
            mark.evaluate("node => node.scrollIntoView({block: 'center'})")
            page.wait_for_timeout(250)
            page.screenshot(path=f"{shots}/{name}-{scheme}-{width}.png", animations="disabled")
    page.emulate_media(color_scheme="light")
    page.set_viewport_size(before)
    mark.evaluate(outline, "")


def test_a_browser_signed_in_before_the_lock_stays_signed_out_after_the_unlock(
    admin_page: Page, browser: Browser, live_server: LiveServer
) -> None:
    with live_server.session() as session:
        seed.create_login_tenant_user(session, "mieterin", PASSWORD, [("zone.read", None)])
        session.commit()
    theirs = browser.new_context(base_url=live_server.base_url, color_scheme="light")
    other = theirs.new_page()
    sign_in(other, "/login", "mieterin", PASSWORD)
    expect(other.get_by_role("heading", level=1)).to_be_visible()
    _shot(other, "2a-vor-dem-sperren-angemeldet", other.get_by_role("heading", level=1))

    admin_page.goto("/app/personen/rechte")
    row = admin_page.locator('[data-testid="user-row"][data-username="mieterin"]')
    row.get_by_role("button", name="Sperren: mieterin").click()
    dialog = admin_page.get_by_role("alertdialog").or_(admin_page.get_by_role("dialog"))
    expect(dialog).to_contain_text("Passkeys")
    _shot(admin_page, "1-konto-sperren", dialog)
    dialog.get_by_role("button", name="Sperren").click()
    expect(row).to_contain_text("gesperrt")
    row.get_by_role("button", name="Aktivieren: mieterin").click()
    expect(row.get_by_role("button", name="Sperren: mieterin")).to_be_visible()

    other.goto("/app")
    signed_out = other.get_by_role("heading", name="Anmelden")
    expect(signed_out).to_be_visible()
    _shot(other, "2b-nach-dem-entsperren-abgemeldet", signed_out)
    sign_in(other, "/login", "mieterin", PASSWORD)
    theirs.close()


def test_a_device_that_moved_to_another_room_can_no_longer_be_added(
    browser: Browser, live_server: LiveServer
) -> None:
    """Der Raumverwalter hat die Seite noch offen, während der Fühler in einen Raum kommt, den
    er nicht sieht: Seine Auswahl nennt ihn noch, der Server kennt ihn für ihn nicht mehr."""
    with live_server.session() as session:
        mine, foreign = seed.create_bare_zone(session, "wohnung"), seed.create_bare_zone(
            session, "nachbar"
        )
        sensor = seed.create_temperature_device(session, "wanderfuehler")
        seed.create_login_user(
            session, "raumverwalter", PASSWORD,
            [(code, mine.id) for code in ("zone.read", "device.read", "device.manage")],
        )
        session.commit()
        sensor_id, foreign_id, mine_id = sensor.id, foreign.id, mine.id
    context = browser.new_context(base_url=live_server.base_url, color_scheme="light")
    page = context.new_page()
    sign_in(page, "/login", "raumverwalter", PASSWORD)
    page.goto("/app/geraete/karte?tab=liste")
    first, second = page.locator("main form select").nth(0), page.locator("main form select").nth(1)
    first.select_option(f"dev-{sensor_id}-temperature")
    second.select_option(zone_port_id(mine_id, "temperature_source"))
    _shot(page, "3a-auswahl-vor-dem-verbinden", first)

    with live_server.session() as session:
        zone, device = session.get(Zone, foreign_id), session.get(Device, sensor_id)
        assert zone is not None and device is not None
        zone_mit_fuehler(session, zone, device)
        session.commit()

    page.locator("main form button[type=submit]").click()
    refused = page.get_by_text("Anschluss nicht gefunden.").first
    expect(refused).to_be_visible()
    expect(page.get_by_test_id("connection-row")).to_have_count(0)
    _shot(page, "3b-fremdes-geraet-abgelehnt", refused)
    context.close()


def test_ending_an_override_at_the_wall_tablet_is_in_the_change_log(
    admin_page: Page, browser: Browser, live_server: LiveServer
) -> None:
    with live_server.session() as session:
        zone = seed.create_constant_schedule_zone(session, "flur")
        admin = session.scalar(select(User).where(User.username == live_server.admin_username))
        assert admin is not None
        _token, plaintext = issue_kiosk_token(
            session, admin, "Tablet im Flur", [zone.id], control_allowed=True, expires_at=None
        )
        session.commit()
        zone_id, zone_name = zone.id, zone.display_name
    context = browser.new_context(base_url=live_server.base_url, color_scheme="light")
    tablet = context.new_page()
    tablet.goto(f"/kiosk/{plaintext}")
    expect(tablet.get_by_text(zone_name).first).to_be_visible()
    # Die Übersteuerung kommt aus der Verwaltung, beendet wird sie am Tablet.
    with live_server.session() as session:
        found = session.get(Zone, zone_id)
        assert found is not None
        create_override(session, found, Decimal("23.5"), None, source="web")
        session.commit()
    tablet.reload()
    cancel = tablet.get_by_role("button", name="Übersteuerung aufheben")
    cancel.click()
    expect(cancel).to_have_count(0)
    context.close()

    admin_page.goto("/app/auswertung/ereignisse")
    entry = admin_page.get_by_test_id("changes-list").get_by_role("listitem").first
    expect(entry).to_contain_text(f"Übersteuerung der Zone „{zone_name}“ (23.5 °C) beendet")
    _shot(admin_page, "4-ende-im-protokoll", entry)
