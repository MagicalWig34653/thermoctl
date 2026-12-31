from contextlib import nullcontext
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.helpers import (
    capability,
    create_device,
    create_device_command,
    create_device_state,
    create_settings,
    create_shadow_decision,
    create_zone,
    create_zone_state,
    integration,
    role,
    source,
    user_with_permissions,
    zone_with_schedule,
)
from thermoctl.config import Settings
from thermoctl.db.models.device import Device, DeviceCapabilityLink, ZoneDevice
from thermoctl.db.models.lookup import DeviceCapability
from thermoctl.db.models.operations import Setting
from thermoctl.db.models.override import ZoneOverride
from thermoctl.db.models.schedule import SchedulePoint
from thermoctl.db.models.zone import SetpointMode, Zone
from thermoctl.domain import change_log as change_log_domain
from thermoctl.domain.authz import Forbidden
from thermoctl.domain.credentials.tokens import issue_token
from thermoctl.domain.plant_settings import arm, save_solar_location
from thermoctl.mcp import server

ToolError = pytest.importorskip("mcp.server.mcpserver.exceptions").ToolError


def _assign_switch_actuator(session: Session, zone: Zone) -> None:
    """The minimal assignment `pi_eligible()` accepts."""
    device = Device(
        integration_id=integration(session).id,
        external_id=f"{zone.name}-relais",
        display_name=f"{zone.name}-relais",
    )
    session.add(device)
    session.flush()
    session.add(
        DeviceCapabilityLink(device_id=device.id, capability_id=capability(session, "switch").id)
    )
    session.add(
        ZoneDevice(
            zone_id=zone.id,
            device_id=device.id,
            device_role_id=role(session, "actuator").id,
            thermostat_mode="controlled",
        )
    )
    session.flush()


def _token(session: Session, name: str, permissions: list[tuple[str, int | None]]) -> str:
    user_record = user_with_permissions(session, name, permissions)
    _objekt, plaintext = issue_token(session, user_record, name, permissions, None)
    return plaintext


def test_listing_zones_respects_the_zone_restriction(session: Session) -> None:
    first = create_zone(session, "zone-eins")
    create_zone(session, "zone-zwei")
    plaintext = _token(session, "zonenleser", [("zone.read", first.id)])

    result = server.list_zones(session, plaintext)

    assert result == [
        {
            "name": first.name,
            "display_name": first.display_name,
            "operating_mode": "auto",
            "solar_gain_factor": "0.00",
            "fault_notifications_enabled": True,
        }
    ]


def test_zone_state_returns_the_reading_and_the_sensor_state(session: Session) -> None:
    zone = create_zone(session, "zustandszone")
    state = create_zone_state(session, zone)
    state.temperature_c = Decimal("20.25")
    state.measured_at = datetime(2026, 8, 29, 7, 30)
    plaintext = _token(session, "zustandsleser", [("zone.read", zone.id)])

    result = server.zone_state(session, plaintext, zone.id)

    assert result == {
        "temperature_c": "20.25",
        "measured_at": "2026-08-29T07:30:00",
        "sensor_state": "ok",
        "sensor_stuck": False,
    }


def test_explaining_the_setpoint_passes_the_domain_reason_through(session: Session) -> None:
    zone = zone_with_schedule(
        session, "sollwertzone", [(1, 8 * 60, "tag-sollwertzone", Decimal("21.0"))]
    )
    plaintext = _token(session, "sollwertleser", [("zone.read", zone.id)])
    now = datetime(2026, 8, 31, 9, 0)

    expected = server.resolved_setpoint(session, zone, now)
    result = server.explain_setpoint(session, plaintext, zone.id, now)

    assert result["reason"] == expected.reason
    assert result["temperature_c"] == str(expected.temperature_c)


def test_reading_schedule_and_setpoints_names_the_modes(session: Session) -> None:
    zone = zone_with_schedule(session, "lesezone", [(2, 390, "tag-lesezone", Decimal("20.5"))])
    plaintext = _token(session, "konfigurationsleser", [("zone.read", zone.id)])

    assert server.read_schedule(session, plaintext, zone.id) == [
        {"weekday": 2, "minute_of_day": 390, "mode": "Tag-lesezone"}
    ]
    assert {
        entry["mode"]: entry["temperature_c"]
        for entry in server.read_setpoints(session, plaintext, zone.id)
    }["Tag-lesezone"] == "20.5"


def test_listing_devices_returns_capabilities_and_health(session: Session) -> None:
    device = create_device(session, "testgerät")
    capability = DeviceCapability(code="temperature", label="Temperatur")
    session.add(capability)
    session.flush()
    session.add(DeviceCapabilityLink(device_id=device.id, capability_id=capability.id))
    healthy = create_device_state(session, device)
    healthy.battery_percent = Decimal("87.50")
    plaintext = _token(session, "geräteleser", [("device.read", None)])

    result = server.list_devices(session, plaintext)

    assert result[0]["capabilities"] == ["temperature"]
    assert result[0]["batterie_prozent"] == "87.50"


def test_listing_devices_denies_a_missing_permission(session: Session) -> None:
    create_device(session, "unsichtbares-geraet")
    plaintext = _token(session, "ohnegeräterecht", [("zone.read", None)])

    with pytest.raises(Forbidden, match="device.read"):
        server.list_devices(session, plaintext)


def test_shadow_decisions_returns_the_most_recent_reason(session: Session) -> None:
    zone = create_zone(session, "schattenzone")
    decision = create_shadow_decision(session, zone)
    plaintext = _token(session, "schattenleser", [("zone.read", zone.id)])

    result = server.shadow_decisions(session, plaintext, zone.id, 1)

    assert result == [
        {
            "moment": decision.decided_at.isoformat(),
            "ist_c": None,
            "soll_c": None,
            "setpoint_reason": "Zeitplan",
            "would_heat": False,
            "outcome": "aus",
            "reason": "Sollwert ist erreicht.",
            "requested_controller": "hysteresis",
            "effective_controller": "hysteresis",
            "pi_integral_before": None,
            "pi_integral_after": None,
            "pi_raw_duty": None,
            "pi_frozen_duty": None,
            "pi_feedforward_duty": None,
        }
    ]


def test_shadow_decisions_carries_the_pi_numbers_of_the_decision(session: Session) -> None:
    zone = create_zone(session, "pi-zahlen")
    decision = create_shadow_decision(session, zone)
    decision.requested_controller = "pi"
    decision.effective_controller = "pi"
    decision.pi_integral_before = Decimal("0.200000")
    decision.pi_integral_after = Decimal("0.210000")
    decision.pi_raw_duty = Decimal("0.560000")
    decision.pi_frozen_duty = Decimal("0.550000")
    decision.pi_feedforward_duty = Decimal("0.320000")
    session.flush()
    plaintext = _token(session, "pi-leser", [("zone.read", zone.id)])

    (entry,) = server.shadow_decisions(session, plaintext, zone.id, 1)

    assert entry["effective_controller"] == "pi"
    assert (
        entry["pi_integral_before"],
        entry["pi_integral_after"],
        entry["pi_raw_duty"],
        entry["pi_frozen_duty"],
        entry["pi_feedforward_duty"],
    ) == ("0.200000", "0.210000", "0.560000", "0.550000", "0.320000")


def test_device_commands_reports_an_explicit_utc_offset(session: Session) -> None:
    """Same requirement as the REST endpoint -- see CLAUDE.md and `docs/mcp.md`."""
    zone = create_zone(session, "schaltzone")
    geraet = create_device(session, "schaltgerät")
    create_device_command(session, zone, geraet, at=datetime(2026, 8, 29, 8, 0))
    plaintext = _token(session, "schaltleser", [("audit.read", None)])

    result = server.device_commands(session, plaintext)

    assert result == [
        {
            "sent_at": "2026-08-29T08:00:00+00:00",
            "source": "system",
            "zone": "schaltzone",
            "device": "schaltgerät",
            "command": "setpoint",
            "payload": '{"occupied_heating_setpoint": 21.0}',
            "outcome": "executed",
            "error": None,
            "reason": "Zeitplan",
            "entry_kind": "befehl",
            "simulated": False,
        }
    ]


def test_device_commands_denies_a_missing_permission(session: Session) -> None:
    zone = create_zone(session, "unbefugtzone")
    geraet = create_device(session, "unbefugtgerät")
    create_device_command(session, zone, geraet)
    plaintext = _token(session, "unbefugt", [("zone.read", None)])

    with pytest.raises(Forbidden, match="audit.read"):
        server.device_commands(session, plaintext)


def test_device_commands_filters_by_zone_and_outcome(session: Session) -> None:
    zone_a = create_zone(session, "zone-a")
    zone_b = create_zone(session, "zone-b")
    device_a = create_device(session, "geraet-a")
    device_b = create_device(session, "geraet-b")
    create_device_command(session, zone_a, device_a, outcome_code="executed")
    create_device_command(session, zone_b, device_b, outcome_code="failed")
    plaintext = _token(session, "filterleser", [("audit.read", None)])

    result = server.device_commands(session, plaintext, zone="zone-a")
    assert [entry["device"] for entry in result] == ["geraet-a"]

    result = server.device_commands(session, plaintext, outcome="failed")
    assert [entry["device"] for entry in result] == ["geraet-b"]


def test_device_commands_refuses_a_nonsensical_limit(session: Session) -> None:
    zone = create_zone(session, "grenzzone")
    geraet = create_device(session, "grenzgerät")
    create_device_command(session, zone, geraet)
    plaintext = _token(session, "grenzleser", [("audit.read", None)])

    with pytest.raises(ValueError):
        server.device_commands(session, plaintext, limit=0)


def test_overriding_calls_the_domain_mutation_with_the_token_attached(session: Session) -> None:
    create_settings(session)
    source(session, "api")
    zone = create_zone(session, "übersteuerungszone")
    plaintext = _token(
        session,
        "übersteuerer",
        [("zone.read", zone.id), ("override.create", zone.id)],
    )

    result = server.override_zone(session, plaintext, zone.id, Decimal("22.0"))

    entry = session.query(ZoneOverride).one()
    assert result["temperature_c"] == "22.0"
    assert entry.created_by_token_id is not None


def test_cancelling_an_override_ends_the_history_entry(session: Session) -> None:
    create_settings(session)
    source(session, "api")
    zone = create_zone(session, "aufhebungszone")
    plaintext = _token(
        session,
        "aufheber",
        [
            ("zone.read", zone.id),
            ("override.create", zone.id),
            ("override.cancel", zone.id),
        ],
    )
    server.override_zone(session, plaintext, zone.id, Decimal("19.0"))

    result = server.cancel_override(session, plaintext, zone.id)

    assert result["cancelled"] is True
    assert session.query(ZoneOverride).one().cancelled_at is not None


def test_starting_without_an_mcp_token_is_denied(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(
        _env_file=None, database_url="sqlite://", secret_key="x" * 32, mcp_token=None
    )
    monkeypatch.setattr(server, "get_settings", lambda: settings)

    with pytest.raises(SystemExit, match="THERMOCTL_MCP_TOKEN fehlt"):
        server.main()


def test_a_missing_mcp_package_is_reported_understandably(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def ohne_mcp(name: str) -> object:
        raise ModuleNotFoundError("kein mcp", name=name)

    monkeypatch.setattr(server, "import_module", ohne_mcp)

    with pytest.raises(RuntimeError, match=r"thermoctl\[mcp\]"):
        server._mcp_server_class()


def test_the_registered_mcp_tools_have_descriptions_and_call_the_adapter_functions(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The registered wrappers carry client descriptions, schemas, and behavior."""
    zone = zone_with_schedule(
        session, "registrierungszone", [(1, 0, "tag-registrierung", Decimal("20.0"))]
    )
    source(session, "api")
    create_zone_state(session, zone)
    create_shadow_decision(session, zone)
    geraet = create_device(session, "registrierungsgerät")
    create_device_command(session, zone, geraet)
    permissions = [
        ("zone.read", None),
        ("device.read", None),
        ("audit.read", None),
        ("override.create", zone.id),
        ("override.cancel", zone.id),
        ("schedule.manage", zone.id),
        ("zone.manage", zone.id),
        ("control.arm", None),
        ("control.disarm", None),
        ("vacation.manage", None),
        ("setting.manage", None),
    ]
    plaintext = _token(session, "registrierter-nutzer", permissions)
    from thermoctl.domain.sensor_failure_policy import ProfileValues
    from thermoctl.domain.sensor_failure_policy import save_profile as _save_sensor_failure_profile

    _save_sensor_failure_profile(
        session,
        ProfileValues("Notbetrieb Vorgabe", 600, 1200, 60, 2, Decimal("1"), ()),
    )

    tools: dict[str, object] = {}

    class TestServer:
        def tool(self, name: str | None = None):  # type: ignore[no-untyped-def]
            def dekorator(function):  # type: ignore[no-untyped-def]
                assert name is not None
                tools[name] = function
                return function

            return dekorator

        def run(self, transport: str = "stdio", **kwargs: object) -> None:
            raise AssertionError("Der Test startet keinen Transport")

    monkeypatch.setattr(server, "session_scope", lambda _factory: nullcontext(session))
    server._register_tools(TestServer(), object(), plaintext)  # type: ignore[arg-type]

    assert tools.keys() == {
        "list_zones",
        "zone_state",
        "explain_setpoint",
        "read_schedule",
        "read_setpoints",
        "list_devices",
        "shadow_decisions",
        "device_commands",
        "temperature_history",
        "list_changes",
        "revert_change",
        "read_emergency_state",
        "override",
        "cancel_override",
        "boost",
        "read_control_parameters",
        "set_control_parameters",
        "set_fault_notifications",
        "read_pi_state",
        "reset_pi_integral",
        "set_pi_integral",
        "read_control",
        "force_dry_run",
        "move_schedule_point",
        "read_vacation",
        "vacation",
        "cancel_vacation",
        "read_sensor_failure_defaults",
        "set_sensor_failure_defaults",
        "read_sensor_failure_policy",
        "set_sensor_failure_policy",
        # The water meter tools are called in `test_meter_mcp.py`.
        "list_meter_points",
        "read_consumption",
        "acknowledge_flow",
        "list_discovered_meters",
        "dismiss_discovered_meter",
        "adopt_meter",
        "update_meter_point",
        "replace_meter",
        "remove_meter_point",
        "read_meter_settings",
        "set_meter_settings",
    }
    descriptions = {
        name: getattr(tool, "__doc__", None) for name, tool in tools.items()
    }
    assert all(description and description.strip() for description in descriptions.values())
    assert "MQTT-latch observability" in descriptions["read_control"]  # type: ignore[operator]
    assert tools["list_zones"]()  # type: ignore[operator]
    assert tools["zone_state"](zone.id)  # type: ignore[operator]
    assert tools["explain_setpoint"](zone.id)  # type: ignore[operator]
    assert tools["read_schedule"](zone.id)  # type: ignore[operator]
    assert tools["read_setpoints"](zone.id)  # type: ignore[operator]
    assert tools["list_devices"]()  # type: ignore[operator]
    assert tools["shadow_decisions"](zone.id, 1)  # type: ignore[operator]
    assert tools["device_commands"]()  # type: ignore[operator]
    assert "points" in tools["temperature_history"](zone.id)  # type: ignore[operator]
    assert tools["read_emergency_state"](zone.id)["stage"] == "normal"  # type: ignore[operator]
    assert tools["override"](zone.id, Decimal("21.0"))  # type: ignore[operator]
    assert tools["cancel_override"](zone.id)  # type: ignore[operator]
    assert tools["boost"](zone.id)  # type: ignore[operator]
    assert tools["read_control_parameters"](zone.id)  # type: ignore[operator]
    changed = tools["set_control_parameters"](  # type: ignore[operator]
        zone.id, "hysteresis_k", Decimal("0.4")
    )
    assert changed["change_id"] is not None
    switched = tools["set_fault_notifications"](zone.id, False)  # type: ignore[operator]
    assert (switched["zone"], switched["fault_notifications_enabled"]) == (zone.name, False)
    listed = tools["list_changes"](change_type="control_parameter")  # type: ignore[operator]
    assert listed[0]["id"] == changed["change_id"]
    assert tools["revert_change"](changed["change_id"])["status"] == "reverted"  # type: ignore[operator]
    assert tools["read_control"]()  # type: ignore[operator]
    # `trockenlauf_erzwingen` reports `geändert: False` when dry run already applies --
    # so check for the key, not for the truthiness of the result.
    assert "armed" in tools["force_dry_run"]()  # type: ignore[operator]
    point = session.scalars(select(SchedulePoint).where(SchedulePoint.zone_id == zone.id)).first()
    assert point is not None
    assert tools["move_schedule_point"](  # type: ignore[operator]
        zone.id, point.id, 4, 480
    )
    assert tools["read_vacation"]() is None  # type: ignore[operator]
    created = tools["vacation"](  # type: ignore[operator]
        date(2027, 1, 1), date(2027, 1, 10), Decimal("15.0")
    )
    assert created["setback_temperature_c"] == "15.0"
    assert tools["read_vacation"]() is not None  # type: ignore[operator]
    assert tools["cancel_vacation"]()["cancelled"] is True  # type: ignore[operator]
    assert tools["read_sensor_failure_defaults"]()  # type: ignore[operator]
    assert tools["set_sensor_failure_defaults"](  # type: ignore[operator]
        600, 1200, 60, 2, Decimal("1"), Decimal("16")
    )
    assert tools["read_sensor_failure_policy"](zone.id)  # type: ignore[operator]
    assert tools["set_sensor_failure_policy"](zone.id, False)  # type: ignore[operator]


def test_an_unknown_token_is_refused(session: Session) -> None:
    """The adapter must not be a backdoor around authentication."""
    with pytest.raises(PermissionError):
        server.list_zones(session, "tctl_00000000_gibtesnicht")


def test_a_foreign_zone_cannot_be_found(session: Session) -> None:
    """Not 'forbidden', but 'does not exist' -- otherwise the response would reveal
    which zones exist. The REST adapter behaves the same way."""
    eigene = create_zone(session, "eigene-zone")
    fremde = create_zone(session, "fremde-zone")
    plaintext = _token(session, "eingeschränkt", [("zone.read", eigene.id)])

    with pytest.raises(LookupError):
        server.zone_state(session, plaintext, fremde.id)


def test_reading_emergency_state_refuses_a_foreign_zone(session: Session) -> None:
    """Same zone isolation as every other per-zone MCP read -- a zone outside
    the token's grant is not found, not merely forbidden."""
    eigene = create_zone(session, "eigene-notbetrieb-zone")
    fremde = create_zone(session, "fremde-notbetrieb-zone")
    plaintext = _token(session, "notbetrieb-eingeschränkt", [("zone.read", eigene.id)])

    with pytest.raises(LookupError):
        server.read_emergency_state(session, plaintext, fremde.id)


def test_reading_emergency_state_needs_zone_read(session: Session) -> None:
    """Same shape as `test_a_foreign_zone_cannot_be_found` for every other
    per-zone MCP read: a token without `zone.read` on this zone at all does
    not see it either -- `_visible_zone`'s filter, not a separate `Forbidden`,
    is what a per-zone function raises here."""
    zone = create_zone(session, "notbetrieb-ohne-recht")
    plaintext = _token(session, "notbetrieb-rechtelos", [("token.self", None)])

    with pytest.raises(LookupError):
        server.read_emergency_state(session, plaintext, zone.id)


def test_reading_emergency_state_reports_an_open_episode(session: Session) -> None:
    from decimal import Decimal as _Decimal

    from thermoctl.db.models.sensor_failure import SensorFailureEpisode, ZoneSensorFailureState
    from thermoctl.domain import emergency_operation

    zone = create_zone(session, "notbetrieb-offen")
    episode = SensorFailureEpisode(
        zone_id=zone.id,
        zone_name=zone.display_name,
        started_at=datetime(2026, 10, 2, 12, 0, 0),
        trigger_kind=emergency_operation.TRIGGER_ALLE_QUELLEN,
        profile_version=1,
        fixed_on_seconds=600,
        fixed_off_seconds=1200,
        recovery_seconds=60,
        recovery_samples=2,
        warm_restart_hysteresis_k=_Decimal("1"),
        emergency_setpoint_c=_Decimal("20"),
        sensor_timeout_seconds=1800,
    )
    session.add(episode)
    session.flush()
    session.add(
        ZoneSensorFailureState(
            zone_id=zone.id, episode_id=episode.id, stage=emergency_operation.STAGE_NOTBETRIEB
        )
    )
    session.flush()
    plaintext = _token(session, "notbetrieb-leser", [("zone.read", zone.id)])

    result = server.read_emergency_state(session, plaintext, zone.id)

    assert result["stage"] == "notbetrieb"
    assert result["episode_id"] == episode.id
    assert result["emergency_setpoint_c"] == "20"


def test_without_the_zone_permission_there_is_a_denial_not_an_empty_list(
    session: Session,
) -> None:
    """An empty list would be the wrong answer: it looks like 'no zones
    present' and hides that the permission is simply missing."""
    create_zone(session, "zone-ohne-zugriff")
    plaintext = _token(session, "rechtelos", [("token.self", None)])

    with pytest.raises(Forbidden):
        server.list_zones(session, plaintext)


def test_zone_state_without_a_measurement_reports_empty_values(session: Session) -> None:
    """A freshly created zone has no state yet -- that is not an error."""
    zone = create_zone(session, "zone-ohne-zustand")
    plaintext = _token(session, "leser-ohne-zustand", [("zone.read", None)])

    assert server.zone_state(session, plaintext, zone.id) == {
        "temperature_c": None,
        "measured_at": None,
        "sensor_state": None,
        "sensor_stuck": False,
    }


@pytest.mark.parametrize("count", [0, -1, 101])
def test_shadow_decisions_refuses_a_nonsensical_count(session: Session, count: int) -> None:
    """Without an upper limit, a single call could pull the entire history."""
    zone = create_zone(session, f"zone-anzahl-{count}")
    plaintext = _token(session, f"leser-anzahl-{count}", [("zone.read", None)])

    with pytest.raises(ValueError):
        server.shadow_decisions(session, plaintext, zone.id, count)


def test_overriding_refuses_a_nonsensical_temperature(session: Session) -> None:
    """The MCP server did not check the temperature at all until the closing review.

    It is the adapter most likely to be called unattended -- by a tool, not by a
    human who looks the value over once more. A `temperature_c=99` would have gone
    through and flowed unfiltered into the live control decision in subproject 4.
    The limit now lives in the domain and applies to all three adapters.
    """
    from decimal import Decimal

    from thermoctl.domain.modes import DomainError

    zone = create_zone(session, "zone-mcp-grenze")
    create_settings(session)
    source(session, "mcp")
    plaintext = _token(session, "übersteuerer", [("override.create", None), ("zone.read", None)])

    # -5 has been a valid setpoint since the lower limit was dropped to -20: "no
    # heating here". What lies below that stays unusable.
    for value in (Decimal("99"), Decimal("-30"), Decimal("21.55")):
        with pytest.raises(DomainError):
            server.override_zone(session, plaintext, zone.id, value, None)


# --- Control via MCP --------------------------------------------------------


def test_reading_control_shows_the_operating_state(session: Session) -> None:
    create_settings(session)
    plaintext = _token(session, "leser", [("zone.read", None)])
    response = server.read_control(session, plaintext)
    assert response["armed"] is False
    assert response["mqtt_startup_latch_state"] == "unknown_from_mcp_process"
    assert response["timezone"]


def test_steuerung_lesen_braucht_zone_read(session: Session) -> None:
    create_settings(session)
    plaintext = _token(session, "rechtlos", [("device.read", None)])
    with pytest.raises(Forbidden):
        server.read_control(session, plaintext)


def test_forcing_dry_run_takes_the_installation_back(session: Session) -> None:
    create_settings(session)
    source(session, "mcp")
    source(session, "web")
    arm(session, True, reason="von Hand", user_id=None)
    plaintext = _token(session, "notaus", [("zone.read", None), ("control.disarm", None)])

    response = server.force_dry_run(session, plaintext, "Assistent nimmt zurück")
    assert response["armed"] is False and response["changed"] is True
    assert isinstance(response["change_id"], int)
    assert session.get(Setting, 1).control_armed is False


def test_forcing_dry_run_needs_control_disarm_not_control_arm(session: Session) -> None:
    """Zurück in den Trockenlauf ist die sichere Richtung und braucht kein
    Scharfschaltrecht -- umgekehrt genügt das Scharfschaltrecht dafür nicht mehr."""
    create_settings(session)
    source(session, "mcp")
    arm(session, True, reason="von Hand", user_id=None)
    plaintext = _token(session, "nur-scharf", [("zone.read", None), ("control.arm", None)])

    with pytest.raises(Forbidden, match="control.disarm"):
        server.force_dry_run(session, plaintext, "darf nicht")
    assert session.get(Setting, 1).control_armed is True


def test_mcp_cannot_arm_the_control(session: Session) -> None:
    """A deliberate asymmetry to REST and the UI: the MCP server speaks for a
    language model, and the justification the domain requires for arming is no
    hurdle at all for a model. There is therefore no tool in this direction here
    -- this test records that so nobody adds one later out of a sense of
    symmetry."""
    assert not [
        name
        for name in dir(server)
        if "armed" in name.lower()
    ]
    # Der Adapter importiert die Domänenfunktion `arm` gar nicht mehr und ruft nur
    # `force_dry_run` des Änderungsprotokolls auf, die ausschließlich `arm(False)` kennt.
    assert not hasattr(server, "arm")
    quelltext = (
        Path(server.__file__).read_text(encoding="utf-8")  # type: ignore[arg-type]
    )
    assert quelltext.count("arm(") == 0
    assert quelltext.count("change_log_domain.force_dry_run(") == 1
    assert "arm(True" not in Path(change_log_domain.__file__).read_text(encoding="utf-8")


def test_moving_a_schedule_point_through_mcp(session: Session) -> None:
    zone = zone_with_schedule(session, "mcp-zeitplan", [(1, 360, "tag-mcp", Decimal("21.0"))])
    source(session, "web")
    point = session.scalars(
        select(SchedulePoint).where(SchedulePoint.zone_id == zone.id)
    ).one()
    plaintext = _token(
        session, "planer", [("zone.read", None), ("schedule.manage", zone.id)]
    )
    response = server.move_schedule_point(session, plaintext, zone.id, point.id, 5, 450)
    assert response["weekday"] == 5
    assert response["minute"] == 450
    session.refresh(point)
    assert point.id == response["point_id"]


def test_verschieben_eines_fremden_punktes_scheitert(session: Session) -> None:
    # `zone_mit_zeitplan` creates the settings row itself and therefore tolerates
    # only one call per test; the second zone gets its point set up by hand.
    zone = zone_with_schedule(session, "eigen", [(1, 360, "tag-eigen", Decimal("21.0"))])
    fremde = create_zone(session, "fremd")
    foreign_point = SchedulePoint(
        zone_id=fremde.id,
        weekday=1,
        minute_of_day=360,
        setpoint_mode_id=session.scalars(select(SetpointMode)).first().id,
    )
    session.add(foreign_point)
    session.flush()
    plaintext = _token(
        session, "planer2", [("zone.read", zone.id), ("schedule.manage", zone.id)]
    )
    with pytest.raises(ValueError, match="nicht gefunden"):
        server.move_schedule_point(
            session, plaintext, zone.id, foreign_point.id, 5, 450
        )


def test_boost_brings_the_next_switch_forward(session: Session) -> None:
    """The reliable form of "make it warmer here" for a language model.

    It has to guess neither a temperature nor a duration, and after the schedule
    point the intervention cleans itself up.
    """
    zone = zone_with_schedule(
        session,
        "boostzone",
        [(1, 0, "tag-boost", Decimal("21.0")), (1, 1320, "nacht-boost", Decimal("18.0"))],
    )
    source(session, "mcp")
    plaintext = _token(
        session, "boostnutzer", [("zone.read", zone.id), ("override.create", zone.id)]
    )

    result = server.boost(session, plaintext, zone.id)

    assert result["zone"] == zone.name
    assert result["mode"] in ("tag-boost", "nacht-boost")
    assert result["valid_until"] is not None
    assert Decimal(str(result["temperature_c"])) in (Decimal("21.0"), Decimal("18.0"))


def test_boost_needs_the_permission_to_override(session: Session) -> None:
    """Counter-check: reading alone is not enough, even though the call takes no argument."""
    zone = zone_with_schedule(session, "boostsperre", [(1, 0, "tag-sperre", Decimal("21.0"))])
    plaintext = _token(session, "nurleser", [("zone.read", zone.id)])

    with pytest.raises(Forbidden):
        server.boost(session, plaintext, zone.id)


def test_reading_control_parameters_returns_the_limits_as_well(session: Session) -> None:
    """Without them, every write attempt would just be a guess.

    "0.05 Kelvin hysteresis" looks just as plausible to a language model as "0.5" --
    the limits therefore belong in the same response, not in the documentation.
    """
    zone = zone_with_schedule(session, "parameterzone", [(1, 0, "tag-p", Decimal("21.0"))])
    plaintext = _token(session, "parameterleser", [("zone.read", zone.id)])

    result = server.read_control_parameters(session, plaintext, zone.id)

    parameter = {p["name"]: p for p in result["parameter"]}  # type: ignore[union-attr]
    assert parameter["hysteresis_k"]["minimum"] == "0.0001"
    assert parameter["hysteresis_k"]["maximum"] == "5.0"
    # And whether the value belongs to this zone or comes from the global default.
    assert parameter["hysteresis_k"]["own_value"] is False
    assert parameter["valve_protection_interval_days"]["value"] == "30"
    assert parameter["valve_protection_duration_minutes"]["value"] == "10"


def test_setting_a_control_parameter_leaves_the_others_inherited(session: Session) -> None:
    zone = zone_with_schedule(session, "setzzone", [(1, 0, "tag-s", Decimal("21.0"))])
    source(session, "mcp")
    plaintext = _token(
        session, "parameterschreiber", [("zone.read", zone.id), ("zone.manage", zone.id)]
    )

    result = server.set_control_parameters(
        session, plaintext, zone.id, "hysteresis_k", Decimal("0.4")
    )

    assert result["value"] == "0.4"
    assert zone.hysteresis_k == Decimal("0.4")
    assert zone.min_on_seconds is None, "an inherited value was pinned down"


def test_mcp_can_switch_pi_on_and_off_for_an_eligible_zone(session: Session) -> None:
    """PI (Beta) is not a separate MCP tool -- it goes through the same
    `set_control_parameters` tool as every other control parameter (specification
    section 6, principle 6: implemented once, used by every adapter alike)."""
    zone = zone_with_schedule(session, "pi-mcp-zone", [(1, 0, "tag-pi", Decimal("21.0"))])
    _assign_switch_actuator(session, zone)
    source(session, "mcp")
    plaintext = _token(
        session, "pi-schreiber", [("zone.read", zone.id), ("zone.manage", zone.id)]
    )

    result = server.set_control_parameters(
        session, plaintext, zone.id, "pi_enabled", Decimal(1)
    )

    assert result["value"] == "1"
    assert zone.pi_enabled is True

    server.set_control_parameters(session, plaintext, zone.id, "pi_enabled", Decimal(0))
    assert zone.pi_enabled is False


def test_mcp_refuses_pi_for_an_ineligible_zone(session: Session) -> None:
    """No switch actuator assigned -- rejected before anything is switched on."""
    zone = zone_with_schedule(session, "pi-ungeeignet-mcp", [(1, 0, "tag-u", Decimal("21.0"))])
    source(session, "mcp")
    plaintext = _token(
        session, "pi-schreiber-2", [("zone.read", zone.id), ("zone.manage", zone.id)]
    )

    with pytest.raises(ValueError, match="PI-Regelung"):
        server.set_control_parameters(session, plaintext, zone.id, "pi_enabled", Decimal(1))
    assert zone.pi_enabled is False


def test_reading_control_parameters_lists_pi_with_its_bounds(session: Session) -> None:
    """The Beta parameters are read the same way as every other one -- limits and
    current value included, so a language model does not have to guess them."""
    zone = zone_with_schedule(session, "pi-lesen", [(1, 0, "tag-l", Decimal("21.0"))])
    plaintext = _token(session, "pi-leser", [("zone.read", zone.id)])

    result = server.read_control_parameters(session, plaintext, zone.id)

    parameter = {p["name"]: p for p in result["parameter"]}  # type: ignore[union-attr]
    assert parameter["pi_gain_per_k"]["minimum"] == "0.05"
    assert parameter["pi_gain_per_k"]["maximum"] == "3.00"
    assert parameter["pi_enabled"]["value"] == "False"
    # Die Erweiterungen stehen mit Grenzen und Vorgabe in derselben Liste.
    assert parameter["pi_surplus_decay_factor"]["value"] == "1.00"
    assert parameter["pi_integral_separation_k"]["maximum"] == "2.0"
    assert parameter["pi_feedforward_enabled"]["value"] == "False"
    assert parameter["pi_feedforward_gain"]["minimum"] == "0.005"
    assert parameter["pi_feedforward_smoothing_hours"]["value"] == "3"


def test_regelparameter_setzen_braucht_zone_manage(session: Session) -> None:
    """`zone.manage`, not `override.create`.

    A control parameter acts permanently and on every future decision, an override
    only until the next schedule point.
    """
    zone = zone_with_schedule(session, "setzsperre", [(1, 0, "tag-ss", Decimal("21.0"))])
    plaintext = _token(
        session, "übersteuerer", [("zone.read", zone.id), ("override.create", zone.id)]
    )

    with pytest.raises(Forbidden):
        server.set_control_parameters(
            session, plaintext, zone.id, "hysteresis_k", Decimal("0.4")
        )


def test_read_control_reports_whether_the_solar_setback_is_switched_on(
    session: Session,
) -> None:
    """Without this, an assistant could see the setback's cap and lookahead but never
    learn whether it applies at all -- and would explain a zone heating less than its
    schedule says by guessing.

    The coordinates come back as text like every other number here: through JSON a
    Decimal would arrive as a float, and a coordinate that shifts in its last digit
    points somewhere else.
    """
    create_settings(session)
    source(session, "web")
    plaintext = _token(session, "sonnenleser", [("zone.read", None)])

    off = server.read_control(session, plaintext)
    assert off["solar_forecast_enabled"] is False
    assert off["solar_forecast_latitude"] is None

    save_solar_location(
        session,
        enabled=True,
        latitude_text="52.520",
        longitude_text="13.405",
        user_id=None,
    )
    on = server.read_control(session, plaintext)
    assert on["solar_forecast_enabled"] is True
    assert on["solar_forecast_latitude"] == "52.520"
    assert isinstance(on["solar_forecast_longitude"], str)


def test_device_commands_reports_the_sun_setback_as_absenkung(session: Session) -> None:
    from decimal import Decimal

    from thermoctl.db.models.state import ShadowDecision

    zone = create_zone(session, "sonnenmcp")
    for minute, k in enumerate([None, Decimal("1.5"), None]):
        session.add(
            ShadowDecision(
                decided_at=datetime(2026, 8, 29, 8, minute),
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
    plaintext = _token(session, "absenkungsleser", [("audit.read", None)])

    result = server.device_commands(session, plaintext, zone="sonnenmcp")

    assert [(e["entry_kind"], e["outcome"], e["sent_at"]) for e in result] == [
        ("absenkung", "absenkung_ende", "2026-08-29T08:02:00+00:00"),
        ("absenkung", "absenkung_beginn", "2026-08-29T08:01:00+00:00"),
    ]
    assert result[1]["reason"] == (
        "Sonnenabsenkung -1,5 K: Sollwert vor Absenkung 20,5 °C, wirksam 19,0 °C"
    )
    assert result[1]["device"] == ""


def test_device_commands_absenkung_entries_need_audit_read(session: Session) -> None:
    plaintext = _token(session, "absenkungsunbefugt", [("zone.read", None)])

    with pytest.raises(Forbidden, match="audit.read"):
        server.device_commands(session, plaintext, zone="sonnenmcp")


def _recording_tools(session: Session, monkeypatch, token_source) -> dict[str, object]:
    tools: dict[str, object] = {}

    class RecordingServer:
        def tool(self, name: str | None = None):  # type: ignore[no-untyped-def]
            def dekorator(function):  # type: ignore[no-untyped-def]
                tools[str(name)] = function
                return function

            return dekorator

        def run(self, transport: str = "stdio", **kwargs: object) -> None:
            raise AssertionError("Der Test startet keinen Transport")

    monkeypatch.setattr(server, "session_scope", lambda _factory: nullcontext(session))
    server._register_tools(RecordingServer(), object(), token_source)  # type: ignore[arg-type]
    return tools


def test_tools_ask_the_token_source_on_every_call(session: Session, monkeypatch) -> None:
    """HTTP: jedes Werkzeug liest das Token der laufenden Anfrage, nicht das vom Start."""
    zone = zone_with_schedule(session, "wechselzone", [(1, 0, "tag-wechsel", Decimal("20.0"))])
    source(session, "api")
    create_zone_state(session, zone)
    with_right = _token(session, "mit-recht", [("zone.read", None)])
    without_right = _token(session, "ohne-recht", [("device.read", None)])
    current = {"token": with_right}
    tools = _recording_tools(session, monkeypatch, lambda: current["token"])

    assert tools["list_zones"]()  # type: ignore[operator]
    current["token"] = without_right
    with pytest.raises(ToolError, match="zone.read"):
        tools["list_zones"]()  # type: ignore[operator]


def test_tool_calls_are_logged_with_outcome_and_reason(
    session: Session, monkeypatch, caplog
) -> None:
    import logging

    from thermoctl.mcp import http_auth

    zone = zone_with_schedule(session, "logzone", [(1, 0, "tag-log", Decimal("20.0"))])
    source(session, "api")
    create_zone_state(session, zone)
    plaintext = _token(session, "log-nutzer", [("zone.read", None)])
    tools = _recording_tools(session, monkeypatch, lambda: plaintext)
    caplog.set_level(logging.INFO)
    marker = http_auth.current_key_prefix.set("abcd1234")
    try:
        assert tools["list_zones"]()  # type: ignore[operator]
        with pytest.raises(ToolError):
            tools["list_devices"]()  # type: ignore[operator]
        with pytest.raises(ToolError):
            tools["zone_state"](999_999)  # type: ignore[operator]
    finally:
        http_auth.current_key_prefix.reset(marker)

    records = {
        (r.tool, r.outcome): r for r in caplog.records if getattr(r, "event", "") == "mcp.tool"
    }
    assert records[("list_zones", "ok")].key_prefix == "abcd1234"
    denied = records[("list_devices", "denied")]
    assert "device.read" in denied.reason and plaintext not in denied.reason
    assert ("zone_state", "not_found") in records
    assert not hasattr(records[("list_zones", "ok")], "reason")


def test_unexpected_tool_errors_are_logged_as_error(session: Session, monkeypatch, caplog) -> None:
    import logging

    plaintext = _token(session, "fehler-nutzer", [("zone.read", None)])
    tools = _recording_tools(session, monkeypatch, lambda: plaintext)
    monkeypatch.setattr(
        server, "list_zones", lambda *_a: (_ for _ in ()).throw(ValueError("kaputt"))
    )
    caplog.set_level(logging.INFO)
    with pytest.raises(ValueError):
        tools["list_zones"]()  # type: ignore[operator]
    assert any(
        getattr(r, "outcome", "") == "error" and getattr(r, "reason", "") == "ValueError"
        for r in caplog.records
    )


def test_foreign_exception_text_never_reaches_the_log(
    session: Session, monkeypatch, caplog
) -> None:
    import logging

    plaintext = _token(session, "log-fremd", [("zone.read", None)])
    tools = _recording_tools(session, monkeypatch, lambda: plaintext)
    secret = "tctl_abcd1234_geheimgeheimgeheim"
    monkeypatch.setattr(
        server, "list_zones", lambda *_a: (_ for _ in ()).throw(ValueError(f"Parameter {secret}"))
    )
    caplog.set_level(logging.INFO)
    with pytest.raises(ValueError):
        tools["list_zones"]()  # type: ignore[operator]
    assert secret not in " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)


def test_the_reason_of_a_refusal_reaches_the_client(session: Session, monkeypatch) -> None:
    """Ohne diese Umwandlung sähe das Modell nur "Error executing tool ..."."""
    plaintext = _token(session, "grund-sichtbar", [("zone.read", None)])
    tools = _recording_tools(session, monkeypatch, lambda: plaintext)
    with pytest.raises(ToolError, match="device.read"):
        tools["list_devices"]()  # type: ignore[operator]


def test_unexpected_errors_stay_hidden_from_the_client(session: Session, monkeypatch) -> None:
    plaintext = _token(session, "grund-verborgen", [("zone.read", None)])
    tools = _recording_tools(session, monkeypatch, lambda: plaintext)
    monkeypatch.setattr(server, "list_zones", lambda *_a: (_ for _ in ()).throw(ValueError("x")))
    with pytest.raises(ValueError):
        tools["list_zones"]()  # type: ignore[operator]


@pytest.mark.parametrize(
    "error",
    [
        server.ControlError("feld", "Der Wert liegt außerhalb"),
        server.RemoteControlError("Die Einrichtung ist unvollständig."),
        server.ScheduleError("zeitraum", "Der Zeitraum ist ungültig"),
        server.PolicyError("profil", "Das Profil gibt es nicht"),
        server.UnknownParameter("Parameter unbekannt"),
        server.ParameterOutOfRange("Wert zu groß"),
        server.DomainError("betriebsart", "Die Betriebsart gibt es nicht"),
    ],
)
def test_domain_rejections_reach_the_client_with_their_text(
    session: Session, monkeypatch, caplog, error: Exception
) -> None:
    import logging

    plaintext = _token(session, f"abgewiesen-{type(error).__name__}"[:40], [("zone.read", None)])
    tools = _recording_tools(session, monkeypatch, lambda: plaintext)
    monkeypatch.setattr(server, "list_zones", lambda *_a: (_ for _ in ()).throw(error))
    caplog.set_level(logging.INFO)
    expected = getattr(error, "notice", None) or str(error)
    with pytest.raises(ToolError) as exc:
        tools["list_zones"]()  # type: ignore[operator]
    assert str(exc.value) == expected  # der Satz der Domäne, nicht das Argument-Tupel
    assert any(
        getattr(r, "outcome", "") == "rejected" and getattr(r, "reason", "") == expected
        for r in caplog.records
    )


# --- temperature_history ---------------------------------------------------------------

_HISTORY_FROM = datetime(2026, 8, 29, 8, 0)
_HISTORY_TO = datetime(2026, 8, 29, 10, 0)


def _history_row(session: Session, zone: Zone, minute: int, *, temperature: str = "19.0",
                 heat: bool = False) -> None:
    from thermoctl.db.models.state import ShadowDecision

    session.add(
        ShadowDecision(
            decided_at=_HISTORY_FROM + timedelta(minutes=minute),
            zone_id=zone.id,
            temperature_c=Decimal(temperature),
            setpoint_c=Decimal("21.0"),
            scheduled_setpoint_c=Decimal("21.0"),
            solar_setback_k=Decimal("0.0"),
            setpoint_reason="Zeitplan",
            would_heat=heat,
            outcome_code="an" if heat else "aus",
            reason="Test",
        )
    )
    session.flush()


def _logged_command(session: Session, zone: Zone, device_name: str, minute: int) -> None:
    device = create_device(session, device_name)
    entry = create_device_command(
        session, zone, device, at=_HISTORY_FROM + timedelta(minutes=minute)
    )
    # Das Schaltprotokoll führt die Zone unter ihrem Anzeigenamen.
    entry.zone_name = zone.display_name
    session.flush()


def _history(session: Session, plaintext: str, zone: Zone, **kwargs: object) -> dict[str, object]:
    arguments: dict[str, object] = {"from_at": _HISTORY_FROM, "to_at": _HISTORY_TO}
    arguments.update(kwargs)
    return server.temperature_history(session, plaintext, zone.id, **arguments)  # type: ignore[arg-type]


def test_temperature_history_returns_series_summary_and_the_log_of_this_zone(
    session: Session,
) -> None:
    zone = create_zone(session, "wohnzimmer")
    other = create_zone(session, "schlafzimmer")
    _history_row(session, zone, 10, temperature="18.0", heat=True)
    _history_row(session, zone, 11, temperature="19.0", heat=True)
    _history_row(session, other, 10, temperature="30.0")
    _logged_command(session, zone, "wohn-relais", 12)
    _logged_command(session, other, "schlaf-relais", 13)
    _logged_command(session, zone, "wohn-relais-zu-frueh", -30)
    _logged_command(session, zone, "wohn-relais-zu-spaet", 180)
    plaintext = _token(session, "verlauf-alles", [("zone.read", None), ("audit.read", None)])

    result = _history(session, plaintext, zone, max_points=24)

    assert result["zone"] == "wohnzimmer"
    assert result["display_name"] == "Wohnzimmer"
    assert result["from"] == "2026-08-29T08:00:00+00:00"
    assert result["to"] == "2026-08-29T10:00:00+00:00"
    assert result["bucket_minutes"] == 5
    assert result["summary"] == {
        "sample_count": 2,
        "first_at": "2026-08-29T08:10:00+00:00",
        "last_at": "2026-08-29T08:11:00+00:00",
        "measured_min_c": 18.0,
        "measured_avg_c": 18.5,
        "measured_max_c": 19.0,
        "heat_share": 1.0,
        "buckets_without_data": 23,
    }
    assert result["points"] == [
        {
            "at": "2026-08-29T08:10:00+00:00",
            "measured_c": 18.5,
            "measured_min_c": 18.0,
            "measured_max_c": 19.0,
            "setpoint_c": 21.0,
            "scheduled_setpoint_c": 21.0,
            "solar_setback_k": 0.0,
            "heat_share": 1.0,
        }
    ]
    assert result["switching_log_note"] is None
    log = result["switching_log"]
    assert isinstance(log, list)
    # Der Befehl dieser Zone im Fenster -- und der Beginn der Sonnenabsenkung (Wert 0,0 ist
    # der erste belegte Wert), den das Schaltprotokoll ebenfalls führt. Nichts von der
    # anderen Zone, nichts außerhalb des Fensters.
    assert [(e["entry_kind"], e["device"], e["sent_at"]) for e in log] == [
        ("befehl", "wohn-relais", "2026-08-29T08:12:00+00:00"),
        ("absenkung", "", "2026-08-29T08:10:00+00:00"),
    ]


def test_temperature_history_log_entries_have_the_format_of_device_commands(
    session: Session,
) -> None:
    zone = create_zone(session, "formatzone")
    _logged_command(session, zone, "format-relais", 5)
    plaintext = _token(session, "verlauf-format", [("zone.read", None), ("audit.read", None)])

    log = _history(session, plaintext, zone)["switching_log"]
    expected = server.device_commands(
        session, plaintext, zone=zone.display_name, from_at=_HISTORY_FROM, to_at=_HISTORY_TO
    )

    assert log == expected
    assert expected  # der Vergleich beweist nur etwas, wenn es einen Eintrag gibt


def test_temperature_history_without_audit_read_has_no_log_but_a_note(session: Session) -> None:
    zone = create_zone(session, "ohneprotokoll")
    _history_row(session, zone, 10)
    _logged_command(session, zone, "geheim-relais", 12)
    plaintext = _token(session, "verlauf-nur-zone", [("zone.read", None)])

    result = _history(session, plaintext, zone)

    assert result["switching_log"] is None
    assert result["switching_log_note"] == (
        "Das Schaltprotokoll braucht das Recht audit.read; dieses Token hat es nicht."
    )
    assert result["summary"]["sample_count"] == 1  # type: ignore[index]
    assert "geheim-relais" not in str(result)


def test_temperature_history_zone_scoped_audit_read_shows_the_log_of_exactly_that_zone(
    session: Session,
) -> None:
    """`audit.read` ist raumbezogen: für diese Zone vergeben zeigt es deren Schaltprotokoll."""
    zone = create_zone(session, "zonenprotokoll")
    other = create_zone(session, "andere-zone")
    _logged_command(session, zone, "zonen-relais", 12)
    _logged_command(session, other, "andere-relais", 13)
    plaintext = _token(
        session, "verlauf-zonenaudit", [("zone.read", zone.id), ("audit.read", zone.id)]
    )

    result = _history(session, plaintext, zone)

    assert result["switching_log_note"] is None
    log = result["switching_log"]
    assert isinstance(log, list) and [row["device"] for row in log] == ["zonen-relais"]


def test_temperature_history_audit_read_for_another_zone_gives_no_log(session: Session) -> None:
    """Nur eine andere Zone im `audit.read`: die Messreihe kommt, das Protokoll nicht."""
    zone = create_zone(session, "lesezone")
    other = create_zone(session, "protokollzone")
    _logged_command(session, zone, "lese-relais", 12)
    plaintext = _token(
        session, "verlauf-fremdaudit", [("zone.read", zone.id), ("audit.read", other.id)]
    )

    result = _history(session, plaintext, zone)

    assert result["switching_log"] is None
    assert result["switching_log_note"]


def test_temperature_history_needs_zone_read_even_with_audit_read(session: Session) -> None:
    zone = create_zone(session, "nurprotokoll")
    plaintext = _token(session, "verlauf-nur-audit", [("audit.read", None)])

    with pytest.raises(LookupError, match="Zone nicht gefunden"):
        _history(session, plaintext, zone)


def test_temperature_history_zone_scoped_read_covers_only_that_zone(session: Session) -> None:
    own = create_zone(session, "eigenverlauf")
    foreign = create_zone(session, "fremdverlauf")
    _history_row(session, own, 10, temperature="20.0")
    _history_row(session, foreign, 10, temperature="25.0")
    plaintext = _token(session, "verlauf-einzelzone", [("zone.read", own.id)])

    result = _history(session, plaintext, own)
    assert result["summary"]["measured_max_c"] == 20.0  # type: ignore[index]

    with pytest.raises(LookupError, match="Zone nicht gefunden") as unknown:
        _history(session, plaintext, foreign)
    # Eine nicht sichtbare Zone sieht aus wie eine, die es nicht gibt.
    with pytest.raises(LookupError) as missing:
        server.temperature_history(session, plaintext, 999_999)
    assert str(unknown.value) == str(missing.value)


def test_temperature_history_without_zone_read_is_denied(session: Session) -> None:
    zone = create_zone(session, "ohnerecht")
    plaintext = _token(session, "verlauf-ohne", [("device.read", None)])

    with pytest.raises((Forbidden, LookupError)):
        _history(session, plaintext, zone)


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"hours": 0}, "hours muss zwischen 1 und 168"),
        ({"hours": 169}, "hours muss zwischen 1 und 168"),
        ({"from_at": _HISTORY_TO, "to_at": _HISTORY_FROM}, "from_at muss vor to_at"),
        ({"from_at": _HISTORY_FROM, "to_at": _HISTORY_FROM}, "from_at muss vor to_at"),
        (
            {"from_at": _HISTORY_FROM, "to_at": _HISTORY_FROM + timedelta(days=7, minutes=1)},
            "höchstens 7 Tage",
        ),
        ({"max_points": 9}, "max_points muss zwischen 10 und 1000"),
        ({"max_points": 1001}, "max_points muss zwischen 10 und 1000"),
        ({"log_limit": 0}, "log_limit muss zwischen 1 und 500"),
        ({"log_limit": 501}, "log_limit muss zwischen 1 und 500"),
    ],
)
def test_temperature_history_refuses_out_of_range_values(
    session: Session, arguments: dict[str, object], message: str
) -> None:
    zone = create_zone(session, "grenzverlauf")
    plaintext = _token(session, "verlauf-grenzen", [("zone.read", None), ("audit.read", None)])

    with pytest.raises(ValueError, match=message):
        _history(session, plaintext, zone, **arguments)


def test_temperature_history_naive_bounds_are_utc_and_aware_ones_are_converted(
    session: Session,
) -> None:
    zone = create_zone(session, "zeitangaben")
    _history_row(session, zone, 30)  # 08:30 UTC
    plaintext = _token(session, "verlauf-zeit", [("zone.read", None)])
    plus_two = timezone(timedelta(hours=2))

    naive = _history(session, plaintext, zone)
    aware = _history(
        session,
        plaintext,
        zone,
        from_at=datetime(2026, 8, 29, 10, 0, tzinfo=plus_two),  # 08:00 UTC
        to_at=datetime(2026, 8, 29, 12, 0, tzinfo=plus_two),
    )

    assert naive["from"] == aware["from"] == "2026-08-29T08:00:00+00:00"
    assert naive["summary"] == aware["summary"]
    assert aware["summary"]["sample_count"] == 1  # type: ignore[index]


def test_temperature_history_defaults_to_the_last_hours(session: Session) -> None:
    from thermoctl.db.base import utcnow
    from thermoctl.db.models.state import ShadowDecision

    zone = create_zone(session, "letztestunden")
    now = utcnow()
    for ago in (timedelta(hours=1), timedelta(hours=30)):
        session.add(
            ShadowDecision(
                decided_at=now - ago,
                zone_id=zone.id,
                temperature_c=Decimal("20.0"),
                setpoint_reason="Zeitplan",
                would_heat=False,
                outcome_code="aus",
                reason="Test",
            )
        )
    session.flush()
    plaintext = _token(session, "verlauf-stunden", [("zone.read", None)])

    day = server.temperature_history(session, plaintext, zone.id)
    two_days = server.temperature_history(session, plaintext, zone.id, hours=48)

    assert day["summary"]["sample_count"] == 1  # type: ignore[index]
    assert two_days["summary"]["sample_count"] == 2  # type: ignore[index]


def test_temperature_history_gaps_and_unknowns_reach_the_client_as_null(session: Session) -> None:
    from thermoctl.db.models.state import ShadowDecision

    zone = create_zone(session, "altzeilen")
    session.add(
        ShadowDecision(  # Zeile aus der Zeit vor den Spalten für Absenkung
            decided_at=_HISTORY_FROM + timedelta(minutes=10),
            zone_id=zone.id,
            temperature_c=Decimal("19.5"),
            setpoint_c=Decimal("21.0"),
            setpoint_reason="Zeitplan",
            would_heat=False,
            outcome_code="aus",
            reason="Test",
        )
    )
    session.flush()
    plaintext = _token(session, "verlauf-alt", [("zone.read", None)])

    result = _history(session, plaintext, zone)

    (point,) = result["points"]  # type: ignore[misc]
    assert point["scheduled_setpoint_c"] is None
    assert point["solar_setback_k"] is None
    assert point["measured_c"] == 19.5
    assert result["summary"]["buckets_without_data"] == 119  # type: ignore[index]  # 120 Fächer


def test_temperature_history_range_errors_reach_the_client_with_their_message(
    session: Session, monkeypatch
) -> None:
    zone = create_zone(session, "clientfehler")
    plaintext = _token(session, "verlauf-client", [("zone.read", None)])
    tools = _recording_tools(session, monkeypatch, lambda: plaintext)

    with pytest.raises(ToolError, match="hours muss zwischen 1 und 168"):
        tools["temperature_history"](zone.id, hours=0)  # type: ignore[operator]
    with pytest.raises(ToolError, match="Zone nicht gefunden"):
        tools["temperature_history"](999_999)  # type: ignore[operator]
    assert tools["temperature_history"](zone.id)["switching_log"] is None  # type: ignore[operator]


def test_a_foreign_value_error_stays_hidden_from_the_client(session: Session, monkeypatch) -> None:
    """Nur `HistoryRangeError` ist freigegeben, nicht jeder `ValueError` (der Text kann
    Eingaben des Clients enthalten)."""
    zone = create_zone(session, "fremdfehler")
    plaintext = _token(session, "verlauf-fremd", [("zone.read", None)])
    tools = _recording_tools(session, monkeypatch, lambda: plaintext)
    monkeypatch.setattr(
        server, "history_series", lambda *_a: (_ for _ in ()).throw(ValueError("geheim"))
    )

    with pytest.raises(ValueError, match="geheim") as raised:
        tools["temperature_history"](zone.id)  # type: ignore[operator]
    assert not isinstance(raised.value, ToolError)


def test_mcp_fault_notification_switch_is_written_audited_and_read_back(session: Session) -> None:
    from thermoctl.db.models.operations import AuditEvent

    zone = create_zone(session, "meldezone")
    source(session, "mcp")
    plaintext = _token(
        session, "meldeschreiber", [("zone.read", zone.id), ("zone.manage", zone.id)]
    )
    assert server.list_zones(session, plaintext)[0]["fault_notifications_enabled"] is True

    result = server.set_fault_notifications(session, plaintext, zone.id, False)

    assert (result["zone"], result["fault_notifications_enabled"]) == (zone.name, False)
    assert isinstance(result["change_id"], int)
    assert zone.fault_notifications_enabled is False
    assert server.list_zones(session, plaintext)[0]["fault_notifications_enabled"] is False
    entry = session.scalars(
        select(AuditEvent).where(AuditEvent.object_type == "zone_settings")
    ).one()
    assert entry.summary == (
        f"Ausfallbenachrichtigungen für Zone '{zone.display_name}' auf „aus“ gestellt"
    )
    assert entry.actor_token_id is not None
    # Derselbe Wert noch einmal: keine zweite Zeile.
    server.set_fault_notifications(session, plaintext, zone.id, False)
    remaining = session.scalars(
        select(AuditEvent).where(AuditEvent.object_type == "zone_settings")
    ).all()
    assert len(remaining) == 1


def test_mcp_fault_notification_switch_needs_zone_manage_and_a_visible_zone(
    session: Session,
) -> None:
    zone = create_zone(session, "gesperrt")
    other = create_zone(session, "fremd")
    reader = _token(session, "nurleser", [("zone.read", zone.id)])
    with pytest.raises(Forbidden):
        server.set_fault_notifications(session, reader, zone.id, False)
    assert zone.fault_notifications_enabled is True
    manager_of_other = _token(
        session, "fremdverwalter", [("zone.read", other.id), ("zone.manage", other.id)]
    )
    with pytest.raises(LookupError):
        server.set_fault_notifications(session, manager_of_other, zone.id, False)
    assert zone.fault_notifications_enabled is True


def test_boost_in_a_locked_zone_is_refused_with_the_reason(session: Session) -> None:
    """Aus sperrt (`adjustment_lock`); das Modell bekommt den Grund statt eines stillen Erfolgs."""
    from tests.helpers import operating_mode
    from thermoctl.db.models.override import ZoneOverride

    zone = zone_with_schedule(session, "boostaus", [(1, 0, "tag-aus", Decimal("21.0"))])
    zone.operating_mode = operating_mode(session, "off")
    session.flush()
    source(session, "mcp")
    plaintext = _token(
        session, "boostaus", [("zone.read", zone.id), ("override.create", zone.id)]
    )

    with pytest.raises(ValueError, match="ausgeschaltet"):
        server.boost(session, plaintext, zone.id)
    assert session.query(ZoneOverride).count() == 0
