"""Keep local and external Zigbee addresses distinct.

Revision ID: e7c1b65a3f29
Revises: 2d9bf13ae586
"""

import sqlalchemy as sa

from alembic import op

revision = "e7c1b65a3f29"
down_revision = "2d9bf13ae586"
branch_labels = None
depends_on = None

_OLD_KEY = "adresse_je_anbindung"
_SOURCE_KEY = "adresse_je_anbindung_und_zigbee_herkunft"


def upgrade() -> None:
    with op.batch_alter_table("device") as batch:
        batch.add_column(
            sa.Column("is_external_zigbee", sa.Boolean(), server_default=sa.false(), nullable=False)
        )
        # Create the new index first so the integration FK keeps a supporting index.
        batch.create_unique_constraint(
            _SOURCE_KEY, ["integration_id", "external_id", "is_external_zigbee"]
        )
        batch.drop_constraint(_OLD_KEY, type_="unique")


def downgrade() -> None:
    device = sa.table("device", sa.column("is_external_zigbee", sa.Boolean()))
    external = op.get_bind().scalar(
        sa.select(sa.literal(1)).select_from(device).where(device.c.is_external_zigbee).limit(1)
    )
    if external is not None:
        # The old executable has no origin guard. It could interpret old external
        # assignments as local. Leave all devices and assignments intact.
        raise RuntimeError(
            "Downgrade mit externen Zigbee-Geräten gesperrt. "
            "Die Sicherung vor der externen Einrichtung wiederherstellen."
        )

    with op.batch_alter_table("device") as batch:
        batch.create_unique_constraint(_OLD_KEY, ["integration_id", "external_id"])
        batch.drop_constraint(_SOURCE_KEY, type_="unique")
        batch.drop_column("is_external_zigbee")
