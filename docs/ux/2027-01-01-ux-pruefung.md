# UX-Prüfung der Oberfläche, 2027-01-01 (Karte 6172FE77)

Lokale Instanz mit erfundenen Daten, Chromium: Rechner 1280×800, Handy 390×844, hell und dunkel, dazu Kiosk und
eine Tablet-Stichprobe (820 px). Keine Heizung, kein Live-System, kein Deploy. Die Punkte F1–F8 vom 16.12. sind
erledigt. Überblick ohne Befund: kein waagerechtes Scrollen, keine Programmfehler in der Konsole, keine
unbeschrifteten Felder auf neun geprüften Seiten.

## Alle Seiten

- Rechner hell: [1](bilder/2027-01-01/seiten-rechner-hell-1.jpg), [2](bilder/2027-01-01/seiten-rechner-hell-2.jpg),
  [3](bilder/2027-01-01/seiten-rechner-hell-3.jpg)
- Handy hell: [1](bilder/2027-01-01/seiten-handy-hell-1.jpg), [2](bilder/2027-01-01/seiten-handy-hell-2.jpg),
  [3](bilder/2027-01-01/seiten-handy-hell-3.jpg)
- Rechner dunkel: [1](bilder/2027-01-01/seiten-rechner-dunkel-1.jpg), [2](bilder/2027-01-01/seiten-rechner-dunkel-2.jpg)
- Handy dunkel: [1](bilder/2027-01-01/seiten-handy-dunkel-1.jpg), [2](bilder/2027-01-01/seiten-handy-dunkel-2.jpg)
- [Laden, Ladefehler, Rückfrage](bilder/2027-01-01/zustaende.jpg), [Tablet](bilder/2027-01-01/tablet.jpg)

## Behoben (mit Test)

1. „gültig bis unbegrenzt“ bei API-Tokens und Kiosk-Zugängen heißt „gültig unbegrenzt“.
   [Bild](bilder/2027-01-01/behoben-1-gueltig-unbegrenzt.jpg)
2. Regelvorgaben: „Schattenentscheidungen aufbewahren“ heißt „Regelentscheidungen aufbewahren“, auch im Glossar.
   [Bild](bilder/2027-01-01/behoben-2-regelentscheidungen.jpg)
3. Scheiterte nur das Laden einer Seite, stand da, es sei unklar, ob die Änderung angekommen ist. Jetzt: „Es wurde
   nichts geändert.“ Betrifft alle Seiten mit diesem Ladeweg und die Zeit-Seiten.
   [Bild](bilder/2027-01-01/behoben-3-ladefehler.jpg)

## Offen: Vorschläge für Karten

**K1 (Mittel): Ohne Verbindung zu Geräten steht die Anlage als „Reserve“ da.**
Ohne MQTT, Meross und externes Zigbee2MQTT läuft die Regelschleife nie (`_shadow_loop_needed`) und übernimmt nie
die Führung. Nach der Übernahmefrist heißt es „Nein, in Bereitschaft – wartet als Reserve“. Erwartet: ein Satz, dass
noch keine Geräteverbindung eingerichtet ist, mit dem Weg dorthin.
[Bild](bilder/2027-01-01/karte-1-reserve-ohne-verbindung.jpg)

**K2 (Mittel): „Zone“ statt „Raum“ in der Oberfläche.**
Auswahl „Sollwert der Zone“ bei Bediengeräten (Datenbankwert, braucht eine Datenmigration), Texte im
Änderungsprotokoll, Meldungen in Zuordnung und Datenfluss. Dabei auch „LQI, aber keinen RSSI-Wert“ auf der
Zigbee-Seite in Alltagssprache.
[Bild 1](bilder/2027-01-01/karte-2a-zone-statt-raum.jpg), [Bild 2](bilder/2027-01-01/karte-2b-zone-im-protokoll.jpg)

**K3 (Klein): Verlauf am Handy.**
Der erste Bildschirm zeigt kein Diagramm (Werte untereinander, Vergrößern-Symbol allein in einer Zeile); die
Heizzeit-Balken haben keine Tagesbeschriftung.
[Bild](bilder/2027-01-01/karte-3-verlauf-heizzeit.jpg)

**K4 (Klein): Ladefehler ohne Knopf.**
Die Meldung sagt „Versuche es erneut“, auf „API-Tokens“ gibt es dafür nur das Neuladen der ganzen Seite. Erwartet:
Knopf „Erneut versuchen“ an der Meldung, auf allen Seiten gleich.
[Bild](bilder/2027-01-01/behoben-3-ladefehler.jpg)

## Kein Befund (Eigenheit der Testdaten oder des Prüfbrowsers)

Kiosk-Zugang „Räume: —“, schraffierter Verlauf, „Löschen“ für Mieter, Datumsfelder als MM/TT/JJJJ.

## Nicht geprüft

Bedienung nur mit Tastatur, Screenreader, echtes Gerät, Reiter „Datenfluss“, die meisten Dialoge, Trefferflächen,
200 % Schrift (zuletzt mit Karte 404D31D2). Laden und Ladefehler nur auf „API-Tokens“, Tablet nur stichprobenhaft,
leere neue Anlage nur die Einrichtungsseite.
