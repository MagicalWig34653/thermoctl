"""Migration `e1b7c93a5d20`: Altbestand mit Doppeleintrag bleibt, wie er ist (Karte AFB93230)."""

import pytest
from sqlalchemy import create_engine, inspect, text

from tests.test_migrations import _alembic

_PREVIOUS = "b8d2f4a6c1e9"


def _rows(url: str) -> list[tuple[str, str]]:
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            return [
                (row[0], row[1])
                for row in connection.execute(
                    text("SELECT external_id, display_name FROM device ORDER BY external_id")
                )
            ]
    finally:
        engine.dispose()


@pytest.mark.migration
def test_existing_duplicates_survive_without_an_address(migrations_database_url: str) -> None:
    assert _alembic(migrations_database_url, "downgrade", "base").returncode == 0
    up = _alembic(migrations_database_url, "upgrade", _PREVIOUS)
    assert up.returncode == 0, up.stderr
    old_rows = [("Bad Display", "Bad Display"), ("Display", "Display")]
    engine = create_engine(migrations_database_url)
    try:
        with engine.begin() as connection:
            integration_id = connection.execute(text("SELECT id FROM integration")).first()
            assert integration_id is not None
            for external_id, name in old_rows:
                connection.execute(
                    text(
                        "INSERT INTO device (integration_id, external_id, display_name, "
                        "is_enabled) VALUES (:i, :e, :n, :t)"
                    ),
                    {"i": integration_id[0], "e": external_id, "n": name, "t": True},
                )
    finally:
        engine.dispose()

    up = _alembic(migrations_database_url, "upgrade", "head")
    assert up.returncode == 0, up.stderr
    assert _rows(migrations_database_url) == old_rows
    engine = create_engine(migrations_database_url)
    try:
        with engine.connect() as connection:
            addresses = connection.execute(text("SELECT ieee_address FROM device")).scalars().all()
    finally:
        engine.dispose()
    assert addresses == [None, None]

    down = _alembic(migrations_database_url, "downgrade", _PREVIOUS)
    assert down.returncode == 0, down.stderr
    engine = create_engine(migrations_database_url)
    try:
        assert "ieee_address" not in {c["name"] for c in inspect(engine).get_columns("device")}
    finally:
        engine.dispose()
    assert _rows(migrations_database_url) == old_rows
    assert _alembic(migrations_database_url, "upgrade", "head").returncode == 0
