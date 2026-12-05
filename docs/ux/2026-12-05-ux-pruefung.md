# UX-Prüfung der Oberfläche, 2026-12-05 (Karte 6172FE77)

Stand `5121d516` (vor den Kiosk-Änderungen aus Karte A9957BC1; U1 galt danach unverändert). Geprüft mit einer Wegwerf-Instanz und erfundenen Demodaten (`tools/screenshot_seed.py`),
nichts an der echten Anlage. 29 Ansichten der Verwaltungssicht, Anmeldung, Kiosk und Kiosk-Panel, je
1280×800 und 390×844 (grober Zeiger), hell und dunkel.

Nicht geprüft (in diesem Teil): Wohnungssicht, Einrichtung, Raumansicht „Technik“, Dialoge, Lade- und
Fehlerzustände, Tastatur. Das holt der Abschnitt „Teil 2“ unten nach. Screenreader bleibt offen.
Dunkel wurde stichprobenweise angesehen (Übersichtsblätter), nicht jedes Bild einzeln; die Befunde
sind in beiden Farbschemata gleich.

Bilder liegen in `docs/ux/bilder/`.

## Befunde, nach Priorität

| Nr | Schwere | Ort | Beobachtung | Bild | Stand |
|---|---|---|---|---|---|
| U1 | Hoch | Kiosk, Raumkachel | „Übersteuert bis 07:37“, obwohl die Übersteuerung erst drei Tage später endet; der Tag fehlt. Die Raumseite nennt ihn. | `u1-kiosk-vorher.png`, `u1-kiosk-nachher.png` | behoben |
| U2 | Hoch | 390 px, Personen & Rechte | Die Reiter „Gruppen und Rechte“ und „Übersichten“ laufen ineinander. | `u2-reiter-vorher.png`, `u2-reiter-nachher.png` | behoben |
| U3 | Hoch | Touch-Geräte, alle Schalter (Meldungen, Sonnenabsenkung) | Schalter sind hochkant und verformt; Ein und Aus sind kaum zu erkennen. | `u3-schalter-vorher.png`, `u3-schalter-nachher.png` | behoben |
| U4 | Mittel | 390 px, Anlagenbild | Das Diagramm ist abgeschnitten: nur der Fühler ist zu sehen, Raum und Aktor fehlen im ersten Blick. | `u4-anlagenbild-390.png` | offen |
| U5 | Mittel | Verbindungen | Statusabzeichen auf Englisch („off“, „running“). | `u5-verbindungen.png` | offen |
| U6 | Mittel | Urlaub & Abwesenheit | Datum als Rohwert („2026-12-12 bis 2026-12-18“), sonst überall deutsch. | `u6-urlaub.png` | offen |
| U7 | Mittel | Bediengeräte | Technische Namen als Überschrift („occupied_heating_setpoint · numeric“), Grenzen als „5.0000 bis 30.0000“. | `u7-bediengeraete.png` | offen |
| U8 | Nit | Räume | „Sortierwert 0 ·Automatik“: Leerzeichen fehlt; „Sortierwert“ hilft in der Liste niemandem. | `u8-raeume.png` | offen |
| U9 | Nit | 1280 px, Wochenpläne | Kurze Abschnitte zeigen nur „N..“ statt Modus oder Temperatur. | `u9-wochenplan.png` | offen |

Hell/dunkel: keine eigenen Befunde in den angesehenen Blättern. Kein waagerechtes Scrollen der Seite in
einer der Ansichten (gemessen: `scrollWidth` ≤ Fensterbreite).

## Behobene Punkte, Tests

- U1: `frontend/tests/gap-kiosk.test.ts` „Endet die Übersteuerung an einem anderen Tag, steht der Tag dabei“.
  Gleiche Formatierung wie die Raumseite (`formatInstant`), deshalb steht jetzt auch „Uhr“ dabei.
- U2: `browser_tests/test_ux_mobile.py::test_people_tabs_do_not_overlap_on_a_phone`.
- U3: `browser_tests/test_ux_mobile.py::test_switches_keep_their_shape_on_touch_devices`.
  Die 44-px-Trefferfläche bleibt über das `::after` erhalten (`styles/touch.css`).

## Nebenbefund (kein UX-Befund)

`browser_tests/test_display_channel.py::test_sensor_feeds_the_eink_display_from_the_device_map` ist
wackelig: auf `origin/main` ohne diese Änderung in 3 von 4 Läufen rot, wechselnde Varianten.

## Teil 2: Wohnungssicht, Einrichtung, Raum „Technik“, Dialoge, Zustände, Tastatur (Karte 6D3759C5)

Stand `eb13b4a0`, wieder mit der Wegwerf-Instanz und den Demodaten aus `tools/screenshot_seed.py`.
Aufgenommen mit Playwright, je 1280×800 und 390×844 (Kiosk zusätzlich 480×480), hell und dunkel:

- Verwaltungs- und Wohnungssicht: Start, Raum, Raum „Technik“, Räume, Konto, Wochenplan, Hilfe, Regelvorgaben,
  Modi, Fenster, Sonne, Außenfühler, Verbund, Zigbee, Tokens (21 Ansichten, 84 Bilder).
- Einrichtung, leer und mit Pflichtfeldfehlern; leere Instanz (10 Ansichten); Dialoge (Darstellung, Raum
  bearbeiten, Raum löschen, Raum anlegen, Benutzer anlegen, Token ausstellen, Token widerrufen);
  Zustände: Laden (alle Aufrufe 3 s verzögert), Fehler (jeder `ui-api`-Aufruf 500), offline nach dem Laden.
- Tastatur: Tab-Reihenfolge und sichtbarer Fokus auf Start, Raum, Wochenplan, Konto; Fokusfalle, Escape und
  Fokusrückgabe in jedem Dialog.

Kein waagerechtes Scrollen der Seite in einer Ansicht (`scrollWidth` ≤ Fensterbreite).

### Ergebnis ohne Befund

- Tastatur: Auf allen geprüften Seiten hat jedes erreichbare Element einen sichtbaren Fokus; es gibt einen
  Sprunglink „Zum Inhalt“; die Fokusfalle der Dialoge hält, Escape schließt, der Fokus kehrt auf die
  auslösende Schaltfläche zurück (auch bei der reinen Symbolschaltfläche „Darstellung ändern“).
- Fehlerzustand: Raum und Startseite zeigen eine Meldung mit „Erneut versuchen“. Offline: ein deutliches
  Banner („Verbindung unterbrochen“), Schaltflächen gesperrt, bei einem Versuch der Hinweis, dass der
  Ausgang unklar ist.
- Leere Instanz: Start („Erste Zone anlegen“), Geräte („Noch kein Gerät bekannt“) und Kiosk-Zugänge sind
  erklärt. Einrichtung: Pflichtfelder, Fehler je Feld, Reihenfolge der Felder stimmt.
- Wohnungssicht: gleiche Ansichten wie die Verwaltung mit weniger Menüpunkten, beide Themen sauber.
  Hinweis zur Demo: Der Demo-Mieter hat alle Raumrechte (auch „Löschen“); das ist Seed, kein Fehler.

### Neue Befunde

| Nr | Schwere | Ort | Beobachtung | Bild | Stand |
|---|---|---|---|---|---|
| U11 | Mittel | Raumseite, Notbetrieb-Hinweis | Überschrift und Erklärung laufen in einem Absatz („… taktet 10/30 min Der Raumfühler …“). | `u11-notbetrieb-vorher.png` | behoben |
| U12 | Nit | Token ausstellen | „Nur lesen· 3 Rechte“: Leerzeichen vor dem Mittelpunkt fehlt (gleiche Ursache wie U8). | `u12-token-vorher.png` | behoben |
| U13 | Nit | Raum löschen | „1 Zuordnungen von Geräten“, „1 Übersteuerungen“: Mehrzahl bei einem Posten. | `u13-raum-loeschen-vorher.png` | behoben |
| U14 | Mittel | Leere Anlage: Wochenpläne, Verlauf | „Keine Räume sichtbar“ ohne nächsten Schritt; der Verlauf sagt „Für dein Konto sind keine Räume sichtbar“, obwohl es gar keine Räume gibt. Die Startseite führt dagegen mit „Erste Zone anlegen“. | `u14-leer-wochenplaene.png`, `u14-leer-verlauf.png` | offen |
| U15 | Nit | Darstellung | „Glow“ ist das einzige englische Wort im Dialog; die Akzentfarben enthalten zwei fast gleiche Orange und zwei Violett. | `u15-darstellung.png` | offen |
| U16 | Nit | Ladezustand (alle Seiten) | Solange die Anmeldung lädt, steht nur grau „Lade …“ oben links, ohne Seitenrahmen. | `u16-laden.png` | offen |
| U17 | Nit | 390 px, Raum „Technik“ | In „Regelentscheidung“ sitzt die Zeile „Ergebnis ?“ tiefer als ihr Wert, die anderen Zeilen stehen auf einer Linie. | `u17-technik-ergebnis.png` | offen |
| U18 | Prüfen | Verbund | Einmal `HTTP 500` auf `/ui-api/operation` beim Laden (390 px, dunkel); in den drei anderen Aufnahmen derselben Seite nicht. Ursache unbekannt. | `u18-verbund.png` | offen |

U8 (Leerzeichen vor dem Mittelpunkt, Räume) ist dieselbe Fehlerklasse wie U12; die Ursache (Svelte
entfernt das Leerzeichen am Anfang eines Elements) bleibt dort offen und ist hier nur für die Tokens behoben.

### Behobene Punkte, Tests (Teil 2)

- U11: `browser_tests/test_room_page_layout.py::test_emergency_headline_stands_on_its_own_line`.
- U12: `browser_tests/test_ux_mobile.py::test_token_presets_keep_the_space_before_the_rights_count`.
- U13: `frontend/tests/zones-logic.test.ts` „impactLines: bei genau einem Posten steht die Einzahl“;
  der Satz „dass dieser Eintrag verloren geht“ bei genau einem Eintrag steht im Dialog selbst.
