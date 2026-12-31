"""Betrieb & Freigaben: the suggested offset reads with a German comma and keeps its sign.

Screenshots with `THERMOCTL_SCREENSHOT_DIR`: the room card at desktop and 390 px, light and dark.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from playwright.sync_api import Browser, expect

from browser_tests.conftest import sign_in
from browser_tests.live_server import LiveServer
from browser_tests.seed import create_notbetrieb_zone
from tests.helpers import create_device
from thermoctl.db.models.sensor_failure import SensorFailureSourceComparison

pytestmark = pytest.mark.browser


@pytest.fixture(scope="module")
def room_id(live_server: LiveServer) -> int:
    now = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
    with live_server.session() as session:
        zone = create_notbetrieb_zone(session, "Wohnzimmer")
        for name, raw in (("Heizkörperventil Fenster", "20.75"), ("Heizkörperventil Tür", "19.25")):
            device = create_device(session, name)
            for day in range(1, 3):
                session.add(
                    SensorFailureSourceComparison(
                        zone_id=zone.id,
                        zone_name=zone.display_name,
                        device_id=device.id,
                        device_name=name,
                        measured_at=now - timedelta(days=day),
                        wall_probe_c=Decimal("20.0"),
                        raw_c=Decimal(raw),
                        corrected_c=Decimal(raw),
                        echo=False,
                        usable=True,
                    )
                )
        session.commit()
        return int(zone.id)


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1280, 390])
def test_suggested_offset_uses_a_decimal_comma(
    browser: Browser, live_server: LiveServer, room_id: int, width: int, scheme: str
) -> None:
    context = browser.new_context(
        base_url=live_server.base_url,
        viewport={"width": 1280, "height": 900},
        color_scheme="dark" if scheme == "dark" else "light",
    )
    try:
        page = context.new_page()
        sign_in(page, "/login", live_server.admin_username, live_server.admin_password)
        # Sign in wide: on a phone width the shared helper cannot see "Abmelden".
        page.set_viewport_size({"width": width, "height": 900})
        page.goto("/app/system/betrieb")
        card = page.get_by_test_id(f"emergency-{room_id}")
        lines = card.get_by_role("listitem").filter(has_text="Vergleichswerte")
        expect(lines).to_have_count(2)
        shots = os.environ.get("THERMOCTL_SCREENSHOT_DIR")
        if shots:
            os.makedirs(shots, exist_ok=True)
            page.get_by_test_id(f"decision-{room_id}").screenshot(
                path=f"{shots}/offset-{width}-{scheme}.png"
            )
        expect(lines.nth(0)).to_contain_text("vorgeschlagener Ausgleichswert ≈ +0,75 K")
        expect(lines.nth(1)).to_contain_text("vorgeschlagener Ausgleichswert ≈ -0,75 K")
    finally:
        context.close()
