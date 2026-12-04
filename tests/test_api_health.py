"""`GET /api/v1/health` (Karte 0DC50CB8): Betriebszustand für die Fernüberwachung.

Der Endpunkt ist für ein Token mit genau einem Recht (`health.read`) gedacht. Er gibt
Betriebsdaten aus, nie Temperaturen, Sollwerte, Zeitpläne oder Gerätenamen.
"""

import json
from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

import thermoctl
from tests.helpers import (
    create_device,
    create_device_command,
    create_device_state,
    create_settings,
    create_shadow_decision,
    create_zone,
    create_zone_state,
    sensor_status_of,
    source,
    user_with_permissions,
    zone_mit_fuehler,
)
from thermoctl.db.base import utcnow
from thermoctl.db.models.device import Device, ZoneDevice
from thermoctl.db.models.lookup import DeviceRole
from thermoctl.db.models.measurement import DeviceHealth
from thermoctl.domain.authz import PERMISSION_AREAS
from thermoctl.domain.credentials.tokens import issue_token

URL = "/api/v1/health"
Issue = Callable[..., dict[str, str]]


@pytest.fixture
def issue(session: Session) -> Issue:
    source(session, "api")
    counter = 0

    def _issue(*permissions: tuple[str, int | None]) -> dict[str, str]:
        nonlocal counter
        counter += 1
        owner = user_with_permissions(session, f"health-{counter}", list(permissions))
        _token, plaintext = issue_token(
            session, owner, f"health-{counter}", list(permissions), None
        )
        return {"Authorization": f"Bearer {plaintext}"}

    return _issue


def _fetch(client, issue: Issue) -> dict:
    response = client.get(URL, headers=issue(("health.read", None)))
    assert response.status_code == 200, response.text
    return response.json()


def _assign(session: Session, zone, device: Device) -> None:
    role = session.scalars(select(DeviceRole)).first()
    if role is None:
        role = DeviceRole(code="actuator", label="Aktor")
        session.add(role)
        session.flush()
    session.add(ZoneDevice(zone_id=zone.id, device_id=device.id, device_role_id=role.id))
    session.flush()


def _zigbee(session: Session, external_id: str, battery: str | None, lqi: int | None) -> Device:
    device = create_device(session, external_id)
    state = create_device_state(session, device)
    state.last_payload_at = utcnow()
    state.battery_percent = None if battery is None else Decimal(battery)
    state.link_quality = lqi
    session.flush()
    return device


def test_without_token_is_401(client, session: Session) -> None:
    assert client.get(URL).status_code == 401


@pytest.mark.parametrize("code", ["zone.read", "device.read", "setting.manage"])
def test_other_permissions_do_not_grant_health(client, issue: Issue, code: str) -> None:
    response = client.get(URL, headers=issue((code, None)))
    assert response.status_code == 403
    assert "health.read" in response.json()["detail"]


def test_health_read_opens_nothing_else(client, session: Session, issue: Issue) -> None:
    create_zone(session, "bad")
    headers = issue(("health.read", None))
    assert client.get("/api/v1/zones", headers=headers).json() == []
    assert client.get("/api/v1/devices", headers=headers).status_code == 403
    assert client.get("/api/v1/control", headers=headers).status_code == 403


def test_empty_installation_reports_unknowns_not_made_up_values(
    client, session: Session, issue: Issue
) -> None:
    create_settings(session)
    assert _fetch(client, issue) == {
        "version": thermoctl.__version__,
        "mode": "dry_run",
        "control": {
            "last_decision": None,
            "zones": 0,
            "zones_with_heat_demand": 0,
            "zones_without_reading": 0,
        },
        "devices": {
            "zigbee_bridge": "unknown",
            "weakest_battery_percent": None,
            "worst_signal_quality": None,
            "silent_devices": 0,
            "per_device": [],
        },
        "open_faults": [],
    }


def test_armed_and_control_summary(client, session: Session, issue: Issue) -> None:
    settings = create_settings(session)
    settings.control_armed = True
    warm, cold, mute = (create_zone(session, name) for name in ("warm", "cold", "mute"))
    create_zone_state(session, warm)
    create_zone_state(session, cold)
    # `mute` has no state row at all: no reading either.
    older = create_shadow_decision(session, cold)
    older.would_heat = False
    newer = create_shadow_decision(session, cold)
    newer.decided_at = older.decided_at + timedelta(minutes=5)
    newer.would_heat = True
    heated_before = create_shadow_decision(session, warm)
    heated_before.would_heat = True
    now_off = create_shadow_decision(session, warm)
    now_off.decided_at = heated_before.decided_at + timedelta(minutes=1)
    session.flush()
    assert mute.id

    body = _fetch(client, issue)

    assert body["mode"] == "armed"
    assert body["control"] == {
        "last_decision": "2026-08-29T08:05:00Z",
        "zones": 3,
        "zones_with_heat_demand": 1,
        "zones_without_reading": 1,
    }


def test_device_summary_scales_lqi_and_counts_silent(
    client, session: Session, issue: Issue
) -> None:
    create_settings(session)
    _zigbee(session, "0x00124b0000000001", "62", 255)
    _zigbee(session, "0x00124b0000000002", "17", 51)
    _zigbee(session, "Küchenfühler", "90", 200)
    silent = _zigbee(session, "0x00124b0000000003", None, None)
    row = session.get(DeviceHealth, silent.id)
    assert row is not None
    row.last_payload_at = utcnow() - timedelta(days=2)
    disabled = _zigbee(session, "0x00124b0000000004", "1", 1)
    disabled.is_enabled = False
    session.flush()

    devices = _fetch(client, issue)["devices"]

    assert devices["weakest_battery_percent"] == 17
    assert devices["worst_signal_quality"] == 20
    assert devices["silent_devices"] == 1
    # Only Zigbee addresses leave the installation, never a free-text name.
    assert devices["per_device"] == [
        {"device_id": "0x00124b0000000001", "battery_percent": 62, "signal_quality": 100},
        {"device_id": "0x00124b0000000002", "battery_percent": 17, "signal_quality": 20},
    ]


@pytest.mark.parametrize(("reachable", "expected"), [(True, "connected"), (False, "disconnected")])
def test_bridge_state_and_bridge_fault(
    client, session: Session, issue: Issue, reachable: bool, expected: str
) -> None:
    create_settings(session)
    client.app.state.bridge_reachable = reachable
    client.app.state.bridge_down_since = None if reachable else utcnow() - timedelta(hours=3)

    body = _fetch(client, issue)

    assert body["devices"]["zigbee_bridge"] == expected
    assert [fault["kind"] for fault in body["open_faults"]] == (
        [] if reachable else ["bridge_fault"]
    )


def test_stale_sensor_is_an_open_fault_without_any_temperature(
    client, session: Session, issue: Issue
) -> None:
    create_settings(session)
    zone = create_zone(session, "bad")
    zone_mit_fuehler(session, zone, create_device(session, "fuehler"))
    state = create_zone_state(session, zone)
    state.sensor_status_id = sensor_status_of(session, "veraltet").id
    state.temperature_c = Decimal("19.37")
    state.measured_at = utcnow() - timedelta(hours=5)
    session.flush()

    body = _fetch(client, issue)

    assert body["control"]["zones_without_reading"] == 1
    [fault] = body["open_faults"]
    assert (fault["kind"], fault["zone"]) == ("sensor_fault", zone.display_name)
    assert fault["since"].endswith("Z")
    assert "19.37" not in json.dumps(body)
    assert "fuehler" not in json.dumps(body)


def test_command_failure_since_first_failure_of_the_running_streak(
    client, session: Session, issue: Issue
) -> None:
    create_settings(session)
    zone = create_zone(session, "flur")
    broken = create_device(session, "relais-a")
    fixed = create_device(session, "relais-b")
    disabled = create_device(session, "relais-c")
    unassigned = create_device(session, "relais-d")
    for device in (broken, fixed, disabled):
        _assign(session, zone, device)
    disabled.is_enabled = False
    base = utcnow().replace(microsecond=0) - timedelta(hours=6)
    for minute, device, outcome in (
        (0, broken, "failed"),
        (1, broken, "executed"),
        (2, broken, "failed"),
        (3, broken, "failed"),
        (4, broken, "suppressed"),
        (0, fixed, "failed"),
        (5, fixed, "executed"),
        # No further command will ever end these runs, so they are not open faults.
        (0, disabled, "failed"),
        (0, unassigned, "failed"),
    ):
        create_device_command(
            session, zone, device, at=base + timedelta(minutes=minute), outcome_code=outcome
        )

    faults = _fetch(client, issue)["open_faults"]

    assert faults == [
        {
            "kind": "command_failure",
            "since": (base + timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "zone": zone.name,
        }
    ]


def test_description_is_listed_for_token_and_group_pages() -> None:
    from thermoctl.db.models.lookup import PERMISSIONS
    from thermoctl.domain.authz import PERMISSION_AREAS

    assert PERMISSIONS[-1][0] == "health.read"
    assert PERMISSIONS[-1][2] is False
    assert any("health.read" in codes for _t, _h, codes in PERMISSION_AREAS)


def test_the_rights_area_of_health_read_says_that_it_only_reads() -> None:
    """The area's description is what the group and token pages show above the
    right; it must not read as if `health.read` switched anything."""
    description = next(d for _, d, codes in PERMISSION_AREAS if "health.read" in codes)

    assert "Fernüberwachung" in description
    assert "ändert nichts" in description
