"""Der eine Zugriff auf die Einstellungszeile (Tabelle `setting`, genau eine Zeile).

Was gilt, wenn die Zeile fehlt (503, Vorgabewert, Absturz), entscheidet der Aufrufer.
`tests/test_one_setting_access.py` hält fest, dass niemand sonst sie selbst holt.
"""

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from thermoctl.db.models.operations import Setting

_ROW_ID = 1


def read_setting(session: Session) -> Setting | None:
    """Die Einstellungszeile, oder None, solange die Einrichtung fehlt."""
    return session.get(Setting, _ROW_ID)


def lock_setting(session: Session) -> None:
    """Sperrt die Zeile bis zum Ende der Transaktion (unter SQLite wirkungslos)."""
    session.execute(select(Setting.id).where(Setting.id == _ROW_ID).with_for_update()).all()


def claim_setting(session: Session) -> None:
    """Takes the row as a lock by writing it unchanged, on both databases. Meant as the first
    statement of a transaction: SQLite refuses "read, then write" after a foreign commit."""
    session.execute(
        update(Setting).where(Setting.id == _ROW_ID).values(updated_at=Setting.updated_at)
    )
