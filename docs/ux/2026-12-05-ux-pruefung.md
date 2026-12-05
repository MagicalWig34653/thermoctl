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
| U4 | Mittel | 390 px, Anlagenbild | Das Diagramm ist abgeschnitten: nur der Fühler ist zu sehen, Raum und Aktor fehlen im ersten Blick. | `u4-anlagenbild-390.png` | behoben |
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
- U4: `browser_tests/test_ux_mobile.py::test_plant_diagram_is_fully_visible_on_a_phone`.
- U10 (nachträglich als Karte 01A55B92, gleiche Seite: Brückenstatus sah wie ein Knopf aus, die
  gewählte Darstellung war nur an der Füllung zu erkennen), behoben:
  `browser_tests/test_ux_mobile.py::test_plant_hint_is_not_a_button_and_the_active_switch_is_marked`.

## Nebenbefund (kein UX-Befund)

`browser_tests/test_display_channel.py::test_sensor_feeds_the_eink_display_from_the_device_map` ist
wackelig: auf `origin/main` ohne diese Änderung in 3 von 4 Läufen rot, wechselnde Varianten.
