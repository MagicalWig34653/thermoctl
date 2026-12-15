"""Der eine Zugriff auf die Einstellungszeile (Tabelle `setting`, genau eine Zeile).

Was gilt, wenn die Zeile fehlt (503, Vorgabewert, Absturz), entscheidet der Aufrufer.
`tests/test_one_setting_access.py` hält fest, dass niemand sonst sie selbst holt.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from thermoctl.db.models.operations import Setting

_ROW_ID = 1


def read_setting(session: Session) -> Setting | None:
    """Die Einstellungszeile, oder None, solange die Einrichtung fehlt."""
    return session.get(Setting, _ROW_ID)


def lock_setting(session: Session) -> None:
    """Sperrt die Zeile bis zum Ende der Transaktion (unter SQLite wirkungslos)."""
    session.execute(select(Setting.id).where(Setting.id == _ROW_ID).with_for_update()).all()
