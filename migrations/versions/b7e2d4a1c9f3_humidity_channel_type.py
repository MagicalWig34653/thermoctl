"""Kanalart `sensor_humidity`: Luftfeuchtigkeit eines Fühlers als Anzeigewert

Der SONOFF SNZB-02UL (E-Ink) nimmt neben `remote_temperature` auch `remote_humidity` zur
Anzeige an (Karte 4214B981, Runde 2). Die Quelle ist der Feuchtemesswert eines Fühlers; dafür
braucht `controller_channel` eine eigene Kanalart. Nur ergänzend (N−1-Regel): eine neue Zeile
in einer Lookup-Tabelle, keine Spalte, nichts entfernt. Eine Vorgängerversion liest die Zeile
mit, sendet für die unbekannte Art aber nichts.

`e4b8a21c7f10` legt die Kanalarten aus `CHANNEL_KINDS` an und kennt die neue Art in einer
frisch aufgesetzten Datenbank deshalb schon; das Einfügen hier ist darum bedingt.

Revision ID: b7e2d4a1c9f3
Revises: a3e5c7d9f1b2
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b7e2d4a1c9f3"
down_revision: str | Sequence[str] | None = "a3e5c7d9f1b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CODE = "sensor_humidity"
LABEL = "Luftfeuchtigkeit eines Geräts"


def _ausfuehren(sql: str, **werte: str) -> None:
    # Nur Anweisungen, keine Abfrage: das muss auch als Offline-SQL erzeugbar sein.
    op.execute(sa.text(sql).bindparams(**werte))


def upgrade() -> None:
    _ausfuehren(
        "INSERT INTO channel_kind (code, label) "
        "SELECT :code, :label FROM (SELECT 1 AS eins) AS einmal "
        "WHERE NOT EXISTS (SELECT 1 FROM channel_kind WHERE code = :code)",
        code=CODE,
        label=LABEL,
    )


def downgrade() -> None:
    # Kanäle dieser Art kennt die Vorgängerversion nicht als Anzeige; sie gehen mit der Art.
    _ausfuehren(
        "DELETE FROM controller_channel WHERE kind_id IN "
        "(SELECT id FROM channel_kind WHERE code = :code)",
        code=CODE,
    )
    _ausfuehren("DELETE FROM channel_kind WHERE code = :code", code=CODE)
