from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

from tests.helpers import create_zone
from tests.test_migrations import _alembic
from thermoctl import audit
from thermoctl.db.models.operations import AuditEvent
from thermoctl.db.models.zone import Zone


def _check_zone_ids(session: Session) -> None:
    kept = create_zone(session, "kept")
    removed = create_zone(session, "removed")
    kept_id, removed_id = kept.id, removed.id
    session.commit()
    session.delete(removed)
    session.commit()
    assert create_zone(session, "replacement").id > removed_id
    assert session.get(Zone, kept_id) is not None
    session.rollback()


def test_zone_id_is_not_reused(session: Session) -> None:
    _check_zone_ids(session)


def _insert_old_zone(session: Session, name: str) -> int:
    """Legt eine Zone auf dem *aktuellen* Schemastand der Datenbank an.

    Nur die Spalten, die es dort schon gibt, mit den Vorgaben des Modells; `create_zone()`
    schriebe jede spätere Zonenspalte mit und scheiterte am älteren Stand.
    """
    present = {column["name"] for column in inspect(session.connection()).get_columns("zone")}
    at = datetime(2026, 8, 29, 8, 0)
    mode_id = session.scalar(text("SELECT id FROM operating_mode WHERE code = 'auto'"))
    values: dict[str, object] = {}
    for column in Zone.__table__.columns:
        if column.name in present and not column.primary_key and column.default is not None:
            if column.default.is_scalar:
                value = column.default.arg
                values[column.name] = str(value) if isinstance(value, Decimal) else value
    values.update(
        name=name, display_name=name, operating_mode_id=mode_id,
        sensor_failure_enabled=False, created_at=at, updated_at=at,
    )
    names = ", ".join(values)
    marks = ", ".join(f":{key}" for key in values)
    # Spaltennamen aus dem Modell, Werte gebunden -- keine Eingabe von außen.
    session.execute(text(f"INSERT INTO zone ({names}) VALUES ({marks})"), values)  # noqa: S608
    zone_id = session.scalar(text("SELECT id FROM zone WHERE name = :name"), {"name": name})
    assert zone_id is not None
    return int(zone_id)


@pytest.mark.migration
def test_migrated_zone_id_is_not_reused(migrations_database_url: str) -> None:
    engine = create_engine(migrations_database_url)
    event_id = None
    try:
        for arguments in [("upgrade", "1df5e47b73ac"), ("downgrade", "1df5e47b73ac")]:
            result = _alembic(migrations_database_url, *arguments)
            assert result.returncode == 0, result.stderr
        with Session(engine) as session:
            # Rohes SQL statt `create_zone()`: das ORM kennt die Zonenspalten von *head*,
            # die Datenbank steht hier aber auf einem älteren Stand (jede spätere
            # Zonenspalte, zuletzt `pi_pulse_guard_enabled`, fehlte im INSERT).
            existing_id = _insert_old_zone(session, "before-migration")
            session.execute(
                text(
                    "INSERT INTO zone_state (zone_id, sensor_status_id, updated_at) "
                    "SELECT :zone, id, :at FROM sensor_status WHERE code = 'ok'"
                ),
                {"zone": existing_id, "at": datetime(2026, 8, 29, 8, 0)},
            )
            removed_id = _insert_old_zone(session, "removed-before-migration")
            session.execute(text("DELETE FROM zone WHERE id = :id"), {"id": removed_id})
            event = audit.record(
                session, source="web", action="delete", object_type="zone",
                object_id=str(removed_id), summary="Room deleted before migration",
            )
            session.flush()
            event_id = event.id
            session.commit()
        up = _alembic(migrations_database_url, "upgrade", "head")
        assert up.returncode == 0, up.stderr
        with Session(engine) as session:
            assert create_zone(session, "first-after-migration").id > removed_id
            _check_zone_ids(session)
        for arguments in [("downgrade", "-1"), ("upgrade", "head")]:
            result = _alembic(migrations_database_url, *arguments)
            assert result.returncode == 0, result.stderr
            with Session(engine) as session:
                # Rohes SQL: nach `downgrade -1` fehlt die jüngste Zonenspalte dem ORM-Abbild.
                assert session.scalar(text("SELECT id FROM zone WHERE id = :id"),
                                      {"id": existing_id}) == existing_id
                assert session.scalar(text("SELECT zone_id FROM zone_state WHERE zone_id = :id"),
                                      {"id": existing_id}) == existing_id
    finally:
        with engine.begin() as connection:
            connection.execute(AuditEvent.__table__.delete().where(AuditEvent.id == event_id))
            connection.execute(text("DELETE FROM zone_state"))
            connection.execute(text("DELETE FROM zone"))
        engine.dispose()
