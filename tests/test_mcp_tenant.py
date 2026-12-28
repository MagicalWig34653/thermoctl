"""thermoctl-mcp für Mieter (Konzept „Zwei MCP-Server“): Vorauswahl, alle 42 Werkzeuge mit
einem Mieterkonto, Widerruf beim Sperren des Kontos, Hinweis bei der Zustimmung."""

import base64
import hashlib
import json
from collections.abc import Callable
from contextlib import nullcontext
from datetime import date
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.testclient import TestClient as AsgiClient

from tests.helpers import (
    create_device,
    create_device_command,
    create_shadow_decision,
    create_zone_state,
    ensure_permission,
    source,
    token_with_permissions,
    user_with_permissions,
    zone_with_schedule,
)
from tests.test_mcp_http_app import _rpc, _settings, _SharedSession
from tests.test_web_oauth_consent import _csrf
from thermoctl.db.models.credential import ApiToken
from thermoctl.db.models.oauth import OAuthAuthorizationCode, OAuthRefreshToken
from thermoctl.db.models.schedule import SchedulePoint
from thermoctl.db.models.zone import Zone
from thermoctl.domain import change_log
from thermoctl.domain import oauth as oauth_domain
from thermoctl.domain.administration import set_user_active
from thermoctl.domain.credentials.sessions import create_session
from thermoctl.domain.credentials.tokens import issue_token, resolve_token
from thermoctl.domain.token_presets import PRESETS
from thermoctl.domain.ui_profile import WebUiProfile
from thermoctl.mcp import server
from thermoctl.mcp.http_app import create_mcp_asgi_app

TENANT = {
    "zone.read",
    "device.read",
    "override.create",
    "override.cancel",
    "vacation.manage",
    "schedule.manage",
}
FOREIGN = "fremdwohnung"


def test_tenant_preset_is_exactly_the_agreed_selection() -> None:
    assert PRESETS["tenant"] == TENANT


# -- alle 42 Werkzeuge mit Mieterkonto ---------------------------------------------------


def _tools(session: Session, monkeypatch: pytest.MonkeyPatch, plaintext: str) -> dict:
    tools: dict[str, Callable] = {}

    class Recording:
        def tool(self, name: str | None = None):  # type: ignore[no-untyped-def]
            def register(function):  # type: ignore[no-untyped-def]
                tools[str(name)] = function
                return function

            return register

        def run(self, transport: str = "stdio", **kwargs: object) -> None:
            raise AssertionError("kein Transport")

    monkeypatch.setattr(server, "session_scope", lambda _factory: nullcontext(session))
    server._register_tools(Recording(), object(), plaintext)  # type: ignore[arg-type]
    return tools


def _plant(session: Session) -> tuple[Zone, Zone, dict[str, int]]:
    """Eigene Wohnung und fremde Wohnung, die fremde mit Spuren in jedem Protokoll."""
    for code in (*TENANT, "zone.manage", "token.self"):
        ensure_permission(session, code)  # mit dem Raumbezug des echten Seeds
    own = zone_with_schedule(session, "eigenzimmer", [(1, 0, "tag-eigen", Decimal("20.0"))])
    foreign = Zone(
        name=FOREIGN,
        display_name=FOREIGN.capitalize(),
        operating_mode_id=own.operating_mode_id,
        sensor_failure_enabled=False,
    )
    session.add(foreign)
    session.flush()
    source(session, "api")
    source(session, "web")
    create_zone_state(session, own)
    create_zone_state(session, foreign)
    create_shadow_decision(session, own)
    create_shadow_decision(session, foreign)
    create_device_command(session, foreign, create_device(session, f"{FOREIGN}-ventil"))
    from thermoctl.domain.sensor_failure_policy import ProfileValues, save_profile

    save_profile(session, ProfileValues("Notbetrieb Vorgabe", 600, 1200, 60, 2, Decimal("1"), ()))
    owner = user_with_permissions(session, f"{FOREIGN}-nutzer", [("override.create", None)])
    foreign_token = token_with_permissions(session, owner, [("override.create", None)])
    recorded = change_log.create_override(
        session,
        change_log.Actor(owner.id, foreign_token.id, "api"),
        foreign,
        Decimal("23.0"),
        None,
    )
    return own, foreign, {"foreign_change": recorded.change_id}


def _tenant_token(session: Session, zone_id: int | None) -> str:
    """Konto eines Mieters (raumbezogen, mit `zone_id=None` für die ganze Anlage) und ein
    Token mit der Vorauswahl „Mieter“."""
    grants = [
        (code, None if code == "vacation.manage" else zone_id) for code in sorted(TENANT)
    ]
    user = user_with_permissions(
        session, "mieter", [*grants, ("token.self", None)], ui_profile=WebUiProfile.TENANT
    )
    _token, plaintext = issue_token(session, user, "ki", grants, None)
    return plaintext


def _calls(zone_id: int, point_id: int, change_id: int) -> dict[str, tuple]:
    return {
        "list_zones": (),
        "zone_state": (zone_id,),
        "explain_setpoint": (zone_id,),
        "read_schedule": (zone_id,),
        "read_setpoints": (zone_id,),
        "list_devices": (),
        "shadow_decisions": (zone_id,),
        "device_commands": (),
        "list_changes": (),
        "revert_change": (change_id,),
        "temperature_history": (zone_id,),
        "read_emergency_state": (zone_id,),
        "override": (zone_id, Decimal("21.0")),
        "cancel_override": (zone_id,),
        "boost": (zone_id,),
        "read_vacation": (),
        "vacation": (date(2027, 1, 1), date(2027, 1, 10), Decimal("15.0")),
        "cancel_vacation": (),
        "read_control_parameters": (zone_id,),
        "set_control_parameters": (zone_id, "hysteresis_k", Decimal("0.4")),
        "read_pi_state": (zone_id,),
        "reset_pi_integral": (zone_id,),
        "set_pi_integral": (zone_id, Decimal("0.5")),
        "set_fault_notifications": (zone_id, False),
        "read_control": (),
        "force_dry_run": (),
        "read_sensor_failure_defaults": (),
        "set_sensor_failure_defaults": (600, 1200, 60, 2, Decimal("1"), Decimal("16")),
        "read_sensor_failure_policy": (zone_id,),
        "set_sensor_failure_policy": (zone_id, False),
        "move_schedule_point": (zone_id, point_id, 4, 480),
        # Water meters: a tenant preset carries neither right. The ids match no room.
        "list_meter_points": (),
        "read_consumption": (999999,),
        "acknowledge_flow": (999999, "all_ok"),
        "list_discovered_meters": (),
        "dismiss_discovered_meter": ("none",),
        "adopt_meter": ("none", "New"),
        "update_meter_point": (999999, "New", None),
        "replace_meter": (999999, "none", Decimal("1")),
        "remove_meter_point": (999999, True),
        "read_meter_settings": (),
        "set_meter_settings": (True, 6, 12, 31, 30, 1095),
    }


def _run(tools: dict, calls: dict[str, tuple]) -> dict[str, tuple[bool, str]]:
    results = {}
    for name, arguments in calls.items():
        try:
            results[name] = (True, json.dumps(tools[name](*arguments), default=str))
        except Exception as exc:
            results[name] = (False, str(exc))
    return results


# Was ein Mieter nirgends darf, gleich wie weit sein Konto reicht.
NEVER = {
    "device_commands",
    "list_changes",
    "set_control_parameters",
    "set_fault_notifications",
    "read_pi_state",
    "reset_pi_integral",
    "set_pi_integral",
    "force_dry_run",
    "set_sensor_failure_defaults",
    "set_sensor_failure_policy",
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
# Anlagenweite Angaben: ein auf Räume beschränktes Konto bekommt sie nicht.
PLANT_WIDE = {"list_devices", "read_vacation", "read_control", "read_sensor_failure_defaults"}


def _own_point(session: Session, zone: Zone) -> int:
    point = session.scalars(select(SchedulePoint).where(SchedulePoint.zone_id == zone.id)).first()
    assert point is not None
    return point.id


@pytest.mark.parametrize("room_bound", [True, False], ids=["raumbezogen", "anlagenweit"])
def test_all_42_tools_with_a_tenant_account(
    session: Session, monkeypatch: pytest.MonkeyPatch, room_bound: bool
) -> None:
    own, _foreign, ids = _plant(session)
    tools = _tools(session, monkeypatch, _tenant_token(session, own.id if room_bound else None))
    own_change = tools["override"](own.id, Decimal("21.0"))["change_id"]
    calls = _calls(own.id, _own_point(session, own), own_change)
    assert calls.keys() == tools.keys()
    assert len(calls) == 42

    results = _run(tools, calls)

    refused = NEVER | PLANT_WIDE if room_bound else NEVER
    # `cancel_override`/`revert_change` laufen nach dem Zurücknehmen ins Leere; sie sind hier
    # trotzdem erlaubt (kein Rechtefehler).
    for name, (ok, text) in results.items():
        if name in refused:
            assert not ok and ("Recht" in text or "Anlagensicht" in text), (name, text)
        else:
            assert ok or "Recht" not in text, (name, text)
    failed = {n: t for n, (ok, t) in results.items() if not ok and n not in refused}
    assert set(failed) <= {"cancel_override"}, failed
    if room_bound:
        for name, (_ok, text) in results.items():
            assert FOREIGN not in text.lower(), (name, text)


def test_room_bound_tenant_gets_nothing_of_the_foreign_flat(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    own, foreign, ids = _plant(session)
    tools = _tools(session, monkeypatch, _tenant_token(session, own.id))
    calls = _calls(foreign.id, _own_point(session, own), ids["foreign_change"])
    zoned = {name: args for name, args in calls.items() if args and args[0] == foreign.id}
    assert len(zoned) == 19  # revert_change nimmt eine Eintragsnummer, eigener Test

    for name, (ok, text) in _run(tools, zoned).items():
        assert not ok, (name, text)
        assert text == "Zone nicht gefunden", (name, text)


def test_reverting_a_foreign_change_tells_nothing_about_it(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fremder Eintrag und nicht vorhandener Eintrag antworten gleich -- sonst ließen sich
    Ids, Raumnummern und Änderungsarten der Nachbarn abfragen."""
    own, foreign, ids = _plant(session)
    tools = _tools(session, monkeypatch, _tenant_token(session, own.id))
    change_id = ids["foreign_change"]

    ok, text = _run(tools, {"revert_change": (change_id,)})["revert_change"]
    _, missing = _run(tools, {"revert_change": (999999,)})["revert_change"]

    assert not ok
    assert text.replace(str(change_id), "N") == missing.replace("999999", "N")


# -- Vorauswahl ausstellen ---------------------------------------------------------------


def _web_user(client: TestClient, session: Session, grants: list) -> int:
    user = user_with_permissions(session, "mieterweb", grants, ui_profile=WebUiProfile.TENANT)
    _http, secret = create_session(session, user, 3600)
    from thermoctl.domain.credentials.sessions import COOKIE_NAME

    client.cookies.set(COOKIE_NAME, secret)
    return user.id


def _room_grants(zone_id: int) -> list[tuple[str, int | None]]:
    return [
        *[(c, zone_id) for c in sorted(TENANT - {"vacation.manage"})],
        ("zone.manage", zone_id),
        ("vacation.manage", None),
        ("token.self", None),
    ]


def test_token_preset_tenant_covers_room_bound_rights(
    client: TestClient, session: Session
) -> None:
    own, _foreign, _ids = _plant(session)
    _web_user(client, session, _room_grants(own.id))

    response = client.post(
        "/ui-api/access/tokens", json={"name": "ki", "preset": "tenant"}, headers=_csrf(client)
    )

    assert response.status_code == 201, response.text
    granted = {(g["code"], g["zone_id"]) for g in response.json()["token"]["permissions"]}
    assert granted == {
        (c, None if c == "vacation.manage" else own.id) for c in TENANT
    }
    listed = client.get("/ui-api/access/tokens").json()["presets"]["tenant"]
    assert set(listed) == TENANT


def test_consent_with_tenant_preset_reaches_the_tools_over_http(
    client: TestClient, session: Session
) -> None:
    """E2E: Zustimmungsseite mit Vorauswahl „Mieter“ und Hinweis, Code, Token, Werkzeug."""
    own, _foreign, _ids = _plant(session)
    _web_user(client, session, _room_grants(own.id))
    verifier = "v" * 64
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    app_client = oauth_domain.register_client(session, "KI", ["https://ki.example/cb"])
    request_id = oauth_domain.start_request(
        session,
        app_client,
        "https://ki.example/cb",
        challenge.decode().rstrip("="),
        _settings().mcp_base_url(),
        None,
        _settings().mcp_base_url(),
    )

    page = client.get(f"/oauth/consent?request={request_id}&preset=tenant").text

    assert "Mieter</option>" in page
    assert "Der Dienst erhält die Daten, die er abfragt" in page
    for code in TENANT - {"vacation.manage"}:
        assert f'value="{code}:{own.id}" checked' in page
    assert 'value="vacation.manage" checked' in page
    assert f'value="zone.manage:{own.id}" checked' not in page
    assert "wurden weggelassen" not in page

    chosen = [f"{c}:{own.id}" for c in sorted(TENANT - {"vacation.manage"})]
    response = client.post(
        "/oauth/consent",
        data={
            "request": request_id,
            "action": "allow",
            "permission": [*chosen, "vacation.manage"],
        },
        headers=_csrf(client),
        follow_redirects=False,
    )
    code = parse_qs(urlsplit(response.headers["location"]).query)["code"][0]
    pair = oauth_domain.exchange_code(
        session,
        app_client.client_id,
        code,
        verifier,
        "https://ki.example/cb",
        None,
        _settings().mcp_base_url(),
    )
    headers = {
        "Authorization": f"Bearer {pair.access_token}",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "MCP-Protocol-Version": "2025-06-18",
        "Host": "thermo.example.invalid",
    }
    app = create_mcp_asgi_app(_settings(), _SharedSession(session))
    with AsgiClient(app, base_url="https://thermo.example.invalid") as mcp:

        def call(name: str) -> str:
            body = {**_rpc("tools/call"), "params": {"name": name, "arguments": {}}}
            return mcp.post("/", json=body, headers=headers).text

        zones = call("list_zones")
        assert "eigenzimmer" in zones
        assert FOREIGN not in zones.lower()
        assert "Recht audit.read fehlt" in call("list_changes")


# -- Mieterwechsel -----------------------------------------------------------------------


def _oauth_pair(session: Session, user) -> tuple[str, str]:  # type: ignore[no-untyped-def]
    verifier = "w" * 64
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    resource = "https://mcp.example"

    def code_for(client_row) -> str:  # type: ignore[no-untyped-def]
        request_id = oauth_domain.start_request(
            session,
            client_row,
            "https://client.example/callback?old=1",
            challenge.decode().rstrip("="),
            resource,
            None,
            resource,
        )
        pending = oauth_domain.load_request(session, request_id)
        assert pending is not None
        return oauth_domain.approve(session, pending, user, [("zone.read", None)])

    client_row = oauth_domain.register_client(
        session, "KI", ["https://client.example/callback?old=1"]
    )
    pair = oauth_domain.exchange_code(
        session,
        client_row.client_id,
        code_for(client_row),
        verifier,
        "https://client.example/callback?old=1",
        None,
        resource,
    )
    code_for(client_row)  # ein zweiter, noch nicht eingelöster Code
    return client_row.client_id, pair.refresh_token


def test_locking_the_account_revokes_tokens_and_oauth_for_good(
    client: TestClient, session: Session
) -> None:
    _plant(session)
    _web_user(client, session, [("user.manage", None), ("zone.read", None)])
    tenant = user_with_permissions(session, "auszieher", [("zone.read", None)])
    other = user_with_permissions(session, "bleibt", [("zone.read", None)])
    _row, bearer = issue_token(session, tenant, "skript", [("zone.read", None)], None)
    kiosk, kiosk_plain = issue_token(
        session, tenant, "tablet", [("zone.read", None)], None, is_kiosk=True
    )
    _row, neighbour = issue_token(session, other, "nachbar", [("zone.read", None)], None)
    client_id, refresh_token = _oauth_pair(session, tenant)

    def switch(active: bool) -> None:
        response = client.put(
            f"/ui-api/access/users/{tenant.id}/active",
            json={"active": active},
            headers=_csrf(client),
        )
        assert response.status_code == 200, response.text

    switch(False)
    switch(True)  # Wiederaktivieren darf nichts wiederbeleben.
    session.expire_all()

    assert resolve_token(session, bearer) is None
    assert all(
        row.revoked_at is not None
        for row in session.scalars(select(ApiToken).where(ApiToken.user_id == tenant.id))
        if not row.is_kiosk
    )
    assert all(
        row.revoked_at is not None
        for row in session.scalars(
            select(OAuthRefreshToken).where(OAuthRefreshToken.user_id == tenant.id)
        )
    )
    assert all(
        row.consumed_at is not None
        for row in session.scalars(
            select(OAuthAuthorizationCode).where(OAuthAuthorizationCode.user_id == tenant.id)
        )
    )
    with pytest.raises(oauth_domain.OAuthError):
        oauth_domain.refresh(session, client_id, refresh_token, None, "https://mcp.example")
    assert resolve_token(session, kiosk_plain) is not None, "Wandtablett ist kein MCP-Zugang"
    assert resolve_token(session, neighbour) is not None
    assert kiosk.revoked_at is None


def test_reactivating_alone_revokes_nothing(session: Session) -> None:
    source(session, "web")
    user = user_with_permissions(session, "nur-an", [("zone.read", None)])
    _row, bearer = issue_token(session, user, "skript", [("zone.read", None)], None)
    set_user_active(session, user, True, actor_id=None)
    assert resolve_token(session, bearer) is not None
