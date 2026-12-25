"""0 °C as the frost setpoint (card F4821F93): refused with a notice on every way in, stored
zeros stay untouched and are shown with a notice in the interface, REST and MCP."""

from collections.abc import Callable
from datetime import datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.helpers import create_mode, create_settings, create_zone, source, user_with_permissions
from tests.test_ui_api_rooms import _csrf as csrf
from thermoctl.db.models.operations import AuditEvent, Setting
from thermoctl.db.models.zone import Zone, ZoneSetpoint
from thermoctl.domain.credentials.tokens import issue_token
from thermoctl.domain.modes import (
    FROST_ZERO_REFUSED,
    FROST_ZERO_STORED,
    DomainError,
    step_setpoint,
    update_setpoints,
)
from thermoctl.domain.remote_control import set_setpoint
from thermoctl.mcp import server

NOW = datetime(2026, 12, 24, 9, 0)
RIGHTS: list[tuple[str, int | None]] = [("zone.read", None), ("setpoint.write", None)]


@pytest.fixture
def zone(session: Session) -> Zone:
    create_settings(session)
    for code in ("web", "api", "system"):
        source(session, code)
    zone = create_zone(session, "frostraum")
    session.commit()
    return zone


def _frost_id(session: Session) -> int:
    settings = session.get(Setting, 1)
    assert settings is not None
    return settings.frost_protection_mode_id


def _store(session: Session, zone: Zone, mode_id: int, value: str) -> None:
    session.add(
        ZoneSetpoint(zone_id=zone.id, setpoint_mode_id=mode_id, temperature_c=Decimal(value))
    )
    session.commit()


def _stored(session: Session, zone: Zone, mode_id: int) -> Decimal | None:
    session.expire_all()
    return session.scalar(
        select(ZoneSetpoint.temperature_c).where(
            ZoneSetpoint.zone_id == zone.id, ZoneSetpoint.setpoint_mode_id == mode_id
        )
    )


def _token(session: Session) -> str:
    user = user_with_permissions(session, "frostleser", RIGHTS)
    plaintext = issue_token(session, user, "frost", RIGHTS, None)[1]
    session.commit()
    return plaintext


@pytest.mark.parametrize("value", ["0", "0.0", "-0"])
def test_zero_is_refused_and_nothing_is_written(session: Session, zone: Zone, value: str) -> None:
    frost = _frost_id(session)
    other = create_mode(session, "tag")
    with pytest.raises(DomainError) as refused:
        update_setpoints(
            session, zone, {other.id: Decimal("21"), frost: Decimal(value)}, user_id=None
        )
    assert refused.value.notice == FROST_ZERO_REFUSED
    assert _stored(session, zone, frost) is None
    assert _stored(session, zone, other.id) is None
    assert session.scalars(select(AuditEvent)).all() == []


@pytest.mark.parametrize("value", ["0.1", "-0.5", "5", None])
def test_other_values_and_removing_stay_allowed(
    session: Session, zone: Zone, value: str | None
) -> None:
    frost = _frost_id(session)
    _store(session, zone, frost, "0.0")
    new = None if value is None else Decimal(value)
    update_setpoints(session, zone, {frost: new}, user_id=None)
    session.commit()
    assert _stored(session, zone, frost) == new


def test_zero_stays_allowed_for_every_other_mode(session: Session, zone: Zone) -> None:
    mode = create_mode(session, "garage")
    update_setpoints(session, zone, {mode.id: Decimal("0")}, user_id=None)
    session.commit()
    assert _stored(session, zone, mode.id) == Decimal("0")


def test_the_dial_from_outside_is_refused_too(session: Session, zone: Zone) -> None:
    """Home Assistant, kiosk, panel and buttons: without a schedule the frost mode applies."""
    _store(session, zone, _frost_id(session), "5.0")
    with pytest.raises(DomainError) as refused:
        set_setpoint(session, zone, Decimal("0"), NOW, source="system")
    assert refused.value.notice == FROST_ZERO_REFUSED
    assert _stored(session, zone, _frost_id(session)) == Decimal("5.0")


@pytest.mark.parametrize(("start", "direction"), [("0.5", -1), ("-0.5", 1)])
def test_a_step_does_not_land_on_zero(
    session: Session, zone: Zone, start: str, direction: int
) -> None:
    frost = _frost_id(session)
    _store(session, zone, frost, start)
    with pytest.raises(DomainError) as refused:
        step_setpoint(session, zone, frost, direction)
    assert refused.value.notice == FROST_ZERO_REFUSED
    assert _stored(session, zone, frost) == Decimal(start)


def test_a_first_step_does_not_create_a_zero(session: Session, zone: Zone) -> None:
    frost = _frost_id(session)
    with pytest.raises(DomainError) as refused:
        step_setpoint(session, zone, frost, -1, fallback=Decimal("0.5"))
    assert refused.value.notice == FROST_ZERO_REFUSED
    assert _stored(session, zone, frost) is None


def test_steps_beside_zero_and_in_other_modes_still_work(session: Session, zone: Zone) -> None:
    frost = _frost_id(session)
    mode = create_mode(session, "garage")
    _store(session, zone, frost, "1.0")
    _store(session, zone, mode.id, "0.5")
    assert step_setpoint(session, zone, frost, -1) == Decimal("0.5")
    assert step_setpoint(session, zone, mode.id, -1) == Decimal("0.0")


def test_rest_refuses_zero_and_shows_a_stored_one(
    client: TestClient, session: Session, zone: Zone
) -> None:
    frost = _frost_id(session)
    headers = {"Authorization": f"Bearer {_token(session)}"}
    url = f"/api/v1/zones/{zone.id}/setpoints"
    body = {"setpoints": [{"mode_id": frost, "temperature_c": "0"}]}

    refused = client.put(url, headers=headers, json=body)
    assert refused.status_code == 422
    assert FROST_ZERO_REFUSED in refused.text
    assert _stored(session, zone, frost) is None
    assert [e["notice"] for e in client.get(url, headers=headers).json()] == [None]

    _store(session, zone, frost, "0.0")
    (entry,) = client.get(url, headers=headers).json()
    assert Decimal(entry["temperature_c"]) == 0
    assert entry["notice"] == FROST_ZERO_STORED
    assert _stored(session, zone, frost) == 0  # shown, not changed


def test_mcp_shows_a_stored_zero(session: Session, zone: Zone) -> None:
    """MCP has no tool that writes a mode setpoint (docs/mcp.md), so it only shows it."""
    mode = create_mode(session, "garage")
    _store(session, zone, _frost_id(session), "0.0")
    _store(session, zone, mode.id, "0.0")
    entries = server.read_setpoints(session, _token(session), zone.id)
    assert {e["mode"]: e.get("notice") for e in entries} == {
        "Frost": FROST_ZERO_STORED,
        "Garage": None,
    }


def test_the_interface_refuses_zero_and_shows_a_stored_one(
    client_als: Callable[[list[tuple[str, int | None]]], TestClient], session: Session, zone: Zone
) -> None:
    frost = _frost_id(session)
    client = client_als(RIGHTS)
    headers = csrf(client)
    url = f"/ui-api/rooms/{zone.id}"

    refused = client.put(
        f"{url}/modes/{frost}/setpoint", headers=headers, json={"temperature_c": "0"}
    )
    assert refused.status_code == 422
    assert refused.json()["detail"] == FROST_ZERO_REFUSED
    (mode,) = client.get(url).json()["modes"]
    assert (mode["notice"], mode["zero_refused"]) == (None, FROST_ZERO_REFUSED)

    _store(session, zone, frost, "0.0")
    other = create_mode(session, "garage")
    _store(session, zone, other.id, "0.0")
    modes = {m["mode_id"]: m for m in client.get(url).json()["modes"]}
    assert modes[frost]["notice"] == FROST_ZERO_STORED
    assert (modes[other.id]["notice"], modes[other.id]["zero_refused"]) == (None, None)
    assert _stored(session, zone, frost) == 0
