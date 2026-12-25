"""No number in a REST request makes the service fail: it is taken or refused."""

import json
import re
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.helpers import (
    create_device,
    create_mode,
    create_settings,
    create_zone,
    source,
    user_with_permissions,
)
from thermoctl.db.models.lookup import PERMISSIONS
from thermoctl.domain.credentials.tokens import issue_token

# Written as JSON text: a client can send what Python's encoder would refuse.
NUMBERS = ["9223372036854775808", "1" + "0" * 40, "-9223372036854775809", "1e400", "1e30", "NaN"]


def _sample(schema: dict[str, Any], components: dict[str, Any]) -> Any:
    if "$ref" in schema:
        return _sample(components[schema["$ref"].rsplit("/", 1)[-1]], components)
    for choice in ("anyOf", "allOf", "oneOf"):
        if choice in schema:
            return _sample(schema[choice][0], components)
    if "enum" in schema:
        return schema["enum"][0]
    if "const" in schema:
        return schema["const"]
    kind = schema.get("type")
    if kind == "object":
        return {k: _sample(v, components) for k, v in schema.get("properties", {}).items()}
    if kind == "array":
        return [_sample(schema["items"], components)] if "items" in schema else []
    if kind in ("integer", "number"):
        return 1
    if kind == "boolean":
        return True
    return "2030-01-01T00:00:00" if schema.get("format") == "date-time" else "x"


def _json_with(value: Any, number: str) -> list[str]:
    """`value` as JSON, once per number in it with that number replaced."""
    found: list[str] = []

    def walk(node: Any, put: Any) -> None:
        if isinstance(node, dict):
            for key in node:
                walk(node[key], lambda new, key=key, node=node: node.__setitem__(key, new))
        elif isinstance(node, list):
            for index, entry in enumerate(node):
                walk(entry, lambda new, i=index, node=node: node.__setitem__(i, new))
        elif isinstance(node, int) and not isinstance(node, bool):
            put("@@")
            found.append(json.dumps(value).replace('"@@"', number))
            put(node)  # the sample itself stays as it was

    walk(value, lambda _new: None)
    return found


@pytest.mark.parametrize("number", NUMBERS)
def test_every_number_is_taken_or_refused(
    client: TestClient, session: Session, number: str
) -> None:
    create_settings(session)
    for code in ("web", "api", "system"):
        source(session, code)
    create_mode(session, "tag")
    create_zone(session, "raum")
    create_device(session, "geraet")
    rights: list[tuple[str, int | None]] = [(code, None) for code, _, _ in PERMISSIONS]
    owner = user_with_permissions(session, "zahlen", rights)
    _token, plain = issue_token(session, owner, "zahlen", rights, None)
    session.commit()
    headers = {"Authorization": f"Bearer {plain}", "Content-Type": "application/json"}
    openapi = client.app.openapi()  # type: ignore[attr-defined]
    components = openapi["components"]["schemas"]
    checked = 0
    failures: list[str] = []
    unraised = TestClient(client.app, raise_server_exceptions=False)

    def call(method: str, path: str, body: str | None) -> None:
        nonlocal checked
        checked += 1
        answer = unraised.request(method, path, headers=headers, content=body)
        session.rollback()
        if answer.status_code >= 500:
            failures.append(f"{method} {path} {body} -> {answer.status_code}")

    for path, operations in openapi["paths"].items():
        for method, operation in operations.items():
            body = operation.get("requestBody")
            sample = None
            if body is not None:
                sample = _sample(body["content"]["application/json"]["schema"], components)
            plain_body = None if sample is None else json.dumps(sample)
            integer = {
                p["name"]
                for p in operation.get("parameters", [])
                if p["schema"].get("type") == "integer"
                or any(c.get("type") == "integer" for c in p["schema"].get("anyOf", []))
            }
            in_path = [n for n in re.findall(r"{(\w+)}", path) if n in integer]
            for name in in_path:
                target = path.replace(f"{{{name}}}", number)
                call(method.upper(), re.sub(r"{\w+}", "1", target), plain_body)
            usual = re.sub(r"{\w+}", "1", path)
            for name in integer - set(in_path):
                call(method.upper(), f"{usual}?{name}={number}", plain_body)
            if sample is not None:
                for text in _json_with(sample, number):
                    call(method.upper(), usual, text)
    assert checked > 40
    assert not failures, "\n".join(failures)


def test_the_loser_of_a_concurrent_change_is_asked_to_try_again(
    client: TestClient, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.exc import OperationalError

    owner = user_with_permissions(session, "zahlen", [("zone.read", None)])
    _token, plain = issue_token(session, owner, "zahlen", [("zone.read", None)], None)
    session.commit()

    def busy(*_args: object, **_kwargs: object) -> None:
        raise OperationalError("UPDATE", {}, Exception("database is locked"))

    monkeypatch.setattr("thermoctl.api.routes.resolve_token", busy)
    answer = client.get("/api/v1/zones", headers={"Authorization": f"Bearer {plain}"})
    assert (answer.status_code, answer.json()["code"]) == (409, "concurrent_change")
