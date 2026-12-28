"""Migration `a41d9c02e7b5`: stored labels follow the everyday words, both ways."""

import pytest
from sqlalchemy import create_engine, text

from tests.test_migrations import _alembic
from thermoctl.db.models.lookup import COMMAND_OUTCOMES, PERMISSIONS


@pytest.mark.migration
def test_stored_labels_match_the_code_after_the_upgrade(migrations_database_url: str) -> None:
    for step in (("downgrade", "base"), ("upgrade", "head")):
        done = _alembic(migrations_database_url, *step)
        assert done.returncode == 0, done.stderr

    engine = create_engine(migrations_database_url)

    def stored(query: str) -> str:
        with engine.connect() as connection:
            return str(connection.execute(text(query)).scalar_one())

    arm = "SELECT description FROM permission WHERE code = 'control.arm'"
    disarm = "SELECT description FROM permission WHERE code = 'control.disarm'"
    suppressed = "SELECT label FROM command_outcome WHERE code = 'suppressed'"
    try:
        permissions = {code: label for code, label, _scoped in PERMISSIONS}
        assert stored(arm) == permissions["control.arm"]
        assert stored(disarm) == permissions["control.disarm"]
        assert stored(suppressed) == dict(COMMAND_OUTCOMES)["suppressed"]

        down = _alembic(migrations_database_url, "downgrade", "b7e2c4a91f63")
        assert down.returncode == 0, down.stderr
        assert stored(suppressed) == "Unterdrückt (Trockenlauf)"
        assert stored(arm) == "Die Regelung scharf schalten"
    finally:
        engine.dispose()
        assert _alembic(migrations_database_url, "upgrade", "head").returncode == 0
