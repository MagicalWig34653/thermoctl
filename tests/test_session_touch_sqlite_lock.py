"""Die Verbund-Ansicht lädt, während jemand anderes in die SQLite-Datei schreibt (Karte 9F3B53F3).

Das Auflösen des Sitzungscookies schreibt höchstens einmal je Minute `last_seen_at` -- also
auch bei einem reinen Lesezugriff wie `GET /ui-api/operation`. Hält gerade jemand die
Schreibsperre (die Regelschleife), verweigert SQLite das sofort mit `database is locked`.
Daran darf kein Seitenaufruf scheitern: Der Zeitstempel ist Beiwerk, er kommt beim nächsten
Aufruf. Die Meldung steht im Log.
"""

import logging
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from tests.helpers import create_settings, source, user_with_permissions
from thermoctl.app import create_app
from thermoctl.config import get_settings
from thermoctl.db.base import Base, utcnow
from thermoctl.db.engine import create_engine_from_settings, session_factory
from thermoctl.db.models.credential import Session_ as SessionRow
from thermoctl.domain.credentials.sessions import COOKIE_NAME, create_session


@pytest.fixture
def locked_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, Engine]]:
    """Echte Anwendung auf einer SQLite-Datei, mit einer seit Minuten unberührten Sitzung."""
    url = f"sqlite:///{tmp_path / 'sperre.db'}"
    monkeypatch.setenv("THERMOCTL_DATABASE_URL", url)
    monkeypatch.setenv("THERMOCTL_SECRET_KEY", "s" * 32)
    get_settings.cache_clear()
    engine = create_engine_from_settings(get_settings())
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as setup:
            source(setup, "web")
            create_settings(setup)
            user = user_with_permissions(setup, "leser", [("zone.read", None)])
            row, secret = create_session(setup, user, 3600)
            row.last_seen_at = utcnow() - timedelta(minutes=10)
            setup.commit()
        app = create_app()
        app.state.engine = engine
        app.state.session_factory = session_factory(engine)
        client = TestClient(app, raise_server_exceptions=False)
        client.cookies.set(COOKIE_NAME, secret)
        yield client, engine
    finally:
        engine.dispose()
        get_settings.cache_clear()


def _last_seen(engine: Engine) -> object:
    with Session(engine) as session:
        return session.scalars(select(SessionRow.last_seen_at)).one()


def test_operation_loads_while_someone_else_holds_the_write_lock(
    locked_app: tuple[TestClient, Engine], caplog: pytest.LogCaptureFixture
) -> None:
    client, engine = locked_app
    before = _last_seen(engine)
    with Session(engine) as writer:
        writer.execute(text("UPDATE setting SET shadow_interval_seconds = 61"))
        with caplog.at_level(logging.WARNING, logger="thermoctl.auth.dependencies"):
            answer = client.get("/ui-api/operation")
        writer.rollback()

    assert answer.status_code == 200, answer.text
    assert answer.json()["cluster"]["standby"] is False
    assert _last_seen(engine) == before  # nichts halb geschrieben
    [record] = [r for r in caplog.records if r.name == "thermoctl.auth.dependencies"]
    assert record.levelno == logging.WARNING
    assert "database is locked" in record.__dict__["fehler"]


def test_the_time_stamp_is_written_on_the_next_free_request(
    locked_app: tuple[TestClient, Engine],
) -> None:
    client, engine = locked_app
    before = _last_seen(engine)
    assert client.get("/ui-api/operation").status_code == 200
    assert _last_seen(engine) != before


@pytest.mark.parametrize("path", ["/ui-api/account/sessions", "/ui-api/account"])
def test_pages_that_look_at_the_session_again_load_too(
    locked_app: tuple[TestClient, Engine], path: str
) -> None:
    client, engine = locked_app
    with Session(engine) as writer:
        writer.execute(text("UPDATE setting SET shadow_interval_seconds = 61"))
        answer = client.get(path)
        writer.rollback()

    assert answer.status_code == 200, answer.text
    if path.endswith("sessions"):
        assert [entry["current"] for entry in answer.json()] == [True]
