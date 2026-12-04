"""Release-Wächter: Jede Freigabe trägt einen eigenen Alembic-head.

``ROLLBACK_BASE_REVISION`` (thermoctl/db/schema_state.py) erkennt eine Freigabe nur an
ihrer Schema-Revision. Hat eine Freigabe N keine eigene Migration, ist head(N) gleich
head(N−1). Hört N ohne Migration auf, eine Spalte zu lesen, darf N+1 sie entfernen
(Expand/Contract); ein Sprung von N−1 auf N+1 begänne dann an der Basis, vermerkte eine
Rückfallfreigabe, und das N−1-Abbild startete auf einem Schema ohne diese Spalte.

Läuft in .github/workflows/docker.yml bei jedem Tag ``v*`` vor Bau und Push. Zu diesem
Zeitpunkt ist die Basis noch der head der vorigen Freigabe (sie wird erst nach dem Tag
nachgezogen); ist der head dieses Stands derselbe, endet der Lauf mit Code 1.

Aufruf aus der Wurzel des Repositorys::

    python -m tools.freigabe_pruefung
"""

import sys
from pathlib import Path

from alembic.script import ScriptDirectory

from thermoctl.db.schema_state import ROLLBACK_BASE_REVISION

WURZEL = Path(__file__).resolve().parent.parent


def pruefen(migrationen: Path, basis: str) -> int:
    """0, wenn der einzige head von ``migrationen`` nicht ``basis`` ist, sonst 1."""
    kopfe = ScriptDirectory(str(migrationen)).get_heads()
    if len(kopfe) != 1:
        print(
            "Freigabe angehalten: genau ein Alembic-head erwartet, gefunden: "
            f"{', '.join(sorted(kopfe)) or 'keiner'}. Die Köpfe vor dem Tag zusammenführen."
        )
        return 1
    if kopfe[0] == basis:
        print(
            f"Freigabe angehalten: Diese Freigabe hat keine eigene Migration, ihr Alembic-head "
            f"{basis} ist der der letzten Freigabe (ROLLBACK_BASE_REVISION). Die Rückfallbasis "
            "erkennt Freigaben nur an ihrer Revision; ein Sprung über diese Freigabe hinweg "
            "vermerkte sonst einen Rückfall, den Expand/Contract nicht deckt. Vor dem Tag eine "
            "leere Markierungsmigration anlegen (nur `pass` in upgrade/downgrade) und den Tag "
            "auf den Stand mit ihr setzen."
        )
        return 1
    return 0


def main() -> int:
    return pruefen(WURZEL / "migrations", ROLLBACK_BASE_REVISION)


if __name__ == "__main__":
    sys.exit(main())
