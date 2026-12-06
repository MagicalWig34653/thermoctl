"""Modus-Sollwert speichern, während eine andere Verbindung schreibt (Karte 9C24BDA9).

SQLite im WAL-Modus: Eine Anfrage liest zuerst (Sitzung, Raum, gespeicherte Werte) und
schreibt danach. Hat eine *andere* Verbindung -- die Regelschleife, eine zweite Anfrage --
dazwischen festgeschrieben, ist der Lesestand der Anfrage veraltet, und SQLite meldet beim
ersten Schreiben **sofort** „database is locked“ (SQLITE_BUSY_SNAPSHOT). `busy_timeout`
greift dafür nicht: Warten würde den Stand nicht ändern. Der Endpunkt antwortete mit 500.

Der Rennfall ist hier genau herbeigeführt: Vor dem ersten Schreiben auf `zone_setpoint`
schreibt eine unabhängige Verbindung etwas fest. Nur mit echten Verbindungen auf einer
echten Datei herstellbar (`tests/conftest.py::client` teilt eine einzige Verbindung).
"""

import sqlite3
from collections.abc import Callable, Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event
from sqlalchemy.orm import Session

from tests.helpers import source, user_with_permissions, zone_with_schedule
from thermoctl.app import create_app
from thermoctl.auth.csrf import CSRF_HEADER, csrf_token
from thermoctl.auth.sessions import COOKIE_NAME, create_session
from thermoctl.config import get_settings
from thermoctl.db.base import Base
from thermoctl.db.models.zone import SetpointMode, ZoneSetpoint

ALLES: list[tuple[str, int | None]] = [("zone.read", None), ("setpoint.write", None)]


class Aufbau:
    def __init__(self, client: TestClient, engine: Engine, zone_id: int, mode_id: int,
                 pfad: Path) -> None:
        self.client = client
        self.engine = engine
        self.zone_id = zone_id
        self.mode_id = mode_id
        self.pfad = pfad

    def put(self, wert: str | None) -> Any:
        return self.client.put(
            f"/ui-api/rooms/{self.zone_id}/modes/{self.mode_id}/setpoint",
            json={"temperature_c": wert},
        )

    def stored(self) -> str | None:
        with Session(self.engine) as check:
            row = check.get(ZoneSetpoint, (self.zone_id, self.mode_id))
            return None if row is None else str(row.temperature_c)

    def zwischenschreiber(self, wie_oft: int = 1) -> Callable[[], None]:
        """Vor dem ersten Schreiben auf `zone_setpoint` schreibt eine andere Verbindung fest.

        `wie_oft` Mal -- jeder Versuch des Endpunkts wird so einmal überholt. Gibt die
        Aufräumfunktion zurück."""
        pfad = str(self.pfad)
        gefeuert: list[bool] = []

        def hook(conn: Any, cursor: Any, statement: str, params: Any, context: Any,
                 many: Any) -> None:
            text = " ".join(statement.split()).upper()
            if len(gefeuert) >= wie_oft or not text.startswith(
                ("INSERT INTO ZONE_SETPOINT", "UPDATE ZONE_SETPOINT", "DELETE FROM ZONE_SETPOINT", "SAVEPOINT")
            ):
                return
            gefeuert.append(True)
            andere = sqlite3.connect(pfad, isolation_level=None, timeout=5)
            try:
                andere.execute("UPDATE zone SET display_name = display_name || 'x'")
            finally:
                andere.close()

        event.listen(self.engine, "before_cursor_execute", hook)
        return lambda: event.remove(self.engine, "before_cursor_execute", hook)


@pytest.fixture
def aufbau(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Aufbau]:
    pfad = tmp_path / "wal.db"
    monkeypatch.setenv("THERMOCTL_DATABASE_URL", f"sqlite:///{pfad}")
    monkeypatch.setenv("THERMOCTL_SECRET_KEY", "x" * 40)
    get_settings.cache_clear()
    app = create_app()
    engine: Engine = app.state.session_factory.kw["bind"]
    Base.metadata.create_all(engine)
    with Session(engine) as setup:
        source(setup, "web")
        zone = zone_with_schedule(
            setup, "wohnzimmer", [(1, 420, "tag", Decimal("21.0")), (1, 1320, "nacht", Decimal("17.0"))]
        )
        tag = setup.query(SetpointMode).filter_by(code="tag").one()
        person = user_with_permissions(setup, "lino", ALLES)
        _entry, secret = create_session(setup, person, 3600)
        setup.commit()
        zone_id, mode_id = zone.id, tag.id
    client = TestClient(app, raise_server_exceptions=False)
    client.cookies.set(COOKIE_NAME, secret)
    client.headers[CSRF_HEADER] = csrf_token(secret, get_settings().secret_key.get_secret_value())
    yield Aufbau(client, engine, zone_id, mode_id, pfad)
    engine.dispose()
    get_settings.cache_clear()


def test_put_survives_a_commit_of_another_connection_between_read_and_write(
    aufbau: Aufbau,
) -> None:
    """Das war der sporadische 500: veralteter Lesestand beim ersten Schreiben."""
    weg = aufbau.zwischenschreiber()
    try:
        response = aufbau.put("22.5")
    finally:
        weg()
    assert response.status_code == 200, response.text
    assert aufbau.stored() == "22.5"


def test_put_remove_survives_the_same_race(aufbau: Aufbau) -> None:
    assert aufbau.put("22.5").status_code == 200
    weg = aufbau.zwischenschreiber()
    try:
        response = aufbau.put(None)
    finally:
        weg()
    assert response.status_code == 200, response.text
    assert aufbau.stored() is None


def test_put_gives_a_clear_409_when_every_attempt_is_overtaken(aufbau: Aufbau) -> None:
    """Wird der Endpunkt jedes Mal überholt, gibt es keine rohe 500 mehr, sondern 409 mit
    Hinweis und Code; gespeichert ist dann nichts."""
    vorher = aufbau.stored()
    weg = aufbau.zwischenschreiber(wie_oft=99)
    try:
        response = aufbau.put("22.5")
    finally:
        weg()
    assert response.status_code == 409, response.text
    body = response.json()
    assert body["code"] == "concurrent_change"
    assert "noch einmal speichern" in body["detail"] and "Temperatur" in body["detail"]
    assert aufbau.stored() == vorher
