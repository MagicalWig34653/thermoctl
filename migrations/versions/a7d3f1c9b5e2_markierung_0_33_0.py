"""Markierungsmigration für die Freigabe 0.33.0

Seit 0.32.0 gab es keine Schemaänderung. Jede Freigabe braucht aber einen eigenen
Alembic-head, an dem die Rückfallbasis sie erkennt (tools/freigabe_pruefung.py).

Revision ID: a7d3f1c9b5e2
Revises: f2a6c9d4e8b1
Create Date: 2026-12-12 10:00:00.000000

"""

from collections.abc import Sequence

revision: str = "a7d3f1c9b5e2"
down_revision: str | Sequence[str] | None = "f2a6c9d4e8b1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
