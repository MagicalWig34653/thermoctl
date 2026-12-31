"""Meross-Konto in der Oberfläche (Karte 53DB05D4).

Revision ID: d3a9f1c7b5e2
Revises: 8d5ea2859b7d
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d3a9f1c7b5e2"
down_revision: str | Sequence[str] | None = "8d5ea2859b7d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # NULL = in der Oberfläche nie gesetzt (dann gilt die Umgebungsvariable als Startwert).
    op.add_column("setting", sa.Column("meross_api_base", sa.String(2048), nullable=True))
    op.add_column("setting", sa.Column("meross_email", sa.String(254), nullable=True))
    op.add_column("setting", sa.Column("meross_password", sa.String(512), nullable=True))


def downgrade() -> None:
    op.drop_column("setting", "meross_password")
    op.drop_column("setting", "meross_email")
    op.drop_column("setting", "meross_api_base")
