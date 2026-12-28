"""Empfänger der Störungsmeldungen in der Oberfläche (Karte 2EDD88FC).

Revision ID: b8d2f4a6c1e9
Revises: c4e7a19f3b62
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b8d2f4a6c1e9"
down_revision: str | Sequence[str] | None = "c4e7a19f3b62"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # NULL = in der Oberfläche nie gesetzt (dann gilt die Umgebungsvariable als Startwert).
    op.add_column("setting", sa.Column("notify_webhook", sa.String(2048), nullable=True))
    op.add_column("setting", sa.Column("notify_webhook_token", sa.String(512), nullable=True))


def downgrade() -> None:
    op.drop_column("setting", "notify_webhook_token")
    op.drop_column("setting", "notify_webhook")
