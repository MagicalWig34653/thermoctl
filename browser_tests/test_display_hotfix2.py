"""SNZB-02UL, hotfix 2 (card 4214B981): the owner's real setup in a real browser.

The E-Ink display is the measuring source of its room; the sensor whose value it should show is in
no room. The source must be offered and saved. Since card 404D31D2 there is one way: the role is
given under "Geräte & Zuordnung", the source is chosen under "Bediengeräte".
Pictures only with `THERMOCTL_SHOT_DIR`.

Run: `pytest -c browser_tests/pytest.ini browser_tests/test_display_hotfix2.py`.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import pytest
from playwright.sync_api import Browser, expect
from sqlalchemy import delete, select

from browser_tests.live_server import LiveServer, _live_server
from browser_tests.seed import create_schedule_zone, create_temperature_device
from browser_tests.test_display_channel import _no_errors, _no_sideways_scroll, _open
from browser_tests.test_zigbee_map import Scheme, _shot
from tests.helpers import zone_mit_fuehler
from tests.test_display_channel_snzb02ul import _snzb
from thermoctl.db.models.device import ControllerChannel, ZoneDevice
from thermoctl.db.models.lookup import DeviceRole

pytestmark = pytest.mark.browser


@dataclass(frozen=True)
class Seeded:
    server: LiveServer
    free_sensor_id: int
    display_id: int


@pytest.fixture(scope="module")
def seeded() -> Iterator[Seeded]:
    with contextmanager(_live_server)("") as server:
        with server.session() as db:
            zone = create_schedule_zone(db, "Bad")
            display = _snzb(db, "Sonoff Display")
            zone_mit_fuehler(db, zone, display)  # Display ist Messquelle des Bads
            free = create_temperature_device(db, "Aqara Flur")  # in keinem Raum
            role = db.scalar(select(DeviceRole.id).where(DeviceRole.code == "controller"))
            db.add(ZoneDevice(zone_id=zone.id, device_id=display.id, device_role_id=role))
            db.commit()
            yield Seeded(server, free.id, display.id)


@pytest.mark.parametrize(
    ("scheme", "width"), [("light", 1280), ("dark", 1280), ("light", 390), ("dark", 390)]
)
def test_admin_docks_a_free_sensor_to_the_display_that_measures_the_room(
    browser: Browser, seeded: Seeded, scheme: Scheme, width: int
) -> None:
    server = seeded.server
    with server.session() as db:
        db.execute(
            delete(ControllerChannel).where(ControllerChannel.device_id == seeded.display_id)
        )
        db.commit()
    page = _open(browser, server, scheme, width)
    page.goto("/app/geraete/bediengeraete")
    block = page.locator('[data-testid="channel-write"][data-property="remote_temperature"]')
    block.get_by_role("combobox", name="Quelle", exact=True).select_option("sensor_temperature")
    block.get_by_role("combobox", name="Quellgerät", exact=True).select_option(
        str(seeded.free_sensor_id)
    )
    block.get_by_role("button", name="Speichern", exact=True).click()
    expect(block.get_by_test_id("display-status")).to_have_count(1, timeout=20_000)
    expect(page.get_by_text("Quellgerät nicht gefunden")).to_have_count(0)
    _no_sideways_scroll(page)
    _shot(
        page, scheme, width, "snzb02ul-h2-erfolg-freier-fuehler",
        "Bediengeräte, als Admin: Das Display zeigt die Temperatur von „Aqara Flur“ "
        "(in keinem Raum)",
        block, block="center",
    )
    with server.session() as db:
        channels = db.scalars(
            select(ControllerChannel).where(ControllerChannel.device_id == seeded.display_id)
        ).all()
        assert [(c.property_name, c.source_device_id) for c in channels] == [
            ("remote_temperature", seeded.free_sensor_id)
        ]
    # The map only shows, so a working feed is removed here too.
    block.get_by_role("button", name="Kanal entfernen").click()
    page.get_by_role("dialog").get_by_role("button", name="Kanal entfernen").click()
    expect(block.get_by_role("button", name="Kanal entfernen")).to_have_count(0)
    with server.session() as db:
        assert db.scalars(
            select(ControllerChannel).where(ControllerChannel.device_id == seeded.display_id)
        ).all() == []
    _no_errors(page)
