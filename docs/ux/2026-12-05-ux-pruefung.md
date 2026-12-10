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
| U4 | Mittel | 390 px, Anlagenbild | Das Diagramm ist abgeschnitten: nur der Fühler ist zu sehen, Raum und Aktor fehlen im ersten Blick. | `u4-anlagenbild-390.png` | behoben |
| U5 | Mittel | Verbindungen | Statusabzeichen auf Englisch („off“, „running“). | `u5-verbindungen.png` | behoben |
| U6 | Mittel | Urlaub & Abwesenheit | Datum als Rohwert („2026-12-12 bis 2026-12-18“), sonst überall deutsch. | `u6-urlaub.png` | behoben |
| U7 | Mittel | Bediengeräte | Technische Namen als Überschrift („occupied_heating_setpoint · numeric“), Grenzen als „5.0000 bis 30.0000“. | `u7-bediengeraete.png` | behoben |
| U8 | Nit | Räume | „Sortierwert 0 ·Automatik“: Leerzeichen fehlt; „Sortierwert“ hilft in der Liste niemandem. | `u8-raeume.png` | behoben |
| U9 | Nit | 1280 px, Wochenpläne | Kurze Abschnitte zeigen nur „N..“ statt Modus oder Temperatur. | `u9-wochenplan.png`, `u9-1280-hell.png`, `u9-1280-dunkel.png`, `u9-390-hell.png`, `u9-390-dunkel.png` | behoben |

Hell/dunkel: keine eigenen Befunde in den angesehenen Blättern. Kein waagerechtes Scrollen der Seite in
einer der Ansichten (gemessen: `scrollWidth` ≤ Fensterbreite).

## Behobene Punkte, Tests

- U7: `browser_tests/test_controller_everyday_names.py`, Bilder `u7-bediengeraete-*`.
- U8: `browser_tests/test_rooms_list_actions.py` (Hauptaktion, Menü per Tastatur, ohne Verwaltungsrecht).
- U1: `frontend/tests/gap-kiosk.test.ts` „Endet die Übersteuerung an einem anderen Tag, steht der Tag dabei“.
  Gleiche Formatierung wie die Raumseite (`formatInstant`), deshalb steht jetzt auch „Uhr“ dabei.
- U2: `browser_tests/test_ux_mobile.py::test_people_tabs_do_not_overlap_on_a_phone`.
- U3: `browser_tests/test_ux_mobile.py::test_switches_keep_their_shape_on_touch_devices`.
  Die 44-px-Trefferfläche bleibt über das `::after` erhalten (`styles/touch.css`).
- U4: `browser_tests/test_ux_mobile.py::test_plant_diagram_is_fully_visible_on_a_phone`.
- U10 (nachträglich als Karte 01A55B92, gleiche Seite: Brückenstatus sah wie ein Knopf aus, die
  gewählte Darstellung war nur an der Füllung zu erkennen), behoben:
  `browser_tests/test_ux_mobile.py::test_plant_hint_is_not_a_button_and_the_active_switch_is_marked`.
- U5: Wortliste `connectionState()` in `frontend/src/lib/status-words.ts` (aus dem Matter-Abschnitt
  dorthin verlegt); `browser_tests/test_ux_texts.py::test_connection_badges_are_german`, Wort und Farbe je Zustand in
  `::test_connection_states_show_word_and_colour`.
- U6: `formatIsoDay` (bisher `formatWearDay`);
  `browser_tests/test_ux_texts.py::test_vacation_dates_are_german`.
- Bilder U5/U6: `u5-verbindungen-*` und `u6-urlaub-*` (je Bild vorher neben nachher, 390 und 1280 px, hell und dunkel).

- U9: `browser_tests/test_week_plan_short_labels.py` (390 und 1280 px, hell und dunkel).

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

Grenzen dieser Prüfung, ehrlich:

- Ladezustand: Die 3-Sekunden-Verzögerung traf schon die Anmeldung; die Ladebilder zeigen deshalb nur das
  nackte „Lade …“ (U16), nie den Ladezustand einer einzelnen Seite. Das ist nicht geprüft.
- Screenreader: nicht geprüft.
- Der Dialog „Zugang ausstellen“ (Kiosk-Zugänge) fehlte in der ersten Aufnahme (falscher Schaltflächenname);
  er ist in der zweiten Runde nachgeholt (`dlg-kiosk-zugang-*`).
- Die Bilder `raw2/zst-fehler-*` und `raw2/zst-offline-*` sind ungültig (die Fehlersimulation traf nicht);
  gültig sind die Aufnahmen aus der zweiten Runde (`raw3`).

### Ergebnis ohne Befund

- Tastatur: Auf allen geprüften Seiten hat jedes erreichbare Element einen sichtbaren Fokus; es gibt einen
  Sprunglink „Zum Inhalt“; die Fokusfalle der Dialoge hält, Escape schließt, der Fokus kehrt auf die
  auslösende Schaltfläche zurück (auch bei der reinen Symbolschaltfläche „Darstellung ändern“).
- Fehlerzustand: Start, Raum, Plan und Verlauf zeigen eine Meldung mit „Erneut versuchen“. Die Geräteseite
  zeigt nur „Interner Fehler“ ohne Knopf (U22), und ein Fehler ohne JSON-Antwort erscheint auf Englisch (U20).
  Offline: ein deutliches Banner („Verbindung unterbrochen“), Schaltflächen gesperrt, bei einem Versuch der
  Hinweis, dass der Ausgang unklar ist.
- Leere Instanz: Start („Erste Zone anlegen“), Geräte („Noch kein Gerät bekannt“) und Kiosk-Zugänge sind
  erklärt. Einrichtung: Pflichtfelder, Fehler je Feld, Reihenfolge der Felder stimmt.
- Wohnungssicht: gleiche Ansichten wie die Verwaltung mit weniger Menüpunkten, beide Themen sauber.
  Hinweis zur Demo: Der Demo-Mieter hat alle Raumrechte (auch „Löschen“); das ist Seed, kein Fehler.

### Neue Befunde

| Nr | Schwere | Ort | Beobachtung | Bild | Stand |
|---|---|---|---|---|---|
| U11 | Mittel | Raumseite, Notbetrieb-Hinweis | Überschrift und Erklärung laufen in einem Absatz („… taktet 10/30 min Der Raumfühler …“). | `u11-notbetrieb-vorher.png`, `u11-notbetrieb-nachher-*.png` | behoben |
| U12 | Nit | Token ausstellen | „Nur lesen· 3 Rechte“: Leerzeichen vor dem Mittelpunkt fehlt (gleiche Ursache wie U8). | `u12-token-vorher.png`, `u12-token-nachher-*.png` | behoben |
| U13 | Nit | Raum löschen | „1 Zuordnungen von Geräten“, „1 Übersteuerungen“: Mehrzahl bei einem Posten. Nachher steht „1 Gerätezuordnung“. | `u13-raum-loeschen-vorher.png`, `u13-raum-loeschen-nachher-*.png` | behoben |
| U14 | Mittel | Leere Anlage: Wochenpläne, Verlauf | „Keine Räume sichtbar“ ohne nächsten Schritt; der Verlauf sagt „Für dein Konto sind keine Räume sichtbar“, obwohl es gar keine Räume gibt. Die Startseite führt dagegen mit „Erste Zone anlegen“. | `u14-leer-wochenplaene.png`, `u14-leer-verlauf.png` | behoben (Abschnitt „Zustände“ unten) |
| U15 | Nit | Darstellung | „Glow“ ist das einzige englische Wort im Dialog; die Akzentfarben enthalten zwei fast gleiche Orange und zwei Violett. | `u15-darstellung.png` | behoben (Bilder `u15-vorher/nachher-{390,1280}-{light,dark}.png`; Tests `frontend/tests/ux-buendel2.test.ts`, `browser_tests/test_ux_buendel2.py::test_u15…`) |
| U16 | Nit | Ladezustand (alle Seiten) | Solange die Anmeldung lädt, steht nur grau „Lade …“ oben links, ohne Seitenrahmen. | `u16-laden.png` | behoben (Abschnitt „Zustände“ unten) |
| U17 | Nit | 390 px, Raum „Technik“ | In „Regelentscheidung“ sitzt die Zeile „Ergebnis ?“ tiefer als ihr Wert, die anderen Zeilen stehen auf einer Linie. | `u17-technik-ergebnis.png` | behoben (Bilder `u17-vorher/nachher-{390,1280}-{light,dark}.png`; Tests `browser_tests/test_ux_buendel2.py::test_u17…`) |
| U18 | Prüfen | Verbund | Einmal `HTTP 500` auf `/ui-api/operation` beim Laden (390 px, dunkel); in den drei anderen Aufnahmen derselben Seite nicht. Ursache (nachgestellt 2026-12-07): die Anmeldung schreibt „zuletzt gesehen“, während jemand anderes die SQLite-Sperre hält. | `u18-verbund.png` | behoben (Bilder `u18-verbund-nachher-{390,1280}-{light,dark}.png`; Tests `tests/test_session_touch_sqlite_lock.py`, `browser_tests/test_ux_states.py::test_cluster…`) |
| U19 | Hoch | Raumseite (Verwaltung), Technik, Sensor | Bei Notbetrieb zeigt der Sensor „Status: In Ordnung, Messwert hängt: nein“, direkt darunter steht „Der Raumfühler meldet gerade keinen Wert“, und die Regelentscheidung sagt „Sollwert erreicht“, obwohl der Boden taktet. Nur die Wohnungssicht berücksichtigt `measurement_stale`. | `u19-sensor-widerspruch.png` | behoben (Bilder `u19-vorher/nachher-{390,1280}-{light,dark}.png`; Tests `frontend/tests/ux-buendel2.test.ts`, `browser_tests/test_ux_buendel2.py::test_u19…`) |
| U20 | Mittel | Jeder Fehler ohne JSON-Antwort (Beispiel Verbund) | „Internal Server Error“ auf Englisch; andere Seiten sagen „Interner Fehler“. Ursache ist der Rückfall auf `response.statusText` (`frontend/src/lib/api.ts`, `lib/kiosk/client.ts`). Der einmalige 500 selbst bleibt U18. | `u20-internal-server-error.png` | behoben (Abschnitt „Zustände“ unten) |
| U21 | Mittel | Leere Anlage, Start → Räume | Die Startseite sagt „Zone“ („Erste Zone anlegen“), der Knopf führt auf „Räume“ mit „Raum anlegen“; zwei Wörter für dasselbe auf dem Einstiegsweg. Der Soll für U14 (Link „Erste Zone anlegen“) darf das nicht verbreiten. | `u21-zone-raum.png` | behoben (Bilder `u21-vorher/nachher-{390,1280}-{light,dark}.png`; Tests `browser_tests/test_ux_buendel2.py::test_u21…`) |
| U22 | Mittel | Fehlerzustand Geräte | „Interner Fehler“ ohne „Erneut versuchen“ und ohne nächsten Schritt; Start, Raum, Plan und Verlauf haben den Knopf. | `u22-geraete-fehler.png` | behoben (Abschnitt „Zustände“ unten) |
| U23 | Mittel | Dialog „Raum anlegen“ | Das erste Pflichtfeld ist „Technischer Name“ („feste Kennung“) ohne Beispiel und ohne Formatangabe, vor dem Anzeigenamen. | `u23-technischer-name.png` | behoben (Bilder `u23-vorher/nachher-{390,1280}-{light,dark}.png`; Tests `browser_tests/test_ux_buendel2.py::test_u23…`) |
| U24 | Mittel | Dialog „Kiosk-Zugang ausstellen“, Schalter „Das Tablett darf Sollwerte ändern“ | Hell zeigt der ausgeschaltete Schalter nur einen weißen Daumen (dunkel ist die Spur zu sehen); die Spur hebt sich kaum vom Weiß ab (rund 1,27 : 1, berechnet aus den Farbwerten bei der Abnahme) und es steht kein Zustandswort („Aus“/„Ein“) dabei. Die Kästchen darüber sind klar umrandet. Soll: Aus ist erkennbar (Spur mit Rand oder Kontrast mindestens 3 : 1, dazu ein Wort). Ob dieselbe Schalterkomponente an anderen Stellen gleich aussieht, ist nicht geprüft (Vermutung). | `u24-kiosk-schalter.png` | behoben 2026-12-10 (`docs/ux/bilder/u24/`) |

U8 (Leerzeichen vor dem Mittelpunkt, Räume) ist dieselbe Fehlerklasse wie U12 (Vermutung, nicht im Bild gesehen: dasselbe Muster steht noch in `TokensPage.svelte:137`, `GrantPicker.svelte:47-48`, `CopyPanel.svelte:85`, `ControllersPage.svelte:185/212/246`, `PlantPage.svelte:94`, `DataFlowPanel.svelte:89`); die Ursache (Svelte
entfernt das Leerzeichen am Anfang eines Elements) bleibt dort offen und ist hier nur für die Tokens behoben.

### Behobene Punkte, Tests (Teil 2)

- U11: `browser_tests/test_room_page_layout.py::test_emergency_headline_stands_on_its_own_line`.
- U12: `browser_tests/test_ux_mobile.py::test_token_presets_keep_the_space_before_the_rights_count`.
- U13: `frontend/tests/zones-logic.test.ts` „impactLines: bei genau einem Posten steht die Einzahl“;
  der Satz „dass dieser Eintrag verloren geht“ bei genau einem Eintrag steht im Dialog selbst.
- U13 (Nachbesserung): Einzahl „1 Gerätezuordnung“ statt „1 Zuordnung von Geräten“
  (`frontend/tests/zones-logic.test.ts`, gleicher Test).

### Rot-Beleg der Textfix-Tests

Jeder Test lief vor der Umsetzung rot, auf dem alten Bau (Lauf `rot2.log`, Frontendlauf `npm test`):

- U11: `test_emergency_headline_stands_on_its_own_line[1280]` und `[390]`: `AssertionError: assert 'inline' == 'block'`.
- U12: `test_token_presets_keep_the_space_before_the_rights_count`: `assert 'Nur lesen · ' in '… Nur lesen· 3 Rechte …'`.
- U13: `impactLines: bei genau einem Posten steht die Einzahl` schlug fehl (`npm test`: ✖), die Umbenennung zu
  „Gerätezuordnung“ wieder erst rot, dann grün.

Die Logs liegen außerhalb des Repositories: `/Users/linolaske/.t3/worktrees/thermoctl/ux-rest-bilder/logs/`.

### U15, U17, U19, U21, U23 (Karte 7B95D945, Bündel k5/ux-buendel2)

- U19: Im Notbetrieb steht am Sensor „Meldet keinen Wert (Notbetrieb)“, „Messwert hängt“ entfällt, die
  Entscheidung nennt feste Schaltzeiten statt „Sollwert erreicht“.
- U21: „Raum“ auf dem ganzen Einstiegsweg („Ersten Raum anlegen“).
- U23: Anzeigename zuerst; technischer Name mit Beispiel „wohnzimmer“ und „höchstens 64 Zeichen“.
- U15: „Leuchten“ statt „Glow“. Verschobene Akzente (nur Unterscheidbarkeit, Mindestabstand 0,075 in OKLab):
  Bernstein #f59e0b→#ca8a04, Koralle #f97316→#ff8a65, Himmelblau #0ea5e9→#7dd3fc, Indigo #4f46e5→#3730a3,
  Purpur #a855f7→#c084fc. Alle anderen Farben unverändert.
- U17: Bezeichnung und Wert stehen auf der Grundlinie (`items-baseline`).
- Nachbesserung (f-155c9fca): Ist-Anzeige im Notbetrieb „—“ (B1); Ersatzquelle und Rückkehrprüfung sagen am
  Sensor dasselbe wie der Hinweis (B2); Dialogreihenfolge bei zwei leeren Feldern (B4). Rot-Beleg: 16 von 16
  neuen Läufen rot gegen den alten Bau, 36 von 36 grün gegen den neuen. Bilder `u19-ist-…`,
  `u19-ersatzquelle-…`, `u19-rueckkehrpruefung-…`, `u23-leer-…` in `docs/ux/bilder/`.
- Nachbesserung Runde 2: Raumkarte und Raumliste im Notbetrieb ohne alten Ist-Wert (B8, Bilder `u19-kachel-…`);
  Bildkopf der Stufenbilder ohne „Messwert hängt“ (B5).
- Rot-Beleg: Playwright gegen den alten Bau, 6 von 8 (U19, U17 nur bei 390 px) bzw. 8 von 8 (U15, U21, U23) rot;
  gegen den neuen Bau 20 von 20 grün.

## Zustände: U14, U16, U20, U22 (Karten 512B7532, 38198D2D, 8DD3C1C3, 012DCF74)

Gemeinsame Bausteine statt vier Einzellösungen (`components/states/`, `lib/states.ts`, `docs/entscheidungen.md`).
Bilder je vorher | nachher, 390 und 1280 px, hell und dunkel: `u14-wochenplaene-*`, `u14-verlauf-*`,
`u14-naechster-schritt-*`, `u16-laden-*`, `u20-fehlertext-*`, `u22-geraete-fehler-*`, `u22-nach-erneut-versuchen-*`.

- U14: `browser_tests/test_ux_states.py::test_empty_plant_*`, `frontend/tests/states.test.ts` (Texte, Knopf nur mit Zugang zur Raumliste).
- U16: `::test_loading_state_has_a_page_frame`.
- U20: `states.test.ts` (API-Client und Kiosk-Client, Standardsätze auch im JSON).
- U22: `::test_server_error_on_devices_is_german_and_retryable` (Geräteliste, Anlagenbild); Datenfluss gleicher Baustein.
