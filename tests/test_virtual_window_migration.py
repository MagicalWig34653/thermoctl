"""Verify data and schema on upgrade and downgrade of the virtual contact."""

from datetime import datetime

import pytest
import sqlalchemy as sa

from tests.test_migrations import _alembic
from thermoctl.db.models.operations import Setting

BEFORE = "b7e2d94a16c3"
AFTER = "5b71f2d0c9e4"
NOW = datetime(2026, 11, 30, 8, 0)
MAXIMUM = "window_temp_drop_max_suspected_minutes"
HEATING_OFF = "window_temp_drop_heating_off_minutes"
HOLD = "window_temp_drop_hold_minutes"
GAP = "window_temp_drop_gap_tolerance_minutes"
STREAK_CLOCKS = {"window_temp_drop_streak_started_at", "window_temp_drop_last_detected_at"}
RECOVERED_AT = "window_temp_drop_recovered_at"


@pytest.mark.migration
@pytest.mark.parametrize(
    ("stored", "up", "down"),
    [(45, 120, 90), (60, 120, 90), (61, 61, 61), (90, 120, 90), (180, 180, 180)],
)
def test_virtual_window_migration(
    migrations_database_url: str, stored: int, up: int, down: int
) -> None:
    def run(*args: str) -> None:
        result = _alembic(migrations_database_url, *args)
        assert result.returncode == 0, result.stderr

    run("downgrade", "base")
    run("upgrade", BEFORE)
    engine = sa.create_engine(migrations_database_url)
    try:
        with engine.begin() as connection:
            metadata = sa.MetaData()
            metadata.reflect(bind=connection)
            tables = metadata.tables
            mode = tables["setpoint_mode"]
            setting = tables["setting"]
            frost = connection.execute(mode.insert().values(
                code="frost-migration", name="Frostschutz", sort_order=0, is_builtin=True,
            )).inserted_primary_key[0]
            defaults = {
                column.name: column.default.arg
                for column in Setting.__table__.columns
                if column.name in setting.c
                and column.default is not None
                and column.default.is_scalar
            }
            defaults.update(
                id=1, frost_protection_mode_id=frost, updated_at=NOW,
                **{MAXIMUM: stored, HOLD: 50, GAP: 20},
            )
            connection.execute(setting.insert().values(**defaults))
            operating_mode = tables["operating_mode"]
            automatic = connection.scalar(sa.select(operating_mode.c.id).where(
                operating_mode.c.code == "auto",
            ))
            status = tables["sensor_status"]
            ok = connection.scalar(sa.select(status.c.id).where(status.c.code == "ok"))
            zone = tables["zone"]
            state = tables["zone_state"]
            zone_ids = {}
            for virtual in (True, False):
                name = f"fenster-migration-{virtual}"
                zone_id = connection.execute(zone.insert().values(
                    name=name, display_name=name, operating_mode_id=automatic, sort_order=0,
                    created_at=NOW, updated_at=NOW,
                )).inserted_primary_key[0]
                zone_ids[virtual] = zone_id
                connection.execute(state.insert().values(
                    zone_id=zone_id, sensor_status_id=ok, updated_at=NOW,
                    window_open_by_temperature=virtual, window_open=True,
                    window_open_since=NOW, window_alarm=True,
                ))

        run("upgrade", AFTER)
        with engine.begin() as connection:
            setting = sa.Table("setting", sa.MetaData(), autoload_with=connection)
            state = sa.Table("zone_state", sa.MetaData(), autoload_with=connection)
            limits = sa.select(setting.c[MAXIMUM], setting.c[HEATING_OFF])
            assert connection.execute(limits).one() == (up, 60)
            assert {HOLD, GAP}.isdisjoint(setting.c.keys())
            assert STREAK_CLOCKS.isdisjoint(state.c.keys())
            columns = (
                state.c.window_open_by_temperature, state.c.window_open,
                state.c.window_open_since, state.c.window_alarm, state.c.window_virtual_since,
                state.c[RECOVERED_AT],
            )
            assert connection.execute(sa.select(*columns).where(
                state.c.zone_id == zone_ids[True],
            # Der Alarm bleibt stehen: Erst der erste Regelzyklus sieht so den Übergang zu "aus"
            # und veröffentlicht das retained OFF (sonst hinge ein ON in Home Assistant und Matter).
            )).one() == (False, False, None, True, None, None)
            assert connection.execute(sa.select(*columns).where(
                state.c.zone_id == zone_ids[False],
            )).one() == (False, True, NOW, True, None, None)
            connection.execute(state.update().where(state.c.zone_id == zone_ids[True]).values(
                window_open_by_temperature=True, window_virtual_since=NOW,
            ))
            connection.execute(state.update().where(state.c.zone_id == zone_ids[False]).values(
                {RECOVERED_AT: NOW},
            ))

        run("downgrade", BEFORE)
        with engine.connect() as connection:
            setting = sa.Table("setting", sa.MetaData(), autoload_with=connection)
            state = sa.Table("zone_state", sa.MetaData(), autoload_with=connection)
            assert connection.execute(
                sa.select(setting.c[MAXIMUM], setting.c[HOLD], setting.c[GAP])
            ).one() == (down, 30, 10)
            assert HEATING_OFF not in setting.c
            assert "window_virtual_since" not in state.c
            assert RECOVERED_AT not in state.c
            assert STREAK_CLOCKS.issubset(state.c.keys())
            assert connection.execute(sa.select(
                state.c.window_open_by_temperature, state.c.window_open_since, state.c.window_alarm,
            ).where(state.c.zone_id == zone_ids[True])).one() == (False, None, True)
    finally:
        engine.dispose()
        run("downgrade", "base")
        run("upgrade", "head")
