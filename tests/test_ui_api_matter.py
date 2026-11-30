from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.helpers import create_zone
from tests.matter_socket import (
    FABRIC,
    FORMATTED,
    MANUAL,
    QR,
    bridge_status,
    matter_server,
    socket_directory,
)
from tests.test_ui_api_operations import ALLES, LESEN, Als, _call, _env, _fehler
from thermoctl.db.models.lookup import ActorSource
from thermoctl.db.models.operations import AuditEvent
from thermoctl.web import ui_api_operations

MATTER = "/ui-api/matter"
RESET = f"{MATTER}/reset-pairing"
WINDOW = f"{MATTER}/window"
REMOVE = f"{MATTER}/fabrics/1/remove"


@pytest.mark.parametrize(("method", "path", "body"), [
    ("GET", MATTER, None), ("POST", RESET, {"confirm": True}),
    ("POST", WINDOW, {"open": True}), ("POST", REMOVE, {"confirm": True}),
])
def test_matter_rejects_reader_and_tenant(
    client_als: Als, tenant_client: Als, method: str, path: str, body: dict | None,
) -> None:
    for client in (client_als(LESEN), tenant_client(ALLES)):
        response = _call(client, method, path, body)
        _fehler(response, 403, "forbidden")
        assert response.headers["Cache-Control"] == "no-store"


def test_status_and_interfaces(
    client_als: Als, session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    zone = create_zone(session, "bad")
    with socket_directory(tmp_path) as directory:
        env = _env(matter_bridge="on", matter_bridge_storage_dir=directory)
        monkeypatch.setattr(ui_api_operations, "get_settings", lambda: env)
        with matter_server(directory, {
            "status": bridge_status(zones=[{"id": zone.id, "name": zone.display_name}]),
        }):
            client = client_als(ALLES)
            response = client.get(MATTER)
            assert response.status_code == 200
            assert response.headers["Cache-Control"] == "no-store"
            result = response.json()
            assert result["pairing"] == {"qr_payload": QR, "manual_code": FORMATTED}
            assert result["fabrics"] == []
            assert result["window"] == {"open": True, "kind": "initial", "expires_at": None}
            assert result["mqtt_connected"] and not result["zones_outdated"]
            response = client.get("/ui-api/interfaces")
            entry = next(i for i in response.json()["interfaces"] if i["key"] == "matter")
            assert entry["name"] == "Matter (Apple Home)" and entry["state"] == "running"
            details = {detail["name"]: detail for detail in entry["details"]}
            assert details["Port"]["value"] == "6655"
            assert details["Eingeschaltet"]["variable"] == "THERMOCTL_MATTER_BRIDGE"
            assert details["Port"]["variable"] == "MATTER_BRIDGE_MATTER_PORT"
            assert details.keys() >= {"Zonen", "Gekoppelt"}
    assert all(value not in response.text + caplog.text for value in (QR, MANUAL, FORMATTED))


@pytest.mark.parametrize("body", [{}, {"confirm": False}, {"confirm": "true"}])
def test_reset_needs_explicit_confirmation(client_als: Als, body: dict) -> None:
    response = _call(client_als(ALLES), "POST", RESET, body)
    assert response.status_code in (400, 422)
    assert response.headers["Cache-Control"] == "no-store"


def test_command_errors(
    client_als: Als, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = client_als(ALLES)
    with socket_directory(tmp_path) as directory:
        env = _env(matter_bridge="on", matter_bridge_storage_dir=directory)
        monkeypatch.setattr(ui_api_operations, "get_settings", lambda: env)
        response = _call(client, "POST", RESET, {"confirm": True})
        _fehler(response, 409, "bridge_unreachable")
        assert response.headers["Cache-Control"] == "no-store"
        with matter_server(directory, {
            "reset-pairing": {"ok": False, "error": "reset_failed", "message": f"{QR} {MANUAL}"},
            "remove-fabric 1": {"ok": False, "error": "unknown_fabric"},
            "open-window": {"ok": False, "error": "window_failed"},
        }):
            response = _call(client, "POST", RESET, {"confirm": True})
            _fehler(response, 502, "reset_failed")
            assert response.headers["Cache-Control"] == "no-store"
            for value in (QR, MANUAL, FORMATTED):
                assert value not in response.text and value not in caplog.text
            _fehler(_call(client, "POST", REMOVE, {"confirm": True}), 404, "unknown_fabric")
            _fehler(_call(client, "POST", WINDOW, {"open": True}), 502, "window_failed")


def test_off_reports_configured_port_and_rejects_mutations(
    client_als: Als, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MATTER_BRIDGE_MATTER_PORT", "005541")
    monkeypatch.setattr(ui_api_operations, "get_settings", lambda: _env(matter_bridge="off"))
    client = client_als(ALLES)
    response = client.get("/ui-api/interfaces")
    matter = next(i for i in response.json()["interfaces"] if i["key"] == "matter")
    port = next(detail for detail in matter["details"] if detail["name"] == "Port")
    assert matter["state"] == "off" and port["value"] == "5541" and port["source"] == "Umgebung"
    _fehler(_call(client, "POST", RESET, {"confirm": True}), 409, "bridge_unreachable")


def test_fabric_index_cannot_exceed_command_limit(client_als: Als) -> None:
    path = f"{MATTER}/fabrics/{'1' * 64}/remove"
    _fehler(_call(client_als(ALLES), "POST", path, {"confirm": True}), 404, "unknown_fabric")


def test_commands_return_updated_status_and_audit(
    client_als: Als, session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = client_als(ALLES)
    expires = "2026-11-30T10:15:00.000Z"
    opened = bridge_status(
        commissioned=True, fabrics=[FABRIC],
        window={"open": True, "kind": "additional", "expiresAt": expires},
    )
    closed = bridge_status(
        commissioned=True, fabrics=[FABRIC],
        window={"open": False, "kind": None, "expiresAt": None},
        pairing=None,
    )
    with socket_directory(tmp_path) as directory:
        env = _env(matter_bridge="on", matter_bridge_storage_dir=directory)
        monkeypatch.setattr(ui_api_operations, "get_settings", lambda: env)
        with matter_server(directory, {
            "status": closed, "open-window": opened, "close-window": closed,
            "remove-fabric 1": bridge_status(), "reset-pairing": bridge_status(),
        }) as commands:
            response = _call(client, "POST", WINDOW, {"open": True})
            assert response.status_code == 200
            assert response.headers["Cache-Control"] == "no-store"
            assert response.json()["pairing"]["manual_code"] == FORMATTED
            assert response.json()["window"] == {
                "open": True, "kind": "additional", "expires_at": expires,
            }
            assert response.json()["fabrics"] == [{
                "index": 1, "label": "Zuhause", "vendor_id": 4937, "vendor_name": "Apple",
            }]
            response = _call(client, "POST", WINDOW, {"open": False})
            assert response.status_code == 200 and response.json()["pairing"] is None
            response = _call(client, "POST", REMOVE, {"confirm": True})
            assert response.status_code == 200 and response.json()["fabrics"] == []
            response = _call(client, "POST", RESET, {"confirm": True})
            assert response.status_code == 200
            assert response.headers["Cache-Control"] == "no-store"
            assert response.json()["commissioned"] is False
            assert response.json()["pairing"]["qr_payload"] == QR
            assert [command for command in commands if command != "status"] == [
                "open-window", "close-window", "remove-fabric 1", "reset-pairing",
            ]
    records = list(session.scalars(
        select(AuditEvent).where(AuditEvent.action.like("matter.%")).order_by(AuditEvent.id)
    ))
    assert [record.action for record in records] == [
        "matter.window_opened", "matter.window_closed",
        "matter.fabric_removed", "matter.pairing_reset",
    ]
    web_id = session.scalar(select(ActorSource.id).where(ActorSource.code == "web"))
    assert all(record.source_id == web_id and record.actor_user_id for record in records)
    assert "Apple" in (records[2].detail or "") and records[2].object_id == "1"
    for record in records:
        for value in (QR, MANUAL, FORMATTED):
            assert value not in f"{record.summary} {record.detail} {record.object_id}"
            assert value not in caplog.text


def test_change_timeout_is_reported_as_unknown_and_audited(
    client_als: Als, session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The bridge got the command but did not answer in time. It may have removed every
    pairing; "not reachable" would be wrong and leave no trace in the audit."""
    from threading import Event

    from thermoctl.domain import matter_bridge

    monkeypatch.setattr(matter_bridge, "_CHANGE_TIMEOUT", 0.5)
    release = Event()

    def hang() -> bytes:
        release.wait(5)
        return b""

    with socket_directory(tmp_path) as directory:
        env = _env(matter_bridge="on", matter_bridge_storage_dir=directory)
        monkeypatch.setattr(ui_api_operations, "get_settings", lambda: env)
        with matter_server(directory, {"reset-pairing": hang}):
            try:
                response = _call(client_als(ALLES), "POST", RESET, {"confirm": True})
            finally:
                release.set()
    _fehler(response, 504, "bridge_timeout")
    actions = session.scalars(select(AuditEvent.action)).all()
    assert "matter.pairing_reset_unknown" in actions
