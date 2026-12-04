"""Record which application revision can run after a forward migration."""

import sqlalchemy as sa
from alembic import op

revision = "ee47c3bf319d"
down_revision = "e7c1b65a3f29"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "schema_rollback_compatibility",
        sa.Column("revision", sa.String(32), primary_key=True),
        sa.Column("previous_revision", sa.String(32), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("schema_rollback_compatibility")
