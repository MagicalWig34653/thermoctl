"""Einstellbare Funktionen je Integration (zuerst Matter)

Zwei Tabellen für die Abweichungen vom Katalog: anlagenweit und je Raum. Ohne Zeilen gilt die
Vorgabe, eine bestehende Anlage zeigt über Matter also unverändert ihre Thermostate (dazu die
neu eingeführten Vorgaben des Katalogs). Das Zurückstufen verwirft die Einstellungen.

Revision ID: b7e2d94a16c3
Revises: a4d9c7e2b815
Create Date: 2026-11-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b7e2d94a16c3"
down_revision: str | Sequence[str] | None = "a4d9c7e2b815"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "integration_function",
        sa.Column("integration", sa.String(length=32), nullable=False),
        sa.Column("function", sa.String(length=64), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint(
            "integration", "function", name=op.f("pk_integration_function")
        ),
    )
    op.create_table(
        "integration_function_zone",
        sa.Column("integration", sa.String(length=32), nullable=False),
        sa.Column("function", sa.String(length=64), nullable=False),
        sa.Column("zone_id", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["zone_id"], ["zone.id"],
            name=op.f("fk_integration_function_zone_zone_id_zone"), ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "integration", "function", "zone_id", name=op.f("pk_integration_function_zone")
        ),
    )


def downgrade() -> None:
    op.drop_table("integration_function_zone")
    op.drop_table("integration_function")
