"""Recht `health.read` für den Fernüberwachungs-Agenten

`GET /api/v1/health` bekommt ein eigenes Recht (Karte 0DC50CB8, Fleet-Spezifikation
Abschnitt 10): ein Token, das nur den Betriebszustand lesen darf und nichts sonst.
Gruppen, die `setting.manage` anlagenweit halten, bekommen es dazu, damit die
Verwaltung ein solches Token ausstellen kann (ein Token hat höchstens die Rechte
seines Besitzers). Nur ergänzend (N−1-Regel).

Revision ID: f0a4c81d2b95
Revises: ee47c3bf319d
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f0a4c81d2b95"
down_revision: str | Sequence[str] | None = "ee47c3bf319d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CODE = "health.read"
BESCHREIBUNG = "Betriebszustand für die Fernüberwachung lesen"


def _ausfuehren(sql: str, **werte: str) -> None:
    # Nur Anweisungen, keine Abfrage: das muss auch als Offline-SQL erzeugbar sein.
    op.execute(sa.text(sql).bindparams(**werte))


def upgrade() -> None:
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
