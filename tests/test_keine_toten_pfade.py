"""Kein Altsystem-Leser und keine nur von Tests benutzten Namen mehr (Karte A54CB744).

Das Altsystem ist abgelöst (STATUS.md); die Leser für alte Zeitpläne und alte MQTT-Topics
und ein paar Namen, die nur ihre eigenen Tests aufriefen, waren toter Ballast. Dieser Test
hält fest, dass sie nicht stillschweigend zurückkommen -- und dass die Sichtbarkeitsprüfung
für Räume in der Weboberfläche nur noch einmal existiert.
"""

import importlib
import importlib.util

import pytest

REMOVED_MODULES = [
    "thermoctl.domain.legacy_data",
    "thermoctl.domain.legacy_system",
]

REMOVED_NAMES = [
    ("thermoctl.domain.control_probe", "REJECTIONS"),
    ("thermoctl.web.forms", "password_form_error"),
    ("thermoctl.domain.mqtt_topics", "alle_topics"),
    ("thermoctl.domain.token_presets", "preset_permissions"),
    ("thermoctl.domain.sensor_failure_policy", "read_zone_policy"),
    ("thermoctl.domain.sensor_failure_policy", "ZonePolicy"),
    ("thermoctl.domain.sensor_failure_policy", "read_backup_offset"),
    # Karte D2460053
    ("thermoctl.domain.schedule", "time_of_day_in_minutes"),
    ("thermoctl.db.schema_state", "database_state"),
    ("thermoctl.domain.glossary", "load_glossary"),
    # Card 0DA41CCD
    ("thermoctl.domain.device_classes", "_THERMOSTAT_MODE"),
    ("thermoctl.db.models.credential", "API_TOKEN_SOURCES"),
    ("thermoctl.domain.fault", "state_row"),
]


@pytest.mark.parametrize("module", REMOVED_MODULES)
def test_legacy_reader_modules_are_gone(module: str) -> None:
    assert importlib.util.find_spec(module) is None


@pytest.mark.parametrize(("module", "name"), REMOVED_NAMES)
def test_names_used_only_by_tests_are_gone(module: str, name: str) -> None:
    assert not hasattr(importlib.import_module(module), name)


def test_the_schedule_api_shares_the_room_visibility_check() -> None:
    """Eine Sichtbarkeitsprüfung: die Zeitplan-Schnittstelle benutzt die der Räume."""
    rooms = importlib.import_module("thermoctl.web.ui_api_rooms")
    schedule = importlib.import_module("thermoctl.web.ui_api_schedule")

    assert not hasattr(schedule, "_visible")
    assert schedule.visible_zone_or_404 is rooms.visible_zone_or_404
