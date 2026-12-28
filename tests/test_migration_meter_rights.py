"""Migration `c5a8e2f7d914`: `meter.read` goes to nobody, `meter.manage` to device managers."""

import pytest
from sqlalchemy import create_engine, text

from tests.test_migrations import _alembic


@pytest.mark.migration
def test_upgrading_gives_meter_read_to_no_group(migrations_database_url: str) -> None:
    reset = _alembic(migrations_database_url, "downgrade", "base")
    assert reset.returncode == 0, reset.stderr
    before = _alembic(migrations_database_url, "upgrade", "b7e2c4a91f63")
    assert before.returncode == 0, before.stderr

    db_engine = create_engine(migrations_database_url)
    try:
        with db_engine.begin() as connection:
            for name, code in (("devices", "device.manage"), ("readers", "zone.read")):
                connection.execute(
                    text(
                        "INSERT INTO access_group (name, description, is_builtin) "
                        "VALUES (:name, 'test', false)"
                    ),
                    {"name": name},
                )
                connection.execute(
                    text(
                        "INSERT INTO group_permission (access_group_id, permission_id, zone_id) "
                        "SELECT g.id, p.id, NULL FROM access_group g, permission p "
                        "WHERE g.name = :name AND p.code = :code"
                    ),
                    {"name": name, "code": code},
                )

        up = _alembic(migrations_database_url, "upgrade", "head")
        assert up.returncode == 0, up.stderr

        with db_engine.connect() as connection:
            granted = {
                (group, code)
                for group, code in connection.execute(
                    text(
                        "SELECT g.name, p.code FROM group_permission gp "
                        "JOIN access_group g ON g.id = gp.access_group_id "
                        "JOIN permission p ON p.id = gp.permission_id "
                        "WHERE p.code LIKE 'meter.%'"
                    )
                )
            }
            scoped = dict(
                connection.execute(
                    text(
                        "SELECT code, is_zone_scoped FROM permission WHERE code LIKE 'meter.%'"
                    )
                ).all()
            )
        assert granted == {("devices", "meter.manage")}
        assert {code: bool(value) for code, value in scoped.items()} == {
            "meter.read": True,
            "meter.manage": False,
        }

        down = _alembic(migrations_database_url, "downgrade", "b7e2c4a91f63")
        assert down.returncode == 0, down.stderr
        with db_engine.connect() as connection:
            left = connection.execute(
                text("SELECT count(*) FROM permission WHERE code LIKE 'meter.%'")
            ).scalar_one()
        assert left == 0
    finally:
        db_engine.dispose()
