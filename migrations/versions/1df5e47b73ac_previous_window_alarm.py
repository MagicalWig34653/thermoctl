"""Vorherigen bekannten Fensteralarm über Messlücken hinweg speichern."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "1df5e47b73ac"
down_revision: str | Sequence[str] | None = "5b71f2d0c9e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The first cycle carries forward any known alarm from the existing window_alarm column.
    op.add_column(
        "zone_state", sa.Column("window_alarm_previous_known", sa.Boolean(), nullable=True)
    )


def downgrade() -> None:
    with op.batch_alter_table("zone_state") as batch:
        batch.drop_column("window_alarm_previous_known")
