"""Everyday words in the stored labels of permissions and command outcomes

The interface says "nur zur Probe" and "Regelung einschalten" (approved proposal 1);
these three labels live in lookup tables and are shown to people, so they follow.
Data only, both directions; an older release runs unchanged on either wording.

Revision ID: a41d9c02e7b5
Revises: b7e2c4a91f63
Create Date: 2026-12-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a41d9c02e7b5"
down_revision: str | Sequence[str] | None = "b7e2c4a91f63"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (table, value column, code, old label, new label)
LABELS = (
    ("permission", "description", "control.arm",
     "Die Regelung scharf schalten", "Die Regelung einschalten"),
    ("permission", "description", "control.disarm",
     "Die Regelung in den Trockenlauf zurücknehmen",
     "Die Regelung wieder nur zur Probe laufen lassen"),
    ("command_outcome", "label", "suppressed",
     "Unterdrückt (Trockenlauf)", "Unterdrückt (nur zur Probe)"),
)


def _rewrite(table: str, column: str, code: str, label: str) -> None:
    target = sa.table(table, sa.column("code", sa.String), sa.column(column, sa.String))
    op.execute(target.update().where(target.c.code == code).values({column: label}))


def upgrade() -> None:
    for table, column, code, _old, new in LABELS:
        _rewrite(table, column, code, new)


def downgrade() -> None:
    for table, column, code, old, _new in LABELS:
        _rewrite(table, column, code, old)
