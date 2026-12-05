"""N−1-Prüfung: Läuft das Abbild der Vorgängerversion auf der Datenbank, die der
aktuelle Stand migriert hat?

Regel (docs/konzept-gateway-updates.md, „Datenkonsistenz bei Rollback“): Eine Migration
darf nur ergänzen. Entfernen, Umbenennen und Verengen folgt frühestens ein Release
später. Fällt ein Gerät nach einem Update auf den alten Stand zurück, findet dieser eine
schon migrierte Datenbank vor und muss mit ihr laufen.

Ablauf, Ende zu Ende:

1. Leere Datenbank (SQLite-Datei oder eigener MariaDB-Container) zunächst auf die
   Revision des Vorgängers bringen, dann mit den Migrationen *dieses* Stands auf
   ``head`` migrieren. Damit kennt Alembic die tatsächlich vorher installierte Revision.
2. Mit dem Code dieses Stands Demodaten anlegen (dieselben wie für die Screenshots) und
   eine anmeldefähige Verwaltung.
3. Das Vorgänger-Abbild mit seinem echten Entrypoint und der unveränderten neueren
   Revisionskennung starten. Als Vorgänger prüfen:
   ``/healthz``, Anmeldung samt ``/ui-api/bootstrap``, und jedes Modell, das der Vorgänger
   kennt, vollständig über sein ORM lesen.

Nur für bereits veröffentlichte Abbilder ohne Rückfall-Unterstützung bleibt vorübergehend
der bisherige reine Schematest mit Rückstempeln erhalten (docs/STATUS.md).

Scheitert Schritt 3 und liegt zwischen Vorgänger und diesem Stand eine Migration mit
``n_minus_1_ausnahme = "Begründung"``, gilt das als bewusste Ausnahme: gemeldet, Code 0.
Der Datenpunkt ist dann der einzige Rückfallweg für diese Freigabe. Offengelegte Grenze
(docs/STATUS.md, „Ausnahme-Fenster“): Bis zur nächsten Freigabe entschuldigt die Ausnahme
auch jede weitere, ungekennzeichnete Migration; alle dem Vorgänger unbekannten Revisionen
werden deshalb genannt.

Vor allem anderen: ``ROLLBACK_BASE_REVISION`` (thermoctl/db/schema_state.py) muss der
``head`` des Vorgänger-Abbilds sein. Nur ein Upgrade ab dieser Revision vermerkt eine
Rückfallfreigabe; bleibt sie nach einer Freigabe stehen, gestattet der neue Stand den
Rückfall auf ein Abbild, das älter ist als die letzte Freigabe. Weicht sie ab, endet die
Prüfung sofort mit Code 1. Nur die Gegenproben mit dem Abbild dieses Stands, dessen
``head`` naturgemäß nicht die Basis ist, schalten das mit ``--ohne-basisabgleich`` ab.

Aufruf aus der Wurzel des Repositorys::

    python -m tools.vorgaenger_pruefung --abbild ghcr.io/<inhaber>/thermoctl:<version> \\
        [--datenbank sqlite|mariadb] [--ohne-rueckstempeln] [--ohne-basisabgleich] \\
        [--zusatzmigration <datei.py> ...]

Zugangsdaten entstehen zufällig zur Laufzeit und werden nicht ausgegeben.
"""

import argparse
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from alembic.config import Config

WURZEL = Path(__file__).resolve().parent.parent
ANMELDENAME = "vorgaenger-pruefung"
WARTEN_SEKUNDEN = 240

# Läuft im Container des Vorgängers, also mit *dessen* Code. Liest jedes Modell, das der
# Vorgänger kennt, ganz: Eine fehlende Spalte oder Tabelle scheitert hier sofort, auch
# wenn keine Route sie beim Start braucht.
_MODELLE_LESEN = """
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from thermoctl.config import get_settings
from thermoctl.db import models  # noqa: F401
from thermoctl.db.base import Base

engine = create_engine(get_settings().database_url)
zeilen = 0
klassen = sorted({m.class_ for m in Base.registry.mappers}, key=lambda k: k.__name__)
with Session(engine) as session:
    for klasse in klassen:
        zeilen += len(session.scalars(select(klasse)).unique().all())
print(f"{len(klassen)} Modelle, {zeilen} Zeilen über das Modell des Vorgängers gelesen")
"""

# Anmeldung über die echte HTTP-Schicht des Vorgängers; schreibt dabei auch (Sitzung).
_ANMELDEN = """
import json, os, urllib.request

basis = "http://127.0.0.1:8000"
anfrage = urllib.request.Request(
    basis + "/ui-api/login",
    data=json.dumps(
        {"username": os.environ["N1_NAME"], "password": os.environ["N1_PASSWORT"]}
    ).encode(),
    headers={"Content-Type": "application/json"},
)
with urllib.request.urlopen(anfrage) as antwort:
    kekse = "; ".join(k.split(";", 1)[0] for k in antwort.headers.get_all("Set-Cookie") or [])
bootstrap = urllib.request.Request(basis + "/ui-api/bootstrap", headers={"Cookie": kekse})
with urllib.request.urlopen(bootstrap) as antwort:
    daten = json.load(antwort)
    assert daten, "leere Antwort von /ui-api/bootstrap"
    print(f"Anmeldung und /ui-api/bootstrap als Vorgänger: {antwort.status}")
"""


# Zufällige Zugangsdaten dieses Laufs. Sie gehen nur über Umgebungsvariablen an Docker;
# taucht einer trotzdem in einer Fehlermeldung oder einem Container-Log auf (etwa eine
# Datenbank-URL), wird er vor der Ausgabe geschwärzt.
_GEHEIM: set[str] = set()


def _geheim(wert: str) -> str:
    _GEHEIM.add(wert)
    return wert


def _schwaerzen(text: str) -> str:
    for wert in _GEHEIM:
        text = text.replace(wert, "***")
    return text


class Fehlschlag(Exception):
    """Der Vorgänger läuft nicht auf der migrierten Datenbank."""


@dataclass
class Datenbank:
    url_hier: str  # für Migration und Befüllung mit dem Code dieses Stands
    url_container: str  # für den Vorgänger im Container
    docker_argumente: list[str]


def _docker(
    *argumente: str, pruefen: bool = True, umgebung: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    """Zugangsdaten nur über ``umgebung`` (``-e NAME``), nie als Argument: Argumente
    stehen in Prozesslisten und Fehlermeldungen."""
    lauf = subprocess.run(  # noqa: S603 -- fester Befehl, Argumente aus diesem Skript
        ["docker", *argumente],  # noqa: S607 -- docker aus PATH wie in der CI
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, **(umgebung or {})},
        # Ein hängender Docker-Aufruf soll als Fehler enden, solange die Aufräumpfade
        # (finally) noch laufen, nicht erst am Zeitlimit des Tests.
        timeout=600,
    )
    if pruefen and lauf.returncode != 0:
        raise RuntimeError(_schwaerzen(f"docker {argumente[0]} scheiterte: {lauf.stderr.strip()}"))
    return lauf


def _warte(beschreibung: str, bedingung: Callable[[], bool]) -> None:
    ende = time.monotonic() + WARTEN_SEKUNDEN
    while not bedingung():
        if time.monotonic() > ende:
            raise Fehlschlag(f"{beschreibung} nicht erreicht")
        time.sleep(2)


@contextmanager
def _sqlite(arbeitsordner: Path) -> Iterator[Datenbank]:
    daten = arbeitsordner / "daten"
    daten.mkdir()
    # Der Entrypoint wechselt auf einen unprivilegierten Benutzer; der muss Datei und
    # Ordner (Journal) schreiben dürfen, obwohl beides dem Aufrufer gehört.
    daten.chmod(0o777)
    yield Datenbank(
        url_hier=f"sqlite:///{daten / 'thermoctl.db'}",
        url_container="sqlite:////data/thermoctl.db",
        docker_argumente=["--mount", f"type=bind,src={daten},dst=/data"],
    )


@contextmanager
def _mariadb(name: str) -> Iterator[Datenbank]:
    passwort = _geheim(secrets.token_hex(16))
    netz = f"{name}-netz"
    server = f"{name}-mariadb"
    _docker("network", "create", netz)
    try:
        _docker(
            "run",
            "-d",
            "--name",
            server,
            "--network",
            netz,
            "--network-alias",
            "db",
            "-e",
            "MARIADB_ROOT_PASSWORD",
            "-e",
            "MARIADB_DATABASE=thermoctl",
            "-p",
            "127.0.0.1::3306",
            "mariadb:11",
            umgebung={"MARIADB_ROOT_PASSWORD": passwort},
        )
        port = _docker("port", server, "3306/tcp").stdout.strip().rsplit(":", 1)[1]
        _warte(
            "MariaDB bereit",
            lambda: (
                _docker(
                    "exec",
                    server,
                    "healthcheck.sh",
                    "--connect",
                    "--innodb_initialized",
                    pruefen=False,
                ).returncode
                == 0
            ),
        )
        yield Datenbank(
            url_hier=f"mysql+pymysql://root:{passwort}@127.0.0.1:{port}/thermoctl",
            url_container=f"mysql+pymysql://root:{passwort}@db:3306/thermoctl",
            docker_argumente=["--network", netz],
        )
    finally:
        _docker("rm", "-f", "-v", server, pruefen=False)
        _docker("network", "rm", netz, pruefen=False)


def _alembic(migrationen: Path) -> Config:
    konfiguration = Config(str(WURZEL / "alembic.ini"))
    konfiguration.set_main_option("script_location", str(migrationen))
    return konfiguration


def _migrationen(arbeitsordner: Path) -> Path:
    """Eine Kopie der Migrationen dieses Stands; die Gegenprobe ergänzt sie, das
    Repository bleibt unberührt."""
    ziel = arbeitsordner / "migrations"
    shutil.copytree(WURZEL / "migrations", ziel, ignore=shutil.ignore_patterns("__pycache__"))
    return ziel


def _migrieren_und_befuellen(
    datenbank: Datenbank, migrationen: Path, vorgaenger: str, passwort: str, zusatz: list[Path]
) -> str:
    """Schritte 1 und 2 mit dem Code dieses Stands; gibt den erreichten ``head`` zurück.

    Zusatzmigrationen laufen erst nach der Befüllung: Die Demodaten schreibt das
    Modell dieses Stands, das die Zusatzmigrationen nicht kennt. So entspricht es auch
    dem Ernstfall -- eine Anlage mit Daten wird migriert."""
    os.environ["THERMOCTL_DATABASE_URL"] = datenbank.url_hier
    os.environ.setdefault("THERMOCTL_SECRET_KEY", secrets.token_hex(32))
    from alembic import command
    from alembic.script import ScriptDirectory
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from thermoctl.setup import create_setup_token, run_setup
    from tools.screenshot_seed import seed_demo

    konfiguration = _alembic(migrationen)
    command.upgrade(konfiguration, vorgaenger)
    command.upgrade(konfiguration, "head")
    engine = create_engine(datenbank.url_hier)
    try:
        with Session(engine) as session:
            # Die echte Ersteinrichtung (eingebaute Modi, Beispielgruppen, erste
            # Verwaltung), danach dieselben Demodaten wie für die Screenshots.
            run_setup(
                session,
                username=ANMELDENAME,
                display_name="N−1-Prüfung",
                password=passwort,
                timezone_name="Europe/Berlin",
                token=create_setup_token(session),
            )
            seed_demo(session, passwort)
            session.commit()
    finally:
        engine.dispose()
    if zusatz:
        for datei in zusatz:
            shutil.copy(datei, migrationen / "versions" / datei.name)
        command.upgrade(konfiguration, "head")
    (kopf,) = ScriptDirectory.from_config(konfiguration).get_heads()
    return kopf


def _kopf_des_vorgaengers(abbild: str) -> str:
    ausgabe = _docker("run", "--rm", "--entrypoint", "alembic", abbild, "heads").stdout
    kopfe = [zeile.split()[0] for zeile in ausgabe.splitlines() if "(head)" in zeile]
    if len(kopfe) != 1:
        raise RuntimeError(f"{abbild}: genau ein Alembic-head erwartet, gefunden {kopfe}")
    return kopfe[0]


def basisabgleich(abbild: str, vorgaenger_kopf: str) -> str | None:
    """Die Meldung, wenn die Rückfallbasis nicht der ``head`` des Vorgängers ist."""
    from thermoctl.db.schema_state import ROLLBACK_BASE_REVISION

    if vorgaenger_kopf == ROLLBACK_BASE_REVISION:
        return None
    return (
        f"Rückfallbasis veraltet: ROLLBACK_BASE_REVISION ist {ROLLBACK_BASE_REVISION}, "
        f"der Vorgänger {abbild} steht auf {vorgaenger_kopf}. Nach der Freigabe {abbild} "
        f"ROLLBACK_BASE_REVISION in thermoctl/db/schema_state.py auf {vorgaenger_kopf} setzen."
    )


def _unterstuetzt_rueckfall(abbild: str) -> bool:
    ausgabe = _docker(
        "run", "--rm", "--entrypoint", "python", abbild, "-c",
        "import thermoctl.db.schema_state as s; print(hasattr(s, 'allows_schema_rollback'))",
    ).stdout
    return ausgabe.strip() == "True"


def _revisionskennung(datenbank: Datenbank) -> tuple[str, ...]:
    from sqlalchemy import create_engine

    from thermoctl.db.schema_state import database_heads

    engine = create_engine(datenbank.url_hier)
    try:
        return database_heads(engine)
    finally:
        engine.dispose()


def _neue_revisionen(migrationen: Path, kopf: str, vorgaenger: str) -> list[tuple[str, str | None]]:
    """Revisionen, die der Vorgänger nicht kennt, mit ihrer Ausnahme-Begründung."""
    from alembic.script import ScriptDirectory

    verzeichnis = ScriptDirectory.from_config(_alembic(migrationen))
    if verzeichnis.get_revision(vorgaenger) is None:  # pragma: no cover - Verlauf kaputt
        raise RuntimeError(f"Revision {vorgaenger} des Vorgängers fehlt im Verlauf")
    return [
        (rev.revision, getattr(rev.module, "n_minus_1_ausnahme", None))
        for rev in verzeichnis.iterate_revisions(kopf, vorgaenger)
    ]


def _vorgaenger_pruefen(abbild: str, datenbank: Datenbank, name: str, passwort: str) -> list[str]:
    """Gibt die Belegzeilen zurück, wirft ``Fehlschlag`` mit Log-Auszug."""
    container = f"{name}-vorgaenger"
    umgebung = {
        "THERMOCTL_SECRET_KEY": _geheim(secrets.token_hex(32)),
        "THERMOCTL_DATABASE_URL": datenbank.url_container,
        "N1_NAME": ANMELDENAME,
        "N1_PASSWORT": passwort,
    }
    try:
        # Im try: Legt Docker den Container an und scheitert erst beim Start, räumt
        # das finally ihn trotzdem weg.
        _docker(
            "run",
            "-d",
            "--name",
            container,
            *datenbank.docker_argumente,
            "-e",
            "THERMOCTL_SECRET_KEY",
            "-e",
            "THERMOCTL_DATABASE_URL",
            abbild,
            umgebung=umgebung,
        )

        def laeuft() -> bool:
            zustand = _docker("inspect", "-f", "{{.State.Running}}", container).stdout
            if zustand.strip() != "true":
                raise Fehlschlag("der Container des Vorgängers hat sich beendet")
            return (
                _docker(
                    "exec",
                    container,
                    "python",
                    "-c",
                    "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/healthz')",
                    pruefen=False,
                ).returncode
                == 0
            )

        _warte("/healthz des Vorgängers", laeuft)
        belege = ["/healthz des Vorgängers: 200"]
        for skript in (_ANMELDEN, _MODELLE_LESEN):
            lauf = _docker(
                "exec",
                "-i",
                "-e",
                "N1_NAME",
                "-e",
                "N1_PASSWORT",
                container,
                "python",
                "-c",
                skript,
                pruefen=False,
                umgebung=umgebung,
            )
            if lauf.returncode != 0:
                raise Fehlschlag(lauf.stderr.strip()[-3000:])
            belege.append(lauf.stdout.strip())
        return belege
    except Fehlschlag as fehler:
        log = _docker("logs", "--tail", "60", container, pruefen=False)
        raise Fehlschlag(
            f"{fehler}\n--- Log des Vorgängers ---\n{log.stdout}{log.stderr}"
        ) from None
    finally:
        weg = _docker("rm", "-f", "-v", container, pruefen=False)
        if weg.returncode != 0 and "No such container" not in weg.stderr:
            print(f"Warnung: Container {container} nicht entfernt: {weg.stderr.strip()}")


def pruefen(
    abbild: str,
    datenbank_art: str,
    zusatz: list[Path],
    *,
    ohne_rueckstempeln: bool = False,
    ohne_basisabgleich: bool = False,
) -> int:
    name = f"thermoctl-n1-{secrets.token_hex(4)}"
    passwort = _geheim(secrets.token_urlsafe(24))
    print(f"== N−1-Prüfung: {abbild} auf {datenbank_art}, migriert von diesem Stand")
    vorgaenger_kopf = _kopf_des_vorgaengers(abbild)
    if not ohne_basisabgleich and (meldung := basisabgleich(abbild, vorgaenger_kopf)):
        print(meldung)
        return 1
    rueckfallfaehig = _unterstuetzt_rueckfall(abbild)
    if ohne_rueckstempeln and not rueckfallfaehig:
        raise RuntimeError(f"{abbild} unterstützt den Rückfall ohne Rückstempeln nicht")
    with tempfile.TemporaryDirectory(prefix="thermoctl-n1-") as ordner:
        # resolve(): Docker Desktop (macOS) kennt /var/folders nur als /private/var/folders.
        arbeitsordner = Path(ordner).resolve()
        quelle = _sqlite(arbeitsordner) if datenbank_art == "sqlite" else _mariadb(name)
        with quelle as datenbank:
            migrationen = _migrationen(arbeitsordner)
            kopf = _migrieren_und_befuellen(
                datenbank, migrationen, vorgaenger_kopf, passwort, zusatz
            )
            neu = _neue_revisionen(migrationen, kopf, vorgaenger_kopf)
            print(f"-- Vorgänger kennt {vorgaenger_kopf}, dieser Stand steht auf {kopf}")
            print(f"-- dem Vorgänger unbekannte Revisionen: {[r for r, _ in neu] or 'keine'}")
            erwartete_revision = kopf
            if neu and not rueckfallfaehig:
                # Nur für die bereits veröffentlichten Abbilder ohne Rückfall-Pfad.
                from alembic import command

                command.stamp(_alembic(migrationen), vorgaenger_kopf, purge=True)
                erwartete_revision = vorgaenger_kopf
                print(f"-- Nur Schematest: Revisionskennung für {abbild} zurückgestempelt")
            if _revisionskennung(datenbank) != (erwartete_revision,):
                raise RuntimeError(f"Vor dem Start wurde Revision {erwartete_revision} erwartet")
            # Die Datenbank gehört dem Aufrufer; der unprivilegierte Benutzer des
            # Abbilds muss sie öffnen können. Die Sperrdateien des Aufrufers
            # (`*.lock`, `*.use-lock`) hält niemand mehr: weg damit. Eine fremde
            # Sperrdatei verweigert das Abbild zu Recht (nicht root, nicht der
            # Dienst); im Betrieb legt sie nur der Dienst oder root an.
            for datei in (arbeitsordner / "daten").glob("*"):
                if datei.name.endswith((".lock", ".use-lock")):
                    datei.unlink()
                else:
                    datei.chmod(0o666)
            try:
                belege = _vorgaenger_pruefen(abbild, datenbank, name, passwort)
            except Fehlschlag as fehler:
                print(f"N−1-Prüfung fehlgeschlagen: {_schwaerzen(str(fehler))}")
                print(f"Dem Vorgänger unbekannte Revisionen: {', '.join(r for r, _ in neu)}")
                ausnahmen = [(r, grund) for r, grund in neu if grund]
                for revision, grund in ausnahmen:
                    print(f"bewusste Ausnahme: {revision} ({grund})")
                if ausnahmen:
                    # Jede gekennzeichnete Revision im Fenster entschuldigt jeden Fehlschlag:
                    # Ist eine Freigabe ohnehin nicht rückfallfähig, ändert ein zweiter
                    # Grund daran nichts. Rückfall dann nur per Datenpunkt. Offengelegt in
                    # docs/STATUS.md („Ausnahme-Fenster“), belegt durch den Test
                    # test_eine_ausnahme_entschuldigt_auch_eine_weitere_ungekennzeichnete_migration.
                    print(
                        f"== N−1-Prüfung: bewusste Ausnahme, Rückfall nur per Datenpunkt: {abbild}"
                    )
                    return 0
                print(
                    "Migration rückfallfähig machen (Expand/Contract, Entfernen frühestens ein "
                    'Release später) oder mit n_minus_1_ausnahme = "Begründung" kennzeichnen.'
                )
                return 1
            finally:
                if _revisionskennung(datenbank) != (erwartete_revision,):
                    raise RuntimeError("Das Starten des Vorgängers hat die Revision verändert")
            for beleg in belege:
                print(f"-- {beleg}")
            print(f"-- Revisionskennung beim Start unverändert: {erwartete_revision}")
    print(f"== N−1-Prüfung bestanden: {abbild} ({datenbank_art})")
    return 0


def main(argumente: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--abbild", required=True, help="Vorgänger-Abbild, z. B. …:0.29.0")
    parser.add_argument("--datenbank", choices=["sqlite", "mariadb"], default="sqlite")
    parser.add_argument(
        "--ohne-rueckstempeln",
        action="store_true",
        help="Rückfall-Unterstützung im Abbild verlangen",
    )
    parser.add_argument(
        "--ohne-basisabgleich",
        action="store_true",
        help="nur für die Gegenproben mit dem Abbild dieses Stands",
    )
    parser.add_argument(
        "--zusatzmigration",
        type=Path,
        action="append",
        default=[],
        help="nur für die Gegenprobe; mehrfach angebbar, in Kettenreihenfolge",
    )
    werte = parser.parse_args(argumente)
    return pruefen(
        werte.abbild, werte.datenbank, werte.zusatzmigration,
        ohne_rueckstempeln=werte.ohne_rueckstempeln,
        ohne_basisabgleich=werte.ohne_basisabgleich,
    )


if __name__ == "__main__":
    sys.exit(main())
