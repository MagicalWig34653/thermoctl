"""Keep committed room IDs from being reallocated on SQLite."""

import sqlalchemy as sa
from alembic import op

revision = "2d9bf13ae586"
down_revision = "1df5e47b73ac"
branch_labels = None
depends_on = None


def _rebuild(autoincrement: bool) -> None:
    # Alembic's SQLite connection leaves foreign key enforcement off during
    # table copies, so dropping the old table does not cascade to its children.
    with op.batch_alter_table(
        "zone", recreate="always", table_kwargs={"sqlite_autoincrement": autoincrement}
    ):
        pass


def upgrade() -> None:
    connection = op.get_bind()
    if connection.dialect.name != "sqlite":
        return  # MariaDB's InnoDB already uses a persistent AUTO_INCREMENT counter.

    _rebuild(True)
    # Room deletions through thermoctl leave their IDs in the audit trail.
    # Include them when the old table's current maximum is below its historical maximum.
    audit = sa.table(
        "audit_event", sa.column("object_type"), sa.column("action"), sa.column("object_id")
    )
    deleted = connection.scalars(sa.select(audit.c.object_id).where(
        audit.c.object_type == "zone", audit.c.action == "delete",
    ))
    historical_max = max(
        (int(value) for value in deleted if value and value.isascii() and value.isdecimal()),
        default=0,
    )
    sequence = sa.table("sqlite_sequence", sa.column("name"), sa.column("seq"))
    zone_sequence = sequence.c.name == "zone"
    current = connection.scalar(sa.select(sequence.c.seq).where(zone_sequence))
    if historical_max > (current or 0):
        connection.execute(sequence.delete().where(zone_sequence))
        connection.execute(sequence.insert().values(name="zone", seq=historical_max))


def downgrade() -> None:
    if op.get_bind().dialect.name == "sqlite":
        _rebuild(False)
