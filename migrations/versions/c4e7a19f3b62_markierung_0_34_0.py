"""Markierungsmigration für die Freigabe 0.34.0

Seit 0.33.0 gab es keine Schemaänderung. Jede Freigabe braucht aber einen eigenen
Alembic-head, an dem die Rückfallbasis sie erkennt (tools/freigabe_pruefung.py).

Revision ID: c4e7a19f3b62
Revises: a7d3f1c9b5e2
Create Date: 2026-12-13 19:00:00.000000

"""

from collections.abc import Sequence

revision: str = "c4e7a19f3b62"
down_revision: str | Sequence[str] | None = "a7d3f1c9b5e2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
