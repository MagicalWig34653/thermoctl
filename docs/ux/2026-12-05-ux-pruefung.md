# UX-Prüfung der Oberfläche, 2026-12-05 (Karte 6172FE77)

Stand `5121d516` (vor den Kiosk-Änderungen aus Karte A9957BC1; U1 galt danach unverändert). Geprüft mit einer Wegwerf-Instanz und erfundenen Demodaten (`tools/screenshot_seed.py`),
nichts an der echten Anlage. 29 Ansichten der Verwaltungssicht, Anmeldung, Kiosk und Kiosk-Panel, je
1280×800 und 390×844 (grober Zeiger), hell und dunkel.

Nicht geprüft: Wohnungssicht (Bewohner), Einrichtung, Raumansicht „Technik“, Dialoge, Lade- und
Fehlerzustände, Tastatur und Screenreader. Dunkel wurde stichprobenweise angesehen (Übersichtsblätter),
nicht jedes Bild einzeln; die Befunde sind in beiden Farbschemata gleich.

Bilder liegen in `docs/ux/bilder/`.

## Befunde, nach Priorität

| Nr | Schwere | Ort | Beobachtung | Bild | Stand |
|---|---|---|---|---|---|
| U1 | Hoch | Kiosk, Raumkachel | „Übersteuert bis 07:37“, obwohl die Übersteuerung erst drei Tage später endet; der Tag fehlt. Die Raumseite nennt ihn. | `u1-kiosk-vorher.png`, `u1-kiosk-nachher.png` | behoben |
| U2 | Hoch | 390 px, Personen & Rechte | Die Reiter „Gruppen und Rechte“ und „Übersichten“ laufen ineinander. | `u2-reiter-vorher.png`, `u2-reiter-nachher.png` | behoben |
| U3 | Hoch | Touch-Geräte, alle Schalter (Meldungen, Sonnenabsenkung) | Schalter sind hochkant und verformt; Ein und Aus sind kaum zu erkennen. | `u3-schalter-vorher.png`, `u3-schalter-nachher.png` | behoben |
| U4 | Mittel | 390 px, Anlagenbild | Das Diagramm ist abgeschnitten: nur der Fühler ist zu sehen, Raum und Aktor fehlen im ersten Blick. | `u4-anlagenbild-390.png` | offen |
| U5 | Mittel | Verbindungen | Statusabzeichen auf Englisch („off“, „running“). | `u5-verbindungen.png` | behoben |
| U6 | Mittel | Urlaub & Abwesenheit | Datum als Rohwert („2026-12-12 bis 2026-12-18“), sonst überall deutsch. | `u6-urlaub.png` | behoben |
| U7 | Mittel | Bediengeräte | Technische Namen als Überschrift („occupied_heating_setpoint · numeric“), Grenzen als „5.0000 bis 30.0000“. | `u7-bediengeraete.png` | offen |
| U8 | Nit | Räume | „Sortierwert 0 ·Automatik“: Leerzeichen fehlt; „Sortierwert“ hilft in der Liste niemandem. | `u8-raeume.png` | behoben |
| U9 | Nit | 1280 px, Wochenpläne | Kurze Abschnitte zeigen nur „N..“ statt Modus oder Temperatur. | `u9-wochenplan.png` | offen |

Hell/dunkel: keine eigenen Befunde in den angesehenen Blättern. Kein waagerechtes Scrollen der Seite in
einer der Ansichten (gemessen: `scrollWidth` ≤ Fensterbreite).

## Behobene Punkte, Tests

- U8: `browser_tests/test_rooms_list_actions.py` (Hauptaktion, Menü per Tastatur, ohne Verwaltungsrecht).
- U1: `frontend/tests/gap-kiosk.test.ts` „Endet die Übersteuerung an einem anderen Tag, steht der Tag dabei“.
  Gleiche Formatierung wie die Raumseite (`formatInstant`), deshalb steht jetzt auch „Uhr“ dabei.
- U2: `browser_tests/test_ux_mobile.py::test_people_tabs_do_not_overlap_on_a_phone`.
- U3: `browser_tests/test_ux_mobile.py::test_switches_keep_their_shape_on_touch_devices`.
  Die 44-px-Trefferfläche bleibt über das `::after` erhalten (`styles/touch.css`).
- U5: Wortliste `connectionState()` in `frontend/src/lib/status-words.ts` (aus dem Matter-Abschnitt
  dorthin verlegt); `browser_tests/test_ux_texts.py::test_connection_badges_are_german`, Wort und Farbe je Zustand in
  `::test_connection_states_show_word_and_colour`.
- U6: `formatIsoDay` (bisher `formatWearDay`);
  `browser_tests/test_ux_texts.py::test_vacation_dates_are_german`.
- Bilder U5/U6: `u5-verbindungen-*` und `u6-urlaub-*` (je Bild vorher neben nachher, 390 und 1280 px, hell und dunkel).

## Nebenbefund (kein UX-Befund)

`browser_tests/test_display_channel.py::test_sensor_feeds_the_eink_display_from_the_device_map` ist
wackelig: auf `origin/main` ohne diese Änderung in 3 von 4 Läufen rot, wechselnde Varianten.

## Zustände: U14, U16, U20, U22 (Karten 512B7532, 38198D2D, 8DD3C1C3, 012DCF74)

Gemeinsame Bausteine statt vier Einzellösungen (`components/states/`, `lib/states.ts`, `docs/entscheidungen.md`).
Bilder je vorher | nachher, 390 und 1280 px, hell und dunkel: `u14-wochenplaene-*`, `u14-verlauf-*`,
`u14-naechster-schritt-*`, `u16-laden-*`, `u20-fehlertext-*`, `u22-geraete-fehler-*`, `u22-nach-erneut-versuchen-*`.

- U14: `browser_tests/test_ux_states.py::test_empty_plant_*`, `frontend/tests/states.test.ts` (Texte, Knopf nur mit Zugang zur Raumliste).
- U16: `::test_loading_state_has_a_page_frame`.
- U20: `states.test.ts` (API-Client und Kiosk-Client, Standardsätze auch im JSON).
- U22: `::test_server_error_on_devices_is_german_and_retryable` (Geräteliste, Anlagenbild); Datenfluss gleicher Baustein.
