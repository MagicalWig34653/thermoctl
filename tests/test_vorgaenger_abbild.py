"""N−1-Prüfung: Das Abbild der Vorgängerversion läuft auf der Datenbank, die der aktuelle
Stand migriert hat (docs/konzept-gateway-updates.md, Abschnitt „Datenkonsistenz bei
Rollback“, Risiko R8).

Ende-zu-Ende: echtes Vorgänger-Abbild aus der Registry, echter Entrypoint, echte
Datenbank (SQLite-Datei bzw. eigener MariaDB-Container). Deshalb braucht der Test Docker
und die Abbilder: ``THERMOCTL_N1_ABBILD`` ist die letzte Freigabe und
``THERMOCTL_N1_TESTABBILD`` ist das lokal gebaute Abbild des geprüften Stands.
Letzteres spielt den Vorgänger für künstlich hinzugefügte Migrationen. Der CI-Job
``vorgaenger`` setzt beide Variablen und wertet einen Skip als Fehler. Gegen die letzte
Freigabe verlangt das Werkzeug zuerst, dass ``ROLLBACK_BASE_REVISION`` deren Head ist;
die Gegenproben mit dem Testabbild überspringen das (``--ohne-basisabgleich``).

Lokal, mit der letzten Freigabe als Vorgänger::

    THERMOCTL_N1_ABBILD=ghcr.io/magicalwig34653/thermoctl:0.29.0 \\
        THERMOCTL_N1_TESTABBILD=thermoctl-n1:ci \\
        .venv/bin/python -m pytest tests/test_vorgaenger_abbild.py --no-cov
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

from tests.test_schema_rollback import FUTURE, additive_migration

WURZEL = Path(__file__).resolve().parent.parent
ABBILD = os.environ.get("THERMOCTL_N1_ABBILD", "")
TESTABBILD = os.environ.get("THERMOCTL_N1_TESTABBILD", "")

pytestmark = pytest.mark.skipif(shutil.which("docker") is None, reason="docker fehlt")


@pytest.fixture
def testabbild() -> str:
    if not TESTABBILD:
        pytest.skip("THERMOCTL_N1_TESTABBILD ist nicht gesetzt")
    return TESTABBILD


def _pruefung(abbild: str, *argumente: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 -- fester Befehl, kein Fremdeingang
        [sys.executable, "-m", "tools.vorgaenger_pruefung", "--abbild", abbild, *argumente],
        cwd=WURZEL,
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )


def _ausgabe(lauf: subprocess.CompletedProcess[str]) -> str:
    ausgabe = lauf.stdout + lauf.stderr
    print(ausgabe)  # Beleg im CI-Log (-rP), auch wenn der Test grün ist
    return ausgabe


def _kopf() -> str:
    heads = ScriptDirectory.from_config(Config(str(WURZEL / "alembic.ini"))).get_heads()
    assert len(heads) == 1
    return heads[0]


def _umbenennende_migration(
    ziel: Path,
    ausnahme: str | None = None,
    *,
    revision: str = "ffff00000001",
    vorgaenger: str | None = None,
    spalte: tuple[str, str, str] = ("display_name", "anzeigename", "sa.String(length=128)"),
) -> Path:
    """Eine Migration, wie die Regel sie verbietet: Sie benennt eine Spalte von ``zone``
    um, die jede bisherige Version liest (Standard: ``zone.display_name``). Der Typ steht
    dabei, weil MariaDB beim Umbenennen den vollständigen Spaltentyp verlangt."""
    alt, neu, typ = spalte
    markierung = f"n_minus_1_ausnahme = {ausnahme!r}\n" if ausnahme else ""
    datei = ziel / f"{revision}_zone_{neu}.py"
    datei.write_text(
        f'"""Absichtlich nicht rückfallfähig: benennt zone.{alt} um."""\n'
        "import sqlalchemy as sa\n"
        "from alembic import op\n\n"
        f'revision = "{revision}"\n'
        f'down_revision = "{vorgaenger or _kopf()}"\n'
        "branch_labels = None\n"
        "depends_on = None\n"
        f"{markierung}\n\n"
        "def upgrade() -> None:\n"
        '    with op.batch_alter_table("zone") as batch:\n'
        f'        batch.alter_column("{alt}", new_column_name="{neu}", existing_type={typ},'
        " existing_nullable=False)\n\n\n"
        "def downgrade() -> None:\n"
        '    with op.batch_alter_table("zone") as batch:\n'
        f'        batch.alter_column("{neu}", new_column_name="{alt}", existing_type={typ},'
        " existing_nullable=False)\n",
        encoding="utf-8",
    )
    return datei


@pytest.mark.parametrize("datenbank", ["sqlite", "mariadb"])
@pytest.mark.skipif(not ABBILD, reason="THERMOCTL_N1_ABBILD ist nicht gesetzt")
def test_vorgaenger_laeuft_auf_der_vom_aktuellen_stand_migrierten_datenbank(
    datenbank: str,
) -> None:
    lauf = _pruefung(ABBILD, "--datenbank", datenbank)

    ausgabe = _ausgabe(lauf)
    assert lauf.returncode == 0, ausgabe
    if "== N−1-Prüfung: bewusste Ausnahme" in ausgabe:
        # Eine Migration dieses Stands ist gekennzeichnet: Der Vorgänger scheitert
        # erwartungsgemäß, die Freigabe ist nur per Datenpunkt rückfallfähig.
        assert "N−1-Prüfung fehlgeschlagen" in ausgabe
        assert "bewusste Ausnahme: " in ausgabe
        return
    assert "N−1-Prüfung bestanden" in ausgabe
    # Belegt, dass der Vorgänger wirklich gelesen und bedient hat, nicht nur lief.
    assert "Anmeldung und /ui-api/bootstrap als Vorgänger: 200" in ausgabe
    gelesen = re.search(r"(\d+) Modelle, (\d+) Zeilen über das Modell des Vorgängers", ausgabe)
    assert gelesen is not None, ausgabe
    assert int(gelesen[1]) > 0 and int(gelesen[2]) > 0, gelesen[0]


# Woran der Vorgänger an der umbenannten Spalte scheitert, je Datenbank: belegt, dass
# der Lauf an der Spalte rot wird, nicht an Docker, Registry oder Befüllung.
SPALTE_FEHLT = {
    "sqlite": r"no such column: zone\.display_name",
    "mariadb": r"Unknown column 'zone\.display_name'",
}


@pytest.mark.parametrize("datenbank", ["sqlite", "mariadb"])
def test_kompatible_neue_revision_bleibt_beim_rueckfall_erhalten(
    datenbank: str, testabbild: str, tmp_path: Path,
) -> None:
    datei = additive_migration(tmp_path / "additive_migration.py", _kopf())
    lauf = _pruefung(
        testabbild, "--ohne-rueckstempeln", "--ohne-basisabgleich", "--datenbank", datenbank,
        "--zusatzmigration", str(datei),
    )

    ausgabe = _ausgabe(lauf)
    assert lauf.returncode == 0, ausgabe
    assert f"Revisionskennung beim Start unverändert: {FUTURE}" in ausgabe
    assert "Anmeldung und /ui-api/bootstrap als Vorgänger: 200" in ausgabe
    assert "Zeilen über das Modell des Vorgängers gelesen" in ausgabe


@pytest.mark.parametrize("datenbank", ["sqlite", "mariadb"])
def test_eine_umbenannte_spalte_macht_die_pruefung_rot(
    datenbank: str, testabbild: str, tmp_path: Path,
) -> None:
    lauf = _pruefung(
        testabbild, "--ohne-rueckstempeln", "--ohne-basisabgleich", "--datenbank", datenbank,
        "--zusatzmigration", str(_umbenennende_migration(tmp_path)),
    )

    ausgabe = _ausgabe(lauf)
    assert lauf.returncode == 1, ausgabe
    assert "N−1-Prüfung fehlgeschlagen" in ausgabe
    assert re.search(SPALTE_FEHLT[datenbank], ausgabe), ausgabe
    assert "ffff00000001" in ausgabe


def test_eine_gekennzeichnete_ausnahme_wird_gemeldet_statt_rot(
    testabbild: str, tmp_path: Path,
) -> None:
    grund = "Contract-Release, Vorgänger bestätigt"
    lauf = _pruefung(
        testabbild,
        "--ohne-rueckstempeln",
        "--ohne-basisabgleich",
        "--datenbank",
        "sqlite",
        "--zusatzmigration",
        str(_umbenennende_migration(tmp_path, ausnahme=grund)),
    )

    ausgabe = _ausgabe(lauf)
    assert lauf.returncode == 0, ausgabe
    assert "N−1-Prüfung fehlgeschlagen" in ausgabe
    assert "Can't locate revision identified by 'ffff00000001'" in ausgabe
    assert f"bewusste Ausnahme: ffff00000001 ({grund})" in ausgabe
    assert "== N−1-Prüfung: bewusste Ausnahme" in ausgabe


def test_eine_ausnahme_entschuldigt_auch_eine_weitere_ungekennzeichnete_migration(
    testabbild: str, tmp_path: Path,
) -> None:
    """Offengelegte Grenze (docs/STATUS.md): Steht im Fenster seit der letzten Freigabe
    eine gekennzeichnete Ausnahme, ist der Job bis zur nächsten Freigabe blind für weitere
    nicht rückfallfähige Migrationen. Ob ein Fehlschlag nur von der gekennzeichneten
    Revision kommt, lässt sich nicht trennen: Der Vorgänger scheitert schon an ihr. Der Test
    hält fest, dass eine zweite, ungekennzeichnete Umbenennung dann grün durchgeht, aber
    unter den unbekannten Revisionen genannt wird."""
    erste = _umbenennende_migration(tmp_path, ausnahme="Contract-Release")
    zweite = _umbenennende_migration(
        tmp_path,
        revision="ffff00000002",
        vorgaenger="ffff00000001",
        spalte=("sort_order", "reihenfolge", "sa.Integer()"),
    )
    lauf = _pruefung(
        testabbild,
        "--ohne-rueckstempeln",
        "--ohne-basisabgleich",
        "--datenbank",
        "sqlite",
        "--zusatzmigration",
        str(erste),
        "--zusatzmigration",
        str(zweite),
    )

    ausgabe = _ausgabe(lauf)
    assert lauf.returncode == 0, ausgabe
    assert "== N−1-Prüfung: bewusste Ausnahme" in ausgabe
    assert "bewusste Ausnahme: ffff00000001 (Contract-Release)" in ausgabe
    assert "bewusste Ausnahme: ffff00000002" not in ausgabe
    assert re.search(r"Dem Vorgänger unbekannte Revisionen: .*ffff00000002", ausgabe), ausgabe
