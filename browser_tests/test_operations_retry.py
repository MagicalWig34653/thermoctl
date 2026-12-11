"""„Erneut versuchen“ auf den Einstellungsseiten: danach steht das Formular mit den Serverwerten da.

Die Regelvorgaben prüft `test_ux_states.py`; hier die drei anderen Seiten mit demselben Ablauf.
Alle gespeicherten Werte weichen von den Startwerten der Formulare ab -- ein leeres oder
nicht gefülltes Formular fiele sonst nicht auf.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from decimal import Decimal

import pytest
from playwright.sync_api import Page, expect

from browser_tests.conftest import LiveServer
from browser_tests.seed import create_temperature_device
from thermoctl.db.models.operations import Setting

pytestmark = pytest.mark.browser


@pytest.fixture(scope="module")
def sensor_id(live_server: LiveServer) -> int:
    with live_server.session() as session:
        sensor = create_temperature_device(session, "gartenfuehler")
        setting = session.get(Setting, 1)
        assert setting is not None
        setting.solar_forecast_enabled = True
        setting.solar_forecast_latitude = Decimal("52.520")
        setting.solar_forecast_longitude = Decimal("13.405")
        setting.default_solar_setback_max_k = Decimal("1.5")
        setting.solar_setback_lookahead_hours = 5
        setting.outdoor_temperature_source_device_id = sensor.id
        setting.notify_window_alarm = False
        session.commit()
        return int(sensor.id)


def _solar(page: Page, _sensor_id: int) -> None:
    expect(page.get_by_role("switch", name="Sonnenabsenkung nutzen")).to_be_checked()
    expect(page.locator("#solar-latitude")).to_have_value(re.compile(r"^52,520?$"))
    expect(page.locator("#solar-longitude")).to_have_value(re.compile(r"^13,405$"))
    expect(page.locator("#solar-default_solar_setback_max_k")).to_have_value("1,5")
    expect(page.locator("#solar-solar_setback_lookahead_hours")).to_have_value("5")
    expect(page.get_by_role("button", name="Aktivierung speichern")).to_be_disabled()


def _outdoor(page: Page, sensor_id: int) -> None:
    expect(page.locator("#outdoor-device_id")).to_have_value(str(sensor_id))
    expect(page.get_by_role("button", name="Außenfühler speichern")).to_be_disabled()


def _notifications(page: Page, _sensor_id: int) -> None:
    expect(page.get_by_role("switch", name="Sensorstörungen")).to_be_checked()
    expect(page.get_by_role("switch", name="Fenster-Alarm")).not_to_be_checked()
    expect(page.get_by_role("button", name="Meldungen speichern")).to_be_disabled()


@pytest.mark.parametrize(
    ("path", "filled"),
    [
        ("/app/heizung/sonne", _solar),
        ("/app/heizung/aussenfuehler", _outdoor),
        ("/app/system/meldungen", _notifications),
    ],
    ids=["sonnenabsenkung", "aussenfuehler", "meldungen"],
)
def test_retry_after_failed_load_shows_the_filled_form(
    admin_page: Page, sensor_id: int, path: str, filled: Callable[[Page, int], None]
) -> None:
    errors: list[str] = []
    admin_page.on("pageerror", lambda error: errors.append(str(error)))
    admin_page.route(
        "**/ui-api/settings",
        lambda route: route.fulfill(
            status=500, content_type="text/plain", body="Internal Server Error"
        ),
    )
    admin_page.goto(path)
    state = admin_page.get_by_test_id("error-state")
    expect(state).to_contain_text("Auf dem Server ist etwas schiefgegangen")

    admin_page.unroute("**/ui-api/settings")
    state.get_by_role("button", name="Erneut versuchen").click()

    expect(admin_page.get_by_test_id("error-state")).to_have_count(0)
    filled(admin_page, sensor_id)
    assert errors == []
