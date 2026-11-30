"""Der konkurrierende Erstschreiber trifft zwischen Lesen und Einfügen auf den Endpunkt."""

import sqlite3

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from tests.helpers import create_user
from thermoctl.app import create_app
from thermoctl.auth.dependencies import csrf_protection, current_principal
from thermoctl.db.engine import session_factory
from thermoctl.db.models.identity import User
from thermoctl.db.models.integration_function import IntegrationFunction
from thermoctl.db.models.operations import AuditEvent
from thermoctl.domain import integration_functions as functions
from thermoctl.domain.principal import Principal


@pytest.mark.parametrize("second_collision", [False, True])
def test_first_matter_override_race_is_retried_once(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, second_collision: bool,
) -> None:
    key = ("matter", "boost")
    with Session(engine) as setup:
        user_id = create_user(setup, "matter-race").id
        setup.commit()
    principal = Principal(
        user_id=user_id, token_id=None, grants=frozenset({("setting.manage", None)}),
    )
    app = create_app()
    app.state.session_factory = session_factory(engine)
    app.dependency_overrides[current_principal] = lambda: principal
    app.dependency_overrides[csrf_protection] = lambda: None

    get = Session.get
    set_function = functions.set_function
    competed = False
    attempts = 0

    def get_then_race(session, entity, ident, *args, **kwargs):
        nonlocal competed
        row = get(session, entity, ident, *args, **kwargs)
        if entity is IntegrationFunction and ident == key and not competed:
            assert row is None
            competed = True
            with Session(engine) as other:
                set_function(other, principal, *key, None, False)
                other.commit()
        return row

    def set_with_optional_second_collision(session, *args, **kwargs):
        nonlocal attempts
        attempts += 1
        set_function(session, *args, **kwargs)
        if second_collision and attempts == 2:
            # Die Änderung und ihr Audit liegen schon in der Transaktion.
            session.flush()
            error = sqlite3.OperationalError("database is locked")
            error.sqlite_errorcode = sqlite3.SQLITE_BUSY
            raise OperationalError(None, None, error)

    monkeypatch.setattr(Session, "get", get_then_race)
    monkeypatch.setattr(functions, "set_function", set_with_optional_second_collision)
    try:
        client = TestClient(app, raise_server_exceptions=False)
        reply = client.put("/ui-api/matter/functions", json={
            "function": "boost", "zone_id": None, "enabled": True,
        })
        assert competed
        assert reply.status_code == (409 if second_collision else 200), reply.text
        assert attempts == 2
        if second_collision:
            assert reply.json()["code"] == "matter_function_conflict"
            assert "Bitte erneut versuchen" in reply.json()["detail"]
        with Session(engine) as check:
            row = check.get(IntegrationFunction, key)
            assert row is not None and row.enabled is not second_collision
            events = check.scalars(select(AuditEvent).where(
                AuditEvent.actor_user_id == user_id, AuditEvent.action == "matter.functions",
            ).order_by(AuditEvent.id)).all()
            assert len(events) == (1 if second_collision else 2)
            assert events[0].summary.endswith("aus")
            if not second_collision:
                assert events[1].summary.endswith("ein")
    finally:
        with Session(engine) as cleanup:
            cleanup.execute(delete(IntegrationFunction).where(
                IntegrationFunction.integration == key[0], IntegrationFunction.function == key[1],
            ))
            cleanup.execute(delete(AuditEvent).where(AuditEvent.actor_user_id == user_id))
            cleanup.execute(delete(User).where(User.id == user_id))
            cleanup.commit()


def test_database_error_that_is_no_collision_is_not_retried_or_reported_as_conflict(
    engine: Engine, monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = 0

    def broken(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        error = sqlite3.OperationalError("disk I/O error")
        error.sqlite_errorcode = sqlite3.SQLITE_IOERR
        raise OperationalError(None, None, error)

    monkeypatch.setattr(functions, "set_function", broken)
    principal = Principal(user_id=1, token_id=None, grants=frozenset())
    with Session(engine) as session, pytest.raises(OperationalError, match="disk I/O error"):
        functions.save_function(session, principal, "matter", "boost", None, True)
    assert attempts == 1
