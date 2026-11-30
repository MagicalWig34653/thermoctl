"""Welche Funktionen eine Integration (zuerst: Matter) zeigt -- Katalog, Wirksamkeit,
Verfügbarkeit, Speichern und die Konfiguration für die Bridge (Karte 1A130808)."""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.helpers import (
    capability,
    create_device,
    create_settings,
    create_user,
    create_zone,
    role,
    source,
    zone_mit_fuehler,
)
from thermoctl.db.models.device import ZoneDevice
from thermoctl.db.models.integration_function import IntegrationFunction, IntegrationFunctionZone
from thermoctl.db.models.operations import AuditEvent
from thermoctl.domain import integration_functions as functions
from thermoctl.domain.principal import Principal

ROOM_DEFAULTS = ["thermostat", "window_contact"]


_USER: list[int] = []


@pytest.fixture(autouse=True)
def _actor(session: Session) -> None:
    _USER[:] = [create_user(session, "matter-admin").id]


def _principal() -> Principal:
    return Principal(user_id=_USER[0], token_id=None, grants=frozenset())


def _set(session: Session, code: str, zone_id: int | None, enabled: bool | None) -> None:
    functions.set_function(session, _principal(), "matter", code, zone_id, enabled)


def _state(session: Session, code: str) -> functions.FunctionState:
    return next(f for f in functions.overview(session, "matter").functions if f.code == code)


def test_catalog_codes_levels_and_defaults() -> None:
    catalog = functions.CATALOGS["matter"]
    assert [(f.code, f.level, f.default) for f in catalog.functions] == [
        ("thermostat", "room", True),
        ("window_contact", "room", True),
        ("temperature", "room", False),
        ("boost", "room", False),
        ("sensor_fault", "room", False),
        ("window_alarm", "room", False),
        ("outdoor_temperature", "plant", True),
        ("armed", "plant", False),
    ]
    assert all(f.label and f.reason for f in catalog.fixed)
    assert [f.code for f in catalog.fixed] == [
        "operating_mode", "setpoints_parameters", "timestamps", "vacation", "texts",
    ]


def test_effective_value_is_room_then_plant_then_default(session: Session) -> None:
    source(session, "web")
    bad = create_zone(session, "bad")
    flur = create_zone(session, "flur")

    def values() -> list[tuple[bool, bool | None]]:
        return [(z.enabled, z.override) for z in _state(session, "boost").zones]

    assert values() == [(False, None), (False, None)]
    _set(session, "boost", None, True)
    assert values() == [(True, None), (True, None)]
    assert _state(session, "boost").enabled and _state(session, "boost").custom
    _set(session, "boost", flur.id, False)
    assert values() == [(True, None), (False, False)]
    _set(session, "boost", None, False)
    _set(session, "boost", bad.id, True)
    assert values() == [(True, True), (False, False)]
    # Zurücksetzen: Raum folgt wieder der Anlage, Anlage wieder der Vorgabe.
    _set(session, "boost", bad.id, None)
    _set(session, "boost", bad.id, None)
    assert values() == [(False, None), (False, False)]
    _set(session, "boost", None, None)
    assert not _state(session, "boost").custom
    assert session.scalars(select(IntegrationFunction)).all() == []


def test_changing_a_value_twice_keeps_one_row(session: Session) -> None:
    source(session, "web")
    zone = create_zone(session, "bad")
    for enabled in (True, False, True):
        _set(session, "temperature", None, enabled)
        _set(session, "temperature", zone.id, enabled)
    assert len(session.scalars(select(IntegrationFunction)).all()) == 1
    assert len(session.scalars(select(IntegrationFunctionZone)).all()) == 1


def test_change_is_audited(session: Session) -> None:
    source(session, "web")
    zone = create_zone(session, "bad")
    _set(session, "boost", None, True)
    _set(session, "boost", zone.id, False)
    _set(session, "boost", zone.id, None)
    events = session.scalars(select(AuditEvent).order_by(AuditEvent.id)).all()
    assert [(e.action, e.object_type, e.object_id) for e in events] == [
        ("matter.functions", "matter", None),
        ("matter.functions", "matter", str(zone.id)),
        ("matter.functions", "matter", str(zone.id)),
    ]
    assert "Boost" in events[0].summary and "alle Räume" in events[0].summary
    assert "Bad" in events[1].summary and "aus" in events[1].summary
    assert "Standard" in events[2].summary


def test_window_contact_needs_detection_and_no_real_contact(session: Session) -> None:
    source(session, "web")
    without = create_zone(session, "ohne")
    inferred = create_zone(session, "sturz")
    contact = create_zone(session, "kontakt")
    capability(session, "temperature")
    zone_mit_fuehler(session, inferred, create_device(session, "fuehler"))
    inferred.window_temp_drop_detection_enabled = True
    contact.window_temp_drop_detection_enabled = True
    device = create_device(session, "fenster")
    session.add(ZoneDevice(
        zone_id=contact.id, device_id=device.id,
        device_role_id=role(session, "window_contact").id,
    ))
    session.flush()

    states = {z.zone_id: z for z in _state(session, "window_contact").zones}

    assert states[inferred.id].available and states[inferred.id].reason is None
    assert not states[without.id].available
    assert "Temperatursturz" in (states[without.id].reason or "")
    assert not states[contact.id].available
    assert "Fensterkontakt" in (states[contact.id].reason or "")
    assert _state(session, "window_contact").available
    config = functions.published_config(session, "matter")
    assert config["zones"][str(inferred.id)] == ROOM_DEFAULTS
    assert config["zones"][str(without.id)] == ["thermostat"]
    assert config["zones"][str(contact.id)] == ["thermostat"]
    # Nicht verfügbar: weder ein- noch ausschaltbar, Zurücksetzen bleibt erlaubt.
    for enabled in (True, False):
        with pytest.raises(functions.FunctionUnavailable):
            _set(session, "window_contact", without.id, enabled)
    _set(session, "window_contact", without.id, None)
    # Der Anlagenwert bleibt einstellbar; er wirkt, sobald ein Raum die Funktion kann.
    _set(session, "window_contact", None, False)
    assert functions.published_config(session, "matter")["zones"][str(inferred.id)] == [
        "thermostat"
    ]


def test_outdoor_temperature_needs_a_source(session: Session) -> None:
    source(session, "web")
    row = create_settings(session)
    state = _state(session, "outdoor_temperature")
    assert state.enabled and not state.available and state.zones == []
    assert "Außentemperatur" in (state.reason or "")
    assert functions.published_config(session, "matter")["plant"] == []
    with pytest.raises(functions.FunctionUnavailable):
        _set(session, "outdoor_temperature", None, False)
    row.outdoor_temperature_source_device_id = create_device(session, "wetter").id
    session.flush()
    assert _state(session, "outdoor_temperature").available
    _set(session, "armed", None, True)
    assert functions.published_config(session, "matter")["plant"] == [
        "armed", "outdoor_temperature",
    ]
    _set(session, "outdoor_temperature", None, False)
    assert functions.published_config(session, "matter")["plant"] == ["armed"]


def test_without_a_settings_row_nothing_outdoor_is_available(session: Session) -> None:
    assert not _state(session, "outdoor_temperature").available


def test_config_lists_every_zone_with_sorted_codes(session: Session) -> None:
    source(session, "web")
    assert functions.published_config(session, "matter") == {
        "version": 1, "zones": {}, "plant": [],
    }
    first = create_zone(session, "a")
    second = create_zone(session, "b")
    _set(session, "thermostat", second.id, False)
    _set(session, "temperature", first.id, True)
    _set(session, "boost", first.id, True)
    config = functions.published_config(session, "matter")
    assert config["zones"] == {
        str(first.id): ["boost", "temperature", "thermostat"], str(second.id): [],
    }
    assert list(config["zones"]) == [str(first.id), str(second.id)]

    session.delete(first)
    session.flush()
    assert functions.published_config(session, "matter")["zones"] == {str(second.id): []}


@pytest.mark.parametrize(
    ("code", "zone", "enabled", "error"),
    [
        ("gibtsnicht", False, True, functions.UnknownFunction),
        ("operating_mode", False, True, functions.NotSwitchable),
        ("armed", True, True, functions.WrongLevel),
        ("armed", True, None, functions.WrongLevel),
    ],
)
def test_invalid_changes_are_refused(
    session: Session, code: str, zone: bool, enabled: bool | None, error: type[Exception],
) -> None:
    source(session, "web")
    zone_id = create_zone(session, "bad").id if zone else None
    with pytest.raises(error):
        _set(session, code, zone_id, enabled)
    assert session.scalars(select(AuditEvent)).all() == []


def test_unknown_zone_is_refused(session: Session) -> None:
    with pytest.raises(functions.UnknownZone):
        _set(session, "boost", 999, True)


def test_unknown_integration_is_refused(session: Session) -> None:
    with pytest.raises(functions.UnknownFunction):
        functions.set_function(session, _principal(), "fax", "boost", None, True)


def test_deleting_a_zone_removes_its_overrides(session: Session) -> None:
    source(session, "web")
    zone = create_zone(session, "weg")
    _set(session, "boost", zone.id, True)
    session.delete(zone)
    session.flush()
    session.expire_all()
    assert session.scalars(select(IntegrationFunctionZone)).all() == []


def test_a_row_for_a_removed_code_is_ignored(session: Session) -> None:
    """Ein Code aus einer neueren Fassung (nach einem Downgrade) stört nicht."""
    session.add(IntegrationFunction(integration="matter", function="zukunft", enabled=True))
    session.flush()
    assert functions.published_config(session, "matter")["plant"] == []


def test_virtual_window_contact_requires_a_room_temperature_source(session: Session) -> None:
    capability(session, "temperature")
    zone = create_zone(session, "bad")
    zone.window_temp_drop_detection_enabled = True
    state = _state(session, "window_contact").zones[0]
    assert not state.available and "Temperaturfühler" in (state.reason or "")
    assert functions.published_config(session, "matter")["zones"][str(zone.id)] == ["thermostat"]

    # Eine Zuordnung genügt, auch wenn der neue Fühler noch keine Messung gespeichert hat.
    zone_mit_fuehler(session, zone, create_device(session, "raumfuehler"))
    assert _state(session, "window_contact").zones[0].available
    assert functions.published_config(session, "matter")["zones"][str(zone.id)] == ROOM_DEFAULTS


def test_unchanged_override_does_not_add_an_audit_event(session: Session) -> None:
    source(session, "web")
    _set(session, "boost", None, None)
    _set(session, "boost", None, True)
    _set(session, "boost", None, True)
    events = session.scalars(select(AuditEvent)).all()
    assert len(events) == 1 and events[0].summary.endswith("ein")
