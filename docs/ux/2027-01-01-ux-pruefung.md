# UX-Prüfung der Oberfläche, 2027-01-01 (Karte 6172FE77)

Lokale Instanz mit erfundenen Daten, Chromium: Rechner 1280×800, Handy 390×844 und Tablet 820×1180, je hell und
dunkel: alle Seiten und Reiter (auch „Datenfluss“ und „Technik“) für Verwaltung und Bewohner, Wandtablett als
„Panel“ und „Tafel“, Anmeldung und Ersteinrichtung. Keine Heizung, kein Live-System, kein Deploy. Die Punkte F1–F8
vom 16.12. sind erledigt. Ohne Befund: kein waagerechtes Scrollen, keine Programmfehler in der Konsole, keine
unbeschrifteten Felder auf neun geprüften Seiten.

## Alle Seiten

- Rechner hell: [1](bilder/2027-01-01/seiten-rechner-hell-1.jpg), [2](bilder/2027-01-01/seiten-rechner-hell-2.jpg), [3](bilder/2027-01-01/seiten-rechner-hell-3.jpg)
- Rechner dunkel: [1](bilder/2027-01-01/seiten-rechner-dunkel-1.jpg), [2](bilder/2027-01-01/seiten-rechner-dunkel-2.jpg), [3](bilder/2027-01-01/seiten-rechner-dunkel-3.jpg)
- Handy hell: [1](bilder/2027-01-01/seiten-handy-hell-1.jpg), [2](bilder/2027-01-01/seiten-handy-hell-2.jpg), [3](bilder/2027-01-01/seiten-handy-hell-3.jpg), [4](bilder/2027-01-01/seiten-handy-hell-4.jpg)
- Handy dunkel: [1](bilder/2027-01-01/seiten-handy-dunkel-1.jpg), [2](bilder/2027-01-01/seiten-handy-dunkel-2.jpg), [3](bilder/2027-01-01/seiten-handy-dunkel-3.jpg), [4](bilder/2027-01-01/seiten-handy-dunkel-4.jpg)
- Tablet hell: [1](bilder/2027-01-01/seiten-tablet-hell-1.jpg), [2](bilder/2027-01-01/seiten-tablet-hell-2.jpg), [3](bilder/2027-01-01/seiten-tablet-hell-3.jpg)
- Tablet dunkel: [1](bilder/2027-01-01/seiten-tablet-dunkel-1.jpg), [2](bilder/2027-01-01/seiten-tablet-dunkel-2.jpg), [3](bilder/2027-01-01/seiten-tablet-dunkel-3.jpg)
- [Laden, Ladefehler, Rückfrage](bilder/2027-01-01/zustaende.jpg)

## Behoben (mit Test)

1. „gültig bis unbegrenzt“ bei API-Tokens und Kiosk-Zugängen heißt „gültig unbegrenzt“.
   [Bild](bilder/2027-01-01/behoben-1-gueltig-unbegrenzt.jpg)
2. Regelvorgaben: „Schattenentscheidungen aufbewahren“ heißt „Regelentscheidungen aufbewahren“, auch im Glossar.
   [Bild](bilder/2027-01-01/behoben-2-regelentscheidungen.jpg)
3. Scheiterte nur das Laden einer Seite, stand da, es sei unklar, ob die Änderung angekommen ist. Jetzt: „Es wurde
   nichts geändert.“ Ein Browsertest lädt dafür jede Seite und jeden Reiter mit gekappter Datenverbindung.
   [API-Tokens](bilder/2027-01-01/behoben-3-ladefehler.jpg),
   [Regelvorgaben](bilder/2027-01-01/behoben-3b-ladefehler-einstellungen.jpg)

## Offen: Vorschläge für Karten

**K1 (Mittel): Ohne Verbindung zu Geräten steht die Anlage als „Reserve“ da.**
Ohne MQTT, Meross und externes Zigbee2MQTT läuft die Regelschleife nie (`_shadow_loop_needed`) und übernimmt nie
die Führung. Nach der Übernahmefrist heißt es „Nein, in Bereitschaft – wartet als Reserve“. Erwartet: ein Satz, dass
noch keine Geräteverbindung eingerichtet ist, mit dem Weg dorthin.
[Bild](bilder/2027-01-01/karte-1-reserve-ohne-verbindung.jpg)

**K2 (Mittel): Wortlaut in der Oberfläche („Zone“, gemischte Anrede).**
Auswahl „Sollwert der Zone“ bei Bediengeräten (Datenbankwert, braucht eine Datenmigration), Texte im
Änderungsprotokoll, Meldungen in Zuordnung und Datenfluss („Zone Bad“). Rund 40 Servertexte siezen, die übrige
Oberfläche duzt („legen Sie sie bei Bedarf neu an“; `change_log.py`, `mapping_map.py`, `ui_api_access.py`, die
Gerätekarte, dieselben Sätze im Rust-Port). Dazu „LQI, aber keinen RSSI-Wert“ auf der Zigbee-Seite in
Alltagssprache und der am Handy abgeschnittene Gruppenname unter „Personen & Rechte“.
[Bild 1](bilder/2027-01-01/karte-2a-zone-statt-raum.jpg), [Bild 2](bilder/2027-01-01/karte-2b-zone-im-protokoll.jpg)

**K3 (Klein): Verlauf am Handy.**
Der erste Bildschirm zeigt kein Diagramm (Werte untereinander, Vergrößern-Symbol allein in einer Zeile); die
Heizzeit-Balken haben keine Tagesbeschriftung.
[Bild](bilder/2027-01-01/karte-3-verlauf-heizzeit.jpg)

**K4 (Klein): Laden und Ladefehler.**
Die Meldung sagt „Versuche es erneut“, auf „API-Tokens“ gibt es dafür nur das Neuladen der ganzen Seite. Erwartet:
Knopf „Erneut versuchen“ an der Meldung, auf allen Seiten gleich. Beim Laden steht an vielen Stellen nur
„Wird geladen …“ statt eines Platzhalters in der Form des Inhalts ([Bild](bilder/2027-01-01/zustaende.jpg)).
[Bild](bilder/2027-01-01/behoben-3-ladefehler.jpg)

## Kein Befund (Eigenheit der Testdaten oder des Prüfbrowsers)

Kiosk-Zugang „Räume: —“, schraffierter Verlauf, „Löschen“ für Mieter, Datumsfelder als MM/TT/JJJJ.

## Nicht geprüft

Bedienung nur mit Tastatur, Screenreader, echtes Gerät, Trefferflächen, 200 % Schrift (zuletzt mit Karte 404D31D2),
die meisten Dialoge. Von jeder Seite zeigen die Bögen nur den oberen Ausschnitt. Laden nur auf „API-Tokens“; der
Ladefehler ist im Bild nur auf „API-Tokens“ und „Regelvorgaben“ angesehen, sonst per Test geprüft. Leere neue Anlage
nur als Einrichtungsseite.
