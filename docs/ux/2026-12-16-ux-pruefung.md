# UX-Prüfung, Nachlauf 2026-12-16 (Karte 6172FE77)

Stand `c4b8d201`. Lokale Wegwerf-Instanz mit erfundenen Daten (`tools/screenshot_seed.py`), nichts an der echten
Anlage, kein Code geändert.

## Schon erledigt (nicht noch einmal gemeldet)

Die Karte wurde am 2026-12-05 schon einmal geprüft (`2026-12-05-ux-pruefung.md`), samt Teil 2 und 3.
U1 bis U34 sind laut `abgleich-2026-12-07.md` erledigt oder behoben; die Abgleichskarte AF73E832 steht seit
dem 16.12. am Board auf erledigt. Offen bleibt der Hörtest mit VoiceOver (Karte 0F705CC5).

## Jetzt geprüft

Alle Ansichten aus `tools/screenshot_views.py` (ohne Einrichtung) plus Verbindungen, Fenster, Sonne, Konto,
Bediengeräte, Datenfluss; Verwaltung, Wohnung, Wandtablett; 1280 und 390 px, hell und dunkel. Neu seit dem
10.12. mit Zuständen: Empfänger der Meldungen (leer, ungültig, gespeichert, Test gescheitert, Token entfernt, Ladefehler: deutsche Meldung mit „Erneut versuchen“, ohne Befund).

Ohne Befund: kein waagerechtes Scrollen der Seite, keine eigenen Dunkel-Befunde.

Nicht geprüft: Einrichtung (unverändert seit Teil 2), Lade-Zustände, Tastatur,
Screenreader, Konto ohne Rechte über die Mietersicht hinaus, echtes Gerät.

## Befunde

Bilder: `bilder/2026-12-16/<Name>-desktop.jpg` und `-handy.jpg`, Stelle rot markiert.

| Nr | Schwere | Ort | Beobachtung | Vorschlag | Bild |
|---|---|---|---|---|---|
| F1 | Hoch | Wandtablett, Kacheln und Tafel | Im Notbetrieb steht der letzte Messwert (im Bild 2 Std. alt) groß wie ein aktueller Wert; die Kachel nennt nicht einmal das Alter. Räumeliste und Übersicht zeigen für denselben Raum „—“ (U19, `istOf()`). Die Entscheidung vom 06.12. nimmt den Kiosk aus, weil er den Wert „schon selbst ausblendet“; das stimmt nicht (`KioskApp.svelte` gibt `room.temperature` ungefiltert aus, `services/ingest.py` behält bei Ausfall den letzten Wert). | Dieselbe Regel wie `istOf()`: „—“ und „Kein aktueller Wert“. | `f1-kiosk-kacheln`, `f1-kiosk-tafel`, `f1-vergleich-raeume` |
| F2 | Mittel | Meldungen, Testmeldung | Fehler als „[Errno 61] Connection refused“, zweimal, ohne nächsten Schritt. | Deutsch: „Empfänger nicht erreichbar. Adresse prüfen.“, Technik nur ins Protokoll. | `f2-meldung-fehler` |
| F3 | Mittel | Meldungen, „Token entfernen“ | Löscht beim ersten Tippen; der Token ist nie wieder sichtbar. „Empfänger löschen“ daneben fragt nach. | Gleiche Rückfrage wie beim Empfänger. | `f3-token-entfernen` |
| F4 | Mittel | Datenfluss, 390 px | Diagramm rechts abgeschnitten, Raum und Ventil nicht zu sehen (gleiche Art wie U4 beim Anlagenbild). | Wie bei U4 lösen oder am Handy mit der Liste starten. | `f4-datenfluss` |
| F5 | Mittel | Verlauf, Wohnungssicht, 390 px | Über einen Bildschirm Erklärtext vor Raumwahl und Diagramm. | Erklärung einklappen (wie beim Schaltprotokoll am Handy). | `f5-verlauf` |
| F6 | Nit | Meldungen | „Empfänger“, „Webhook“, „Adresse“ für dasselbe; der Wert steht höher als seine Beschriftung. | Zeile „Adresse“, Grundlinie wie bei U17. | `f6-webhook` |
| F7 | Nit | Geräteliste | „S1· Zigbee2MQTT“: Leerzeichen fehlt (Art wie U8/U12). | Leerzeichen setzen, die übrigen Stellen aus Teil 2 mitprüfen. | `f7-leerzeichen` |
| F8 | Nit | Übersicht, 390 px | „Urlaub geplant“ wirkt wie ein großer runder Knopf zwischen den Hinweisen. | Trefferfläche behalten, sichtbare Form klein wie am Desktop. | `f8-urlaub` |

## Folgekarten (höchstens 3)

1. **Wandtablett zeigt im Notbetrieb keinen alten Wert** (F1, Hoch).
2. **Meldungs-Empfänger: Fehlertext, Rückfrage beim Token, ein Wort** (F2, F3, F6).
3. **Handy: Datenfluss und Verlauf lesbar, zwei Kleinigkeiten** (F4, F5, F7, F8).
