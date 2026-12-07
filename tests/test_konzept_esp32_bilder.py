"""Prüft das ESP32-Panel-Konzept (docs/konzept-esp32-panel.md) und seine Bildschirmentwürfe.

Zwei Dinge, die Abnahmen wiederholt gefunden haben und die ein Mensch leicht übersieht:
Kontrast der Schrift in den SVG-Entwürfen und innere Widersprüche des Textes.
"""

import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

DOCS = Path(__file__).resolve().parent.parent / "docs"
BILDER = DOCS / "bilder" / "esp32-panel"
KONZEPT = DOCS / "konzept-esp32-panel.md"
NS = "{http://www.w3.org/2000/svg}"

# Schrift auf der blauen Nummernmarke der Tastenbelegung: Beschriftung, kein Panel-Text.
AUSNAHMEN_FARBE = {"#2f6fde"}
# Inaktive Bedienelemente (grau): nach WCAG 1.4.3 vom Kontrast ausgenommen. Einzige
# Ausnahme; jede Schrift mit Aussage („wird gesendet“, Hinweise, Zustand) muss 4,5 : 1 erreichen.
INAKTIV = {("#5b6573", "#2c3540"), ("#a3acb7", "#e3e7ec")}


def _lum(hexfarbe: str) -> float:
    h = hexfarbe.lstrip("#")
    kanaele = [int(h[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in kanaele]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def kontrast(a: str, b: str) -> float:
    hell, dunkel = sorted((_lum(a), _lum(b)), reverse=True)
    return (hell + 0.05) / (dunkel + 0.05)


def _texte_mit_grund(svg: Path) -> list[tuple[str, str, str, float]]:
    """Je Text: (Text, Schriftfarbe, Hintergrundfarbe an seiner Position, Größe)."""
    flaechen: list[tuple[float, float, float, float, str]] = []
    ergebnis: list[tuple[str, str, str, float]] = []

    def gehe(el: ET.Element, dx: float, dy: float) -> None:
        for kind in el:
            tag = kind.tag.replace(NS, "")
            a = kind.attrib
            if tag == "svg":
                gehe(kind, dx + float(a.get("x", 0)), dy + float(a.get("y", 0)))
            elif tag == "rect" and a.get("fill", "none") != "none":
                x, y = dx + float(a.get("x", 0)), dy + float(a.get("y", 0))
                flaechen.append((x, y, x + float(a["width"]), y + float(a["height"]), a["fill"]))
            elif tag == "circle":
                cx, cy, r = dx + float(a["cx"]), dy + float(a["cy"]), float(a["r"])
                flaechen.append((cx - r, cy - r, cx + r, cy + r, a["fill"]))
            elif tag == "text":
                x, y = dx + float(a["x"]), dy + float(a["y"])
                size = float(a.get("font-size", 16))
                grund = None
                for x0, y0, x1, y1, fill in flaechen:
                    if x0 <= x <= x1 and y0 <= y - size * 0.3 <= y1:
                        grund = fill  # später gezeichnet liegt oben
                if grund and a.get("fill", "").startswith("#"):
                    ergebnis.append(("".join(kind.itertext()).strip(), a["fill"], grund, size))

    gehe(ET.parse(svg).getroot(), 0.0, 0.0)  # noqa: S314 - eigene Dateien im Repo
    return ergebnis


def _alle_svg() -> list[Path]:
    return sorted(BILDER.glob("*.svg"))


@pytest.mark.parametrize("svg", _alle_svg(), ids=lambda p: p.name)
def test_schrift_in_entwuerfen_hat_mindestens_4_5_zu_1(svg: Path) -> None:
    zu_schwach = [
        (t, f, g, round(kontrast(f, g), 2))
        for t, f, g, _ in _texte_mit_grund(svg)
        if g.lower() not in AUSNAHMEN_FARBE
        and (f.lower(), g.lower()) not in INAKTIV
        and t
        and kontrast(f, g) < 4.5
    ]
    assert not zu_schwach, f"{svg.name}: {zu_schwach}"


def test_neu_koppeln_ist_lesbar() -> None:
    treffer = [
        kontrast(f, g)
        for t, f, g, _ in _texte_mit_grund(BILDER / "480-entkoppelt-dunkel.svg")
        if t == "Neu koppeln"
    ]
    assert treffer and min(treffer) >= 4.5


def test_jedes_eingebundene_bild_existiert() -> None:
    text = KONZEPT.read_text(encoding="utf-8")
    fehlend = [p for p in re.findall(r"\]\((bilder/[^)]+)\)", text) if not (DOCS / p).is_file()]
    assert not fehlend


def test_neue_zustandsbilder_sind_eingebunden() -> None:
    text = KONZEPT.read_text(encoding="utf-8")
    for name in (
        "480-raum-aus-dunkel.svg",
        "480-raum-notbetrieb-hell.svg",
        "wand-panels-hell.svg",
        "wand-panels-dunkel.svg",
    ):
        assert (BILDER / name).is_file(), name
        assert f"bilder/esp32-panel/{name}" in text, name


def test_raumbild_nennt_betriebsart_und_naechste_schaltung() -> None:
    for name in (
        "480-raum-dunkel.svg",
        "480-raum-hell.svg",
        "720-raum-dunkel.svg",
        "720-raum-hell.svg",
    ):
        inhalt = (BILDER / name).read_text(encoding="utf-8")
        assert "Automatik" in inhalt, name
        assert "Nächste Schaltung 22:00" in inhalt, name


def test_zu_viele_eingaben_ohne_unklaren_satz() -> None:
    inhalt = (BILDER / "480-raum-zu-viele-hell.svg").read_text(encoding="utf-8")
    assert "Gezählt hat" not in inhalt
    assert "Es gilt 21,5 °C" in inhalt
    assert "Gezählt hat" not in KONZEPT.read_text(encoding="utf-8")


def test_abgelehnt_zeigt_keine_betriebsart_aus_neben_heizanforderung() -> None:
    inhalt = (BILDER / "480-raum-abgelehnt-hell.svg").read_text(encoding="utf-8")
    assert not ("Betriebsart steht auf Aus" in inhalt and "Heizanforderung" in inhalt)


def test_erststart_erklaert_hotspot_passwort_und_meint_das_panel_netz() -> None:
    inhalt = (BILDER / "480-erststart-dunkel.svg").read_text(encoding="utf-8")
    assert "Passwort aus thermoctl" not in inhalt
    assert "Panel-WLAN eingeben" not in inhalt
    assert "Passwort steht auf diesem Bildschirm" in inhalt or "Passwort:" in inhalt


def test_tasterpruefung_gehoert_zu_geraeten_der_bestellliste() -> None:
    text = KONZEPT.read_text(encoding="utf-8")
    bestell = text.split("### Bestellliste für den Pilot", 1)[1].split("### Messplan", 1)[0]
    e10 = next(z for z in text.splitlines() if z.startswith("| E10 |"))
    assert "WIFI6-Touch-LCD-4B" in e10
    assert "WIFI6-Touch-LCD-4B" in bestell


def test_web_bluetooth_ist_mit_quelle_vermerkt() -> None:
    text = KONZEPT.read_text(encoding="utf-8")
    assert "not on your iOS device" in text
    assert "https://www.improv-wifi.com/" in text


def _texte(svg: Path) -> list[str]:
    return ["".join(t.itertext()).strip() for t in ET.parse(svg).getroot().iter(NS + "text")]  # noqa: S314


@pytest.mark.parametrize("svg", _alle_svg(), ids=lambda p: p.name)
def test_jedes_bild_sagt_was_zu_pruefen_ist(svg: Path) -> None:
    assert any(t.startswith("Hier prüfen:") for t in _texte(svg)), svg.name


def test_nummern_im_raumbild_sind_im_bild_erklaert() -> None:
    nummeriert = [s for s in _alle_svg() if {"1", "2", "3", "4", "5"} <= set(_texte(s))]
    nummeriert = [s for s in nummeriert if "-raum-" in s.name]
    assert len(nummeriert) == 4
    for svg in nummeriert:
        texte = _texte(svg)
        for n in "12345":
            assert any(t.startswith(f"{n} = ") for t in texte), (svg.name, n)


def test_raum_ohne_zeitplan_ist_als_frostschutz_gezeigt() -> None:
    texte = " | ".join(_texte(BILDER / "480-raum-abgelehnt-hell.svg"))
    assert "Heizanforderung" not in texte
    assert "Soll · Frostschutz" in texte
    assert "Kein Zeitplan hinterlegt" in texte


def test_konzept_beschreibt_sperre_als_abweichung_vom_kiosk() -> None:
    text = KONZEPT.read_text(encoding="utf-8")
    assert "das Panel erfindet keine Regel" not in text
    assert "wirken wie am Kiosk" not in text
    frage7 = next(z for z in text.splitlines() if z.startswith("| 7 |"))
    assert "Kiosk" in frage7 and "Abweichung" in frage7


@pytest.mark.parametrize("zustand", ["", "-leer", "-abgelaufen", "-widerrufen"])
@pytest.mark.parametrize("thema", ["hell", "dunkel"])
def test_wandpanels_gibt_es_in_handygroesse(zustand: str, thema: str) -> None:
    name = f"wand-panels-390{zustand}-{thema}.svg"
    assert ET.parse(BILDER / name).getroot().get("width") == "390"  # noqa: S314
    assert f"bilder/esp32-panel/{name}" in KONZEPT.read_text(encoding="utf-8")
