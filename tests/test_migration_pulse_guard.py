"""Migration c4d8e2f6a1b3 (Impulsschutz, Karte 87E5B330) lässt bestehende Zonen beim alten
Verhalten: Der Schalter kommt für jede vorhandene Zone ausgeschaltet an.
"""

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from tests.test_migrations import _alembic
from tests.test_zone_ids import _insert_old_zone

BEFORE = "b7e2d4a1c9f3"
GUARD = "c4d8e2f6a1b3"


def test_existing_zones_arrive_with_the_guard_switched_off(migrations_database_url: str) -> None:
    engine = create_engine(migrations_database_url)
    try:
        for arguments in [("upgrade", BEFORE), ("downgrade", BEFORE)]:
            result = _alembic(migrations_database_url, *arguments)
            assert result.returncode == 0, result.stderr
        with Session(engine) as session:
            zone_id = _insert_old_zone(session, "vor-dem-schutz")
            session.commit()
        up = _alembic(migrations_database_url, "upgrade", GUARD)
        assert up.returncode == 0, up.stderr
        with Session(engine) as session:
            value = session.scalar(
                text("SELECT pi_pulse_guard_enabled FROM zone WHERE id = :id"), {"id": zone_id}
            )
        assert value is not None
        assert bool(value) is False
    finally:
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM zone"))
        engine.dispose()
        assert _alembic(migrations_database_url, "upgrade", "head").returncode == 0
