"""Temperatursturz-Schwelle: Vorgabe 0,8 K statt 1,5 K

Die Vorgabe 1,5 K war geschätzt; zusammen mit der alten Rechenweise hat die
Erkennung an der Anlage nie ausgelöst. Die neue Rechenweise ist an echten
Verläufen mit 0,8 K ausgelegt. Eine Anlage, deren Wert noch auf der alten Vorgabe
steht, bekommt die neue; jeder andere (also selbst gewählte) Wert bleibt. Ob
jemand 1,5 K bewusst gesetzt hat, ist aus der Zeile nicht zu erkennen. Wirkung
hat der Wert nur in Zonen mit eingeschalteter Erkennung (Vorgabe: aus). Das
Zurückstufen macht es umgekehrt (0,8 wird wieder 1,5).

Revision ID: a4d9c7e2b815
Revises: e3b7c1d9a452
Create Date: 2026-11-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a4d9c7e2b815"
down_revision: str | Sequence[str] | None = "e3b7c1d9a452"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMN = "window_temp_drop_threshold_k"


def _move(old: str, new: str) -> None:
    with op.batch_alter_table("setting") as batch_op:
        batch_op.alter_column(
            COLUMN,
            existing_type=sa.Numeric(3, 1),
            existing_nullable=False,
            server_default=sa.text(new),
        )
    column = sa.column(COLUMN, sa.Numeric(3, 1))
    setting = sa.table("setting", column)
    op.execute(setting.update().where(column == sa.text(old)).values({COLUMN: sa.text(new)}))


def upgrade() -> None:
    _move("1.5", "0.8")


def downgrade() -> None:
    _move("0.8", "1.5")
