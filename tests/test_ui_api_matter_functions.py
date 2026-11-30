"""`/ui-api/matter/functions`: Rechte, Fehler, Speichern und sofortige Veröffentlichung."""

import json
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.helpers import create_zone, source
from tests.matter_socket import bridge_status, matter_server, socket_directory
from tests.test_publishing import Mitschrift
from tests.test_ui_api_operations import (
    ALLES,
    LESEN,
    Als,
    _call,
    _env,
    _fehler,
    _foreign_claim,
)
from thermoctl.db.models.integration_function import IntegrationFunction
from thermoctl.db.models.operations import AuditEvent
from thermoctl.web import ui_api_operations

URL = "/ui-api/matter/functions"
TOPIC = "thermoctl/matter/config"
CHANGE = {"function": "boost", "zone_id": None, "enabled": True}


class Publisher(Mitschrift):
    def __init__(self, session: Session) -> None:
        super().__init__()
        self.session = session

    async def publishing(
        self, topic: str, payload: str, *, switches: bool, retained: bool = False
    ) -> bool:
        # Festgeschrieben, bevor gesendet wird: keine offene Transaktion am Broker.
        assert not self.session.in_transaction()
        return await super().publishing(topic, payload, switches=switches, retained=retained)


@pytest.fixture(autouse=True)
def _actors(session: Session) -> None:
    source(session, "web")


@pytest.mark.parametrize(("method", "body"), [("GET", None), ("PUT", CHANGE)])
def test_functions_reject_reader_and_tenant(
    client_als: Als, tenant_client: Als, session: Session, method: str, body: dict | None,
) -> None:
    without_view = [("setting.manage", None)]
    for client in (client_als(LESEN), tenant_client(ALLES), tenant_client(without_view)):
        response = _call(client, method, URL, body)
        _fehler(response, 403, "forbidden")
        assert response.headers["Cache-Control"] == "no-store"
    assert session.scalars(select(IntegrationFunction)).all() == []


def test_change_needs_csrf(client_als: Als, session: Session) -> None:
    response = client_als(ALLES).put(URL, json=CHANGE)
    assert response.status_code == 403
    assert session.scalars(select(IntegrationFunction)).all() == []


def test_read_and_change_while_the_bridge_is_off(
    client_als: Als, session: Session, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ui_api_operations, "get_settings", lambda: _env(matter_bridge="off"))
    zone = create_zone(session, "bad")
    client = client_als(ALLES)

    response = client.get(URL)

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    body = response.json()
    boost = next(f for f in body["functions"] if f["code"] == "boost")
    assert boost == {
        "code": "boost", "label": boost["label"], "level": "room", "default": False,
        "enabled": False, "custom": False, "available": True, "reason": None,
        "zones": [{
            "zone_id": zone.id, "name": "Bad", "enabled": False, "override": None,
            "available": True, "reason": None,
        }],
    }
    assert {f["code"] for f in body["fixed"]} >= {"operating_mode", "vacation"}

    response = _call(client, "PUT", URL, {**CHANGE, "zone_id": zone.id})

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    boost = next(f for f in response.json()["functions"] if f["code"] == "boost")
    assert boost["zones"][0]["override"] is True and boost["zones"][0]["enabled"] is True
    assert boost["enabled"] is False
    event = session.scalars(
        select(AuditEvent).where(AuditEvent.action == "matter.functions")
    ).one()
    assert event.object_id == str(zone.id) and event.actor_user_id is not None
    # Zurücksetzen auf den Raumwert.
    response = _call(client, "PUT", URL, {**CHANGE, "zone_id": zone.id, "enabled": None})
    boost = next(f for f in response.json()["functions"] if f["code"] == "boost")
    assert boost["zones"][0]["override"] is None


@pytest.mark.parametrize(
    ("body", "status", "code", "field"),
    [
        ({**CHANGE, "function": "x"}, 404, "unknown_function", "function"),
        ({**CHANGE, "zone_id": 999}, 404, "unknown_zone", "zone_id"),
        ({**CHANGE, "function": "vacation"}, 422, "not_switchable", "function"),
        ({**CHANGE, "function": "armed", "zone_id": "ZONE"}, 422, "wrong_level", "zone_id"),
        ({**CHANGE, "function": "window_contact", "zone_id": "ZONE"}, 422, "not_available",
         "function"),
        ({**CHANGE, "function": "outdoor_temperature"}, 422, "not_available", "function"),
    ],
)
def test_refused_changes(
    client_als: Als, session: Session, body: dict, status: int, code: str, field: str,
) -> None:
    zone = create_zone(session, "bad")
    if body["zone_id"] == "ZONE":
        body = {**body, "zone_id": zone.id}
    response = _call(client_als(ALLES), "PUT", URL, body)
    _fehler(response, status, code, field)
    assert response.headers["Cache-Control"] == "no-store"
    assert session.scalars(select(IntegrationFunction)).all() == []


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"function": "boost", "zone_id": None},
        {"function": "boost", "enabled": True},
        {**CHANGE, "enabled": "true"},
        {**CHANGE, "zone_id": "1"},
        {**CHANGE, "zone_id": True},
    ],
)
def test_incomplete_or_loose_bodies_are_refused(
    client_als: Als, session: Session, body: dict,
) -> None:
    response = _call(client_als(ALLES), "PUT", URL, body)
    assert response.status_code in (400, 422), response.text
    assert session.scalars(select(IntegrationFunction)).all() == []


def test_change_is_published_retained_at_once(client_als: Als, session: Session) -> None:
    zone = create_zone(session, "bad")
    client = client_als(ALLES)
    publisher = Publisher(session)
    client.app.state.publisher = publisher  # type: ignore[attr-defined]

    assert _call(client, "PUT", URL, CHANGE).status_code == 200

    assert publisher.topics() == [TOPIC]
    assert publisher.switched == [] and publisher.flüchtig == []
    assert json.loads(publisher.messages[0][1]) == {
        "version": 1, "zones": {str(zone.id): ["boost", "thermostat"]}, "plant": [],
    }
    # Lesen sendet nichts.
    client.get(URL)
    assert len(publisher.messages) == 1


def test_standby_stores_but_does_not_publish(client_als: Als, session: Session) -> None:
    _foreign_claim(session)
    client = client_als(ALLES)
    publisher = Publisher(session)
    client.app.state.publisher = publisher  # type: ignore[attr-defined]

    assert _call(client, "PUT", URL, CHANGE).status_code == 200

    assert publisher.messages == []
    assert session.scalars(select(IntegrationFunction)).one().enabled is True


def test_a_broken_broker_does_not_fail_the_change(
    client_als: Als, session: Session, caplog: pytest.LogCaptureFixture,
) -> None:
    class Broken(Mitschrift):
        async def publishing(
            self, topic: str, payload: str, *, switches: bool, retained: bool = False
        ) -> bool:
            raise OSError("Broker weg")

    client = client_als(ALLES)
    client.app.state.publisher = Broken()  # type: ignore[attr-defined]

    assert _call(client, "PUT", URL, CHANGE).status_code == 200

    assert session.scalars(select(IntegrationFunction)).one().enabled is True
    assert any(getattr(record, "topic", None) == TOPIC for record in caplog.records)


@pytest.mark.parametrize("entities", [True, False])
def test_status_passes_entities_through(
    client_als: Als, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entities: bool,
) -> None:
    changes: dict[str, object] = {}
    if entities:
        changes["entities"] = [
            {"function": "thermostat", "zoneId": 1, "name": "Bad"},
            {"function": "outdoor_temperature", "zoneId": None, "name": "Außen"},
        ]
    with socket_directory(tmp_path) as directory:
        env = _env(matter_bridge="on", matter_bridge_storage_dir=directory)
        monkeypatch.setattr(ui_api_operations, "get_settings", lambda: env)
        with matter_server(directory, {"status": bridge_status(**changes)}):
            body = client_als(ALLES).get("/ui-api/matter").json()
    assert body["entities"] == (
        [
            {"function": "thermostat", "zone_id": 1, "name": "Bad"},
            {"function": "outdoor_temperature", "zone_id": None, "name": "Außen"},
        ]
        if entities
        else None
    )
