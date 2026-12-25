"""IEEE-Adresse der Zigbee-Geräte (Karte AFB93230).

Bestehende Zeilen bleiben unverändert und bekommen die Adresse mit der nächsten
Geräteliste; Doppeleinträge werden nicht zusammengeführt.

Revision ID: e1b7c93a5d20
Revises: b8d2f4a6c1e9
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e1b7c93a5d20"
down_revision: str | Sequence[str] | None = "b8d2f4a6c1e9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("device", sa.Column("ieee_address", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("device", "ieee_address")
