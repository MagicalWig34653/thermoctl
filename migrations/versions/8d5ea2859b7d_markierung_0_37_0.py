"""Markierungsmigration für die Freigabe 0.37.0

Seit 0.36.0 gab es keine Schemaänderung. Jede Freigabe braucht aber einen eigenen
Alembic-head, an dem die Rückfallbasis sie erkennt (tools/freigabe_pruefung.py).

Revision ID: 8d5ea2859b7d
Revises: f3a8c6d2b714
Create Date: 2026-12-18 04:00:00.000000

"""

from collections.abc import Sequence

revision: str = "8d5ea2859b7d"
down_revision: str | Sequence[str] | None = "f3a8c6d2b714"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
