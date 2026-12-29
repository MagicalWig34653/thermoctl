import json
from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from tests.helpers import (
    capability,
    command_outcome,
    create_device,
    create_device_state,
    create_settings,
    integration,
    operating_mode,
    role,
    sensor_status_of,
    source,
    user_with_permissions,
    zone_mit_fuehler,
)
from thermoctl.db.models.device import Device, DeviceCapabilityLink, ZoneDevice
from thermoctl.db.models.lookup import DeviceCapability
from thermoctl.db.models.state import DeviceCommand, ZoneState
from thermoctl.db.models.zone import Zone
from thermoctl.domain.credentials.tokens import issue_token


def _assign_switch_actuator(session: Session, zone_id: int) -> None:
    """The minimal assignment `pi_eligible()` accepts for a REST test zone."""
    device = Device(
        integration_id=integration(session).id,
        external_id=f"zone-{zone_id}-relais",
        display_name=f"zone-{zone_id}-relais",
    )
    session.add(device)
    session.flush()
    session.add(
        DeviceCapabilityLink(device_id=device.id, capability_id=capability(session, "switch").id)
    )
    session.add(
        ZoneDevice(
            zone_id=zone_id,
            device_id=device.id,
            device_role_id=role(session, "actuator").id,
            thermostat_mode="controlled",
        )
    )
    session.flush()


@pytest.fixture
def token_fuer(session: Session) -> Callable[[list[tuple[str, str | None]]], dict[str, str]]:
    kind = operating_mode(session)
    bad = Zone(id=1, name="bad", display_name="Bad", operating_mode_id=kind.id,
               sensor_failure_enabled=False)  # test baseline: emergency operation off
    others = Zone(id=2, name="andere", display_name="Andere", operating_mode_id=kind.id,
                  sensor_failure_enabled=False)
    session.add_all([bad, others])
    session.flush()
    source(session, "api")

    counter = 0

    def _token_fuer(permissions: list[tuple[str, str | None]]) -> dict[str, str]:
        nonlocal counter
        counter += 1
        aufgelöst = [(code, bad.id if zone == "bad" else None) for code, zone in permissions]
        owner = user_with_permissions(session, f"api-{counter}", aufgelöst)
        _token, plaintext = issue_token(
            session, owner, f"test-{counter}", aufgelöst, None
        )
        return {"Authorization": f"Bearer {plaintext}"}

    return _token_fuer


def test_no_access_without_a_token(client) -> None:
    assert client.get("/api/v1/zones").status_code == 401


def test_an_invalid_token_is_refused(client) -> None:
    response = client.get("/api/v1/zones", headers={"Authorization": "Bearer tctl_x_y"})
    assert response.status_code == 401


def test_a_token_sees_only_the_zones_it_is_allowed(client, token_fuer) -> None:
    """visible_zones must work here too -- otherwise the API leaks what the UI hides."""
    head = token_fuer([("zone.read", "bad")])
    names = [z["name"] for z in client.get("/api/v1/zones", headers=head).json()]
    assert names == ["bad"]


def test_access_to_a_foreign_zone_yields_404(client, token_fuer) -> None:
    """404, not 403: a 403 would reveal that the zone exists."""
    head = token_fuer([("zone.read", "bad")])
    assert client.get("/api/v1/zones/2", headers=head).status_code == 404


def test_the_device_list_needs_device_read(client, token_fuer) -> None:
    head = token_fuer([("zone.read", "bad")])
    assert client.get("/api/v1/devices", headers=head).status_code == 403


def test_the_device_list_reports_signs_of_life(client, token_fuer, session: Session) -> None:
    beispiele = json.loads(
        (Path(__file__).parent / "sample_data/installation-examples.json").read_text("utf-8")
    )
    device = create_device(session, beispiele["geraete"][2])
    zone_mit_fuehler(session, session.get(Zone, 1), device)
    session.add(
        ZoneDevice(
            zone_id=2,
            device_id=device.id,
            device_role_id=role(session, "controller").id,
        )
    )
    capability = DeviceCapability(code="temperature", label="Temperaturmessung")
    session.add(capability)
    session.flush()
    session.add(DeviceCapabilityLink(device_id=device.id, capability_id=capability.id))
    state = create_device_state(session, device)
    state.availability = "online"
    session.flush()
    head = token_fuer([("device.read", None)])

    response = client.get("/api/v1/devices", headers=head)

    assert response.status_code == 200
    assert response.json()[0]["external_id"] == beispiele["geraete"][2]
    assert response.json()[0]["availability"] == "online"
    assert response.json()[0]["capabilities"] == ["temperature"]
    assert response.json()[0]["zones"] == ["andere", "bad"]


def _befehl(
    session: Session,
    *,
    device_name: str = "geraet",
    zone_name: str = "bad",
    at: datetime = datetime(2026, 8, 15, 12, 0, 0),
    outcome_code: str = "executed",
) -> DeviceCommand:
    entry = DeviceCommand(
        sent_at=at,
        source_id=source(session, "system").id,
        zone_id=None,
        zone_name=zone_name,
        device_id=None,
        device_name=device_name,
        command="setpoint",
        payload='{"occupied_heating_setpoint": 21.0}',
        outcome_id=command_outcome(session, outcome_code).id,
        error=None,
        reason="Zeitplan",
    )
    session.add(entry)
    session.flush()
    return entry


def test_device_commands_needs_audit_read(client, token_fuer) -> None:
    head = token_fuer([("zone.read", None)])
    assert client.get("/api/v1/device-commands", headers=head).status_code == 403


def test_device_commands_lists_with_an_explicit_utc_offset(
    client, token_fuer, session: Session
) -> None:
    """`sent_at` must be unambiguous -- see CLAUDE.md and `docs/api.md`."""
    _befehl(session)
    head = token_fuer([("audit.read", None)])

    response = client.get("/api/v1/device-commands", headers=head)

    assert response.status_code == 200
    entry = response.json()[0]
    assert entry["sent_at"] == "2026-08-15T12:00:00Z"
    assert entry["outcome"] == "executed"
    assert entry["device"] == "geraet"
    assert entry["zone"] == "bad"


def test_device_commands_zone_filter_matches_the_name_snapshot(
    client, token_fuer, session: Session
) -> None:
    _befehl(session, device_name="im-filter", zone_name="bad")
    _befehl(session, device_name="außerhalb", zone_name="andere")
    head = token_fuer([("audit.read", None)])

    response = client.get("/api/v1/device-commands?zone=bad", headers=head)

    devices = [entry["device"] for entry in response.json()]
    assert devices == ["im-filter"]


def test_device_commands_outcome_filter(client, token_fuer, session: Session) -> None:
    _befehl(session, device_name="ausgeführt", outcome_code="executed")
    _befehl(session, device_name="gescheitert", outcome_code="failed")
    head = token_fuer([("audit.read", None)])

    response = client.get("/api/v1/device-commands?outcome=failed", headers=head)

    devices = [entry["device"] for entry in response.json()]
    assert devices == ["gescheitert"]


def test_device_commands_date_range_filter(client, token_fuer, session: Session) -> None:
    _befehl(session, device_name="zu-alt", at=datetime(2026, 8, 1))
    _befehl(session, device_name="im-zeitraum", at=datetime(2026, 8, 15))
    _befehl(session, device_name="zu-neu", at=datetime(2026, 9, 1))
    head = token_fuer([("audit.read", None)])

    response = client.get(
        "/api/v1/device-commands"
        "?from_at=2026-08-10T00:00:00&to_at=2026-08-20T00:00:00",
        headers=head,
    )

    devices = [entry["device"] for entry in response.json()]
    assert devices == ["im-zeitraum"]


def test_device_commands_limit_out_of_bounds_is_rejected(
    client, token_fuer, session: Session
) -> None:
    _befehl(session)
    head = token_fuer([("audit.read", None)])

    response = client.get("/api/v1/device-commands?limit=0", headers=head)

    assert response.status_code == 422


def test_device_commands_respects_the_limit(client, token_fuer, session: Session) -> None:
    _befehl(session, device_name="eins", at=datetime(2026, 8, 15, 12, 0, 0))
    _befehl(session, device_name="zwei", at=datetime(2026, 8, 15, 13, 0, 0))
    head = token_fuer([("audit.read", None)])

    response = client.get("/api/v1/device-commands?limit=1", headers=head)

    assert len(response.json()) == 1
    assert response.json()[0]["device"] == "zwei"


def test_zone_state_is_readable_only_for_a_visible_zone(
    client, token_fuer, session: Session
) -> None:
    moment = datetime(2026, 8, 29, 8, 0)
    session.add_all(
        [
            ZoneState(
                zone_id=1,
                temperature_c=Decimal("19.75"),
                measured_at=moment,
                sensor_status_id=sensor_status_of(session).id,
                updated_at=moment,
            ),
            ZoneState(
                zone_id=2,
                temperature_c=Decimal("21.00"),
                measured_at=moment,
                sensor_status_id=sensor_status_of(session).id,
                updated_at=moment,
            ),
        ]
    )
    session.flush()
    head = token_fuer([("zone.read", "bad")])

    response = client.get("/api/v1/zones/1/state", headers=head)

    assert response.status_code == 200
    assert response.json()["temperature_c"] == "19.75"
    assert response.json()["sensor_status"] == "ok"
    assert client.get("/api/v1/zones/2/state", headers=head).status_code == 404


def test_a_visible_zone_without_state_yields_404(client, token_fuer) -> None:
    head = token_fuer([("zone.read", "bad")])
    assert client.get("/api/v1/zones/1/state", headers=head).status_code == 404


def test_overriding_without_the_permission_is_refused(client, token_fuer) -> None:
    head = token_fuer([("zone.read", "bad")])
    response = client.post("/api/v1/zones/1/override", headers=head,
                          json={"temperature_c": "22.0", "duration_minutes": 30})
    assert response.status_code == 403


def test_overriding_with_the_permission_creates_an_entry(client, token_fuer, session) -> None:
    from thermoctl.db.models.override import ZoneOverride

    head = token_fuer([("zone.read", "bad"), ("override.create", "bad")])
    response = client.post("/api/v1/zones/1/override", headers=head,
                          json={"temperature_c": "22.0", "duration_minutes": 30})
    assert response.status_code == 201
    entry = session.query(ZoneOverride).one()
    assert entry.ends_at is not None  # duration is computed at creation time
    assert entry.created_by_token_id is not None


def test_the_api_needs_no_csrf_token(client, token_fuer) -> None:
    """Token requests send no cookie and are therefore not CSRF-vulnerable."""
    head = token_fuer([("zone.read", "bad"), ("override.create", "bad")])
    response = client.post("/api/v1/zones/1/override", headers=head,
                          json={"temperature_c": "22.0", "duration_minutes": 30})
    assert response.status_code == 201


def test_the_token_hash_appears_in_no_response(client, token_fuer) -> None:
    head = token_fuer([("zone.read", "bad"), ("token.self", None)])
    assert "token_hash" not in client.get("/api/v1/me", headers=head).text


def test_me_without_the_permission_is_refused(client, token_fuer) -> None:
    """token.self is deliberately absent here -- viewing even your own token is a permission."""
    head = token_fuer([("zone.read", "bad")])
    response = client.get("/api/v1/me", headers=head)
    assert response.status_code == 403


def test_overriding_until_the_next_switch_without_a_schedule(client, token_fuer) -> None:
    """Without schedule points in the zone, the override stays open-ended."""
    head = token_fuer([("zone.read", "bad"), ("override.create", "bad")])
    response = client.post(
        "/api/v1/zones/1/override", headers=head,
        json={"temperature_c": "22.0", "until_next_switch": True},
    )
    assert response.status_code == 201
    assert response.json()["ends_at"] is None


def test_overriding_until_the_next_switch_with_a_schedule(client, token_fuer, session) -> None:
    from thermoctl.db.models.operations import Setting
    from thermoctl.db.models.schedule import SchedulePoint
    from thermoctl.db.models.zone import SetpointMode

    mode = SetpointMode(code="tag", name="Tag")
    session.add(mode)
    session.flush()
    session.add(SchedulePoint(zone_id=1, weekday=1, minute_of_day=0, setpoint_mode_id=mode.id))
    session.add(Setting(id=1, timezone="Europe/Berlin", frost_protection_mode_id=mode.id))
    session.flush()

    head = token_fuer([("zone.read", "bad"), ("override.create", "bad")])
    response = client.post(
        "/api/v1/zones/1/override", headers=head,
        json={"temperature_c": "22.0", "until_next_switch": True},
    )
    assert response.status_code == 201
    assert response.json()["ends_at"] is not None


def test_cancelling_an_override_without_the_permission_is_refused(client, token_fuer) -> None:
    head = token_fuer([("zone.read", "bad")])
    response = client.delete("/api/v1/zones/1/override", headers=head)
    assert response.status_code == 403


def test_cancelling_an_override_ends_the_active_one(client, token_fuer, session) -> None:
    from thermoctl.db.models.change_log import ChangeLog
    from thermoctl.db.models.lookup import ActorSource
    from thermoctl.db.models.override import ZoneOverride

    head = token_fuer([("zone.read", "bad"), ("override.create", "bad"),
                       ("override.cancel", "bad")])
    client.post("/api/v1/zones/1/override", headers=head,
               json={"temperature_c": "22.0", "duration_minutes": 30})
    response = client.delete("/api/v1/zones/1/override", headers=head)
    assert response.status_code == 204
    entry = session.query(ZoneOverride).one()
    assert entry.cancelled_at is not None
    logged = session.query(ChangeLog).one()
    assert (logged.change_type, logged.zone_id) == ("override_cancel", 1)
    assert logged.source_id == session.query(ActorSource.id).filter_by(code="api").scalar()
    assert logged.actor_token_id is not None and logged.actor_user_id is not None
    # Nothing is running any more: still 204, and nothing to log.
    assert client.delete("/api/v1/zones/1/override", headers=head).status_code == 204
    assert session.query(ChangeLog).count() == 1


def _zone_with_plan(session: Session) -> None:
    """Zone 1 gets day starting at 00:00 and night starting at 22:00, both with a setpoint."""
    from thermoctl.db.models.operations import Setting
    from thermoctl.db.models.schedule import SchedulePoint
    from thermoctl.db.models.zone import SetpointMode, ZoneSetpoint

    day = SetpointMode(code="tag", name="Tag")
    night = SetpointMode(code="nacht", name="Nacht")
    session.add_all([day, night])
    session.flush()
    session.add_all(
        [
            Setting(id=1, timezone="UTC", frost_protection_mode_id=day.id),
            SchedulePoint(zone_id=1, weekday=1, minute_of_day=0, setpoint_mode_id=day.id),
            SchedulePoint(zone_id=1, weekday=1, minute_of_day=1320, setpoint_mode_id=night.id),
            ZoneSetpoint(zone_id=1, setpoint_mode_id=day.id, temperature_c=Decimal("21.0")),
            ZoneSetpoint(zone_id=1, setpoint_mode_id=night.id, temperature_c=Decimal("18.0")),
        ]
    )
    session.flush()


def test_boost_needs_the_permission_to_override(client, token_fuer) -> None:
    """It *is* an override -- just one whose value the schedule determines."""
    head = token_fuer([("zone.read", "bad")])
    assert client.post("/api/v1/zones/1/boost", headers=head).status_code == 403


def test_boost_brings_the_next_switch_forward(client, token_fuer, session) -> None:
    from thermoctl.db.models.override import ZoneOverride

    _zone_with_plan(session)
    head = token_fuer([("zone.read", "bad"), ("override.create", "bad")])

    response = client.post("/api/v1/zones/1/boost", headers=head)

    assert response.status_code == 201
    data = response.json()
    # The mode is included: "18.0 °C until 22:00" does not say why.
    assert data["mode_code"] in ("tag", "nacht")
    assert data["gilt_bis"] is not None
    entry = session.query(ZoneOverride).one()
    # It ends at the switch it is bringing forward -- not at some arbitrary time.
    assert entry.ends_at is not None
    assert entry.ends_at.isoformat() == data["gilt_bis"]


def test_boost_without_a_schedule_says_why(client, token_fuer, session) -> None:
    """Counter-check: without a schedule there is nothing to bring forward, and that is
    not a server error."""
    from thermoctl.db.models.operations import Setting
    from thermoctl.db.models.zone import SetpointMode

    mode = SetpointMode(code="frost", name="Frost")
    session.add(mode)
    session.flush()
    session.add(Setting(id=1, timezone="UTC", frost_protection_mode_id=mode.id))
    session.flush()

    head = token_fuer([("zone.read", "bad"), ("override.create", "bad")])
    response = client.post("/api/v1/zones/1/boost", headers=head)

    assert response.status_code == 409
    assert "Zeitplan" in response.json()["detail"]


def _defaults(session: Session) -> None:
    """The global defaults that every zone inherits from."""
    from thermoctl.db.models.operations import Setting
    from thermoctl.db.models.zone import SetpointMode

    mode = SetpointMode(code="frost", name="Frost")
    session.add(mode)
    session.flush()
    session.add(Setting(id=1, timezone="UTC", frost_protection_mode_id=mode.id))
    session.flush()


def test_a_single_parameter_leaves_the_others_inherited(client, token_fuer, session) -> None:
    """Whoever wants to change only the hysteresis should not have to send all six.

    Doing so would pin down every inherited value as a zone-specific deviation --
    and a later change to the global default would then bypass this zone.
    """
    _defaults(session)
    head = token_fuer([("zone.read", "bad"), ("zone.manage", "bad")])

    response = client.put(
        "/api/v1/zones/1/parameters/hysteresis_k", headers=head, json={"value": "0.40"}
    )

    assert response.status_code == 200
    assert response.json()["hysteresis_k"] == "0.40"
    zone = session.get(Zone, 1)
    assert zone is not None
    assert zone.hysteresis_k == Decimal("0.40")
    assert zone.min_on_seconds is None, "an inherited value was pinned down"


def test_rest_reads_and_writes_valve_protection_parameters(client, token_fuer, session) -> None:
    _defaults(session)
    head = token_fuer([("zone.read", "bad"), ("zone.manage", "bad")])
    response = client.put(
        "/api/v1/zones/1/parameters", headers=head,
        json={"valve_protection_enabled": True,
              "valve_protection_interval_days": 14,
              "valve_protection_duration_minutes": 7},
    )
    assert response.status_code == 200
    assert response.json()["valve_protection_enabled"] is True
    assert response.json()["valve_protection_interval_days"] == 14
    assert response.json()["valve_protection_duration_minutes"] == 7


def test_rest_can_switch_pi_on_and_off_for_an_eligible_zone(client, token_fuer, session) -> None:
    """The bulk PUT and the single-value PUT both go through
    `domain.zone_settings.save_control_parameters`/`set_parameter` -- the same
    functions `test_pi_schema.py` already proves for MCP."""
    _defaults(session)
    _assign_switch_actuator(session, 1)
    head = token_fuer([("zone.read", "bad"), ("zone.manage", "bad")])

    response = client.put(
        "/api/v1/zones/1/parameters", headers=head,
        json={"pi_enabled": True, "pi_gain_per_k": "0.30",
              "pi_integral_time_minutes": 90, "pi_min_on_seconds": 90,
              "pi_min_off_seconds": 90},
    )
    assert response.status_code == 200
    assert response.json()["pi_enabled"] is True
    assert response.json()["pi_gain_per_k"] == "0.30"
    zone = session.get(Zone, 1)
    assert zone is not None
    assert zone.pi_enabled is True

    single = client.put(
        "/api/v1/zones/1/parameters/pi_enabled", headers=head, json={"value": "0"}
    )
    assert single.status_code == 200
    assert single.json()["pi_enabled"] is False
    assert zone.pi_enabled is False


def test_rest_refuses_pi_for_a_zone_without_a_switch_actuator(client, token_fuer, session) -> None:
    """Section 6 of the specification: rejected up front, not switched on and left
    to fall back silently."""
    _defaults(session)
    head = token_fuer([("zone.read", "bad"), ("zone.manage", "bad")])

    response = client.put(
        "/api/v1/zones/1/parameters", headers=head, json={"pi_enabled": True}
    )
    assert response.status_code == 422
    assert "PI-Regelung" in response.json()["detail"]
    zone = session.get(Zone, 1)
    assert zone is not None
    assert zone.pi_enabled is False


def test_rest_schema_rejects_a_pi_value_off_step(client, token_fuer, session) -> None:
    _defaults(session)
    _assign_switch_actuator(session, 1)
    head = token_fuer([("zone.read", "bad"), ("zone.manage", "bad")])

    response = client.put(
        "/api/v1/zones/1/parameters", headers=head, json={"pi_gain_per_k": "0.32"}
    )
    assert response.status_code == 422
    assert "Schritten" in response.json()["detail"]

    invalid = client.put(
        "/api/v1/zones/1/parameters", headers=head,
        json={"valve_protection_enabled": True,
              "valve_protection_interval_days": 1,
              "valve_protection_duration_minutes": 1441},
    )
    assert invalid.status_code == 422
    assert "nicht länger" in invalid.json()["detail"]


def test_rest_schema_rejects_valve_protection_values_above_the_domain_limits(
    client, token_fuer, session
) -> None:
    _defaults(session)
    head = token_fuer([("zone.read", "bad"), ("zone.manage", "bad")])

    for field, value in (
        ("valve_protection_interval_days", 3651),
        ("valve_protection_duration_minutes", 5_256_001),
    ):
        response = client.put(
            "/api/v1/zones/1/parameters", headers=head, json={field: value}
        )
        assert response.status_code == 422, field

    schema = client.get("/openapi.json").json()["components"]["schemas"][
        "WriteControlParameters"
    ]["properties"]
    assert schema["valve_protection_interval_days"]["maximum"] == 3650
    assert schema["valve_protection_duration_minutes"]["maximum"] == 5_256_000


def test_an_unknown_parameter_name_lists_the_valid_ones(client, token_fuer, session) -> None:
    _defaults(session)
    head = token_fuer([("zone.read", "bad"), ("zone.manage", "bad")])
    response = client.put(
        "/api/v1/zones/1/parameters/farbe", headers=head, json={"value": "1"}
    )
    assert response.status_code == 404
    assert "hysteresis_k" in response.json()["detail"]


def test_a_parameter_outside_the_limits_is_refused(client, token_fuer, session) -> None:
    """The limits live in the domain and apply the same way for every path."""
    _defaults(session)
    head = token_fuer([("zone.read", "bad"), ("zone.manage", "bad")])
    response = client.put(
        "/api/v1/zones/1/parameters/hysteresis_k", headers=head, json={"value": "99"}
    )
    assert response.status_code == 422
    zone = session.get(Zone, 1)
    assert zone is not None
    assert zone.hysteresis_k is None


def test_a_single_parameter_needs_zone_manage(client, token_fuer, session) -> None:
    _defaults(session)
    head = token_fuer([("zone.read", "bad")])
    response = client.put(
        "/api/v1/zones/1/parameters/hysteresis_k", headers=head, json={"value": "0.4"}
    )
    assert response.status_code == 403


# --- Vacation --------------------------------------------------------------------
#
# Plant-wide: unlike override, `vacation.manage` and `zone.read` here are granted with
# no zone (`token_fuer([("zone.read", None), ...])`), the same reasoning
# `domain.schedule.create_vacation`'s docstring gives for the permission itself.


def test_reading_the_vacation_needs_zone_read(client, token_fuer) -> None:
    head = token_fuer([("vacation.manage", None)])
    response = client.get("/api/v1/vacation", headers=head)
    assert response.status_code == 403


def test_reading_the_vacation_returns_null_when_none_is_set(client, token_fuer) -> None:
    head = token_fuer([("zone.read", None)])
    response = client.get("/api/v1/vacation", headers=head)
    assert response.status_code == 200
    assert response.json() is None


def test_creating_a_vacation_needs_the_permission(client, token_fuer, session) -> None:
    create_settings(session)
    head = token_fuer([("zone.read", None)])
    response = client.post(
        "/api/v1/vacation",
        headers=head,
        json={
            "start_date": "2030-08-01",
            "end_date": "2030-08-10",
            "setback_temperature_c": "15.0",
        },
    )
    assert response.status_code == 403


def test_creating_a_vacation_creates_an_entry(client, token_fuer, session) -> None:
    from thermoctl.db.models.vacation import Vacation

    create_settings(session)
    head = token_fuer([("zone.read", None), ("vacation.manage", None)])
    response = client.post(
        "/api/v1/vacation",
        headers=head,
        json={
            "start_date": "2030-08-01",
            "end_date": "2030-08-10",
            "setback_temperature_c": "15.0",
        },
    )
    assert response.status_code == 201
    body = response.json()
    assert body["setback_temperature_c"] == "15.0"
    assert body["cancelled_at"] is None
    entry = session.query(Vacation).one()
    assert entry.created_by_token_id is not None


def test_creating_a_vacation_rejects_an_end_before_the_start(
    client, token_fuer, session
) -> None:
    create_settings(session)
    head = token_fuer([("zone.read", None), ("vacation.manage", None)])
    response = client.post(
        "/api/v1/vacation",
        headers=head,
        json={
            "start_date": "2030-08-10",
            "end_date": "2030-08-01",
            "setback_temperature_c": "15.0",
        },
    )
    assert response.status_code == 422
    assert "Ende" in response.json()["detail"]


def test_creating_a_vacation_refuses_a_second_overlapping_one(
    client, token_fuer, session
) -> None:
    create_settings(session)
    head = token_fuer([("zone.read", None), ("vacation.manage", None)])
    payload = {
        "start_date": "2030-08-01",
        "end_date": "2030-08-10",
        "setback_temperature_c": "15.0",
    }
    first = client.post("/api/v1/vacation", headers=head, json=payload)
    assert first.status_code == 201
    second = client.post(
        "/api/v1/vacation",
        headers=head,
        json={**payload, "start_date": "2030-09-01", "end_date": "2030-09-10"},
    )
    assert second.status_code == 422
    assert "laufend" in second.json()["detail"] or "geplant" in second.json()["detail"]


def test_cancelling_a_vacation_needs_the_permission(client, token_fuer) -> None:
    head = token_fuer([("zone.read", None)])
    response = client.delete("/api/v1/vacation", headers=head)
    assert response.status_code == 403


def test_cancelling_a_vacation_ends_the_running_one(client, token_fuer, session) -> None:
    from thermoctl.db.models.vacation import Vacation

    create_settings(session)
    head = token_fuer([("zone.read", None), ("vacation.manage", None)])
    client.post(
        "/api/v1/vacation",
        headers=head,
        json={
            "start_date": "2030-08-01",
            "end_date": "2030-08-10",
            "setback_temperature_c": "15.0",
        },
    )
    response = client.delete("/api/v1/vacation", headers=head)
    assert response.status_code == 204
    entry = session.query(Vacation).one()
    assert entry.cancelled_at is not None
    # And the plant-wide GET now reflects that too, closing the loop between the
    # three endpoints instead of only checking the row in the database.
    after = client.get("/api/v1/vacation", headers=head)
    assert after.json() is None


def test_emergency_state_is_readable_only_for_a_visible_zone(
    client, token_fuer, session: Session
) -> None:
    head = token_fuer([("zone.read", "bad")])

    response = client.get("/api/v1/zones/1/emergency-state", headers=head)

    assert response.status_code == 200
    assert response.json()["stage"] == "normal"
    assert response.json()["actuators"] == []
    assert response.json()["comparisons"] == []
    assert client.get("/api/v1/zones/2/emergency-state", headers=head).status_code == 404


def test_emergency_state_requires_zone_read(client, token_fuer) -> None:
    """Same shape as `/zones/{zone_id}/state` above: `_visible_zone` already
    filters by `zone.read` before this endpoint's own body ever runs, so a
    caller without it sees the same 404 as a nonexistent zone -- not a 403
    that would distinguish "exists, no permission" from "does not exist"."""
    head = token_fuer([("override.create", "bad")])
    response = client.get("/api/v1/zones/1/emergency-state", headers=head)
    assert response.status_code == 404


def test_emergency_state_reports_an_open_episode(client, token_fuer, session: Session) -> None:
    from decimal import Decimal

    from thermoctl.db.models.sensor_failure import SensorFailureEpisode, ZoneSensorFailureState
    from thermoctl.domain import emergency_operation

    create_settings(session)
    episode = SensorFailureEpisode(
        zone_id=1,
        zone_name="Bad",
        started_at=datetime(2026, 10, 2, 12, 0, 0),
        trigger_kind=emergency_operation.TRIGGER_ALLE_QUELLEN,
        profile_version=1,
        fixed_on_seconds=600,
        fixed_off_seconds=1200,
        recovery_seconds=60,
        recovery_samples=2,
        warm_restart_hysteresis_k=Decimal("1"),
        emergency_setpoint_c=Decimal("20"),
        sensor_timeout_seconds=1800,
    )
    session.add(episode)
    session.flush()
    session.add(
        ZoneSensorFailureState(
            zone_id=1,
            episode_id=episode.id,
            stage=emergency_operation.STAGE_NOTBETRIEB,
        )
    )
    session.flush()
    head = token_fuer([("zone.read", "bad")])

    response = client.get("/api/v1/zones/1/emergency-state", headers=head)

    assert response.status_code == 200
    body = response.json()
    assert body["stage"] == "notbetrieb"
    assert body["episode_id"] == episode.id
    assert body["emergency_setpoint_c"] == "20"


def test_device_commands_lists_the_sun_setback_as_absenkung(
    client, token_fuer, session: Session
) -> None:
    from decimal import Decimal

    from tests.helpers import create_zone
    from thermoctl.db.models.state import ShadowDecision

    zone = create_zone(session, "sonnenbad")
    for minute, k in enumerate([None, Decimal("2.0"), None]):
        session.add(
            ShadowDecision(
                decided_at=datetime(2026, 8, 15, 12, minute),
                zone_id=zone.id,
                setpoint_c=Decimal("20.5") - (k or 0),
                scheduled_setpoint_c=Decimal("20.5"),
                solar_setback_k=k,
                setpoint_reason="Zeitplan",
                would_heat=False,
                outcome_code="aus",
                reason="Sollwert ist erreicht.",
            )
        )
    session.flush()
    head = token_fuer([("audit.read", None)])

    response = client.get("/api/v1/device-commands?zone=sonnenbad", headers=head)

    assert response.status_code == 200
    assert [(e["entry_kind"], e["outcome"], e["sent_at"]) for e in response.json()] == [
        ("absenkung", "absenkung_ende", "2026-08-15T12:02:00Z"),
        ("absenkung", "absenkung_beginn", "2026-08-15T12:01:00Z"),
    ]
    beginn = response.json()[1]
    assert beginn["reason"] == (
        "Sonnenabsenkung -2,0 K: Sollwert vor Absenkung 20,5 °C, wirksam 18,5 °C"
    )
    assert beginn["source"] == "sonnenabsenkung"
    assert beginn["device"] == ""
    assert beginn["simulated"] is False


def test_device_commands_absenkung_entries_need_audit_read(
    client, token_fuer, session: Session
) -> None:
    head = token_fuer([("zone.read", None)])
    assert client.get("/api/v1/device-commands?zone=sonnenbad", headers=head).status_code == 403


def test_overriding_by_duration_keeps_start_and_end_naive_utc_and_exact(
    client, token_fuer, session
) -> None:
    """Befund 5: REST nimmt kein `ends_at` an, nur eine Dauer; Beginn und Ende bleiben
    naive UTC und liegen genau die Dauer auseinander.

    (Ein mitgeschicktes `ends_at` ignoriert das Schema ohne Fehler -- Bestand, nicht Teil
    der Offset-Behebung.)
    """
    from thermoctl.db.models.override import ZoneOverride

    head = token_fuer([("zone.read", "bad"), ("override.create", "bad")])

    response = client.post("/api/v1/zones/1/override", headers=head,
                          json={"temperature_c": "22.0", "duration_minutes": 30})

    assert response.status_code == 201
    entry = session.query(ZoneOverride).one()
    assert entry.ends_at is not None
    assert entry.ends_at.tzinfo is None
    # `starts_at` liest die Uhr in der Domäne noch einmal (Mikrosekunden nach dem Ende der Route).
    assert abs(entry.ends_at - entry.starts_at - timedelta(minutes=30)) < timedelta(seconds=1)


def test_boost_in_a_locked_zone_is_refused_with_the_reason(client, token_fuer, session) -> None:
    """Aus sperrt (`adjustment_lock`): 409 mit dem Grund, und es entsteht keine Übersteuerung."""
    from tests.helpers import operating_mode
    from thermoctl.db.models.override import ZoneOverride
    from thermoctl.db.models.zone import Zone

    _zone_with_plan(session)
    zone = session.get(Zone, 1)
    assert zone is not None
    zone.operating_mode = operating_mode(session, "off")
    session.flush()
    head = token_fuer([("zone.read", "bad"), ("override.create", "bad")])

    response = client.post("/api/v1/zones/1/boost", headers=head)

    assert response.status_code == 409
    assert "ausgeschaltet" in response.json()["detail"]
    assert session.query(ZoneOverride).count() == 0
