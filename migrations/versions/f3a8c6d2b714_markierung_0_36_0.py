"""Markierungsmigration für die Freigabe 0.36.0

Seit 0.35.0 gab es keine Schemaänderung. Jede Freigabe braucht aber einen eigenen
Alembic-head, an dem die Rückfallbasis sie erkennt (tools/freigabe_pruefung.py).

Revision ID: f3a8c6d2b714
Revises: e1b7c93a5d20
Create Date: 2026-12-17 09:30:00.000000

"""

from collections.abc import Sequence

revision: str = "f3a8c6d2b714"
down_revision: str | Sequence[str] | None = "e1b7c93a5d20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
