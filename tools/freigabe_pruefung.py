"""Release-Wächter: Version, eigener Alembic-head je Freigabe und Rückfallbasis stimmen.

``ROLLBACK_BASE_REVISION`` (thermoctl/db/schema_state.py) erkennt eine Freigabe nur an
ihrer Schema-Revision. Hat eine Freigabe N keine eigene Migration, ist head(N) gleich
head(N−1). Hört N ohne Migration auf, eine Spalte zu lesen, darf N+1 sie entfernen
(Expand/Contract); ein Sprung von N−1 auf N+1 begänne dann an der Basis, vermerkte eine
Rückfallfreigabe, und das N−1-Abbild startete auf einem Schema ohne diese Spalte.

Läuft in .github/workflows/docker.yml bei jedem Tag ``v*`` vor Bau und Push. Der Wächter
bestimmt den vorigen Freigabe-Tag (der letzte ``v[0-9]*``-Tag vor ``HEAD``) und dessen head
selbst aus git, ohne Datenbank und ohne Checkout, und verlangt:

* jeder Freigabe-Tag auf ``HEAD`` heißt ``v`` + ``__version__`` — sonst meldet das Abbild
  eine andere Version als die, unter der es ausgeliefert wird (so geschehen bei v0.35.0);
* genau einen head in diesem Stand und im vorigen Tag;
* ``ROLLBACK_BASE_REVISION`` == head(voriger Tag) — sonst ist die Basis veraltet, und ein
  Vergleich nur gegen sie sähe eine Freigabe ohne eigene Migration als eigenständig an;
* head(HEAD) != head(voriger Tag) — sonst hat diese Freigabe keine eigene Migration.

Ohne vorigen Freigabe-Tag (etwa ein flacher Checkout) endet er mit Code 1: im Zweifel
anhalten. Aufruf aus der Wurzel des Repositorys::

    python -m tools.freigabe_pruefung
"""

import io
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

from alembic.script import ScriptDirectory

from thermoctl.db.schema_state import ROLLBACK_BASE_REVISION

WURZEL = Path(__file__).resolve().parent.parent
# Wie im CI-Job `vorgaenger` (.github/workflows/ci.yml).
TAG_MUSTER = "v[0-9]*"


def _git(repo: Path, *argumente: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(  # noqa: S603 -- fester Befehl, Argumentliste, kein shell
        ["git", "-C", str(repo), *argumente],  # noqa: S607 -- git aus PATH wie in der CI
        capture_output=True, check=False,
    )


def _git_ausgabe(repo: Path, *argumente: str) -> str:
    """Standardausgabe von ``git -C repo argumente``; leer, wenn git scheitert."""
    lauf = _git(repo, *argumente)
    return lauf.stdout.decode().strip() if lauf.returncode == 0 else ""


def voriger_tag(repo: Path) -> str | None:
    """Der letzte Freigabe-Tag vor ``HEAD``; ein Tag auf ``HEAD`` selbst zählt nicht."""
    return _git_ausgabe(
        repo, "describe", "--tags", "--abbrev=0", "--match", TAG_MUSTER, "HEAD^"
    ) or None


def kopfe_von_tag(repo: Path, tag: str) -> list[str]:
    """Die Alembic-heads im Stand ``tag``, gelesen per ``git archive`` ohne Checkout."""
    lauf = _git(repo, "archive", "--format=tar", tag, "migrations")
    if lauf.returncode != 0:
        raise RuntimeError(f"git archive {tag} gescheitert: {lauf.stderr.decode().strip()}")
    archiv = lauf.stdout
    with tempfile.TemporaryDirectory() as ziel:
        with tarfile.open(fileobj=io.BytesIO(archiv)) as tar:
            tar.extractall(ziel, filter="data")
        return sorted(ScriptDirectory(str(Path(ziel) / "migrations")).get_heads())


def _ein_kopf(kopfe: list[str], stand: str) -> str | None:
    if len(kopfe) == 1:
        return kopfe[0]
    print(
        f"Freigabe angehalten: genau ein Alembic-head erwartet ({stand}), gefunden: "
        f"{', '.join(sorted(kopfe)) or 'keiner'}. Die Köpfe vor dem Tag zusammenführen."
    )
    return None


def _version_passt(repo: Path) -> bool:
    text = (repo / "thermoctl" / "__init__.py").read_text(encoding="utf-8")
    treffer = re.search(r'^__version__ = "([^"]+)"', text, re.MULTILINE)
    version = treffer.group(1) if treffer else "?"
    falsch = [
        tag
        for tag in _git_ausgabe(repo, "tag", "--points-at", "HEAD", "-l", TAG_MUSTER).split()
        if tag != f"v{version}"
    ]
    if falsch:
        print(
            f"Freigabe angehalten: Tag {', '.join(falsch)}, aber thermoctl/__init__.py sagt "
            f'__version__ = "{version}". Version dort und in pyproject.toml anheben, den '
            "Abschnitt in CHANGELOG.md benennen und den Tag auf diesen Stand setzen."
        )
    return not falsch


def pruefen(repo: Path, basis: str) -> int:
    """0, wenn ``repo`` freigegeben werden darf (siehe Modulbeschreibung), sonst 1."""
    kopf = _ein_kopf(
        sorted(ScriptDirectory(str(repo / "migrations")).get_heads()), "dieser Stand"
    )
    if kopf is None:
        return 1
    tag = voriger_tag(repo)
    if tag is None:
        print(
            f"Freigabe angehalten: kein voriger Freigabe-Tag ({TAG_MUSTER}) vor HEAD "
            "gefunden. Ohne ihn lässt sich weder die Rückfallbasis noch ein eigener "
            "Alembic-head belegen. Fehlen Verlauf oder Tags (flacher Checkout)? In "
            "docker.yml braucht actions/checkout `fetch-depth: 0`."
        )
        return 1
    vorgaenger_kopf = _ein_kopf(kopfe_von_tag(repo, tag), f"voriger Tag {tag}")
    if vorgaenger_kopf is None:
        return 1
    ergebnis = 0 if _version_passt(repo) else 1
    if basis != vorgaenger_kopf:
        print(
            f"Freigabe angehalten: Rückfallbasis veraltet: ROLLBACK_BASE_REVISION ist {basis}, "
            f"der Vorgänger {tag} steht auf {vorgaenger_kopf}. Nach der Freigabe {tag} "
            f"ROLLBACK_BASE_REVISION in thermoctl/db/schema_state.py auf {vorgaenger_kopf} "
            "setzen."
        )
        ergebnis = 1
    if kopf == vorgaenger_kopf:
        print(
            f"Freigabe angehalten: Diese Freigabe hat keine eigene Migration, ihr Alembic-head "
            f"{kopf} ist der der letzten Freigabe {tag}. Die Rückfallbasis erkennt Freigaben "
            "nur an ihrer Revision; ein Sprung über diese Freigabe hinweg vermerkte sonst "
            "einen Rückfall, den Expand/Contract nicht deckt. Vor dem Tag eine leere "
            "Markierungsmigration anlegen (nur `pass` in upgrade/downgrade) und den Tag auf "
            "den Stand mit ihr setzen."
        )
        ergebnis = 1
    return ergebnis


def main() -> int:
    return pruefen(WURZEL, ROLLBACK_BASE_REVISION)


if __name__ == "__main__":
    sys.exit(main())
