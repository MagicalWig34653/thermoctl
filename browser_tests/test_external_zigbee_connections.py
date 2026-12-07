"""The external broker's outage is visible on the real Connections page."""

import socket
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from playwright.sync_api import Browser, expect

from browser_tests.conftest import sign_in
from browser_tests.live_server import LiveServer, _live_server
from thermoctl.db.base import utcnow
from thermoctl.services.ingest import process_message

pytestmark = pytest.mark.browser


@pytest.fixture(scope="module")
def disconnected_server() -> Iterator[LiveServer]:
    # The local socket reserves the port without accepting TCP connections.
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        with contextmanager(_live_server)(
            "",
            extra_env={
                "THERMOCTL_Z2M_EXTERNAL_HOST": "127.0.0.1",
                "THERMOCTL_Z2M_EXTERNAL_PORT": str(reserved.getsockname()[1]),
                "THERMOCTL_Z2M_EXTERNAL_BASE_TOPIC": "wohnung/zigbee",
                "THERMOCTL_Z2M_EXTERNAL_DEVICES": '["Thermometer"]',
                "THERMOCTL_Z2M_EXTERNAL_PASSWORD": "browsertest-secret",  # noqa: S105
            },
        ) as server:
            with server.session() as db:
                now = utcnow()
                process_message(
                    db,
                    "zigbee2mqtt/Thermometer",
                    b'{"temperature":21}',
                    base="zigbee2mqtt",
                    received_at=now,
                )
                process_message(
                    db,
                    "wohnung/zigbee/Thermometer",
                    b'{"temperature":22}',
                    base="wohnung/zigbee",
                    received_at=now,
                    device_names=("Thermometer",),
                    device_prefix="z2m-external/browser/",
                )
                db.commit()
            yield server


@pytest.mark.parametrize("color_scheme", ["light", "dark"])
def test_external_broker_outage_in_connections(
    browser: Browser,
    disconnected_server: LiveServer,
    color_scheme: str,
    tmp_path: Path,
) -> None:
    with browser.new_context(
        base_url=disconnected_server.base_url,
        color_scheme=color_scheme,
        viewport={"width": 1180, "height": 900},
    ) as context:
        page = context.new_page()
        sign_in(
            page,
            "/login",
            disconnected_server.admin_username,
            disconnected_server.admin_password,
        )
        page.goto("/app/system/verbindungen")
        card = page.get_by_test_id("interface-mqtt")
        expect(card.get_by_role("heading", name="Zigbee2MQTT (extern)")).to_be_visible()
        expect(card.get_by_text("Der externe MQTT-Broker ist nicht verbunden.")).to_be_visible()
        expect(card.locator("dd").filter(has_text="Nur lesen")).to_be_visible()
        devices_link = card.get_by_role("link", name="Geräte ansehen")
        expect(devices_link).to_be_visible()
        assert "browsertest-secret" not in card.inner_text()
        card.screenshot(path=tmp_path / f"zigbee-{color_scheme}.png")
        devices_link.click()
        devices = page.get_by_test_id("survey")
        expect(devices.get_by_text("Thermometer", exact=True)).to_be_visible()
        expect(devices.get_by_text("Thermometer (extern)", exact=True)).to_be_visible()
        devices.screenshot(path=tmp_path / f"zigbee-devices-{color_scheme}.png")
