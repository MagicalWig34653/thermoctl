"""Water meter tables (card F60B82DD). Additive only.

Revision ID: b7e2c4a91f63
Revises: d3a9f1c7b5e2
"""
from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

import sqlalchemy as sa
from alembic import op

revision: str = "b7e2c4a91f63"
down_revision: str | Sequence[str] | None = "d3a9f1c7b5e2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _value(name: str, *, nullable: bool = False) -> sa.Column[Decimal]:
    return sa.Column(name, sa.Numeric(14, 3), nullable=nullable)


def _parent(table: str, column: str, target: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column],
        [f"{target}.id"],
        name=f"fk_{table}_{column}_{target}",
        ondelete="CASCADE",
    )


def upgrade() -> None:
    op.create_table(
        "meter_point",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("zone_id", sa.Integer(), nullable=True),
        sa.Column("cutoff_month", sa.Integer(), nullable=False),
        sa.Column("cutoff_day", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["zone_id"], ["zone.id"], name="fk_meter_point_zone_id_zone", ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_meter_point"),
    )
    op.create_table(
        "meter",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("meter_point_id", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("external_id", sa.String(64), nullable=False),
        sa.Column("installed_at", sa.DateTime(), nullable=False),
        sa.Column("removed_at", sa.DateTime(), nullable=True),
        _value("start_value"),
        _value("end_value", nullable=True),
        _value("last_value"),
        sa.Column("last_at", sa.DateTime(), nullable=False),
        _value("held_value", nullable=True),
        sa.Column("held_at", sa.DateTime(), nullable=True),
        sa.Column("reset_at", sa.DateTime(), nullable=True),
        _parent("meter", "meter_point_id", "meter_point"),
        sa.PrimaryKeyConstraint("id", name="pk_meter"),
    )
    op.create_index("ix_meter_source_external_id", "meter", ["source", "external_id"])
    op.create_table(
        "meter_reading",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("meter_id", sa.Integer(), nullable=False),
        sa.Column("hour", sa.DateTime(), nullable=False),
        _value("value"),
        sa.Column("received_at", sa.DateTime(), nullable=False),
        _parent("meter_reading", "meter_id", "meter"),
        sa.PrimaryKeyConstraint("id", name="pk_meter_reading"),
        sa.UniqueConstraint("meter_id", "hour", name="uq_meter_reading_meter_hour"),
    )
    op.create_index("ix_meter_reading_hour", "meter_reading", ["hour"])
    op.create_table(
        "meter_day",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("meter_point_id", sa.Integer(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        _value("consumption"),
        sa.Column("estimated", sa.Boolean(), nullable=False),
        _parent("meter_day", "meter_point_id", "meter_point"),
        sa.PrimaryKeyConstraint("id", name="pk_meter_day"),
        sa.UniqueConstraint("meter_point_id", "day", name="uq_meter_day_point_day"),
    )
    op.create_index("ix_meter_day_day", "meter_day", ["day"])
    op.create_table(
        "meter_month",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("meter_point_id", sa.Integer(), nullable=False),
        sa.Column("month", sa.Date(), nullable=False),
        _value("consumption"),
        _value("end_reading", nullable=True),
        sa.Column("estimated", sa.Boolean(), nullable=False),
        sa.Column("cutoff_date", sa.Date(), nullable=True),
        _value("cutoff_reading", nullable=True),
        _parent("meter_month", "meter_point_id", "meter_point"),
        sa.PrimaryKeyConstraint("id", name="pk_meter_month"),
        sa.UniqueConstraint("meter_point_id", "month", name="uq_meter_month_point_month"),
    )


def downgrade() -> None:
    # Indexes go with their tables; MariaDB refuses dropping one a foreign key uses.
    for table in ("meter_month", "meter_day", "meter_reading", "meter", "meter_point"):
        op.drop_table(table)
