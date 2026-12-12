"""Add-on mitziehen: ``config.yaml`` auf die neue Version und ein CHANGELOG-Abschnitt.

Läuft in .github/workflows/addon.yml, nachdem docker.yml das Abbild des Tags nach ghcr.io
veröffentlicht hat (die Versionsnummer im Add-on muss zu einem vorhandenen Abbild passen,
sonst scheitert die Installation beim Betreiber). Der Aufruf arbeitet auf einem Checkout
des Add-on-Repositorys (``MagicalWig34653/thermoctl-addon``)::

    python -m tools.addon_nachziehen --addon <checkout> --tag v0.31.0 \
        --app-changelog CHANGELOG.md [--trocken] [--ohne-pruefung]

Er ändert nur ``thermoctl/config.yaml`` (Zeile ``version``) und ``thermoctl/CHANGELOG.md``
(je ein Abschnitt für die neue und jede übersprungene Version)
und startet danach ``pruefe-konfiguration.py`` des Add-ons. Was ein Betreiber beim Upgrade
wissen muss, kann kein Skript beurteilen: Der Abschnitt enthält deshalb den Anwendungs-Abschnitt
wörtlich und einen ``PRÜFEN``-Hinweis, den der Mensch im Pull-Request ersetzt. ``--trocken``
schreibt nichts.
"""

import argparse
import re
import subprocess
import sys
from pathlib import Path

_TAG = re.compile(r"^(?:refs/tags/)?v(\d+)\.(\d+)\.(\d+)$")
_VERSIONSZEILE = re.compile(r'^(version:\s*)"[^"]*"', re.MULTILINE)
_ABSCHNITT = re.compile(r"^## (\d+\.\d+\.\d+)\b", re.MULTILINE)


def version_aus_tag(tag: str) -> str:
    """``v0.31.0`` oder ``refs/tags/v0.31.0`` -> ``0.31.0``; Vorabversionen sind kein Release."""
    treffer = _TAG.match(tag)
    if treffer is None:
        raise ValueError(f"Kein Freigabe-Tag der Form vX.Y.Z: {tag!r}")
    return ".".join(treffer.groups())


def _zahlen(version: str) -> tuple[int, ...]:
    return tuple(int(teil) for teil in version.split("."))


def config_version_setzen(text: str, version: str) -> str:
    """Setzt die Zeile ``version: "…"`` in config.yaml; Kommentare und Rest bleiben."""
    neu, anzahl = _VERSIONSZEILE.subn(lambda m: f'{m.group(1)}"{version}"', text, count=1)
    if anzahl != 1:
        raise ValueError("config.yaml hat keine Zeile 'version: \"…\"'")
    return neu


def aktuelle_version(config_text: str) -> str:
    treffer = re.search(r'^version:\s*"([^"]*)"', config_text, re.MULTILINE)
    if treffer is None:
        raise ValueError("config.yaml hat keine Zeile 'version: \"…\"'")
    return treffer.group(1)


def anwendungs_abschnitt(changelog: str, version: str) -> str:
    """Der Abschnitt ``## <version> — …`` aus dem CHANGELOG der Anwendung; sonst leer."""
    treffer = re.search(rf"^## {re.escape(version)}\b.*$", changelog, re.MULTILINE)
    if treffer is None:
        return ""
    rest = changelog[treffer.end():]
    ende = re.search(r"^## ", rest, re.MULTILINE)
    abschnitt = (rest[: ende.start()] if ende else rest).strip()
    return abschnitt.removesuffix("---").rstrip()


def uebersprungene_versionen(app_changelog: str, alt: str, neu: str) -> list[str]:
    """Versionen mit Abschnitt in der Anwendung zwischen ``alt`` und ``neu``, aufsteigend."""
    gefunden = _ABSCHNITT.findall(app_changelog)
    return sorted((v for v in gefunden if _zahlen(alt) < _zahlen(v) < _zahlen(neu)), key=_zahlen)


def changelog_eintragen(changelog: str, version: str, abschnitt: str) -> str:
    """Fügt ``## <version>`` vor dem nächsten Versionsabschnitt ein; Vorhandenes bleibt."""
    if re.search(rf"^## {re.escape(version)}\s*$", changelog, re.MULTILINE):
        return changelog
    kopf = f"- Verweist auf `thermoctl:{version}`."
    if abschnitt:
        kopf += " Neu in der Anwendung (aus deren CHANGELOG, von Hand zu kürzen):"
    else:
        kopf += f" Im CHANGELOG der Anwendung steht kein Abschnitt {version}."
    zeilen = [f"## {version}", "", kopf]
    if abschnitt:
        zeilen += ["", *(f"  {z}" if z else "" for z in abschnitt.splitlines())]
    zeilen += [
        "",
        "- PRÜFEN (vor dem Merge ersetzen): Was ein Betreiber beim Upgrade wissen muss -- neue "
        "Optionen, Ports, Rechte, Verhalten, das sich ändert; und ob DOCS.md noch stimmt.",
        "",
    ]
    block = "\n".join(zeilen) + "\n"
    erste = _ABSCHNITT.search(changelog)
    if erste is None:
        return changelog.rstrip("\n") + "\n\n" + block
    return changelog[: erste.start()] + block + changelog[erste.start():]


def nachziehen(
    addon: Path, tag: str, app_changelog: Path, *, pruefung: bool = True, trocken: bool = False
) -> str:
    """Zieht das Add-on in ``addon`` auf ``tag``; gibt die neue Version zurück."""
    version = version_aus_tag(tag)
    config = addon / "thermoctl" / "config.yaml"
    changelog = addon / "thermoctl" / "CHANGELOG.md"
    config_text = config.read_text(encoding="utf-8")
    alt = aktuelle_version(config_text)
    if _zahlen(version) <= _zahlen(alt):
        raise ValueError(f"{version} ist nicht neuer als die Add-on-Version {alt}")
    app = app_changelog.read_text(encoding="utf-8")
    neu_config = config_version_setzen(config_text, version)
    neu_changelog = changelog.read_text(encoding="utf-8")
    # Aufsteigend: jeder Eintrag landet vor dem vorigen, die Zielversion steht oben.
    for v in [*uebersprungene_versionen(app, alt, version), version]:
        neu_changelog = changelog_eintragen(neu_changelog, v, anwendungs_abschnitt(app, v))
    if not trocken:
        config.write_text(neu_config, encoding="utf-8")
        changelog.write_text(neu_changelog, encoding="utf-8")
        if pruefung:
            lauf = subprocess.run(  # noqa: S603 -- fester Befehl, Pfad aus dem Checkout
                [sys.executable, str(addon / "pruefe-konfiguration.py")],
                cwd=addon, check=False,
            )
            if lauf.returncode != 0:
                raise RuntimeError("pruefe-konfiguration.py beanstandet die neue config.yaml")
    return version


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--version-aus-tag", metavar="TAG", help="nur die Version ausgeben")
    parser.add_argument("--addon", type=Path, help="Checkout des Add-on-Repositorys")
    parser.add_argument("--tag", help="Freigabe-Tag, z. B. v0.31.0")
    parser.add_argument("--app-changelog", type=Path)
    parser.add_argument("--trocken", action="store_true", help="nichts schreiben")
    parser.add_argument("--ohne-pruefung", action="store_true")
    args = parser.parse_args(argv)
    if args.version_aus_tag is not None:
        try:
            print(version_aus_tag(args.version_aus_tag))
        except ValueError as fehler:
            print(f"addon_nachziehen: {fehler}", file=sys.stderr)
            return 1
        return 0
    if not (args.addon and args.tag and args.app_changelog):
        parser.error("--addon, --tag und --app-changelog sind nötig")
    try:
        version = nachziehen(
            args.addon, args.tag, args.app_changelog,
            pruefung=not args.ohne_pruefung, trocken=args.trocken,
        )
    except (ValueError, RuntimeError) as fehler:
        print(f"addon_nachziehen: {fehler}", file=sys.stderr)
        return 1
    print(f"Add-on {'würde' if args.trocken else 'wurde'} auf {version} gezogen")
    return 0


if __name__ == "__main__":
    sys.exit(main())
