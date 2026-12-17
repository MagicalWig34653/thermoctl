"""E2E: der Empfänger der Störungsmeldungen wird in der Oberfläche eingerichtet (Karte 2EDD88FC).

Gegenstelle ist ein echter HTTP-Server auf 127.0.0.1; gesendet wird über den echten Versandweg.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.test_ui_api_operations import _anlage, _call
from thermoctl.config import get_settings
from thermoctl.db.models.operations import AuditEvent, Setting

Als = Callable[[list[tuple[str, int | None]]], TestClient]

RECHTE: list[tuple[str, int | None]] = [("setting.manage", None), ("zone.read", None)]
ROUTE = "/ui-api/settings/notifications/recipient"
TEST_ROUTE = "/ui-api/settings/notifications/test"


class Empfaenger:
    def __init__(self) -> None:
        received: list[tuple[str, str | None, dict[str, Any]]] = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                body = self.rfile.read(int(self.headers["Content-Length"]))
                received.append((self.path, self.headers.get("Authorization"), json.loads(body)))
                self.send_response(204)
                self.end_headers()

            def log_message(self, *args: object) -> None:
                pass

        self.received = received
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def empfaenger() -> Iterator[Empfaenger]:
    server = Empfaenger()
    yield server
    server.server.shutdown()
    server.server.server_close()


def _einstellung(session: Session) -> Setting:
    row, _zone = _anlage(session)
    return row


def _einstellung_lesen(session: Session) -> Setting:
    session.expire_all()
    row = session.get(Setting, 1)
    assert row is not None
    return row


def test_save_test_notification_arrives_and_no_secret_comes_back(
    client_als: Als, session: Session, empfaenger: Empfaenger
) -> None:
    _einstellung(session)
    client = client_als(RECHTE)
    url = f"{empfaenger.url}/hooks/GEHEIMPFAD"

    saved = _call(client, "PUT", ROUTE, {"url": url, "token": "geheim-token-1"})
    assert saved.status_code == 200, saved.text
    assert saved.json()["notifications"]["webhook_configured"] is True
    assert saved.json()["notifications"]["token_configured"] is True

    sent = _call(client, "POST", TEST_ROUTE)
    assert sent.status_code == 200, sent.text
    assert sent.json()["ok"] is True
    assert [(path, auth) for path, auth, _ in empfaenger.received] == [
        ("/hooks/GEHEIMPFAD", "Bearer geheim-token-1")
    ]

    antworten = [
        saved,
        sent,
        client.get("/ui-api/settings"),
        client.get("/ui-api/interfaces"),
    ]
    session.expire_all()
    audit = session.scalars(select(AuditEvent)).all()
    protokoll = " ".join(f"{e.action} {e.summary} {e.detail}" for e in audit)
    assert "Adresse für Meldungen gespeichert" in protokoll
    for text in [*(a.text for a in antworten), protokoll]:
        assert "GEHEIMPFAD" not in text
        assert "geheim-token" not in text
    assert all(a.status_code == 200 for a in antworten)


def test_change_and_delete(client_als: Als, session: Session, empfaenger: Empfaenger) -> None:
    row = _einstellung(session)
    client = client_als(RECHTE)

    def senden() -> tuple[str, str | None]:
        row.notify_last_attempt_at = None
        session.commit()
        assert _call(client, "POST", TEST_ROUTE).json()["ok"] is True
        path, auth, _ = empfaenger.received[-1]
        return path, auth

    _call(client, "PUT", ROUTE, {"url": f"{empfaenger.url}/a", "token": "alt"})
    assert senden() == ("/a", "Bearer alt")
    # nur der Token
    _call(client, "PUT", ROUTE, {"token": "neu"})
    session.refresh(row)
    assert senden() == ("/a", "Bearer neu")
    # eine neue Adresse bekommt den alten Token nie mit
    _call(client, "PUT", ROUTE, {"url": f"{empfaenger.url}/b"})
    session.refresh(row)
    assert senden() == ("/b", None)
    # nur den Token entfernen
    _call(client, "PUT", ROUTE, {"token": "weg"})
    removed = _call(client, "PUT", ROUTE, {"token": ""})
    assert removed.json()["notifications"]["token_configured"] is False
    session.refresh(row)
    assert senden() == ("/b", None)

    deleted = _call(client, "PUT", ROUTE, {"url": ""})
    assert deleted.json()["notifications"]["webhook_configured"] is False
    nothing = _call(client, "POST", TEST_ROUTE)
    assert nothing.status_code == 409
    assert nothing.json()["code"] == "no_webhook"


def test_environment_is_only_the_start_value(
    client_als: Als,
    session: Session,
    empfaenger: Empfaenger,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    row = _einstellung(session)
    monkeypatch.setenv("THERMOCTL_NOTIFY_WEBHOOK", f"{empfaenger.url}/umgebung")
    monkeypatch.setenv("THERMOCTL_NOTIFY_WEBHOOK_TOKEN", "env-token")
    get_settings.cache_clear()
    try:
        client = client_als(RECHTE)
        assert client.get("/ui-api/settings").json()["notifications"]["webhook_configured"] is True
        assert _call(client, "POST", TEST_ROUTE).json()["ok"] is True
        assert empfaenger.received[-1][:2] == ("/umgebung", "Bearer env-token")

        # gelöscht bleibt gelöscht, auch wenn die Variable weiter gesetzt ist
        deleted = _call(client, "PUT", ROUTE, {"url": ""}).json()["notifications"]
        assert deleted["webhook_configured"] is False
        assert deleted["token_configured"] is False
        session.refresh(row)
        row.notify_last_attempt_at = None
        session.commit()
        assert _call(client, "POST", TEST_ROUTE).status_code == 409
    finally:
        get_settings.cache_clear()


def test_without_permission_nothing_is_written(client_als: Als, session: Session) -> None:
    row = _einstellung(session)
    client = client_als([("zone.read", None)])
    answer = _call(client, "PUT", ROUTE, {"url": "http://192.0.2.1/x"})
    assert answer.status_code == 403
    session.refresh(row)
    assert row.notify_webhook is None


@pytest.mark.parametrize(
    "body",
    [
        {"url": "ftp://example.invalid/GEHEIM"},
        {"url": "GEHEIM.example.invalid/hook"},
        {"url": "http://user:GEHEIM@example.invalid/"},
        {"url": "http://example.invalid/GE HEIM"},
        {"url": "http://[GEHEIM"},
        {"url": "http://example.invalid:GEHEIM/"},
        {"url": "https://example.invalid/" + "GEHEIM" * 400},
        {"url": "https://example.invalid/", "token": "GEHEIM\r\nX: 1"},
        {"url": "https://example.invalid/", "token": "GEHEIMü"},
        {"url": "https://example.invalid/", "token": "GEHEIM" * 100},
        {"url": "", "token": "GEHEIM"},
        {"token": "GEHEIM"},
        {},
    ],
)
def test_invalid_input_is_refused_without_echoing_it(
    client_als: Als, session: Session, body: dict[str, str]
) -> None:
    row = _einstellung(session)
    answer = _call(client_als(RECHTE), "PUT", ROUTE, body)
    assert answer.status_code == 422, answer.text
    assert "GEHEIM" not in answer.text
    session.refresh(row)
    assert (row.notify_webhook, row.notify_webhook_token) == (None, None)


def test_read_only_sees_that_there_is_a_recipient_but_not_where(
    client_als: Als, session: Session
) -> None:
    row = _einstellung(session)
    row.notify_webhook = "http://intern.example.invalid/hook"
    session.commit()
    answer = client_als([("zone.read", None)]).get("/ui-api/settings")
    assert answer.json()["notifications"]["webhook_configured"] is True
    assert "intern.example" not in answer.text


def test_the_page_says_where_the_recipient_comes_from(
    client_als: Als, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    _einstellung(session)
    client = client_als(RECHTE)

    def herkunft() -> str | None:
        value = client.get("/ui-api/settings").json()["notifications"]["recipient_source"]
        return str(value) if value is not None else None

    get_settings.cache_clear()
    assert herkunft() is None
    # ohne Vorgabe vom Server gibt es nach dem Speichern nichts zu erklären
    _call(client, "PUT", ROUTE, {"url": "http://seite.example.invalid/x"})
    assert herkunft() is None
    row = _einstellung_lesen(session)
    row.notify_webhook = row.notify_webhook_token = None
    session.commit()
    monkeypatch.setenv("THERMOCTL_NOTIFY_WEBHOOK", "http://umgebung.example.invalid/x")
    get_settings.cache_clear()
    try:
        assert herkunft() == "umgebung"
        _call(client, "PUT", ROUTE, {"url": "http://seite.example.invalid/x"})
        assert herkunft() == "oberflaeche"
        # auch nach dem Löschen: die Vorgabe wird nicht mehr beachtet, und das steht da
        _call(client, "PUT", ROUTE, {"url": ""})
        assert herkunft() == "oberflaeche"
    finally:
        get_settings.cache_clear()
