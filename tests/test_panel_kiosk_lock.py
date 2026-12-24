"""Sperre von Panel und Kiosk in „Aus“ und „Notbetrieb“ (Karte CC9B8866).

Eine Regel (`domain.remote_control.adjustment_lock`) gilt für jeden Weg von außen:
Kiosk-Tafel, MQTT-Befehle (Home-Assistant-Thermostat, Matter-Rad, Panel) und die
Bedienkanäle der Wandgeräte. Geprüft wird je Weg, dass in „Aus“ und im Notbetrieb
**nichts** am Sollwert geschieht -- weder an den Modus-Temperaturen noch als Übersteuerung --
und dass dieselbe Zone im Normalzustand weiter bedienbar bleibt (sonst wäre die Sperre
einfach „alles kaputt“).
"""

from datetime import datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.helpers import operating_mode, source
from tests.test_kiosk_api import _cookie, _csrf, _setup
from thermoctl.app import _execute_command
from thermoctl.config import Settings
from thermoctl.db.base import utcnow
from thermoctl.db.models.operations import AuditEvent
from thermoctl.db.models.override import ZoneOverride
from thermoctl.db.models.sensor_failure import ZoneSensorFailureState
from thermoctl.db.models.zone import Zone, ZoneSetpoint
from thermoctl.domain import emergency_operation
from thermoctl.domain.remote_control import (
    RemoteControlError,
    adjustment_lock,
    boost,
    set_setpoint,
    set_temporary_setpoint,
)

ENVIRONMENT = Settings(_env_file=None, database_url="sqlite://", secret_key="s" * 32)

LOCKS = ["off", "notbetrieb"]


def _lock(session: Session, zone: Zone, how: str) -> None:
    if how == "off":
        zone.operating_mode = operating_mode(session, "off")
    else:
        session.add(
            ZoneSensorFailureState(zone_id=zone.id, stage=emergency_operation.STAGE_NOTBETRIEB)
        )
    session.flush()


def _snapshot(session: Session, zone: Zone) -> tuple[object, ...]:
    """Alles, was ein Sollwert-Eingriff verändern würde."""
    session.expire_all()
    setpoints = sorted(
        (r.setpoint_mode_id, r.temperature_c)
        for r in session.scalars(select(ZoneSetpoint).where(ZoneSetpoint.zone_id == zone.id))
    )
    overrides = [
        (o.id, o.temperature_c, o.cancelled_at)
        for o in session.scalars(select(ZoneOverride).where(ZoneOverride.zone_id == zone.id))
    ]
    audits = session.query(AuditEvent).filter(
        AuditEvent.object_type.in_(["zone_setpoint", "zone"])
    ).count()
    return (setpoints, overrides, audits)


# -- Kiosk (E2E über /kiosk-api) -------------------------------------------------------


@pytest.mark.parametrize("how", LOCKS)
@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("setpoint-step", {"direction": "up"}),
        ("setpoint-step", {"direction": "down"}),
        ("boost", None),
    ],
)
def test_kiosk_changes_nothing_when_locked(
    client: TestClient, session: Session, how: str, path: str, body: dict[str, str] | None
) -> None:
    zone, _admin, _token, plaintext = _setup(session)
    _lock(session, zone, how)
    before = _snapshot(session, zone)
    _cookie(client, plaintext)

    response = client.post(
        f"/kiosk-api/rooms/{zone.id}/{path}", json=body, headers=_csrf(plaintext)
    )

    assert response.status_code == 422
    assert response.json()["code"] == "rejected"
    assert response.json()["detail"]  # Alltagssprache, nicht leer
    assert _snapshot(session, zone) == before


@pytest.mark.parametrize("how", LOCKS)
def test_kiosk_state_reports_the_lock_in_plain_words(
    client: TestClient, session: Session, how: str
) -> None:
    zone, _admin, _token, plaintext = _setup(session)
    _cookie(client, plaintext)
    free = client.get("/kiosk-api/state").json()["rooms"][0]
    assert free["lock"] is None
    assert free["actions"]["setpoint"] is True and free["actions"]["boost"] is True

    _lock(session, zone, how)
    room = client.get("/kiosk-api/state").json()["rooms"][0]

    assert room["lock"]["code"] == how
    assert len(room["lock"]["text"]) > 20
    assert room["actions"]["setpoint"] is False
    assert room["actions"]["boost"] is False


def test_kiosk_still_works_when_not_locked(client: TestClient, session: Session) -> None:
    zone, _admin, _token, plaintext = _setup(session)
    _cookie(client, plaintext)
    response = client.post(
        f"/kiosk-api/rooms/{zone.id}/setpoint-step", json={"direction": "up"},
        headers=_csrf(plaintext),
    )
    assert response.status_code == 200


# -- MQTT: HA-Thermostat, Matter-Rad, Panel ----------------------------------------------


@pytest.mark.parametrize("how", LOCKS)
@pytest.mark.parametrize(
    ("kind", "payload"),
    [
        ("setpoint", b"23.0"), ("temporary_setpoint", b"23.0"), ("boost", b"PRESS"),
        ("mode/__MODE__", b"23.0"),
    ],
)
def test_mqtt_commands_change_nothing_when_locked(
    session: Session, how: str, kind: str, payload: bytes
) -> None:
    zone, *_ = _setup(session)
    source(session, "system")
    row = session.scalars(select(ZoneSetpoint)).first()
    assert row is not None
    kind = kind.replace("__MODE__", str(row.setpoint_mode_id))
    _lock(session, zone, how)
    before = _snapshot(session, zone)

    result = _execute_command(
        session, f"thermoctl/zones/{zone.id}/command/{kind}", payload, ENVIRONMENT
    )

    assert result is zone  # der unveränderte Stand wird zurückgemeldet
    assert _snapshot(session, zone) == before


# -- Eine Regel: die Domänenfunktionen selbst (deckt auch die Wandgeräte-Kanäle) -----------


@pytest.mark.parametrize("how", LOCKS)
def test_domain_functions_share_one_lock(session: Session, how: str) -> None:
    zone, *_ = _setup(session)
    source(session, "system")
    now = utcnow()
    assert isinstance(now, datetime)
    assert adjustment_lock(session, zone) is None
    _lock(session, zone, how)
    lock = adjustment_lock(session, zone)
    assert lock is not None and lock.code == how
    before = _snapshot(session, zone)

    for call in (
        lambda: set_setpoint(session, zone, Decimal("23.0"), now, source="system"),
        lambda: set_temporary_setpoint(session, zone, Decimal("23.0"), now, source="system"),
        lambda: boost(session, zone, now, source="system"),
    ):
        with pytest.raises(RemoteControlError) as caught:
            call()
        assert str(caught.value) == lock.notice

    assert _snapshot(session, zone) == before


@pytest.mark.parametrize("stage", ["ersatzquelle", "rueckkehrpruefung"])
def test_the_stages_around_the_notbetrieb_stay_adjustable(session: Session, stage: str) -> None:
    """Sie regeln noch gegen einen echten Messwert; gesperrt wird nur der Notbetrieb."""
    zone, *_ = _setup(session)
    session.add(ZoneSensorFailureState(zone_id=zone.id, stage=stage))
    session.flush()
    assert adjustment_lock(session, zone) is None
