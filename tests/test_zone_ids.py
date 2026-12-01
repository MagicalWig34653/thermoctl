import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from tests.helpers import create_zone, create_zone_state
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


@pytest.mark.migration
def test_migrated_zone_id_is_not_reused(migrations_database_url: str) -> None:
    engine = create_engine(migrations_database_url)
    event_id = None
    try:
        for arguments in [("upgrade", "1df5e47b73ac"), ("downgrade", "1df5e47b73ac")]:
            result = _alembic(migrations_database_url, *arguments)
            assert result.returncode == 0, result.stderr
        with Session(engine) as session:
            existing = create_zone(session, "before-migration")
            existing_id = existing.id
            create_zone_state(session, existing)
            removed = create_zone(session, "removed-before-migration")
            removed_id = removed.id
            session.delete(removed)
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
                assert session.get(Zone, existing_id) is not None
                assert session.scalar(text("SELECT zone_id FROM zone_state WHERE zone_id = :id"),
                                      {"id": existing_id}) == existing_id
    finally:
        with engine.begin() as connection:
            connection.execute(AuditEvent.__table__.delete().where(AuditEvent.id == event_id))
            connection.execute(text("DELETE FROM zone_state"))
            connection.execute(text("DELETE FROM zone"))
        engine.dispose()
