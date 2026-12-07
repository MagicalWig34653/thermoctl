"""`get_session` committet, bevor die Antwort gesendet wird (Karte BBC553A5).

FastAPI führt den Code hinter `yield` einer Abhängigkeit seit 0.118 erst nach dem Senden der
Antwort aus. Ein Schreibendpunkt meldete deshalb 200, bevor gespeichert war; scheiterte der
Commit, hatte der Client die Erfolgsmeldung längst -- und ein sofortiges Nachladen konnte den
alten Stand lesen. Die Tests hier fahren die echte Anwendung mit echten Sitzungen je Anfrage
(nicht die Übersteuerung der Fixture `client`, die diesen Pfad umgeht) und dem echten Commit.
"""

import asyncio
from collections.abc import Iterator
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy import Engine, delete, event, func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from tests.helpers import alle_api_routen, ensure_permission, operating_mode, source
from thermoctl.app import create_app
from thermoctl.auth.dependencies import get_session
from thermoctl.config import Settings, get_settings
from thermoctl.db.base import Base
from thermoctl.db.engine import session_factory
from thermoctl.db.models.identity import AccessGroup, GroupPermission, User, UserAccessGroup
from thermoctl.db.models.zone import Zone
from thermoctl.domain.credentials.passwords import hash_password
from thermoctl.domain.credentials.tokens import issue_token


@pytest.fixture
def live(
    settings: Settings, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[FastAPI, dict[str, str], int]]:
    """Anwendung, Kopfzeile mit Token und die ID einer festgeschriebenen Zone.

    Hier wird wirklich committet. Aufgeräumt werden alle Tabellen, die vorher leer waren
    (die Nachschlagetabellen der Session-Fixture bleiben unberührt)."""
    tables = list(reversed(Base.metadata.sorted_tables))
    with engine.connect() as conn:
        empty = [
            t for t in tables
            if conn.execute(select(func.count()).select_from(t)).scalar() == 0
        ]
    with Session(engine) as setup:
        source(setup, "api")
        mode = operating_mode(setup)
        perms = [
            ensure_permission(setup, c, zone_scoped=True) for c in ("zone.manage", "zone.read")
        ]
        owner = User(username="lino", display_name="Lino", password_hash=hash_password("x" * 20))
        setup.add(owner)
        group = AccessGroup(name="Verwaltung", is_builtin=True)
        setup.add(group)
        setup.flush()
        setup.add(UserAccessGroup(user_id=owner.id, access_group_id=group.id))
        for perm in perms:
            setup.add(GroupPermission(
                access_group_id=group.id, permission_id=perm.id, zone_id=None
            ))
        zone = Zone(name="bad", display_name="Bad", operating_mode_id=mode.id,
                    sensor_failure_enabled=False)
        setup.add(zone)
        setup.flush()
        grants: list[tuple[str, int | None]] = [("zone.manage", None), ("zone.read", None)]
        _, plaintext = issue_token(setup, owner, "t", grants, None)
        setup.commit()
        zone_id = zone.id
    monkeypatch.setenv("THERMOCTL_DATABASE_URL", settings.database_url)
    monkeypatch.setenv("THERMOCTL_SECRET_KEY", settings.secret_key.get_secret_value())
    get_settings.cache_clear()
    app = create_app()
    app.state.engine = engine
    app.state.session_factory = session_factory(engine)
    try:
        yield app, {"Authorization": f"Bearer {plaintext}"}, zone_id
    finally:
        get_settings.cache_clear()
        with Session(engine) as teardown:
            for table in empty:
                teardown.execute(delete(table))
            teardown.commit()


def _put(
    app: FastAPI, headers: dict[str, str], zone_id: int, name: str, events: list[str]
) -> tuple[list[int], Any]:
    """PUT gegen die echte Anwendung; `events` bekommt `response` beim Senden des Kopfes.

    Rückgabe: die Statuscodes, die ein Client am Draht sieht -- der erste zählt. Die
    Antwort des Test-Transports wäre nicht maßgeblich: Er wartet das Ende der Anwendung ab
    und meldet danach einen Fehler, den ein echter Client nach der 200 nicht mehr bekäme."""
    wire: list[int] = []

    async def spy(scope: Any, receive: Any, send: Any) -> None:
        async def watching(message: Any) -> None:
            if message["type"] == "http.response.start":
                events.append("response")
                wire.append(message["status"])
            await send(message)

        await app(scope, receive, watching)

    with Session(app.state.engine) as lookup:
        mode_id = operating_mode(lookup).id

    answers: list[Any] = []

    async def run() -> None:
        transport = httpx2.ASGITransport(app=spy, raise_app_exceptions=False)
        async with httpx2.AsyncClient(transport=transport, base_url="http://test") as client:
            answers.append(await client.put(
                f"/api/v1/zones/{zone_id}", headers=headers,
                json={"name": name, "display_name": "Neu", "operating_mode_id": mode_id},
            ))

    asyncio.run(asyncio.wait_for(run(), timeout=60))
    return wire, answers[0]


def _stored_name(engine: Engine, zone_id: int) -> str:
    with Session(engine) as check:
        return check.get(Zone, zone_id).name  # type: ignore[union-attr]


def test_the_write_is_committed_before_the_response_goes_out(
    live: tuple[FastAPI, dict[str, str], int], engine: Engine
) -> None:
    """Reihenfolge am echten Draht: erst Commit, dann `http.response.start`."""
    app, headers, zone_id = live
    events: list[str] = []
    def note(_conn: Any) -> None:
        events.append("commit")

    event.listen(engine, "commit", note)
    try:
        wire, answer = _put(app, headers, zone_id, "neu", events)
    finally:
        event.remove(engine, "commit", note)
    assert wire == [200]
    assert answer.json()["name"] == "neu"  # die Antwort entsteht aus einem festgeschriebenen Objekt
    assert _stored_name(engine, zone_id) == "neu"  # Nachladen liest den neuen Stand
    # Mindestens ein Commit, und nach dem Senden des Kopfes keiner mehr.
    assert events.count("commit") >= 1 and events[-1] == "response", events


def test_a_failing_commit_is_not_reported_as_success(
    live: tuple[FastAPI, dict[str, str], int], engine: Engine
) -> None:
    app, headers, zone_id = live

    def refuse(_session: Session) -> None:
        if _session.in_nested_transaction():  # Savepoints der Domäne nicht stören
            return
        raise OperationalError("COMMIT", {}, Exception("Datenbank weg"))

    event.listen(app.state.session_factory, "before_commit", refuse)
    try:
        wire, _ = _put(app, headers, zone_id, "kaputt", [])
    finally:
        event.remove(app.state.session_factory, "before_commit", refuse)
    assert wire and wire[0] >= 500, wire
    assert _stored_name(engine, zone_id) == "bad"


def test_a_collision_at_commit_answers_409(
    live: tuple[FastAPI, dict[str, str], int], engine: Engine
) -> None:
    """Verlierer eines gleichzeitigen Schreibens (MariaDB 1213) bekommt 409, nicht 500."""
    app, headers, zone_id = live

    def deadlock(_session: Session) -> None:
        if _session.in_nested_transaction():
            return
        raise OperationalError("COMMIT", {}, Exception(1213, "Deadlock found"))

    event.listen(app.state.session_factory, "before_commit", deadlock)
    try:
        wire, answer = _put(app, headers, zone_id, "kollision", [])
    finally:
        event.remove(app.state.session_factory, "before_commit", deadlock)
    assert wire == [409]
    assert "nichts gespeichert" in answer.json()["detail"]
    assert _stored_name(engine, zone_id) == "bad"


def test_every_route_takes_its_session_in_function_scope() -> None:
    """Gilt für alle Endpunkte: Der Commit hinter `yield` liegt vor der Antwort.

    Neue Endpunkte kommen von selbst hinein; wer `Depends(get_session)` ohne `scope` schreibt,
    macht diesen Test rot."""
    app = create_app()
    unsafe: list[str] = []
    seen = 0

    def walk(dependant: Any, route: str) -> None:
        nonlocal seen
        for sub in dependant.dependencies:
            if sub.call is get_session:
                seen += 1
                if sub.scope != "function":
                    unsafe.append(route)
            walk(sub, route)

    for route in alle_api_routen(app):
        walk(route.dependant, f"{sorted(route.methods or [])} {route.path}")
    assert seen > 100  # der Test sieht wirklich alle Endpunkte
    assert unsafe == []
