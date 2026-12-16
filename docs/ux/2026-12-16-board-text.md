# Board-Texte zur UX-Prüfung 16.12. (zum Eintragen, Karte 6172FE77)

## 1. Kommentar an Karte 6172FE77

UX-Nachlauf 16.12.: 8 Befunde, Bilder hängen an der Karte.

| Nr | Schwere | Wo | Problem | Vorschlag | Bild |
|---|---|---|---|---|---|
| F1 | Hoch | Wandtablett | Fühler ausgefallen, alte Temperatur steht groß wie aktuell | „—“ und „Kein aktueller Wert“ | f1-* |
| F2 | Mittel | Meldungen, Test | Fehler nur englisch („Connection refused“) | deutsch, mit nächstem Schritt | f2-meldung-fehler |
| F3 | Mittel | Meldungen | „Token entfernen“ löscht ohne Rückfrage | Rückfrage wie beim Empfänger | f3-token-entfernen |
| F4 | Mittel | Datenfluss, Handy | Bild rechts abgeschnitten | wie Anlagenbild lösen oder Liste zuerst | f4-datenfluss |
| F5 | Mittel | Verlauf (Bewohner), Handy | langer Erklärtext vor dem Diagramm | Erklärung einklappen | f5-verlauf |
| F6 | Klein | Meldungen | „Empfänger“, „Webhook“, „Adresse“ für dasselbe; Zeile schief | ein Wort, gerade ausrichten | f6-webhook |
| F7 | Klein | Geräteliste | Leerzeichen vor dem Punkt fehlt | ergänzen | f7-leerzeichen |
| F8 | Klein | Übersicht, Handy | „Urlaub geplant“ sieht wie großer Knopf aus | klein wie am Desktop | f8-urlaub |

Reihenfolge: F1 zuerst, dann Meldungen (F2, F3, F6), dann Handy (F4, F5, F7, F8).

## 2. Folgekarten (Projekt thermoctl, je „Aus UX-Prüfung 6172FE77“)

**Wandtablett zeigt bei ausgefallenem Fühler keinen alten Wert** (Priorität hoch, wartet auf die Frage unten)
- F1: Kacheln und Tafel zeigen „—“ und „Kein aktueller Wert“, wie Räumeliste und Übersicht (`istOf()`).
- Stellen: `frontend/src/lib/kiosk/KioskApp.svelte:196,431`.
- Entscheidung vom 6.12. in `docs/entscheidungen.md` mitkorrigieren (der Kiosk blendet den Wert nicht aus).
- Fertig: Browsertest im Notbetrieb für Kacheln und Tafel, Bilder Desktop und Handy.

**Meldungs-Empfänger: deutscher Fehlertext, Rückfrage beim Token, ein Wort** (mittel)
- F2: Testfehler deutsch mit nächstem Schritt. F3: Rückfrage vor „Token entfernen“. F6: ein Wort statt drei, Zeile ausrichten.

**Handy: Datenfluss und Verlauf lesbar, zwei Kleinigkeiten** (mittel)
- F4: Datenfluss bei 390 px nicht abgeschnitten. F5: Erklärung im Verlauf einklappen.
- F7: Leerzeichen in der Geräteliste. F8: „Urlaub geplant“ klein darstellen.

## 3. Frage an Lino (an die Wandtablett-Karte, mit Bild f1-kiosk-kacheln-handy)

Fühler ausgefallen: Soll das Wandtablett statt der alten Temperatur „—“ zeigen, wie die anderen Seiten?
- Ja, „—“ und „Kein aktueller Wert“ (Empfehlung)
- Nein, alten Wert behalten, aber klar als alt kennzeichnen
