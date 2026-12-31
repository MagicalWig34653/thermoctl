"""File names in migrations, tools and tests are English (code is English only)."""

import re
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CHECKED = ("migrations/", "tools/", "tests/", "browser_tests/", "frontend/tests/")

# Words that occurred in German file names before the rename, plus common relatives.
# Extend the list when a new German word slips in.
GERMAN_WORDS = frozenset(
    """
    abbild aenderungsprotokoll aktiv aktivierung anlage anordnung anteil anzeige
    aufbewahrung ausfallbenachrichtigungen datenmodell aussentemperatur bediengeraete begruendung
    beispiele belege benachrichtigung benutzer bereitschafts betrieb betriebsart
    barrierefreiheit buendel buendel2 daten defekt der eingriff einmal einstellbar empfaenger
    englische erkennung erweiterungen erzeugen faehigkeiten fehler fenster
    fensteralarm festhaengender freigabe fuehler gemerkt geraet geraete geraetekarte
    geraeteherkunft gesund glossar gruppe gruppen herkunft hysterese
    impulsschutz initiale je kachel kanalart kaskade keine konto konzept kumulative
    lauf lebensdauer leere leerzeichen luftfeuchte manueller markierung mehrere meldezustand
    mittelpunkt
    meldungen meldungsarten meldungsempfaenger meldungsende messen messwert mieter
    mit nach nachkommastellen nachschlagebezeichnungen nachschlagetabellen nachziehen
    notbetrieb obergrenze oberflaeche pfade pruefung raum raumbezogen raumkarte
    recht rechtebeschreibungen rechtezuordnung regelpfad regelweg relais
    rueckstellung runde schaltprotokoll schaltpunkte scharfschalten
    schattenbetrieb schattenhistorie schattenprotokoll schwach schwelle selbstregelnde
    sollwertrad sonnenabsenkung spalte spaltennamen sperre stellprobe straehne
    strom stromausfall stromunterbrechung strukturiert stufen takt temperaturfuehler
    temperatursturz thermostatventil thermostatventile toten uebersteuerung
    uebersteuerungen umlaute umlauten und ventilschutz verbund verbindung vergleich
    verlauf verschleiss versand vierstellig virtueller vorgaenger vorheriger vorlagen
    verwaist weiterleitung wohnung zonen zugaenge zuordnungen
    zurueck zuruecknehmen zustand zwischenstufen
    """.split()
)


def german_words_in(path: str) -> set[str]:
    words = re.split(r"[/._\- ]+", path.lower())
    return GERMAN_WORDS.intersection(words)


def test_the_word_check_recognises_german_and_accepts_english() -> None:
    assert german_words_in("tools/freigabe_pruefung.py") == {"freigabe", "pruefung"}
    assert german_words_in("migrations/versions/0002_zonen.py") == {"zonen"}
    assert not german_words_in("tools/release_check.py")


def test_no_tracked_file_in_code_folders_has_a_german_name() -> None:
    tracked = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],  # noqa: S607
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split("\0")
    offenders = [
        path
        for path in tracked
        if path.startswith(CHECKED) and (REPO_ROOT / path).exists() and german_words_in(path)
    ]
    assert not offenders, "German file names:\n" + "\n".join(sorted(offenders))
