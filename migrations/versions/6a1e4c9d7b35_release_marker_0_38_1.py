"""Marker migration for release 0.38.1

No schema change since 0.38.0. Every release still needs its own Alembic head, by which
the rollback base recognizes it (tools/freigabe_pruefung.py).

Revision ID: 6a1e4c9d7b35
Revises: d3a9f1c7b5e2
Create Date: 2026-12-24 10:00:00.000000

"""

from collections.abc import Sequence

revision: str = "6a1e4c9d7b35"
down_revision: str | Sequence[str] | None = "d3a9f1c7b5e2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
