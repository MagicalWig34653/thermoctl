"""Virtueller Fensterkontakt mit eigener Uhr und verzögerter Heizungswirkung.

Beim Wechsel zwischen den Modellen werden laufende Temperatur-Episoden
zurückgesetzt. Ihre Uhren haben verschiedene Bedeutungen. Zustände echter
Kontakte und bestehende Erkennungspausen bleiben erhalten.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "5b71f2d0c9e4"
down_revision: str | Sequence[str] | None = "b7e2d94a16c3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MAXIMUM = "window_temp_drop_max_suspected_minutes"
HEATING_OFF = "window_temp_drop_heating_off_minutes"
HOLD = "window_temp_drop_hold_minutes"
GAP = "window_temp_drop_gap_tolerance_minutes"
VIRTUAL_SINCE = "window_virtual_since"
RECOVERED_AT = "window_temp_drop_recovered_at"
STREAK_START = "window_temp_drop_streak_started_at"
LAST_DETECTED = "window_temp_drop_last_detected_at"

maximum = sa.column(MAXIMUM, sa.Integer())
setting = sa.table("setting", maximum)


def _clock(name: str) -> sa.Column:
    return sa.Column(
        name, sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb"),
        nullable=True,
    )


def _reset_temperature_episodes() -> None:
    state = sa.table(
        "zone_state",
        sa.column("window_open_by_temperature", sa.Boolean()),
        sa.column("window_open", sa.Boolean()),
        sa.column("window_open_since", sa.DateTime()),
    )
    # `window_alarm` bleibt bewusst stehen: Benachrichtigung und MQTT-Zustand werden nur beim
    # Übergang veröffentlicht. Setzte die Migration den Alarm still auf "aus", sähe der erste
    # Regelzyklus keinen Übergang, und ein retained ON bliebe in Home Assistant und Matter stehen.
    # So berechnet der Zyklus den Alarm neu und meldet die Entwarnung selbst.
    op.execute(
        state.update()
        .where(state.c.window_open_by_temperature == sa.true())
        .values(
            window_open_by_temperature=False,
            window_open=False,
            window_open_since=None,
        )
    )


def upgrade() -> None:
    with op.batch_alter_table("setting") as batch:
        batch.add_column(sa.Column(HEATING_OFF, sa.Integer(), nullable=False, server_default="60"))
        batch.alter_column(
            MAXIMUM, existing_type=sa.Integer(), existing_nullable=False, server_default="120",
        )
        batch.drop_column(HOLD)
        batch.drop_column(GAP)
    # At or below the new 60-minute delay, the contact would never take effect.
    op.execute(setting.update().where((maximum <= 60) | (maximum == 90)).values({MAXIMUM: 120}))

    _reset_temperature_episodes()
    with op.batch_alter_table("zone_state") as batch:
        batch.add_column(_clock(VIRTUAL_SINCE))
        batch.add_column(_clock(RECOVERED_AT))
        batch.drop_column(STREAK_START)
        batch.drop_column(LAST_DETECTED)


def downgrade() -> None:
    with op.batch_alter_table("setting") as batch:
        batch.add_column(sa.Column(HOLD, sa.Integer(), nullable=False, server_default="30"))
        batch.add_column(sa.Column(GAP, sa.Integer(), nullable=False, server_default="10"))
        batch.alter_column(
            MAXIMUM, existing_type=sa.Integer(), existing_nullable=False, server_default="90",
        )
        batch.drop_column(HEATING_OFF)
    op.execute(setting.update().where(maximum == 120).values({MAXIMUM: 90}))

    _reset_temperature_episodes()
    with op.batch_alter_table("zone_state") as batch:
        batch.add_column(_clock(STREAK_START))
        batch.add_column(_clock(LAST_DETECTED))
        batch.drop_column(VIRTUAL_SINCE)
        batch.drop_column(RECOVERED_AT)
