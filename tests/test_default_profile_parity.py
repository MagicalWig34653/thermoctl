"""Grundsatz 6: das anlagenweite Vorgabeprofil wird einmal in der Domäne bestimmt
(`default_profile_id`); REST und MCP rufen nur auf und müssen dasselbe Profil nennen --
mit gesetzter Anlagenvorgabe wie ohne (dann gilt das Migrationsprofil).
Je Endpunkt und Werkzeug: ohne Recht 403 beziehungsweise `Forbidden`."""

from collections.abc import Callable
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.helpers import create_settings, source, user_with_permissions
from thermoctl.db.models.operations import Setting
from thermoctl.domain.authz import Forbidden
from thermoctl.domain.credentials.tokens import issue_token
from thermoctl.domain.sensor_failure_policy import (
    ProfileValues,
    default_profile_id,
    effective_default_profile,
    migration_default_profile_id,
    save_profile,
)
from thermoctl.mcp import server

MIGRATION = ProfileValues("Notbetrieb Vorgabe", 600, 1200, 60, 2, D("1"), ())
EIGEN = ProfileValues("Eigenes Profil", 300, 900, 30, 3, D("0.5"), ())

PAYLOAD = {
    "fixed_on_seconds": 900,
    "fixed_off_seconds": 1200,
    "recovery_seconds": 60,
    "recovery_samples": 2,
    "warm_restart_hysteresis_k": "1",
    "curve_points": [],
    "emergency_setpoint_c": "17.5",
}


def _bearer(session: Session, name: str, permissions: list[tuple[str, int | None]]) -> str:
    source(session, "web")
    user_record = user_with_permissions(session, name, permissions)
    _token, plaintext = issue_token(session, user_record, name, permissions, None)
    return plaintext


def _select_default(session: Session, profile_id: int | None) -> None:
    row = session.get(Setting, 1)
    assert row is not None
    row.sensor_failure_default_profile_id = profile_id
    session.flush()


@pytest.mark.parametrize("gesetzt", [False, True])
def test_domain_resolves_the_default_profile_once(session: Session, gesetzt: bool) -> None:
    create_settings(session)
    migration = save_profile(session, MIGRATION)
    eigen = save_profile(session, EIGEN)
    if gesetzt:
        _select_default(session, eigen.id)
    erwartet = eigen.id if gesetzt else migration_default_profile_id(session)

    assert default_profile_id(session) == erwartet
    assert effective_default_profile(session).id == erwartet
    assert migration.id != eigen.id


@pytest.mark.parametrize("gesetzt", [False, True])
def test_rest_and_mcp_name_the_same_default_profile(
    client: TestClient, session: Session, gesetzt: bool
) -> None:
    create_settings(session)
    save_profile(session, MIGRATION)
    eigen = save_profile(session, EIGEN)
    if gesetzt:
        _select_default(session, eigen.id)
    plaintext = _bearer(session, "parity-leser", [("zone.read", None), ("setting.manage", None)])
    head = {"Authorization": f"Bearer {plaintext}"}

    rest_read = client.get("/api/v1/control/sensor-failure-defaults", headers=head).json()
    mcp_read = server.read_sensor_failure_defaults_tool(session, plaintext)
    assert rest_read["profile_id"] == mcp_read["profile_id"] == default_profile_id(session)
    assert rest_read["profile_name"] == mcp_read["profile_name"]

    # Beide schreiben in dasselbe Profil, nicht in ein selbst bestimmtes.
    rest_put = client.put(
        "/api/v1/control/sensor-failure-defaults", json=PAYLOAD, headers=head
    ).json()
    mcp_put = server.set_sensor_failure_defaults_tool(
        session,
        plaintext,
        fixed_on_seconds=900,
        fixed_off_seconds=1200,
        recovery_seconds=60,
        recovery_samples=2,
        warm_restart_hysteresis_k=D("1"),
        emergency_setpoint_c=D("17.5"),
    )
    assert rest_put["profile_id"] == mcp_put["profile_id"] == mcp_read["profile_id"]


@pytest.fixture
def api_without_right(
    client: TestClient, session: Session
) -> Callable[[str, str], int]:
    create_settings(session)
    save_profile(session, MIGRATION)
    plaintext = _bearer(session, "parity-ohne-recht", [("zone.manage", None)])
    head = {"Authorization": f"Bearer {plaintext}"}

    def call(method: str, url: str) -> int:
        return client.request(method, url, json=PAYLOAD, headers=head).status_code

    return call


def test_rest_get_without_zone_read_is_403(api_without_right: Callable[[str, str], int]) -> None:
    assert api_without_right("GET", "/api/v1/control/sensor-failure-defaults") == 403


def test_rest_put_without_setting_manage_is_403(
    api_without_right: Callable[[str, str], int],
) -> None:
    assert api_without_right("PUT", "/api/v1/control/sensor-failure-defaults") == 403


def test_mcp_tools_without_the_right_are_forbidden(session: Session) -> None:
    create_settings(session)
    save_profile(session, MIGRATION)
    plaintext = _bearer(session, "parity-mcp-ohne-recht", [("zone.manage", None)])

    with pytest.raises(Forbidden):
        server.read_sensor_failure_defaults_tool(session, plaintext)
    with pytest.raises(Forbidden):
        server.set_sensor_failure_defaults_tool(
            session,
            plaintext,
            fixed_on_seconds=900,
            fixed_off_seconds=1200,
            recovery_seconds=60,
            recovery_samples=2,
            warm_restart_hysteresis_k=D("1"),
            emergency_setpoint_c=D("17.5"),
        )
