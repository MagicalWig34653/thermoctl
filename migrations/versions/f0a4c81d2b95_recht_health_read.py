"""Recht `health.read` für den Fernüberwachungs-Agenten

`GET /api/v1/health` bekommt ein eigenes Recht (Karte 0DC50CB8, Fleet-Spezifikation
Abschnitt 10): ein Token, das nur den Betriebszustand lesen darf und nichts sonst.
Gruppen, die `setting.manage` anlagenweit halten, bekommen es dazu, damit die
Verwaltung ein solches Token ausstellen kann (ein Token hat höchstens die Rechte
seines Besitzers). Nur ergänzend (N−1-Regel).

Revision ID: f0a4c81d2b95
Revises: e7c1b65a3f29
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f0a4c81d2b95"
down_revision: str | Sequence[str] | None = "e7c1b65a3f29"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CODE = "health.read"
BESCHREIBUNG = "Betriebszustand für die Fernüberwachung lesen"


def upgrade() -> None:
    verbindung = op.get_bind()
    suche = sa.text("SELECT id FROM permission WHERE code = :code")
    vorhanden = verbindung.execute(suche, {"code": CODE}).scalar()
    if vorhanden is None:
        verbindung.execute(
            sa.text(
                "INSERT INTO permission (code, description, is_zone_scoped) "
                "VALUES (:code, :beschreibung, :zonenbezogen)"
            ),
            {"code": CODE, "beschreibung": BESCHREIBUNG, "zonenbezogen": False},
        )
        vorhanden = verbindung.execute(suche, {"code": CODE}).scalar()

    # Nur anlagenweit und nur, wo die Zuteilung noch fehlt (wiederholbar).
    verbindung.execute(
        sa.text(
            "INSERT INTO group_permission (access_group_id, permission_id, zone_id) "
            "SELECT gp.access_group_id, :neu, NULL "
            "FROM group_permission gp "
            "JOIN permission p ON p.id = gp.permission_id "
            "WHERE p.code = 'setting.manage' AND gp.zone_id IS NULL "
            "AND NOT EXISTS ("
            "  SELECT 1 FROM group_permission vorhanden "
            "  WHERE vorhanden.access_group_id = gp.access_group_id "
            "    AND vorhanden.permission_id = :neu AND vorhanden.zone_id IS NULL"
            ")"
        ),
        {"neu": vorhanden},
    )


def downgrade() -> None:
    verbindung = op.get_bind()
    for tabelle in ("group_permission", "api_token_permission"):
        verbindung.execute(
            sa.text(
                f"DELETE FROM {tabelle} WHERE permission_id IN "  # noqa: S608
                "(SELECT id FROM permission WHERE code = :code)"
            ),
            {"code": CODE},
        )
    verbindung.execute(sa.text("DELETE FROM permission WHERE code = :code"), {"code": CODE})
