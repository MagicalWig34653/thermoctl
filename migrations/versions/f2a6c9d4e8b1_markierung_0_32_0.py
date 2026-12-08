"""Markierungsmigration für die Freigabe 0.32.0

Seit 0.31.0 gab es keine Schemaänderung. Jede Freigabe braucht aber einen eigenen
Alembic-head, an dem die Rückfallbasis sie erkennt (tools/freigabe_pruefung.py).

Revision ID: f2a6c9d4e8b1
Revises: c4d8e2f6a1b3
Create Date: 2026-12-08 11:30:00.000000

"""

from collections.abc import Sequence

revision: str = "f2a6c9d4e8b1"
down_revision: str | Sequence[str] | None = "c4d8e2f6a1b3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
