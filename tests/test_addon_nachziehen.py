"""Add-on mitziehen: config.yaml auf die neue Version, ein CHANGELOG-Abschnitt, Prüfung.

``tools/addon_nachziehen.py`` läuft in .github/workflows/addon.yml, nachdem docker.yml das
Abbild des Tags veröffentlicht hat. Die Tests fahren es gegen eine Kopie der Add-on-Dateien
in ``tmp_path`` -- echte Dateien, kein Stub.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tools import addon_nachziehen

WURZEL = Path(__file__).resolve().parent.parent

CONFIG = '''---
name: thermoctl
version: "0.30.0"
slug: thermoctl
image: "ghcr.io/magicalwig34653/thermoctl"
'''

CHANGELOG = """# Änderungen (Add-on)

Einleitung.

## Unveröffentlicht

- Erste Fassung.

## 0.30.0

- Verweist auf `thermoctl:0.30.0`.
"""

HAUPT_CHANGELOG = """# Änderungen

## Unveröffentlicht

- Noch nicht.

## 0.31.0 — 2026-12-10

- **Neu:** etwas Sichtbares.
- **Verhalten ändert sich:** Etwas Wichtiges.

## 0.30.0 — 2026-12-06

- Alt.
"""


def _addon(tmp_path: Path) -> Path:
    (tmp_path / "thermoctl").mkdir()
    (tmp_path / "thermoctl" / "config.yaml").write_text(CONFIG, encoding="utf-8")
    (tmp_path / "thermoctl" / "CHANGELOG.md").write_text(CHANGELOG, encoding="utf-8")
    return tmp_path


def test_version_aus_tag() -> None:
    assert addon_nachziehen.version_aus_tag("v0.31.0") == "0.31.0"
    assert addon_nachziehen.version_aus_tag("refs/tags/v1.2.3") == "1.2.3"


@pytest.mark.parametrize("tag", ["0.31.0", "v0.31", "v0.31.0-rc1", "main", ""])
def test_version_aus_tag_lehnt_alles_ausser_vollversion_ab(tag: str) -> None:
    with pytest.raises(ValueError):
        addon_nachziehen.version_aus_tag(tag)


def test_config_version_ersetzt_nur_die_versionszeile() -> None:
    neu = addon_nachziehen.config_version_setzen(CONFIG, "0.31.0")
    assert neu == CONFIG.replace('version: "0.30.0"', 'version: "0.31.0"')


def test_config_version_ohne_versionszeile_ist_fehler() -> None:
    with pytest.raises(ValueError):
        addon_nachziehen.config_version_setzen("name: x\n", "0.31.0")


def test_abschnitt_der_anwendung_wird_gefunden() -> None:
    text = addon_nachziehen.anwendungs_abschnitt(HAUPT_CHANGELOG, "0.31.0")
    assert "etwas Sichtbares" in text
    assert "Etwas Wichtiges" in text
    assert "Alt." not in text and "Noch nicht" not in text


def test_abschnitt_fehlt_gibt_leer() -> None:
    assert addon_nachziehen.anwendungs_abschnitt(HAUPT_CHANGELOG, "9.9.9") == ""


def test_changelog_eintrag_steht_vor_der_vorigen_version() -> None:
    neu = addon_nachziehen.changelog_eintragen(CHANGELOG, "0.31.0", "- **Neu:** x.")
    assert neu.index("## 0.31.0") < neu.index("## 0.30.0")
    assert neu.index("## Unveröffentlicht") < neu.index("## 0.31.0")
    assert "Verweist auf `thermoctl:0.31.0`" in neu
    assert "- **Neu:** x." in neu
    # Betreiberhinweise kann kein Skript wissen -- der Eintrag sagt, dass sie noch fehlen.
    assert "PRÜFEN" in neu


def test_changelog_eintrag_ist_nicht_doppelt() -> None:
    schon = addon_nachziehen.changelog_eintragen(CHANGELOG, "0.31.0", "")
    assert addon_nachziehen.changelog_eintragen(schon, "0.31.0", "") == schon


def test_nachziehen_schreibt_beide_dateien_und_prueft(tmp_path: Path) -> None:
    addon = _addon(tmp_path)
    haupt = tmp_path / "haupt.md"
    haupt.write_text(HAUPT_CHANGELOG, encoding="utf-8")
    addon_nachziehen.nachziehen(addon, "v0.31.0", haupt, pruefung=False)
    assert 'version: "0.31.0"' in (addon / "thermoctl" / "config.yaml").read_text(encoding="utf-8")
    assert "## 0.31.0" in (addon / "thermoctl" / "CHANGELOG.md").read_text(encoding="utf-8")


def test_nachziehen_trockenlauf_aendert_nichts(tmp_path: Path) -> None:
    addon = _addon(tmp_path)
    haupt = tmp_path / "haupt.md"
    haupt.write_text(HAUPT_CHANGELOG, encoding="utf-8")
    addon_nachziehen.nachziehen(addon, "v0.31.0", haupt, pruefung=False, trocken=True)
    assert (addon / "thermoctl" / "config.yaml").read_text(encoding="utf-8") == CONFIG
    assert (addon / "thermoctl" / "CHANGELOG.md").read_text(encoding="utf-8") == CHANGELOG


def test_nachziehen_verweigert_rueckwaerts(tmp_path: Path) -> None:
    addon = _addon(tmp_path)
    haupt = tmp_path / "haupt.md"
    haupt.write_text(HAUPT_CHANGELOG, encoding="utf-8")
    with pytest.raises(ValueError, match="nicht neuer"):
        addon_nachziehen.nachziehen(addon, "v0.29.0", haupt, pruefung=False)
    with pytest.raises(ValueError, match="nicht neuer"):
        addon_nachziehen.nachziehen(addon, "v0.30.0", haupt, pruefung=False)


def test_kommandozeile_version_aus_tag() -> None:
    gut = subprocess.run(  # noqa: S603 -- fester Befehl, Testdaten
        [sys.executable, "-m", "tools.addon_nachziehen", "--version-aus-tag", "v0.31.0"],
        cwd=WURZEL, capture_output=True, text=True, check=False,
    )
    assert (gut.returncode, gut.stdout.strip()) == (0, "0.31.0")
    schlecht = subprocess.run(  # noqa: S603 -- fester Befehl, Testdaten
        [sys.executable, "-m", "tools.addon_nachziehen", "--version-aus-tag", "v0.31.0-rc1"],
        cwd=WURZEL, capture_output=True, text=True, check=False,
    )
    assert schlecht.returncode == 1 and schlecht.stdout == ""


def test_kommandozeile_trockenlauf(tmp_path: Path) -> None:
    addon = _addon(tmp_path)
    haupt = tmp_path / "haupt.md"
    haupt.write_text(HAUPT_CHANGELOG, encoding="utf-8")
    lauf = subprocess.run(  # noqa: S603 -- fester Befehl, Testdaten
        [sys.executable, "-m", "tools.addon_nachziehen", "--addon", str(addon),
         "--tag", "v0.31.0", "--app-changelog", str(haupt), "--trocken", "--ohne-pruefung"],
        cwd=WURZEL, capture_output=True, text=True, check=False,
    )
    assert lauf.returncode == 0, lauf.stderr
    assert "0.31.0" in lauf.stdout


def test_sprung_ueber_versionen_traegt_jede_ein(tmp_path: Path) -> None:
    # Stand 12.12.2026: Add-on auf 0.30.0, veröffentlicht 0.33.0 -- die Hinweise aus 0.31.0
    # und 0.32.0 dürfen beim Sprung nicht verloren gehen.
    addon = _addon(tmp_path)
    haupt = tmp_path / "haupt.md"
    haupt.write_text(
        "# Änderungen\n\n## Unveröffentlicht\n\n- Später.\n\n## 0.33.0 — x\n\n- Drei.\n\n"
        "## 0.32.0 — x\n\n- Zwei.\n\n---\n\n## 0.31.0 — x\n\n- Eins.\n\n## 0.30.0 — x\n\n- Alt.\n",
        encoding="utf-8",
    )
    lauf = subprocess.run(  # noqa: S603 -- fester Befehl, Testdaten
        [sys.executable, "-m", "tools.addon_nachziehen", "--addon", str(addon),
         "--tag", "v0.32.0", "--app-changelog", str(haupt), "--ohne-pruefung"],
        cwd=WURZEL, capture_output=True, text=True, check=False,
    )
    assert lauf.returncode == 0, lauf.stderr
    neu = (addon / "thermoctl" / "CHANGELOG.md").read_text(encoding="utf-8")
    assert neu.index("## 0.32.0") < neu.index("## 0.31.0") < neu.index("## 0.30.0")
    assert "Zwei." in neu and "Eins." in neu
    assert "---" not in neu  # Trennlinie der Anwendung gehört nicht in den Add-on-Eintrag
    assert "Drei." not in neu and "Später." not in neu and "Alt." not in neu
    assert 'version: "0.32.0"' in (addon / "thermoctl" / "config.yaml").read_text(encoding="utf-8")


def test_kommandozeile_mit_relativem_pfad_fuehrt_die_pruefung_aus(tmp_path: Path) -> None:
    # So ruft addon.yml auf: ``--addon addon``. Die Prüfung des Add-ons muss dabei laufen.
    addon = tmp_path / "addon"
    addon.mkdir()
    _addon(addon)
    (addon / "pruefe-konfiguration.py").write_text(
        "from pathlib import Path\nPath('geprueft').write_text('ja')\n", encoding="utf-8"
    )
    (tmp_path / "haupt.md").write_text(HAUPT_CHANGELOG, encoding="utf-8")
    lauf = subprocess.run(  # noqa: S603 -- fester Befehl, Testdaten
        [sys.executable, "-m", "tools.addon_nachziehen", "--addon", "addon",
         "--tag", "v0.31.0", "--app-changelog", "haupt.md"],
        cwd=tmp_path, env={**os.environ, "PYTHONPATH": str(WURZEL)},
        capture_output=True, text=True, check=False,
    )
    assert lauf.returncode == 0, lauf.stderr
    assert (addon / "geprueft").exists()
