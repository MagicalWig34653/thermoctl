"""`a4d9c7e2b815` moves only the untouched old default, in both directions."""

from datetime import datetime
from decimal import Decimal

import pytest
import sqlalchemy as sa

from tests.test_migrations import _alembic
from thermoctl.db.models.operations import Setting

BEFORE = "e3b7c1d9a452"
AFTER = "a4d9c7e2b815"


@pytest.mark.parametrize(
    ("stored", "upgraded", "downgraded"),
    [("1.5", "0.8", "1.5"), ("1.0", "1.0", "1.0"), ("2.0", "2.0", "2.0")],
)
def test_only_the_old_default_threshold_moves(
    migrations_database_url: str, stored: str, upgraded: str, downgraded: str
) -> None:
    def run(*args: str) -> None:
        result = _alembic(migrations_database_url, *args)
        assert result.returncode == 0, result.stderr

    run("downgrade", "base")
    run("upgrade", BEFORE)
    engine = sa.create_engine(migrations_database_url)

    def threshold() -> Decimal:
        with engine.connect() as connection:
            value = connection.scalar(
                sa.text("SELECT window_temp_drop_threshold_k FROM setting")
            )
        return Decimal(str(value)).quantize(Decimal("0.1"))

    try:
        metadata = sa.MetaData()
        setting = sa.Table("setting", metadata, autoload_with=engine)
        with engine.begin() as connection:
            if connection.scalar(sa.select(sa.func.count()).select_from(setting)) == 0:
                mode = sa.Table("setpoint_mode", metadata, autoload_with=engine)
                mode_id = connection.execute(
                    mode.insert().values(
                        code="frostschutz", name="Frostschutz", sort_order=0, is_builtin=True
                    )
                ).inserted_primary_key[0]
                # Python-side ORM defaults supply the required columns.
                values = {
                    column.name: column.default.arg
                    for column in Setting.__table__.columns
                    if column.name in setting.c
                    and column.default is not None
                    and column.default.is_scalar
                }
                values.update(
                    id=1, frost_protection_mode_id=mode_id, updated_at=datetime(2026, 11, 28)
                )
                connection.execute(setting.insert().values(**values))
            connection.execute(
                setting.update().values(window_temp_drop_threshold_k=Decimal(stored))
            )
        engine.dispose()

        run("upgrade", AFTER)
        assert threshold() == Decimal(upgraded)
        engine.dispose()

        run("downgrade", BEFORE)
        assert threshold() == Decimal(downgraded)
    finally:
        engine.dispose()
        run("upgrade", "head")
