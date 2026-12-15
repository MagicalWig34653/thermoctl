"""Ein sichtbarer Raum wird an genau einer Stelle gesucht (Karte C9DB756B).

`domain.authz.visible_zone` ist die Regel „unbekannt = nicht sichtbar“. Die Adapter
(REST, Weboberfläche, Wandtablett, MCP) übersetzen nur das `None` in ihren Fehler. Geprüft
wird der Syntaxbaum: niemand sonst filtert `visible_zones(...)` selbst nach einer Kennung.
"""

import ast
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

import thermoctl
from tests.helpers import create_settings, create_zone, user_with_permissions
from thermoctl.domain.credentials.sessions import COOKIE_NAME, create_session
from thermoctl.domain.credentials.tokens import issue_token
from thermoctl.domain.principal import Principal
from thermoctl.mcp import server

PACKAGE = Path(thermoctl.__file__).parent
HOME = PACKAGE / "domain" / "authz.py"
UNKNOWN = 999_999


def _calls_visible_zones(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    return getattr(node.func, "id", getattr(node.func, "attr", "")) == "visible_zones"


def _picks_by_id(node: ast.GeneratorExp | ast.ListComp | ast.SetComp) -> bool:
    """`x.id == ...` als Bedingung oder Ergebnis, mit `x` aus `visible_zones(...)`."""
    for generator in node.generators:
        if not _calls_visible_zones(generator.iter) or not isinstance(generator.target, ast.Name):
            continue
        for part in (*generator.ifs, node.elt):
            if (
                isinstance(part, ast.Compare)
                and isinstance(part.ops[0], ast.Eq)
                and any(
                    isinstance(side, ast.Attribute)
                    and side.attr == "id"
                    and getattr(side.value, "id", "") == generator.target.id
                    for side in (part.left, *part.comparators)
                )
            ):
                return True
    return False


def _own_lookups(path: Path) -> list[str]:
    return [
        f"{path.relative_to(PACKAGE)}:{node.lineno}"
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, (ast.GeneratorExp, ast.ListComp, ast.SetComp)) and _picks_by_id(node)
    ]


def test_a_visible_room_is_looked_up_in_one_place_only() -> None:
    assert _own_lookups(HOME), "der Test findet die Suche an ihrer Heimat nicht"
    elsewhere = [
        lookup
        for path in sorted(PACKAGE.rglob("*.py"))
        if path != HOME
        for lookup in _own_lookups(path)
    ]
    assert elsewhere == []


def test_unknown_and_invisible_rooms_are_both_no_room(session: Session) -> None:
    from thermoctl.domain.authz import visible_zone

    create_settings(session)
    own = create_zone(session, "eigener-raum")
    foreign = create_zone(session, "fremder-raum")
    principal = Principal(user_id=1, token_id=None, grants=frozenset({("zone.read", own.id)}))

    assert visible_zone(session, principal, own.id) is own
    assert visible_zone(session, principal, foreign.id) is None
    assert visible_zone(session, principal, UNKNOWN) is None
    assert visible_zone(session, principal, own.id, "device.read") is None


def test_every_adapter_answers_unknown_and_invisible_rooms_alike(
    client: TestClient, session: Session
) -> None:
    """Über die echten Wege: REST mit Token, Oberfläche mit Sitzung, MCP mit Token.

    Das Wandtablett prüft dasselbe in `test_kiosk_api.py`.
    """
    create_settings(session)
    own = create_zone(session, "eigener-raum")
    foreign = create_zone(session, "fremder-raum")
    permissions = [("zone.read", own.id)]
    user = user_with_permissions(session, "nur-ein-raum", permissions)
    _token, plaintext = issue_token(session, user, "nur-ein-raum", permissions, None)
    _http_session, secret = create_session(session, user, 3600)
    client.cookies.set(COOKIE_NAME, secret)
    headers = {"Authorization": f"Bearer {plaintext}"}

    for path in ("/api/v1/zones/{}", "/ui-api/rooms/{}"):
        assert client.get(path.format(own.id), headers=headers).status_code == 200
        answers = [
            client.get(path.format(zone_id), headers=headers)
            for zone_id in (foreign.id, UNKNOWN)
        ]
        assert [answer.status_code for answer in answers] == [404, 404]
        assert answers[0].json() == answers[1].json()

    assert server.zone_state(session, plaintext, own.id)
    messages = []
    for zone_id in (foreign.id, UNKNOWN):
        with pytest.raises(LookupError) as refused:
            server.zone_state(session, plaintext, zone_id)
        messages.append(str(refused.value))
    assert messages[0] == messages[1]
