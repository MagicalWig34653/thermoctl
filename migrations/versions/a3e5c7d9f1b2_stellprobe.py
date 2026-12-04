"""Stellprobe aus der Ferne: Tabelle `control_probe` und Recht `control.probe`

Karte E5305D78 (Entscheidung 10 im Konzept der Gateway-Updates): ein Ausgang,
höchstens 5 Minuten, Rückkehr durch die Regelschleife. Die Tabelle hält Frist und
Rückkehr am Gerät; das Recht bekommt das Token des Fleet-Agenten. Gruppen, die
`setting.manage` anlagenweit halten, bekommen es dazu, damit die Verwaltung ein
solches Token ausstellen kann. Nur ergänzend (N−1-Regel): die Vorgängerversion
kennt weder Tabelle noch Recht und läuft unverändert.

Revision ID: a3e5c7d9f1b2
Revises: f0a4c81d2b95
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a3e5c7d9f1b2"
down_revision: str | Sequence[str] | None = "f0a4c81d2b95"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CODE = "control.probe"
BESCHREIBUNG = "Stellprobe: einen Ausgang höchstens 5 Minuten einschalten"


def _ausfuehren(sql: str, **werte: str) -> None:
    # Nur Anweisungen, keine Abfrage: das muss auch als Offline-SQL erzeugbar sein.
    op.execute(sa.text(sql).bindparams(**werte))


def upgrade() -> None:
    op.create_table(
        "control_probe",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("device_id", sa.Integer(), nullable=True),
        sa.Column("zone_id", sa.Integer(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("ends_at", sa.DateTime(), nullable=False),
        sa.Column("person", sa.String(length=255), nullable=False),
        sa.Column("grant_id", sa.String(length=32), nullable=False),
        sa.Column("switch_outcome", sa.String(length=16), nullable=True),
        sa.Column("returned_at", sa.DateTime(), nullable=True),
        sa.Column("returned_heating", sa.Boolean(), nullable=True),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["device.id"],
            name=op.f("fk_control_probe_device_id_device"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["zone_id"],
            ["zone.id"],
            name=op.f("fk_control_probe_zone_id_zone"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_control_probe")),
    )
    op.create_index(op.f("ix_control_probe_device_id"), "control_probe", ["device_id"])
    op.create_index(op.f("ix_control_probe_ends_at"), "control_probe", ["ends_at"])

    _ausfuehren(
        "INSERT INTO permission (code, description, is_zone_scoped) "
        "SELECT :code, :beschreibung, FALSE FROM (SELECT 1 AS eins) AS einmal "
        "WHERE NOT EXISTS (SELECT 1 FROM permission WHERE code = :code)",
        code=CODE,
        beschreibung=BESCHREIBUNG,
    )
    # Nur anlagenweit und nur, wo die Zuteilung noch fehlt (wiederholbar).
    _ausfuehren(
        "INSERT INTO group_permission (access_group_id, permission_id, zone_id) "
        "SELECT gp.access_group_id, neu.id, NULL "
        "FROM group_permission gp "
        "JOIN permission p ON p.id = gp.permission_id "
        "JOIN permission neu ON neu.code = :code "
        "WHERE p.code = 'setting.manage' AND gp.zone_id IS NULL "
        "AND NOT EXISTS ("
        "  SELECT 1 FROM group_permission vorhanden "
        "  WHERE vorhanden.access_group_id = gp.access_group_id "
        "    AND vorhanden.permission_id = neu.id AND vorhanden.zone_id IS NULL"
        ")",
        code=CODE,
    )


def downgrade() -> None:
    for tabelle in ("group_permission", "api_token_permission"):
        _ausfuehren(
            f"DELETE FROM {tabelle} WHERE permission_id IN "  # noqa: S608
            "(SELECT id FROM permission WHERE code = :code)",
            code=CODE,
        )
    _ausfuehren("DELETE FROM permission WHERE code = :code", code=CODE)
    # Die Indizes gehen mit der Tabelle; einzeln gelöscht verweigert MariaDB den
    # Index, an dem der Fremdschlüssel hängt (Fehler 1553).
    op.drop_table("control_probe")
