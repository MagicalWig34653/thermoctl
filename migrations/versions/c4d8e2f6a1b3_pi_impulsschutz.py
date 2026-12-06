"""PI-Impulsschutz: Zonenschalter `pi_pulse_guard_enabled` (Karte 87E5B330)

Eine neue Spalte, NOT NULL, Vorgabe aus: bestehende Zonen behalten ihr Verhalten.
Nur ergänzend (N−1-Regel): eine Vorgängerversion liest die Spalte nicht und rechnet wie
bisher; der Schalter wirkt erst mit dieser Version.

Bewusst ohne `batch_alter_table`: unter SQLite baut der Batch-Modus `zone` neu auf und
verliert dabei den AUTOINCREMENT-Zähler (`sqlite_sequence`), gelöschte Raum-IDs würden
wiederverwendet (`tests/test_zone_ids.py`). `ADD COLUMN` mit konstanter Vorgabe und
`DROP COLUMN` (SQLite >= 3.35) gehen ohne Neuaufbau.

Revision ID: c4d8e2f6a1b3
Revises: b7e2d4a1c9f3
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c4d8e2f6a1b3"
down_revision: str | Sequence[str] | None = "b7e2d4a1c9f3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "zone",
        sa.Column(
            "pi_pulse_guard_enabled",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("zone", "pi_pulse_guard_enabled")
