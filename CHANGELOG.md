# Änderungen

Alle nennenswerten Änderungen an `thermoctl`, neueste zuerst. Das Format folgt lose
[Keep a Changelog](https://keepachangelog.com/de/1.1.0/), die Versionen
[semantischer Versionierung](https://semver.org/lang/de/).

Der Stand im Einzelnen — was gebaut ist, was an der echten Anlage noch aussteht und warum
etwas so entschieden wurde — steht in [docs/STATUS.md](docs/STATUS.md).

---

## Unveröffentlicht

**Beim Upgrade:**

- Add-on mit MariaDB: Das Datenbank-Passwort in den Add-on-Optionen gilt genau so, wie es dort steht. Wer
  Sonderzeichen von Hand umgeschrieben hat (`%40` statt `@`), trägt das echte Passwort ein.
- Befehle über MQTT ohne retain-Flag senden ([docs/mqtt.md](docs/mqtt.md)).
- Wasserzähler: Den Verbrauch sieht nach dem Upgrade niemand, bis jemand unter „Personen & Rechte“ das Recht
  `meter.read` vergibt. `meter.manage` bekommen die Gruppen, die Geräte anlagenweit verwalten.

### Neu

- Wasserzähler über REST und MCP: übernehmen, tauschen, entfernen, Verbrauch lesen, Dauerlauf bestätigen
  ([docs/api.md](docs/api.md#wasserzähler)). In der Oberfläche unter
  „Geräte → Zähler“ ([docs/bedienung.md](docs/bedienung.md#wasserzähler)); eine Seite für den Verbrauch folgt.

### Geändert

- **Wörter:** „scharf“, „Trockenlauf“ und „Festtakt“ heißen überall „eingeschaltet“, „nur zur Probe“ und „fester
  Rhythmus“. In Home Assistant heißt die Entität jetzt „Regelung eingeschaltet“ (die Kennung bleibt).
- **Konto sperren** beendet jetzt auch alle Sitzungen und entfernt die Passkeys des Kontos dauerhaft. Nach dem
  Entsperren meldet sich die Person mit dem Passwort an und richtet Passkeys neu ein. Sperren und Entsperren geht nur
  bei Konten, die nicht mehr Rechte haben als man selbst.
- **REST, Fühler einer Zone:** Wer `temperature_source_device_ids` ändert, braucht zusätzlich `device.manage`.
  Bestehende Token ohne dieses Recht bekommen dafür `403`; alles andere an der Zone bleibt mit `zone.manage` änderbar.

### Verbessert

- Oberfläche: Zugänge ohne Ablauf heißen „gültig unbegrenzt“, die Aufbewahrung „Regelentscheidungen aufbewahren“,
  und ein gescheitertes Laden behauptet nicht mehr, es sei eine Änderung offen.

- Die Oberfläche spricht Alltagssprache statt Systemnamen; Dauern haben eine wählbare Einheit.
- Gerätekarte und Anlagenbild zeigen nur noch. Zugeordnet wird unter „Geräte & Zuordnung“, Displays bekommen
  ihre Quelle unter „Bediengeräte“. Am Handy erscheint zuerst die Liste.

- Verständliche Wörter statt Systemnamen auf „Verbindungen“ und „Verbund“; neue Räume brauchen nur den Anzeigenamen.
- Regelvorgaben: Dauern mit Einheit, ein Schalter statt 1/0, Zeitzone aus einer Liste. Sonnenabsenkung: Standort des
  Geräts übernehmen.
- Kein zweites Feld „zwei Zeiten“ im Wochenplan und keine zweite Matter-Karte.
- Pflege an Kontenverwaltung, Geräteanbindung und Schnittstellen.

### Behoben

- Wurde eine Gruppe oder ein Konto in dem Moment gelöscht, in dem jemand anderes es änderte, endete die Änderung
  mit einem Serverfehler. Jetzt kommt der Hinweis, dass gleichzeitig geändert wurde.
- „Betrieb & Freigaben“ zeigt den vorgeschlagenen Ausgleichswert mit deutschem Komma und zwei Nachkommastellen; REST und
  MCP liefern denselben Text (`suggested_offset_text`). Die Zahlenfelder daneben bleiben unverändert.
- **Plus/Minus bei gespeicherten 0 °C Frostschutz:** Der Schritt geht vom angezeigten Wert aus (16,0 → 16,5) statt
  0,5 °C zu speichern.
- **Neuer Raum auf gespeicherten Übersichten:** Wer die Übersicht gespeichert hatte, sah später angelegte Räume dort
  nicht. Jetzt kommt beim Anlegen eine Raumkachel in den Raum-Abschnitt. Früher angelegte Räume werden nicht
  nachgetragen.
- **Geräte zuordnen:** Geräte aus Räumen, die man nicht sehen darf, lassen sich nicht mehr zuordnen.
- **Übersteuerung beenden** steht jetzt auch vom Wandtablett, über REST und über MQTT im Änderungsprotokoll.
- **Ereignisse:** Änderungsarten, Quelle, beendete Zeitpunkte und Temperaturen stehen in Alltagsschreibweise
  statt als interne Kürzel.

---

## 0.39.0 — 2026-12-25

**Beim Upgrade:** Die Migration `b7e2c4a91f63` legt beim Start fünf neue Tabellen für Wasserzähler an; bestehende
Daten bleiben unverändert.

### Neu

- **Wasserzähler, erste Bausteine:** thermoctl empfängt Zählerstände über MQTT, speichert sie und berechnet Tages- und
  Monatsverbräuche. Noch ohne Oberfläche, REST und MCP: Einen Zähler übernehmen kann man noch nicht.

### Verbessert

- **Gespeicherte 0 °C sichtbar:** Ein früher gespeicherter Frostschutz von 0 °C steht jetzt mit einem Hinweis auf der
  Raumseite, in REST und MCP.

### Behoben

- **0 °C als Frostschutz:** Die Heizung behandelte 0 teils als „nicht eingestellt“ und hielt dann 16 °C. Der Wert wird
  jetzt mit einem Hinweis abgelehnt (Oberfläche, REST, Wandtablett, Home Assistant). Eine schon gespeicherte 0 bleibt
  stehen.
- **Notbetrieb, wenn auch der Ersatzfühler ausfällt:** Fiel der Ersatzfühler aus, während der wiedergekehrte Raumfühler
  noch geprüft wurde, blieb die Heizung bis zum Ende der Prüfung aus. Jetzt läuft sie in dieser Zeit in den festen
  Ein- und Aus-Zeiten des Notbetriebs (beginnend mit der Aus-Zeit), Thermostate bekommen den Notsollwert.
- **Ventile bei Fühlerausfall:** Solange ein Raum nach der Messung seines Thermostats regelt, schickt thermoctl diesem
  keine Raumtemperatur mehr. Sonst galt die Messung kurz darauf als unbrauchbar.
  Danach und nach einem Notbetrieb bekommen Ventile, die nur die Raumtemperatur erhalten, sie einmal erneut.
- **Tasten:** Führt ein Tastendruck auf einen unzulässigen Sollwert, gehen die Messwerte derselben Nachricht nicht mehr
  verloren.
- **Rechte-Überschrift „Geräte“:** Zustimmungsseite und Rechteverwaltung zeigten „Geraete“.

---

## 0.38.1 — 2026-12-24

**Beim Upgrade:** Keine Schemaänderung; die leere Migration `6a1e4c9d7b35` läuft beim Start von selbst.

### Behoben

- **Meross-Fehlermeldung nennt den Ort:** Bei einem Fehler sagt die Meross-Kachel, dass du die Kontoangaben im
  Abschnitt „Meross-Konto“ unter den Verbindungen änderst; vorher stand dort nur „hier“.

---

## 0.38.0 — 2026-12-20

**Beim Upgrade:** Neue Migration `d3a9f1c7b5e2` (drei optionale Spalten), sie läuft beim Start von selbst. Sonst ist
nichts zu tun: Ein Meross-Konto aus `THERMOCTL_MEROSS_*` bzw. aus den Add-on-Optionen gilt weiter.

### Neu

- **Meross-Konto in der Oberfläche:** E-Mail, Passwort und Adresse unter „System & Betrieb → Verbindungen“
  setzen, ändern und löschen; das Passwort wird nie angezeigt. Ein geändertes Konto gilt ohne Neustart. Die
  Variablen `THERMOCTL_MEROSS_*` sind nur noch der Startwert.

### Verbessert

- **Meross-Anmeldung nachvollziehbar:** Formular und Kachel zeigen den letzten Versuch mit Uhrzeit; bei einer
  Ablehnung steht dort, was zu prüfen ist. Der Knopf „Zum Meross-Konto“ führt auch am Telefon direkt zum Formular.
- **Übersicht am Telefon umsortieren:** Im Anpassen-Modus steht die Reihenfolge der Abschnitte als kurze Liste
  mit Pfeilen neben „Speichern“; bisher lagen die Pfeile nur an den Überschriften, mehrere Bildschirme weit unten.
  Die Anordnung gilt je Benutzer auf allen Geräten.

### Behoben

- **Anpassen-Modus: Rückfragen und Fehler bleiben sichtbar:** Sie stehen direkt unter den Knöpfen und werden ins
  Bild geholt; am Telefon lagen sie sonst unter dem Bildrand.
- **Wandtablett im Notbetrieb:** Kacheln, Raumdialog und Tafel zeigen „—“ und „Kein aktueller Wert“ statt der
  letzten, veralteten Temperatur.

---

## 0.37.0 — 2026-12-18

**Beim Upgrade:** Die vier Variablen `THERMOCTL_DB_POOL_SIZE`, `_MAX_OVERFLOW`, `_POOL_TIMEOUT` und `_POOL_RECYCLE`
können aus `.env` bzw. dem `env`-Feld des Add-ons weg (siehe unten). Sonst ist nichts zu tun. Eine leere
Markierungsmigration (`8d5ea2859b7d`) kennzeichnet diese Freigabe; am Schema ändert sich nichts.

- **Verschleiß:** Beim Laden stehen Platzhalter in der Form der Karten bzw. der Tabelle; gekürzte Einträge in „Heute
  relevant“ zeigen den vollen Text beim Darüberfahren, und die Pfeile bleiben in der Kachel.
- **Relaisverschleiß am Handy:** Unter 1024 px steht je Gerät eine Karte mit allen Werten statt der abgeschnittenen
  Tabelle.
- **Meldungen:** Schlägt die Testmeldung oder ein Versand fehl, steht der Grund auf Deutsch mit nächstem Schritt da
  (der technische Text steht im Protokoll). „Token entfernen“ fragt vorher nach. Wohin die Meldungen gehen,
  heißt überall „Adresse“ (statt „Empfänger“ und „Webhook“).
- **Am Handy:** Der Datenfluss beginnt mit der Liste, die Erklärung im Verlauf ist eingeklappt, „Urlaub geplant“ ist
  so klein wie am Desktop. In Listen fehlt das Leerzeichen vor dem Punkt nicht mehr.
- **Verbindungspool fest eingestellt:** Die vier `THERMOCTL_DB_POOL_*`-Variablen gibt es nicht mehr; es gelten die
  bisherigen Vorgaben (10, 20, 30 s, 1800 s). Wer eine davon gesetzt hat: Sie wird ohne Fehlermeldung ignoriert.
- **Aufgeräumt und Abhängigkeiten:** Eine Löschschleife in der Aufbewahrung und je eine Stelle für die Helfer der
  Oberfläche, Verhalten unverändert. Vite 8.4.4 (nur Bau der Oberfläche).

---

## 0.36.0 — 2026-12-17

Aufräum- und Absicherungsfreigabe; an der Bedienung ändert sich nichts.

**Beim Upgrade:** Nichts zu tun. Eine leere Markierungsmigration (`f3a8c6d2b714`) kennzeichnet diese Freigabe; am
Schema ändert sich nichts, keine neuen Einstellungen.

- **Anzeige der Version:** Das Abbild meldet in `/healthz` die Version, unter der es getaggt ist (0.35.0 nannte sich
  dort noch 0.34.0). Der Freigabe-Wächter hält einen Tag an, der nicht zur Version der Anwendung passt.
- **Weniger Doppelcode:** Die Raumsuche („unbekannt = nicht sichtbar“) und der Zugriff auf die Einstellungszeile
  stehen je einmal in der Domäne, REST, Oberfläche, Wandtablett und MCP benutzen dieselbe Regel; die Antworten und
  Fehlermeldungen bleiben, wie sie waren.
- **Altlasten entfernt:** Die Leser für Altsystem-Daten und mehrere nur von Tests benutzte Funktionen sind gelöscht.
- **Schichtung abgesichert:** Ein Test hält fest, dass die Domäne nicht aus den Adaptern importiert (auch
  `from thermoctl import …` und relative Importe).
- **Add-on nachziehen:** Das Werkzeug zum Nachziehen des Add-on-Repositorys findet `pruefe-konfiguration.py` auch bei
  relativem Pfad und schreibt je übersprungener Version einen CHANGELOG-Abschnitt.
- **Dokumentation:** Konzept für den Zigbee-Dongle am Gateway (Technikerfenster statt WireGuard am Dongle), Pflege-Runde
  vom 15.12., Vorher/Nachher-Tafeln zum Kontrast.

---

## 0.35.0 — 2026-12-15

Das veröffentlichte Abbild `0.35.0` nennt sich in `/healthz` noch `0.34.0`; die Version wurde erst nach dem Tag
angehoben.

**Beim Upgrade:** Zwei Datenbankmigrationen, beide nur ergänzend (`e1b7c93a5d20`: eine Spalte für die
IEEE-Adresse; `b8d2f4a6c1e9`: zwei Spalten für den Meldungsempfänger). Keine neuen Pflichteinstellungen.

- **Zigbee-Geräte** werden an der IEEE-Adresse erkannt: Umbenennen in Zigbee2MQTT behält Gerät, Raumrolle, Kanäle
  und Verlauf. Am echten Sonoff-Display noch nicht geprüft.
- **Gelöschte Räume** werden auch nach Ausfall oder Neustart bei Home Assistant abgemeldet.
- **Empfänger der Störungsmeldungen in der Oberfläche:** „System & Betrieb → Meldungen“ setzt, ändert und löscht
  Webhook-Adresse und Token; beide werden nie wieder vollständig angezeigt. **Beim Upgrade:** Nichts zu tun.
  `THERMOCTL_NOTIFY_WEBHOOK(_TOKEN)` bzw. die Add-on-Optionen `notify_webhook(_token)` sind jetzt nur noch der
  Startwert; sobald in der Oberfläche gespeichert oder gelöscht wurde, gilt das dort Gespeicherte. Die Werte liegen
  dann in der Datenbank (und in deren Backup). Neue Migration (zwei Spalten, nur ergänzend).
- **MQTT-Befehle bei belegter Datenbank:** Ein Befehl (Home Assistant, Matter-Bridge), der auf eine gerade belegte
  Datenbank trifft, wird einmal wiederholt statt verworfen. Gleiches doppelt angelegt gibt auch unter SQLite den
  Hinweis „gleichzeitig geändert“ statt eines Serverfehlers.
- **Erstinstallation:** Die nach Anleitung ausgefüllte `.env.example` startet wieder (vorher 12 Fehler, weil
  Kommentare als Werte ankamen). Eine ältere `.env` mit Zeilen wie `NAME=   # Kommentar` hat dasselbe Problem.

## 0.34.0 — 2026-12-13

- **Gerätekarte am Handy, Startansicht:** Die Karte liegt ganz im ersten Bildschirm, Suche und Legende stehen
  hinter „Mehr“, der Bedienhinweis unter der Karte. Fühler- und Raumspalte stehen ganz im Bild, die dritte Spalte
  erreicht man per Wischen; gemerkte Positionen stehen auf Handy und PC an derselben Stelle.
- **Gerätekarte, Treffflächen am Touch:** „Einklappen“, Verschiebegriff und Verbindungslinien sind in jedem
  Maßstab mindestens 24 px groß, Anschlusspunkte ab 45 %; verkleinert vergrößert ein Antippen zuerst. Wischen auf
  einer Linie verschiebt die Karte.
- **Bediengeräte, „Nicht belegt“:** Ohne gespeicherten Kanal steht die Verwendung auf „Nicht belegt“; Speichern
  bleibt gesperrt, bis eine Verwendung gewählt ist, und darunter steht, was fehlt. An einem gespeicherten Kanal
  entfernt „Nicht belegt“ plus „Speichern“ die Belegung (mit Rückfrage).
- **Wochenplan am Handy:** „Neue Zeit anlegen“ steht direkt unter dem Wochenraster.
- **Gesperrte Knöpfe lesbar:** Deaktivierte Primärknöpfe haben mindestens 4,5:1 Kontrast.
- **Beim Upgrade:** Eine leere Markierungsmigration kennzeichnet diese Freigabe; am Schema ändert sich nichts.

---

## 0.33.0 — 2026-12-12

- **Verlauf, Hilfe an „Geplanter Sollwert“:** Das „?“ erklärt den Wert jetzt auch bei Übersteuerung, Urlaub
  und „Aus“ richtig. In der Wohnungssicht heißt die Hilfe wie der Wert daneben („Zielwert“). Passen die
  Datenreihen nicht ins Fenster, führt „Weitere Datenreihen“ zu den übrigen.
- **Regelvorgaben: „Erneut versuchen“ funktioniert wieder:** Schlug das Laden fehl, erschien das Formular
  nach dem erneuten Versuch gar nicht. Sonnenabsenkung, Außenfühler und Meldungen waren nicht betroffen.
- **Kiosk ohne Verbindung:** Bei einer laufenden Übersteuerung steht der Tag jetzt immer dabei, damit ein
  stehengebliebener Stand von gestern nicht wie heute aussieht.
- **Kiosk, Raumdialog ohne Verbindung:** Auch der geöffnete Raum zeigt jetzt „Keine Verbindung“ und sperrt das
  Bedienen. Hat der Ausfall vor heute begonnen, steht der Tag dabei.
- **Handy: nichts springt mehr beim Laden (U34):** Auf den 11 Seiten, die am Handy über CLS 0,1 lagen, sind es
  jetzt weniger als 0,06. Die Fußzeile erscheint erst nach dem Laden, der Verlauf reserviert Platz fürs Diagramm.
- **Schalter „Aus“ im hellen Modus erkennbar (U24):** Die ausgeschaltete Spur ist deutlich grau; im
  Kiosk-Dialog steht „Aus“ bzw. „Ein“ daneben.
- **Verlauf, „Geplanter Sollwert“:** Die Datenreihe nennt alle Quellen statt nur den Wochenplan.
- **Beim Upgrade:** Eine leere Markierungsmigration kennzeichnet diese Freigabe; am Schema ändert sich nichts.

---

## 0.32.0 — 2026-12-08

- **Panel und Kiosk in „Aus“ und Notbetrieb, Verhalten ändert sich:** Ein Raum in „Aus“ oder im Notbetrieb
  nimmt von außen (Kiosk, Wandgerät, MQTT) keinen Sollwert, keinen Boost und keine Modus-Temperatur mehr an;
  der Kiosk sagt, warum.
- **Anmeldung und Raumseite:** Nach einem falschen Passwort steht der Cursor wieder im Passwortfeld. Die
  Raumseite hat schon beim Laden eine Überschrift, und das Menü markiert dort nicht mehr die Startseite.
- **Fehler und Laden in Alltagssprache:** Unlesbare Antworten und Startfehler heißen nicht mehr wie
  Technikmeldungen, die Geräte-Seiten bieten „Erneut versuchen“, und nach einem Speichern mit unklarem Ausgang
  sagt die Oberfläche das und liest neu.
- **Ruhigeres Laden:** Verlauf und Verbindungen springen beim Laden nicht mehr.
- **Notbetrieb und leere Anlage:** Hinter „—“ steht keine Einheit mehr; ohne Räume behauptet die Oberfläche
  vor der Antwort nichts über fehlende Rechte.
- **Barrierefreiheit:** Hilfe-Knöpfe stehen neben den Überschriften, gleich lautende Knöpfe nennen dem
  Screenreader ihr Ziel, Akzentfarben heben sich im Dunkeln deutlicher ab.
- **Seiten laden auch bei belegter SQLite-Datei;** Datenbankarbeit im Hintergrund blockiert den Dienst nicht
  mehr. **Beim Upgrade:** SQLite-Dateien laufen jetzt einheitlich im WAL-Betrieb mit `synchronous=FULL`.
- **Beim Upgrade:** Eine leere Markierungsmigration kennzeichnet diese Freigabe; am Schema ändert sich nichts.
- **Anlagenbild am Handy:** Fühler, Raum und Aktor stehen bei schmaler Fläche untereinander statt
  rechts außer Sicht. Der Brückenstatus ist ein Hinweis statt einer Pille, und die gewählte
  Darstellung (Diagramm/Liste) trägt Haken und Rand.
- **Wochenplan:** Kurze Zeitbereiche zeigen statt „N..“ die Temperatur („17°“); keine Beschriftung wird mehr
  abgeschnitten, der Tooltip nennt auch die Temperatur.
- **Bediengeräte:** keine Typangaben wie „numeric“ mehr, Schrittweite mit Komma, mehr
  Gerätefelder mit Alltagsnamen.
  Der technische Feldname steht nur noch unter „Technische Details“; unbekannte Felder heißen
  „Weiteres Gerätefeld“; bei K steht „1 K = 1 °C Unterschied“.

## 0.31.0 — 2026-12-07

- **Deutsch statt Rohwerte:** Die Abzeichen unter „Verbindungen“ heißen „Läuft“, „Eingerichtet“,
  „Ausgeschaltet“ oder „Nicht bereit“ statt `running`/`off`, und der Anlagenurlaub zeigt
  `12.12.2026` statt `2026-12-12`.
- **Temperaturen je Modus:** Scheitert das Speichern teilweise, steht jetzt da, welcher Modus
  gespeichert wurde und welcher nicht; das ungültige Feld ist kräftiger umrandet. Serverfehler ohne
  Meldung heißen nirgends mehr „Internal Server Error“.

## 0.30.0 — 2026-12-06

- **MCP für Mieter:** neue Vorauswahl „Mieter“ für Token und OAuth-Zustimmung; die Zustimmung
  sagt, dass der Dienst die abgefragten Daten erhält.
- **Verhalten ändert sich:** Ein Konto zu sperren widerruft jetzt dauerhaft seine API-/MCP-Token
  und OAuth-Zugänge (Kiosk bleibt). Nach dem Aktivieren neu ausstellen.
- **Bediengeräte, Verhalten ändert sich:** Werte aus Fühlern und Räumen (auch Ist- und
  Solltemperatur) gehen nicht mehr an Geräte mit Ventil, Stellantrieb oder Relais und nur noch in
  Felder passender Einheit. Bestehende solche Kanäle werden nicht mehr gesendet, bleiben aber
  gespeichert und sind auf „Bediengeräte“ gemeldet; dort stehen jetzt auch Kanäle ohne Gerät oder
  Feld. Bitte nach dem Update einmal ansehen.
- **Oberfläche am Handy und am Kiosk:** Schalter haben auf Touch-Geräten wieder ihre liegende Form,
  die Reiter unter „Personen & Rechte“ überlappen bei 390 px nicht mehr, und der Kiosk nennt bei einer
  Übersteuerung über den Tag hinaus auch den Tag („bis Di., 08.12., 07:37 Uhr“).
- **Stellprobe aus der Ferne:** `POST /api/v1/control-probe` schaltet einen Ein/Aus-Ausgang für
  höchstens 5 Minuten ein, danach regelt thermoctl wieder von selbst. Nur scharf, nicht im
  Notbetrieb, eine Probe zur Zeit mit 10 Minuten Pause, Mindestschaltdauern bleiben; Eintrag im
  Protokoll des Raums. Neues Recht `control.probe`; Gruppen mit „Globale Einstellungen ändern“
  erhalten es. Neue Tabelle `control_probe` (Migration nur ergänzend).
- **Übersicht und Raumseite aufgeräumt:** Im Standardlayout füllt „Anlagenstatus“ die Zeile unter den
  Kennzahlen (vorher halbe Breite mit leerem Platz daneben). „Temperaturen je Modus“ hat einen
  Speichern-Knopf für alle Modi statt einem je Modus; geänderte, noch nicht gespeicherte Felder sind
  markiert (ein ungültiges Feld bleibt rot umrandet); „Entfernen“ ist ein schlichter Link. Wer seine
  Übersicht schon angepasst hat, behält sein Layout.
- **E-Ink-Fühler als Anzeige (SONOFF SNZB-02UL):** In der Gerätekarte lässt sich ein Fühler oder die
  Raumtemperatur eines Raums an `remote_temperature` andocken; thermoctl schaltet die Fernanzeige ein
  (`remote_sensors_state`) und schickt den Wert erneut, wenn sich das schlafende Batteriegerät meldet.
  Auch die Luftfeuchtigkeit eines Fühlers lässt sich an die Feuchte-Anzeige (`remote_humidity`) andocken;
  die übrigen Felder des Geräts (Komfortgrenzen, Kalibrierung) sind als technisch markiert und mit
  Begründung gesperrt. Die Eingänge heißen „Anzeige: Temperatur“ und „Anzeige: Luftfeuchtigkeit“ (der
  Feldname nur noch mit „technische Werte zeigen“, jetzt auch in der Liste). Jede Anzeige-Verbindung
  sagt, ob der Wert angekommen ist („Angezeigt: 21,4 °C“, „Gesendet, vom Gerät noch nicht bestätigt“
  oder „Noch kein Wert der Quelle“). Nur am eigenen Zigbee2MQTT. **Beim Upgrade:** Eine Migration ergänzt die
  Kanalart „Luftfeuchtigkeit eines Geräts“ (nur eine neue Zeile).
  Gerätekarte und „Bediengeräte“ folgen derselben Regel: An einem Anzeigegerät nimmt die
  Temperatur-Anzeige einen Fühler, die Raumtemperatur oder den Sollwert, die Feuchte-Anzeige nur die
  Luftfeuchtigkeit eines Fühlers, und alle übrigen Felder sind Einstellungen des Geräts, die nur einen
  festen Wert annehmen (Meldung an beiden Stellen gleich). „Bediengeräte“ liefert dazu Beschriftung,
  erlaubte Quellen, Hinweis, Wertebereich in Worten („5 bis 95 %“) und den Stand der Anzeige.
  „Nicht gesendet“ nennt die Zone, in der das Gerät Aktor ist, und die Linie, die man trennen muss.
  Auf „Bediengeräte“ heißen die Felder wie in der Gerätekarte, die Quelle bietet nur Erlaubtes, und es
  erscheinen nur die Eingaben, die dazu passen (ein Zahlenfeld fragt nur eine Zahl, ein Feld mit
  Auswahlwerten bietet die Auswahl); unter jeder Anzeige steht ihr Stand – außer der Kanal liest eine
  Zone, die der Betrachter nicht sehen darf. In der Liste der Gerätekarte steht das Gerät in jeder
  Auswahl vorn, „passt nicht“ ganz am Anfang, und eine Linie, die hinter Kacheln lief, ist sichtbar.
  **Beim Upgrade:** Schon gespeicherte Kanäle, die die Regel jetzt ablehnen würde (etwa ein Fühler an
  einer Komfortgrenze), bleiben bestehen; erst beim Ändern greift die Prüfung.
- **Rechte „Betrieb der Anlage“:** Die Beschreibung sagt jetzt, dass das Recht für die
  Fernüberwachung nur liest und nichts ändert.
- **Betriebszustand für die Fernüberwachung:** `GET /api/v1/health` liefert Betriebsart, letzte
  Regelentscheidung, Zonen ohne Messwert, Zigbee-Bridge, Batterie, Funk und offene Störungen, keine
  Temperaturen. Neues Recht `health.read`; Gruppen mit „Globale Einstellungen ändern“ erhalten es.
- **Gateway-Datenpunkt** (`thermoctl datenpunkt`): Sicherung und Wiederherstellung rund um Updates,
  Bedienung in `docs/datenpunkt.md`. **Beim Upgrade zu beachten:** `thermoctl` startet den Dienst nur noch
  ohne Argumente oder mit `serve`; unbekannte Befehle, Optionen und zusätzliche Argumente enden mit Code 2.
- **Lesbarere Fehlertexte:** Rote Hinweise, Abzeichen und Knöpfe auf rötlichem Grund haben im hellen Schema einen
  dunkleren Rotton und erreichen damit den geforderten Kontrast (vorher knapp 4:1).
- **Rückfallprüfung in der CI (N−1):** Jede Änderung wird darauf geprüft, ob die vorige Freigabe noch
  mit der Datenbank läuft, die der neue Stand migriert hat (SQLite und MariaDB). Eine Migration, die
  Spalten entfernt oder umbenennt, macht die CI rot, solange sie nicht als bewusste Ausnahme gekennzeichnet
  ist. Für Betreiber ändert sich nichts. Die Regel steht in `CLAUDE.md`; dass eine Ausnahme die
  Prüfung bis zur nächsten Freigabe auch für weitere Migrationen abschaltet, ist in `docs/STATUS.md`
  offengelegt und durch einen Test belegt.
- **Zigbee-Netzkarte** (System → Geräte → „Zigbee-Netz“): Karte des Zigbee-Netzes mit Verbindungsqualität (LQI), schwachen Stellen und Räumen, mit Abruf-Knopf (frühestens alle 300 s). Funktioniert auch mit einer externen Zigbee2MQTT-Quelle: Die Anfrage geht dann an deren Broker, und der Kopf der Seite nennt die Quelle. Das Diagramm ordnet jeden Knoten auf dem Ring seines Abstands an, benennt auch in großen Netzen alle Knoten mit ganzem Namen (lange Namen an Wortgrenzen umbrochen, Breite im Browser gemessen) ohne Überlappung und passt mit 30 Geräten am Desktop ganz in den Rahmen (verkleinert, Schrift nie unter 11 px). Auf dem Telefon bleibt es lesbar: seitlich verschiebbar statt weiter verkleinert, der erste Ausschnitt zeigt die schwachen Geräte samt Namen, per Tastatur erreichbar und mit Pfeiltasten verschiebbar. Verbindungen laufen nicht durch fremde Knoten, wo nötig als Bogen. Fehler von Zigbee2MQTT, fehlendes MQTT und eine leere Karte erklären sich auf Deutsch mit Ursache und nächstem Schritt; ohne MQTT führt ein Link zu „System & Betrieb › Verbindungen“.
- **Fensteralarm:** Eine neue Datenbankmigration erlaubt es, den letzten bestätigten Alarm über
  fehlende Messwerte hinweg zu speichern. Sobald feststeht, dass der Alarm beendet ist, sendet
  thermoctl die Entwarnung an MQTT und Matter, auch wenn der erste Regelzyklus den Fensterkontakt
  oder die Außentemperatur noch nicht kannte.
- **Matter-Raumidentität:** Gelöschte Räume geben ihre IDs und Matter-Endpunktnummern nicht mehr
  zur Wiederverwendung frei. Die Bridge entfernt die zugehörigen Thermostate, Boost-Schalter und Sensoren.

## 0.29.0 — 2026-12-01

- **Matter kann mehr:** Neben den Thermostaten kann die Bridge den virtuellen Fensterkontakt, Raum- und
  Außentemperatur, Boost, Sensorstörung, Fensteralarm und „Regelung unscharf“ anbieten. Unter Verbindungen →
  „Matter (Apple Home)“ ist je Funktion für alle Räume und je Raum wählbar, was erscheint. Die Wahl wirkt ohne
  Neustart und ohne neues Koppeln. Was Matter nicht abbilden kann, steht in [docs/matter.md](docs/matter.md).
- **Virtueller Fensterkontakt:** Ein erkannter Temperatursturz erscheint sofort in der Weboberfläche, per MQTT
  und per Matter. Auf die Regelung wirkt er erst, wenn er die einstellbare Abschaltverzögerung (ab Werk
  60 Minuten) lang offen ist, und nur, solange eine verwertbare Raumtemperatur vorliegt. Er schließt, wenn die Raumtemperatur wieder steigt, spätestens nach der
  Höchstdauer (ab Werk 120 Minuten).
- **Behoben: Matter „Heizen“ nach „Aus“:** Kam die Bestätigung des vorherigen „Aus“ erst nach dem
  nächsten „Heizen“ an, verwarf die Bridge den Wunsch, und ein gleich danach gedrehter Sollwert wurde
  abgelehnt. Jetzt erledigt nur die passende Bestätigung den Moduswunsch. Auch ein verspäteter Zustand von
  vor dem „Aus“, gefolgt von dessen Bestätigung, verwirft einen nach „Heizen“ angenommenen Sollwert nicht mehr.
- **Behoben: Container mit MCP-Port konnte hängen,** wenn Web- und MCP-Dienst gleichzeitig endeten: Er blieb
  „laufend“ ohne Dienst, statt zu enden und neu zu starten.
- **Matter-Geräteangaben:** Bridge und Geräte melden Hersteller, Modell, Seriennummer und thermoctl-Version,
  die Bridge zusätzlich Projektseite und Betriebsart. Die Hersteller-ID bleibt die Test-ID 0xFFF1.
- **Bekannter Fehler seit 0.27.0 (wird in einer Folgeversion behoben):** Unter SQLite bekommt ein neu
  angelegter Raum dieselbe Nummer wie der zuvor gelöschte Raum mit der höchsten Nummer. Matter-Geräte und
  Apple-Home-Automationen des gelöschten Raums wirken dann auf den neuen Raum und können ihn zum Beispiel
  auf „Aus“ schalten; der Frostschutz bleibt wirksam. Bis zur Behebung: nach dem Löschen eines Raums die
  Automationen des alten Raums in Apple Home entfernen, bevor ein neuer Raum angelegt wird.
- **Beim Upgrade zu wissen:**
  - Zwei neue Datenbankmigrationen. Eine bisherige Höchstdauer von 90 Minuten oder höchstens 60 Minuten wird
    120. Laufende Temperatursturz-Episoden beginnen neu. Ein dadurch endender Fensteralarm wird im ersten
    Regelzyklus als Entwarnung gemeldet, auch per MQTT und Matter. Sind Außentemperatur oder Fensterkontakt
    dann unbekannt, kann dort „an“ stehen bleiben, bis ein späterer Fensteralarm endet.
  - Ein Temperatursturz schaltet die Heizung nicht mehr sofort ab, sondern erst nach der Abschaltverzögerung.
  - Broker mit Zugriffsregeln: thermoctl muss `<präfix>/matter/config` schreiben, die Bridge es lesen dürfen.
  - Fensterkontakt (Räume mit Erkennung und ohne echten Kontakt) und Außentemperatur erscheinen ab Werk in
    Apple Home. Ausgeblendete Geräte verschwinden dort, die Raumzuordnung muss danach eventuell neu gesetzt
    werden.
  - Bestehende Kopplungen bleiben erhalten.
  - Mit echtem Apple Home, Home Assistant und Google Home ist das nicht geprüft.

---

## 0.28.0 — 2026-11-30

- **Matter in der Weboberfläche:** Unter System & Betrieb → Verbindungen steht jetzt „Matter (Apple Home)“
  mit Status, QR-Code und Zahlencode zum Koppeln und einer Anleitung. Der Code ist dort abrufbar, solange
  ein Kopplungsfenster offen ist, und nur für Konten mit dem Recht „Einstellungen verwalten“ in der
  Anlagensicht. Er steht nicht im Protokoll.
- **Mehrere Smart-Home-Systeme:** Die Seite listet die gekoppelten Systeme, entfernt einzelne davon und
  öffnet mit „Weiteres System koppeln“ ein 15-Minuten-Fenster mit eigenem, frischem Code (etwa für
  Home Assistant oder Google Home). „Kopplung zurücksetzen“ entfernt alle Systeme.
- **Beim Upgrade zu wissen:** Ein- und ausgeschaltet wird die Bridge weiter über die Add-on-Option
  `matter_bridge` bzw. `THERMOCTL_MATTER_BRIDGE=on`. Wer den Code aus dem Protokoll von 0.27.0 schon
  genutzt hat, muss nichts tun. Die Kopplung mit echtem Apple Home, Home Assistant und Google Home ist
  weiterhin nicht geprüft.

---

## 0.27.0 — 2026-11-30

- **Matter-Bridge im Home-Assistant-Add-on:** `matter_bridge` schaltet die experimentelle Bridge ein
  (Vorgabe aus). Sie übernimmt die MQTT-Konfiguration und alle Zonen beim Start. Mit `matter_port`
  lässt sich bei Bedarf ein anderer Matter-Port als 5540 wählen. Nach Zonenänderungen das Add-on neu
  starten. Die [Matter-Anleitung](matter-bridge/README.md) beschreibt Kopplung und MQTT-Zugänge.
- **Beim Add-on-Upgrade gilt das Host-Netz auch ohne Bridge.** Web-Port 8000 und im MCP-Portmodus
  `mcp_port` lauschen direkt am Host. Port 8000 muss frei sein, damit das Add-on startet und regelt.
  Die bisherige Portzuordnung entfällt. Reverse Proxys verwenden die Host-Adresse. Ingress bleibt
  verfügbar.

---

## 0.26.0 — 2026-11-29

**Neu: optionale Matter-Bridge für Apple Home und Google Home (experimentell).** Sie ist nur in einem virtuellen Matter-Netz getestet, **nicht an einem echten Apple Home oder Google Home**, und nicht zertifiziert. Sie steckt im bestehenden thermoctl-Abbild (kein eigener Container) und ist standardmäßig aus; wer sie nicht aktiviert, merkt außer einem größeren Abbild nichts von ihr.

### Beim Upgrade zu wissen

- **Das Abbild wird größer:** Es enthält jetzt Node 22 und die Matter-Bridge (Laufzeit nur für die Bridge; ohne `THERMOCTL_MATTER_BRIDGE=on` startet davon nichts). Neu: Port 5540 (nur für die Bridge) ist im Abbild als `EXPOSE` eingetragen; ohne eingeschaltete Bridge lauscht dort nichts.
- **Vor dem Update prüfen, wo die Fenster-Erkennung per Temperatursturz eingeschaltet ist** (je Raum, Vorgabe: aus). Wo sie an ist, **kann sie jetzt die Heizung dieses Raums abschalten**; die frühere Fassung hat an der Anlage nie ausgelöst. Wer nur beobachten will, lässt sie aus: Eine Erkennung ohne Wirkung auf die Heizung gibt es noch nicht.
- Vier Migrationen (`b5d1f8a3c264`, `c7e2a9f4d813`, `e3b7c1d9a452`, `a4d9c7e2b815`), Einzelheiten unten.
- **Migration** `b5d1f8a3c264`: zwei neue Einstellungen für die Dauer der Übersteuerung vom Sollwertrad (Vorgabe: bis zur nächsten Schaltung, Ersatzfrist 120 Minuten). Beim Zurückstufen entfallen sie.
- Die Fenster-Erkennung per Temperatursturz rechnet neu: Verglichen wird jeder Fühler mit seinem Stand zu Beginn des Zeitfensters. Die Vorgabe der Sturzschwelle ist 0,8 K statt 1,5 K; ein Wert, der noch auf 1,5 steht, wird beim Update auf 0,8 umgestellt, jeder andere bleibt. Beim Zurückstufen wird umgekehrt jeder Wert 0,8 auf 1,5 gesetzt, auch ein bewusst gewählter. Geprüft an aufgezeichneten Verläufen, **nicht an der Anlage abgenommen**. Betroffen sind nur Räume ohne Fensterkontakt, in denen die Erkennung aktiviert ist (Vorgabe: aus). Die erste Fassung hat an der Anlage nie ausgelöst; mit der neuen kann die Regelung dort ein offenes Fenster annehmen.
- Wohnungskonten bekommen die PI-Zahlen einer Regelentscheidung auch in der Betriebsübersicht und über MCP (`shadow_decisions`) nicht mehr; die Felder sind dort `null`, und der Tastgrad fehlt auch im Begründungstext (Entscheidung und Schaltprotokoll, auch über REST). Bisher genügte das Leserecht.
- **Migration** `e3b7c1d9a452`: neue Tabelle `pi_manual_request` für vorgemerkte Eingriffe in den I-Anteil (beim Zurückstufen entfällt sie). Keine bestehende Tabelle ändert sich.
- **Eine Migration** (`c7e2a9f4d813`): Spalte `show_pi` an den Übersichtskacheln, neue Kachelart `controller` und ein Index auf dem Schattenprotokoll (bei großem Protokoll dauert der erste Start etwas länger). Beim Zurückstufen entfallen die Regler-Kacheln, die Spalte und der Index.

### Neu

- **Matter-Bridge (`matter-bridge/`, experimentell):** Node-Dienst im thermoctl-Abbild, der Zonen über MQTT als Matter-Thermostate bereitstellt (nur Aus und Heizen). Das Sollwertrad ist eine befristete Übersteuerung und ändert nie die Modus-Temperatur. Beim Wechsel Aus → Heizen verwirft die Bridge 2 s lang einen mitgeschriebenen unveränderten Sollwert, damit daraus keine Übersteuerung wird. **Sie steckt im thermoctl-Abbild, es gibt keinen eigenen Container:** Einschalten mit `THERMOCTL_MATTER_BRIDGE=on` und den `MATTER_BRIDGE_*`-Einstellungen (Beispiel auskommentiert in `docker/compose.beispiel.yml`, Anleitung und offene Geräteprüfung in `matter-bridge/README.md`). Eine Störung der Bridge stoppt thermoctl nicht; sie steht im Log und wird nicht automatisch neu gestartet. Sie läuft unter demselben Benutzer wie thermoctl (keine Abschottung). Noch kein Fensterkontakt über Matter.
- **Befristete Übersteuerung über MQTT** (`command/temporary_setpoint`, für Brücken): endet an der nächsten Schaltung oder nach fester Dauer (Regelvorgaben), ersetzt laufende Übersteuerungen des Raums, die der Abwesenheit bleiben. Nach einem abgelehnten Befehl meldet thermoctl den unveränderten Zustand zurück.
- **Verlauf:** zeigt als Standard einen Raum, „Alle Räume“ ist wählbar. **Schaltprotokoll am Handy:** Karten statt Tabelle.
- **I-Anteil zurücksetzen und setzen (Karte A391AABC, Teil 2):** Auf der Raumseite („I zurücksetzen“, „I setzen“ in Prozent, je mit Bestätigung), über REST (`GET /zones/{id}/pi-state`, `POST …/pi-state/reset`, `PUT …/pi-state/integral`) und MCP (`read_pi_state`, `reset_pi_integral`, `set_pi_integral`). Nur Anlagensicht mit `zone.manage`; Wert 0–1 wird auf dem Server geprüft; Audit-Eintrag mit altem und neuem Wert. Wirkung erst im nächsten Regelzyklus: Schaltprotokoll-Grund `manuell_reset` / `manuell_gesetzt`; Tore und sicherer Anlauf unverändert. CSV-Auswertung: neue letzte Spalte `pi_integral` (Anlagensicht). Der Kiosk zeigt den I-Anteil weiterhin nicht.
- **I-Anteil des PI-Reglers anzeigen (nur Anlagenprofil):** Karte auf der Raumseite mit letztem Reset (Zeit und Grund), eigene Reihe im Verlauf mit Achse 0–100 % und Reset-Markern, Einstellung „I-Anteil zeigen“ der Verlaufskachel und neue Kachel „Regler“. 
- Entscheidungen ohne PI-Rechnung (Fenster, Frostschutz, Sensorausfall, Ventilschutz, Haltephase, sicherer Anlauf) protokollieren jetzt den gehaltenen bzw. zurückgesetzten Integralanteil (`pi_integral_before`/`after`). Die Regelung selbst ist unverändert.

### Behoben

- **Mobile Navigation:** Wer aus der offenen Schublade eine Seite oder einen Suchtreffer wählt, landet mit dem Tastatur- und Screenreader-Fokus jetzt im neuen Inhalt. Bisher sprang er auf den Menüknopf zurück, weil der Inhalt in diesem Moment noch gesperrt (`inert`) war. Auch wer die Seite wählt, auf der er schon ist, landet im Inhalt (vorher blieb die Schublade beim Verweis offen).
- **Viele gleichzeitige Anmeldungen:** Passwort- und Passkey-Anmeldung geben ihre Datenbankverbindung sofort zurück. Bisher konnten mehr gleichzeitige Anmeldungen als Pool-Verbindungen (auch mit erfundenen Namen) den ganzen Dienst samt Regelschleife bis zur Zeitgrenze des Pools anhalten; Anfragen endeten mit 500.
- **Parallele Anmeldeversuche** umgehen die Wartezeit nicht mehr (je Name höchstens fünf Prüfungen gleichzeitig), und die Wartezeiten verraten nicht, ob es ein Konto gibt.
- **Gleichzeitige Verwaltung:** Zwei Verwaltende können sich nicht mehr gegenseitig alle Verwaltungsrechte nehmen; Kollisionen an Konten, Gruppen, Sitzungen, Tokens und Passkeys antworten mit 409 statt 500.
- **Zeitumstellung:** In der doppelten Stunde im Herbst springt der Plan-Sollwert nicht mehr zurück, und „nächste Schaltung“ meint immer einen Zeitpunkt, der noch kommt.
- **Übersteuerungen:** Ein Ende mit Zeitzonenangabe (MCP) wird richtig umgerechnet; „Übersteuerung beenden“ trifft nur die gerade laufende.
- **Anmeldedrosselung unter MariaDB:** Der Zähler folgt jetzt der Kollation der Datenbank. Schreibweisen, die dasselbe Konto treffen (z. B. mit eingestreutem U+034F oder Tatweel), bekamen bisher je einen eigenen Zähler und umgingen so die Wartezeiten.

---

## 0.25.0 — 2026-11-20

**PI-Regelung (Beta) zum Praxistest: alle neuen Regeln sind standardmäßig aus.** Mit den Vorgaben verhält sich die Regelung (PI wie Ein/Aus) bitgleich wie in 0.24.0; ein Test vergleicht das Zyklus für Zyklus mit einer Kopie der alten Formel. Wer PI (Beta) nutzt, aktiviert die neuen Regeln je Raum selbst. **Nicht gemessen:** Die Wirksamkeit ist nur in einer Simulation und einem Replay (offene Schleife) gezeigt, nicht an der Anlage. Offen sind dort **Überschwingen nach Sonne ≤ +0,3 K** (Simulation: +0,6 bis +0,7 K) und **Zeit im Band ±0,2 K ≥ 80 %** auf der trägen Strecke (Simulation: etwa 76 %); I erreicht den nötigen Wert bei fallender Außentemperatur nur mit eingeschalteter Vorsteuerung innerhalb von 1,5 h. Praxisdaten nach dem Update stehen aus. Die Vorsteuerung ist mit **festem** Wert c (`pi_feedforward_gain`) umgesetzt, ein lernender Wert ist nicht enthalten; der Anti-Windup beim Annähern von unten (B) ist als Integraltrennung umgesetzt, nicht als Vorhersage.

### Beim Upgrade zu wissen

- **Eine Migration** (`a3e8c5d17b94`): fünf neue Spalten an `zone` (Vorgaben = bisheriges Verhalten: Abbauwert 1,00, Integraltrennung 0,0 K, Vorsteuerung aus, Verstärkung der Vorsteuerung 0,020, Glättung 3 h), die Obergrenze von Kp wird von 0,50 auf 3,00 angehoben, und `shadow_decision` bekommt `pi_feedforward_duty`. Bestehende Zonen ändern ihr Verhalten nicht. Beim Zurückstufen wird Kp über 0,50 auf 0,50 begrenzt und die neuen Spalten entfallen.

### Neu

- **Was von der PI-Verbesserung umgesetzt ist und was nicht:** Der Anti-Windup beim Annähern von unten (Auftrag B) ist als **Integraltrennung** (`pi_integral_separation_k`) umgesetzt; die vorgeschlagene Vorhersage „Ist + Anstieg × Verzögerung“ ist **nicht** umgesetzt (in der Simulation kaum Wirkung). Das Ti-Minimum bleibt bei 60 Minuten, weil ein kleineres Ti die Dämpfung bei großem Kp verschlechtert. Eine **lernende** Vorsteuerung (Auftrag D) ist **nicht** enthalten: Der Wert c ist ein fester Zonenparameter (`pi_feedforward_gain`). Die Simulationen sind keine Messung an der Anlage.
- **Hysterese im PI-Betrieb (Auftrag E, nur Dokumentation, kein Code):** Im PI-Betrieb beeinflusst `hysteresis_k` die Entscheidung über die Heizpulse nicht, nur Rückfall, Vorrangregeln und die Haltephase. Die strikten Vergleiche an den Schwellen im Ein/Aus-Betrieb bleiben unverändert (eine Änderung auf „kleiner gleich“ / „größer gleich“ würde den Ein/Aus-Betrieb verändern und gehört nicht zu dieser Änderung). Der Text „Hysterese 0,00 K“ in der Begründung entsteht durch die Rundung auf zwei Nachkommastellen.
- **Abbau bei Überschuss 0:** Der Integralanteil wird dann zur Ratsche und kann im Messrauschen nur steigen; die Oberfläche weist darauf hin.
- **PI-Regelung (Beta), neue Einstellungen je Raum:** Abbau des Integralanteils bei Überschuss (0 bis 1), Integraltrennung (0 bis 2 K), Vorsteuerung mit der geglätteten Außentemperatur (aus, Wert 0,005 bis 0,050 je K, Glättung 1 bis 12 h). Die Vorsteuerung nutzt den Plan-Sollwert vor der Sonnenabsenkung und fällt ohne gültigen Außenwert (über drei Stunden) auf 0 zurück. Verstärkung Kp jetzt bis 3,00; die Oberfläche warnt ab 0,5 vor Schwingneigung und empfiehlt ab 1,0 eine Nachstellzeit von mindestens 180 Minuten. REST, MCP und Oberfläche kennen die Felder.
- **Entscheidungsdetails zeigen die PI-Zahlen:** Integralanteil vor und nach dem Zyklus, Tastgrad roh und eingefroren und der Anteil der Vorsteuerung stehen in `GET /ui-api/operation`, in `shadow_decisions` (MCP) und auf der Betriebsseite.

### Geändert

- **Speichern aller Raumfelder erzwingt die Grenzen:** `PUT /api/v1/zones/{id}/parameters` und die Raum-Einstellungen der Oberfläche prüfen jetzt Hysterese (einschließlich Obergrenze 5,0 K), Mindest-Ein-/Ausschaltdauer, Sensorausfall, Fensternachlauf, Sensorabgleich und die Obergrenze der Sonnenabsenkung gegen dieselben Bereiche wie der Einzelwert (`PUT …/parameters/{name}`) und MCP. Bisher galt dort nur „nicht negativ“; Werte wie 0 s Mindestdauer oder 99 K Hysterese ließen sich speichern. Abgelehnt wird mit „<Bezeichnung> muss zwischen … und … liegen.“ (422), die Oberfläche markiert das Feld. Leere Felder (geerbt) bleiben erlaubt. **Beim Upgrade zu wissen:** Ein Wert, der schon vor dem Update außerhalb des Bereichs gespeichert war, blockiert das Speichern anderer Felder nicht, solange er unverändert bleibt; wer ihn ändert, muss in den Bereich. Nur die Hysterese wird immer geprüft: Steht eine Raumhysterese außerhalb von 0,0001–5,0 K, lässt sich die Zone erst nach Korrektur dieses Werts speichern.
- **Eine Quelle für die Parametergrenzen:** Die Grenzen der Raum-Regelparameter (`domain/zone_settings.PARAMETERS`) sind jetzt die einzige Beschreibung; die globalen Standardwerte mit Raum-Gegenstück (Hysterese, Mindestzeiten, Sensorausfall, Fensternachlauf, Obergrenze Sonnenabsenkung) lesen ihre Grenzen von dort. Die Zahlen sind unverändert (Hysterese 0,0001–5,0 K, Mindestzeiten 30–7200 s, PI-Bereiche wie zuvor). Ein Test hält die Datenbank-Constraints der PI-Felder gegen die Tabelle, die OpenAPI-Beschreibung von `PUT /api/v1/zones/{id}/parameters` nennt die echten Bereiche.
- **Einheitliche Fehlermeldungen** für Raum und globale Standardwerte, z. B. „Hysterese muss zwischen 0.0001 und 5.0 liegen.“ und „Hysterese muss in Schritten von 0.0001 liegen.“ statt „Bitte einen Wert zwischen 0.0001 und 5 angeben.“ bzw. „Bitte höchstens vier Nachkommastellen angeben.“ / „… darf höchstens vier Nachkommastellen haben.“ / „Hysterese muss mindestens 0.0001 K betragen.“. Gilt für die sechs Felder oben; die übrigen globalen Felder behalten ihren Text. Eine globale Hysterese wie „0,50000“ (überzählige Nullen) wird jetzt angenommen.
- `NaN` und `Infinity` als globaler Standardwert oder als Raumwert werden mit einer Fehlermeldung abgewiesen statt einen Serverfehler auszulösen.

### Sicherheit

- Wer ein Konto umgruppiert, braucht dafür auch die bisherigen Rechte dieses Kontos. Eine Änderung an Gruppen oder Gruppenrechten, nach der der Handelnde als Einziger ein Verwaltungsrecht hielte, wird abgelehnt.
- Messzeitstempel, die mehr als fünf Minuten in der Zukunft liegen, werden durch die Empfangszeit ersetzt; bereits gespeicherte werden beim Lesen übergangen.
- Der Rumpf einer OAuth-Anfrage wird stückweise gelesen und bei mehr als 16 KiB sofort abgewiesen.

---

## 0.24.0 — 2026-11-13

### Beim Upgrade zu wissen

- **Eine Migration** (`f7c2a91d4e08`): die Hysterese-Spalten (`zone.hysteresis_k`, `setting.default_hysteresis_k`, `warm_restart_hysteresis_k` in Profil und Episode) speichern vier statt zwei Nachkommastellen. Bestehende Werte bleiben unverändert; die Migration läuft beim Start von selbst. Beim Zurückstufen werden die Werte auf Hundertstel gerundet, aber nie auf 0 (mindestens 0,01). Keine neuen Optionen.
- **Hysterese:** Die Raumhysterese ist jetzt strikt auf mindestens 0,0001 K geprüft (vorher nur „nicht negativ“, 0 war möglich und lässt die Regelung am Sollwert in jedem Zyklus wechseln). Ein bestehender Raum mit Eigenwert 0 lässt sich erst nach Eingabe eines Werts ab 0,0001 K wieder speichern; gespeicherte Werte werden nicht verändert.
- **PI-Regelung:** Der Integralanteil bleibt bei Fenster, Frostschutz, Sensorausfall, Ventilschutz, Neustart und Update erhalten und wird nur noch nach mehr als 24 Stunden ohne Heizanforderung auf 0 gesetzt (Grund `keine_heizaktivitaet_24h` im Schaltprotokoll). Der Modulator beginnt in diesen Fällen wie bisher neu, der sichere Anlauf bleibt.

### Neu

- **Hysterese bis 0,0001 K einstellbar.** Raumtechnik, Regelvorgaben (Anlage) und die Hysterese beim Wiederanlauf (Notbetrieb) nehmen Werte ab 0,0001 K in Schritten von 0,0001 K an (Obergrenze 5 K, beim Wiederanlauf wie bisher 99,99 K und 0 erlaubt). Feinere Werte (zum Beispiel 0,00009) werden abgelehnt statt gerundet; die Datenbank (SQLite und MariaDB) speichert vier Nachkommastellen. Sehr kleine Werte lassen die Regelung am Sollwert häufiger wechseln.

- **Verbindungsanzeige.** Nach zwei Abfragen ohne Antwort des Servers (Netzfehler, Zeitüberschreitung, 502/503/504) zeigt die Oberfläche ein Banner „Verbindung unterbrochen – Anzeige veraltet seit hh:mm" und sperrt alle Bedienelemente mit Schreibwirkung, auch im Kiosk. Alle 10 Sekunden wird die Verbindung geprüft, das Banner verschwindet von selbst. Ein einzelner Fehler eines Endpunkts (gewöhnliche 500, 401, 403, 404) löst es nicht aus.

- **Fehler- und Leerzustände verständlicher.** Eine Seite ohne Recht erklärt, was zu tun ist („nicht freigegeben“, Person fragen, die die Anlage verwaltet), statt „entscheidet der Server“ zu sagen. Ein unbekannter Raum sagt „nicht gefunden“ nur einmal und führt zur Übersicht. Der Verbindungsfehler beim Start ist eine gestaltete, zentrierte Karte mit Hinweis. Beim Lesen meldet ein Netzfehler „Es wurde nichts geändert“ statt einer unklaren Änderung. Leere Listen unter „Ereignisse“ (Änderungen, Audit-Protokoll, Schaltprotokoll) sagen „für diese Filter“ nur noch bei gesetztem Filter. Benennung: „Ereignisse“ ist die Seite, „Schaltprotokoll“ eine ihrer drei Ansichten; veraltete Verweise „Einstellungen → Schaltprotokoll“ in `docs/` stehen jetzt richtig.
- **Deaktivierte Primärknöpfe lesbar.** „Speichern“, „Raumtechnik speichern“ und andere ausgegraute Primärknöpfe waren halb durchsichtig (Beschriftung nur 2,2:1 im hellen, Fläche kaum vom Hintergrund unterscheidbar im dunklen Thema). Sie zeigen jetzt zentral in der Knopf-Komponente eine gedämpfte Fläche mit Umriss und Beschriftung mit mindestens 4:1; vom aktiven, vollfarbigen Knopf bleiben sie klar unterscheidbar. Aufbau und Zahl der Speichern-Knöpfe sind unverändert. Messung: `browser_tests/test_disabled_button_contrast.py`.
- **Raumseite: Betreiber-Einstellungen schneller zu finden.** Der Schalter „Ausfallbenachrichtigungen“ steht jetzt sichtbar am Anfang der Raumtechnik statt in einer eingeklappten Gruppe. Ein kurzer Text erklärt „Erbt“ (Feld leer, der Raum übernimmt den Wert der Anlage oder die Vorgabe), „Eigenwert“ und „Erben“; der Knopf „Erben“ hat zusätzlich einen Hinweistext. Alle Gruppen der Raumtechnik sind anfangs eingeklappt (vorher stand „Regelverhalten“ offen); die Seite wird dadurch am Desktop von 2500 auf 2250 px kürzer. Hinweise wie der Notbetrieb brechen auch sehr lange Wörter (Gerätenamen ohne Leerzeichen) um, statt über den Rand zu laufen. Messung: `browser_tests/test_room_page_layout.py`.
- **Wochenplan:** Direkt unter dem Plan steht der Link „Zeit per Formular anlegen“, der zum Formular springt und es fokussiert.
- **Anmeldung:** Dauert die Prüfung länger als 1 Sekunde, erklärt die Seite die absichtliche Verzögerung (Server und Drosselung unverändert).

### Behoben

- **Mobile Navigation:** Bei geöffneter Schublade ist der Seiteninhalt für die Tastatur gesperrt; der Fokus geht in die Schublade und beim Schließen zurück auf den Auslöser.
- **Startseite, Kennzahl-Kacheln:** Jede Kennzahl hat ein eigenes Symbol; das Warndreieck erscheint nur bei tatsächlichen Auffälligkeiten, nicht bei fehlender Außentemperaturquelle.
- **Betriebsseite:** Regler und Ergebnis stehen lesbar statt als Rohcode, die doppelte Statuszeile der Notbetriebskarte ist beschriftet, und über den Zustandskarten steht eine Gesamtzeile, ob geschaltet wird.
- **Startseite am Handy:** Die Kennzahl-Titel brechen nicht mehr mitten im Wort.
- **Navigation am Handy:** Die Seitenleiste ist deckend, der Inhalt scheint nicht mehr durch.
- **Zu kleine Touch-Ziele am Handy.** Auf Geräten mit grobem Zeiger (`@media (pointer: coarse)`) sind
  Knöpfe, Tabs, Eingabefelder, Auswahlfelder samt Beschriftung, Schalter und alleinstehende Links jetzt
  mindestens 44 px hoch (vorher 13 bis 40 px, etwa Raumliste, Wochenpläne, Raumseite, Konto). Zentral in
  `frontend/src/styles/touch.css`; am Desktop ändert sich nichts. Links im Fließtext bleiben bewusst
  Zeilenhöhe. Neuer Browsertest `browser_tests/test_touch_targets.py` misst auf vier Seiten bei 390 px.

---

## 0.23.0 — 2026-11-09

### Beim Upgrade zu wissen

- **Eine Migration** (`e9b4c27a1f60`): neue Spalte `zone.fault_notifications_enabled` (ja/nein, Vorgabe **an**). Bestehende Räume behalten ihr Verhalten, es ändert sich nichts, solange der Schalter nicht umgelegt wird. Rückwärts entfällt die Spalte wieder.
- **MCP:** ein neues Werkzeug (`set_fault_notifications`), damit sind es 28. Es schreibt ins Änderungsprotokoll und braucht `zone.manage`.

### Neu

- **Schalter je Raum für Ausfallbenachrichtigungen.** Wer einen Raum ändern darf (`zone.manage`), kann dessen Störungsmeldungen abschalten, in der Raumtechnik unter „Benachrichtigungen", per REST (`fault_notifications_enabled` an `/api/v1/zones`) und per MCP. Betroffen sind Sensorstörung, Notbetrieb samt Entwarnung, festhängender Messwert, Fenster-Alarm und „Schaltbefehl gescheitert". **Es entfällt nur die Benachrichtigung (Webhook):** die Störung bleibt in der Oberfläche und im Schaltprotokoll sichtbar, Home Assistant wird nicht berührt; das Audit führt eine so unterdrückte Meldung als `suppressed`. Anlagenweite Meldungen (Brücke/Broker) und Mieter-Problemmeldungen bleiben unberührt, der anlagenweite Schalter der Meldungsart gilt zusätzlich.
- **Im Zweifel wird zugestellt.** Ist ein Gerät keinem Raum als Aktor zugeordnet oder lässt sich die Zuordnung nicht lesen, kommt die Meldung wie bisher. Hängt ein Gerät an mehreren Räumen, entfällt sie nur, wenn alle diese Räume abgeschaltet sind.
- **Grenze bei Notbetrieb:** Wird der Schalter mitten in einer Störung umgelegt, entscheidet jede Meldung einzeln zum Versandzeitpunkt (wie beim anlagenweiten Schalter). Wer nach einer Störung abschaltet, bekommt keine Entwarnung; wer währenddessen wieder anschaltet, bekommt die Entwarnung ohne die vorherige Störungsmeldung.

---

## 0.22.2 — 2026-11-09

### Beim Upgrade zu wissen

- **Keine Migration.** Die Regelung verhält sich nach dem Update anders (siehe unten): Der Integralanteil der PI-Regelung bleibt bei Moduswechsel, Übersteuerung und Zeitlücke erhalten. Im Schaltprotokoll erscheint `sollwertkontext_wechsel` nicht mehr als Rücksetzgrund, und bei Zeitlücken steht `angehalten` statt `zurueckgesetzt`. Ältere Zeilen bleiben lesbar.

### Behoben

- **Ein Netzfehler bei der Meross-Anmeldung stoppte die Regelung aller Zonen.** `ensure_transport` fing nur `MerossError`; ein DNS-Fehler (`URLError`, `Temporary failure in name resolution`) oder Timeout lief als unbehandelte Ausnahme in die Schleife, **vor** `cycle()`. Beim Internetausfall am 2026-11-09 (14:46 UTC) fielen so drei Zyklen für alle Zonen aus, auch ohne Meross-Aktor. Jetzt wird der Netzfehler wie eine Ablehnung behandelt (kein Transport, der Zyklus läuft weiter) mit kurzem, nicht eskalierendem Backoff von einer Minute.
- **PI: Der Integralanteil wurde nach der Zeitlücke auf 0 gesetzt.** Folge des vorigen Fehlers: Raum 3–6 h unter Soll, danach Überschwingen (±0,5 K, Periode 6–8,5 h). Bei mehr als zwei erwarteten Zyklen Abstand (oder Uhr rückwärts) bleibt I jetzt erhalten und wird nicht über die Lücke integriert; der Modulator (Fenster, Tastgrad) beginnt neu. Ohne vorherige Auswertung bleibt I = 0.
- **PI: Moduswechsel und Übersteuerung setzten den Integralanteil zurück.** Ein Wechsel des Sollwertkontexts (Tag/Nacht, Beginn und Ende einer Übersteuerung oder von Boost, Urlaub) setzt nichts mehr zurück: I, Modulator und die Haltezeit der laufenden Phase laufen weiter, damit sich die Mindestdauer nicht durch einen Wechsel umgehen lässt. Anti-Windup, Neustart und die Sicherheitsregeln (Fenster, Frostschutz, Sensorausfall, Ventilschutz, Hysterese-Phase) setzen unverändert zurück.

---

## 0.22.1 — 2026-11-08

### Beim Upgrade zu wissen

- **Eine Migration** (`d4a8e1b73c52`): zwei neue Indizes auf `shadow_decision` (`zone_id, would_heat, decided_at, id` und `zone_id, outcome_code, decided_at, id`). Reine Indexänderung; auf großen Tabellen dauert das Anlegen einige Sekunden. Rückwärts werden sie wieder entfernt.

### Behoben

- **Zähe Oberfläche durch den Regelzyklus.** `_previous_state` (Mindestschaltdauer) lud je Zone und Zyklus die gesamte `shadow_decision`-Historie und lief in Python bis zum Zustandswechsel; bei über 100 000 Zeilen je Zone dauerte der Zyklus mehr als 6 s (im Betrieb etwa 14 s) und blockierte dabei die Ereignisschleife. Jetzt genügen vier Einzelzugriffe über Indizes (neueste Zeile, neueste Zeile mit dem anderen Wert, neuester Rückkehr-Marker, älteste Zeile des Laufs). Ergebnis bitgleich zur alten Fassung (Referenzvergleich im Test, auch mit zufälligen Historien). Gemessen auf MariaDB, 10 Zonen mit je 100 000 Zeilen: Ermittlung für alle Zonen von etwa 5,0 bis 5,5 s auf 0,03 bis 0,08 s.
- **Raumübersicht (`GET /ui-api/rooms`) war bei vielen Vergleichsdaten langsam.** Die Mittelwerte der Ersatzquelle-Vergleiche (letzte 7 Tage) lud der Dienst als ORM-Objekte und rechnete in Python (bei 75.000 Zeilen rund 0,9 s CPU); jetzt aggregiert die Datenbank (`GROUP BY`, `COUNT`, `SUM`), der Mittelwert wird weiter in Python aus Summe und Anzahl gebildet, die Anzeige ist unverändert.
- **Rund 10 Abfragen je Zone** (Rollen, Fähigkeiten, Notbetriebszustand, Aktorzustand, Vergleiche) gibt es nicht mehr: Die Übersicht lädt sie einmal je Anfrage. Gemessen mit 10 Zonen: 119 statt 28 Statements.

---

## 0.22.0 — 2026-11-07

### Beim Upgrade zu wissen

- **Eine Migration** (`c7e2a4f91d38`): Die Spalte `zone.temperature_source_device_id` entfällt, die Fühler stehen in der neuen Tabelle `zone_temperature_source`; bestehende Zuordnungen werden übernommen. **Ein Downgrade behält je Zone nur den ersten Fühler.**
- **REST:** `POST|PUT /api/v1/zones` kennt `temperature_source_device_ids` (Liste) statt `temperature_source_device_id`. Das alte Feld wird nicht mehr angenommen: Ein Aufruf, der es noch sendet, bekommt `422` (statt dass die Zuordnung stillschweigend entfiele). Fehlt `temperature_source_device_ids` oder ist es `null`, bleiben die Fühler unverändert (beim Anlegen: keine); eine Liste, auch eine leere, ersetzt sie genau.
- Neue Einstellungen für den DB-Pool (`THERMOCTL_DB_POOL_SIZE`, `_MAX_OVERFLOW`, `_TIMEOUT`, `_RECYCLE`) und `THERMOCTL_LOOP_MONITOR_ENABLED`; für SQLite ohne Wirkung.

### Neu

- **Mehrere Temperaturfühler je Raum.** Der Istwert ist der Mittelwert der brauchbaren Fühler; fällt einer aus, regelt der Raum mit den übrigen weiter, Notbetrieb erst ohne brauchbaren Fühler. Thermostate sind als Fühler nicht zugelassen. Die Fenstererkennung per Temperatursturz bewertet jeden Fühler für sich.
- **Antwortzeiten im Log** (`dauer_ms`), Warnung bei blockierter Ereignisschleife, Frontend-Timeout von 30 s.

### Behoben

- Ein Zigbee2MQTT-Gerät mit überlangem Textwert (IR-Sender) führte bei MariaDB zu „Data too long“ und verwarf die ganze Nachricht; der Wert wird jetzt nicht gespeichert, der Rest der Nachricht wird verarbeitet.

---

## 0.21.1 — 2026-10-30

### Beim Upgrade zu wissen

- Keine Migration, keine neuen Einstellungen. Die Sonnenabsenkung greift ab jetzt seltener: nur noch bei **direkter** Sonne, nicht mehr bei hellem diffusem Licht.

### Behoben

- **Sonnenabsenkung bei Nebel:** Die Absenkung wurde ausgelöst, obwohl dichter Nebel herrschte und keine Sonne schien (30.10.2026, Wohnzimmer: Sollwert 20,5 °C auf 19,5 °C abgesenkt, Ist 19,14 °C). Ursache war die Prüfung der Globalstrahlung, die diffuses Licht mitzählt und die Schwelle von 120 W/m² auch bei Nebel überschreitet. Die Prognose fragt jetzt zusätzlich `direct_radiation` ab, und nur diese entscheidet; fehlt der Wert, gilt das als keine Sonne. Die Schwelle bleibt bei 120 W/m². Eine manuelle Übersteuerung wird weiterhin abgesenkt (bewusst so belassen).

---

## 0.21.0 — 2026-10-18

### Beim Upgrade zu wissen

- **Zwei Migrationen.** Die erste legt zwei Spalten für die Aufbewahrung des Schaltprotokolls an, die zweite macht `audit.read` raumbezogen. Wer auf die Vorversion zurückgeht, verliert dabei alle auf Räume beschränkten Vergaben von `audit.read`.
- **Schaltprotokoll mit Obergrenze.** Es bleibt höchstens 3 Jahre (`command_log_retention_days`, Vorgabe 1095) und höchstens etwa 2 GiB (`command_log_max_mb`, Vorgabe 2048, aus der Zeilengröße geschätzt). Beides steht auf der Seite „Regelvorgaben“. Der tägliche Aufbewahrungslauf löscht die ältesten Zeilen in Blöcken; bei einem großen Bestand kann der erste Lauf länger dauern.
- **REST:** `PUT /control/defaults` verlangt die beiden neuen Felder wie die übrigen Aufbewahrungswerte. Clients, die den vollen Satz senden, müssen sie ergänzen.
- **Das Gruppenprofil sperrt nichts mehr.** Sichtbarkeit und Zugriff folgen allein den Rechten. Ein Konto mit Mieterprofil sieht Geräte, Betrieb, Berichte und Verwaltung, sobald es das passende Recht hat. Wer das nicht will, entzieht das Recht.

### Neu

- **Vorschau für Administratoren:** Unter „Personen“ zeigt „Vorschau“ je Konto, wie die Oberfläche für diese Person aussieht (Navigation, Rechte, Übersicht). Nur Ansicht, nichts lässt sich darin bedienen.
- **`audit.read` lässt sich auf Räume beschränken.** Dann zeigen Audit, Schaltprotokoll, Relaisverschleiß und Änderungen (Oberfläche, REST, MCP) nur Einträge dieser Räume; anlagenweite Ereignisse sehen weiter nur Konten mit dem Recht für die ganze Anlage.
- **Mehr Einträge im Audit:** Ausstellung von API- und Kiosk-Token, Tastenbelegung und Kanalkonfiguration von Bediengeräten, Einrichtung, „Zur nächsten Schaltzeit springen“, Boost am Kiosk und die Testmeldung. Geheimnisse stehen nie darin.

### Geändert

- **Letzter Inhaber von `group.manage` geschützt:** Wie bei `user.manage` lässt sich das letzte Konto mit diesem Recht weder sperren noch umgruppieren, und die letzte Gruppe damit nicht löschen oder entrechten.
- **Nur andere verwalten:** Das eigene Konto lässt sich unter „Personen“ nicht deaktivieren oder umgruppieren, und der eigenen Gruppe lassen sich keine Rechte hinzufügen. Ausnahme: Ist man die einzige Person mit `group.manage`, bleibt Erweitern möglich.

---

## 0.20.3 — 2026-10-18

### Beim Upgrade zu wissen

- **Keine Migration**, keine neuen Einstellungen oder Add-on-Optionen.

### Behoben

- **Glow „Intensiv“ zeigte hinter dem Seitenkopf einen Kasten.** Die durchscheinende Fläche mit Weichzeichner galt für jedes
  Kopf-Element, auch für den Titelbereich jeder Seite. Sie gilt jetzt nur noch für Seitenleiste, Kopfzeile, Karten und Dialoge.

---

## 0.20.2 — 2026-10-18

### Beim Upgrade zu wissen

- **Keine Migration**, keine neuen Einstellungen oder Add-on-Optionen.

### Behoben

- **Räume ließen sich nicht mehr anlegen.** Seit der aufklappbaren Navigation (0.19.0) war die Seite „Räume“ nur noch
  über den Link „Erste Zone anlegen“ erreichbar, und der erscheint nur, solange es keinen Raum gibt. „Übersicht“ ist jetzt
  eine Gruppe mit den Punkten „Übersicht“ und „Räume“, sobald man Räume verwalten darf.
- **Seiten luden manchmal erst beim zweiten Mal.** Scheiterte das Nachladen des Seitencodes (kurzer Netzausfall, oder die
  Anwendung wurde gerade aktualisiert), blieb die Seite leer oder zeigte nur eine Fehlermeldung. Jetzt wird der Abruf einmal
  von selbst wiederholt und danach die Seite einmal neu geladen, erst dann erscheint die Meldung. Lokal ließ sich der
  Fehler nicht nachstellen, die Ursache ist daher eine Annahme (siehe `docs/STATUS.md`).

---

## 0.20.1 — 2026-10-17

### Beim Upgrade zu wissen

- **Keine Migration**, keine neuen Einstellungen oder Add-on-Optionen.
- **Glow hat jetzt sechs Stufen statt Schalter plus drei Stärken** (Schieberegler im Darstellungsdialog, 0 ist aus).
  Wer ihn vorher gewählt hatte, bekommt „Mittel“; die alte Stärke wird nicht übernommen.
- **Neues Symbol auf iOS:** Das Web-App-Symbol ist jetzt das Zifferblatt, das auch das Add-on benutzt. Wer die Web-App
  schon mit dem alten Symbol angelegt hat, entfernt sie einmal und fügt sie neu hinzu.

### Geändert

- **Glow feiner:** Jede Stufe leuchtet stärker und an mehr Stellen. Stufe 1: Primärknöpfe, Schalter und der farbige
  Tagesbalken der Raumkarten (er leuchtet in seiner eigenen Farbe). Stufe 2: aktiver Menüpunkt (nur Symbol und Schrift,
  kein Kasten) und Statuspunkte. Stufe 3: Seitentitel, Akzenttexte, Diagrammlinien. Stufe 4: zarter Hof um Karten.
  Stufe 5: Farbschein im Hintergrund. Stufe 6: durchscheinende Flächen mit Weichzeichner. Hinweiskästen und die
  Menüzeile leuchten nie als Fläche.
- **App-Symbol einheitlich:** Anmeldung, Einrichtung, Seitenleiste, Browser-Tab und iOS-Symbol zeigen dasselbe
  Zifferblatt wie das Add-on (vorher ein Thermometer).
- **Verlaufskurven:** Die Überschrift trägt nur noch den Raumnamen; „Temperaturverlauf:“ davor entfällt.

### Behoben

- **Raum bedienen auf dem Handy:** Der Plus-Knopf stand über, wenn die Kachel schmal war. Bei schmalen Kacheln steht der
  Sollwert jetzt über den beiden Knöpfen.

---

## 0.20.0 — 2026-10-17

### Beim Upgrade zu wissen

- **Zwei Datenbankmigrationen** (Kachelart `control`, Alembic `d4b8f2a60c19`; Übersichtsvorlagen, Tabellen
  `dashboard_template*`, `e7a3c15b9d28`). Sie laufen beim Start von selbst; das Zurückstufen entfernt Kacheln der Art
  „Raum bedienen“ und löscht die Vorlagen.
- **Keine neuen Add-on-Optionen**, keine neuen Einstellungen.
- Wer Übersichten anderer Personen und Vorlagen pflegen will, braucht das Recht `user.manage` (und die Anlagensicht,
  wie bei der übrigen Benutzerverwaltung). Solche Änderungen stehen im Änderungsprotokoll.
- Praxistest an der echten Anlage steht weiter aus (siehe 0.18.0).

### Neu

- **Kachel „Raum bedienen“:** Auf der Übersicht lässt sich der Sollwert eines Raums direkt in halben Grad ändern und
  eine laufende Übersteuerung beenden. Es sind dieselben Aufrufe wie auf der Raumseite; was der Server nicht anbietet,
  wird ausgeblendet.
- **Vorlagen für die Übersicht:** Unter „Personen & Rechte“, Reiter „Übersichten“, lassen sich Vorlagen anlegen, aus der
  Übersicht einer Person übernehmen, bearbeiten und löschen. Beim Anlegen einer Person wählt man eine Vorlage; die Person
  bekommt eine Kopie und kann sie selbst anpassen. Räume, die sie nicht sehen darf, erscheinen auch mit Vorlage nicht.
- **Übersicht einer beliebigen Person bearbeiten** (und auf Standard zurücksetzen), im selben Reiter. Der Editor zeigt,
  was die Person sieht; ihre Rechte begrenzen, welche Räume und Kacheln hineinkommen.
- **20 statt 6 Akzentfarben**, darunter Gelb.

### Geändert

- **Glow sichtbarer:** Im Dunkelmodus leuchtet er in aufgehellter Akzentfarbe. Ab Stufe „Kräftig“ liegt ein Farbschein im
  Hintergrund; bei „Intensiv“ sind Seitenleiste, Kopfzeile, Karten und Dialoge durchscheinend mit Weichzeichner. Auch
  grüne, gelbe, rote und blaue Statusfarben leuchten in ihrer eigenen Farbe. Die Abschaltung über „Transparenz
  reduzieren“ entfällt (der Glow ist keine Transparenz).
- **Als Web-App auf iOS:** Das Symbol fehlte, weil iOS ein PNG verlangt. Jetzt gibt es `apple-touch-icon`, ein
  Web-App-Manifest und die iOS-Angaben. Eine bereits ohne Symbol angelegte Web-App muss einmal entfernt und neu
  hinzugefügt werden.
- **Raumkarte auf schmalen Kacheln** (Handy): Sollwert und Status brechen um, statt sich zu überlappen; Kachel-Titel
  werden nicht mehr abgeschnitten.
- **Einheitliche Abstände:** Überall 24 Pixel zwischen Seitenkopf und Inhalt (bisher 32 auf manchen Seiten der
  Bereiche Regelung und Betrieb); Reiterleiste der Geräteseite angeglichen.

---

## 0.19.1 — 2026-10-17

### Beim Upgrade zu wissen

- **Keine Migration**, keine neuen Einstellungen oder Add-on-Optionen.
- **Neue Begriffe in der Oberfläche:** „Primärrolle“ statt „Führung“ und „Standby“ statt „Reserve“ (für die Rolle einer
  Instanz im Aktiv-Bereitschafts-Verbund). Die Schnittstelle bleibt unverändert: `cluster_state` (`leading`, `standby`,
  `determining`) und `cluster_standby` heißen weiter so. Die Einstellungssuche findet die Seite auch unter „Führung“
  und „Reserve“.
- **Der Glow ist kräftiger und hat drei Stufen** (Dezent, Kräftig, Intensiv). Wer ihn schon eingeschaltet hat, bekommt die
  neue Vorgabe „Kräftig“; die Stufe lässt sich im Darstellungsdialog ändern.
- Praxistest an der echten Anlage steht weiter aus (siehe 0.18.0).

### Geändert

- **Primärrolle statt Führung, Standby statt Reserve** in Oberfläche, Glossar und Dokumentation.
- **Glow:** Die Schatten hatten einen negativen Streuwert und waren dadurch kaum zu sehen. Jetzt leuchten außerdem
  Karten, Dialoge und der Seitentitel in der Akzentfarbe; Text und Kontrast bleiben unverändert. Bei reduzierter
  Transparenz und reduzierter Bewegung bleibt er aus beziehungsweise ohne Übergang.

---

## 0.19.0 — 2026-10-17

### Beim Upgrade zu wissen

- **Eine Datenbankmigration** (Anordnung der Gerätekarte, Tabellen `map_layout*`, Alembic `c5e1a9d3b072`). Sie läuft
  beim Start von selbst.
- **Keine neuen Add-on-Optionen**, keine neuen Einstellungen.
- **Die Anordnung der Gerätekarte liegt jetzt auf dem Server**, je Benutzer. Was bisher nur im Browser (`localStorage`)
  stand, wird als Rückfall weiter gelesen, aber nicht automatisch hochgeladen; wer seine Anordnung behalten will,
  verschiebt einen Knoten einmal oder speichert sie als Vorgabe.
- **Nach einem Start zeigt die Anlage „Führung wird ermittelt“ statt „Reserve“**, solange der Anspruch einer abgestürzten
  Vorgängerinstanz noch gültig ist (Übernahmezeit, Standard 5 Minuten). Währenddessen schaltet die Instanz nichts, wie bei
  der Reserve; an der Schaltlogik hat sich nichts geändert.
- Praxistest an der echten Anlage steht weiter aus (siehe 0.18.0).

### Neu

- **Gerätekarte:** Anordnung je Benutzer auf dem Server; ein Administrator mit dem anlagenweiten Recht `device.manage`
  kann sie als Vorgabe für alle hinterlegen und wieder entfernen. „Anordnung zurücksetzen“ führt zur Vorgabe.
- **Aufklappbare Navigation:** Bereiche mit mehreren Seiten klappen in der Seitenleiste auf (Tastatur, merkt den Zustand).
- **Glow-Schalter** im Darstellungsdialog: Akzente leuchten leicht, vor allem im Dunkelmodus.
- **Schnellere Seiten:** Seiten werden erst beim Aufruf geladen, gehashte Dateien lange gecacht, statische Dateien
  komprimiert. Gemessen mit gedrosseltem Netz (1,6 Mbit/s, 150 ms): erster Besuch etwa 5,3 s auf 2,3 s, weiterer Besuch
  etwa 1,1 s auf 0,4 s.

### Geändert

- Der breite Anlagenstatus-Block oben in der Übersicht entfällt; die Kachel „Anlagenstatus“ zeigt die drei Riegel weiter
  getrennt, und eine einzeilige Meldung erscheint, wenn die Anlage nicht schaltet.
- Abstände auf der Seite „Betrieb & Freigaben“ überarbeitet.
- Alle Karten auf „Konto & Sicherheit“ sind gleich breit (820 px).

### Behoben

- **Temperaturmodi:** Das Feld „Reihenfolge“ ragte über den Kartenrand.
- **Die Aussagen zu 0.18.0 waren in zwei Punkten falsch.** Das Formular für neue Schaltpunkte und Zeiträume im Wochenplan
  und die Anzeige von Takt-Phase, Taktquelle, Frist und Sensor-Timeout in der Notbetrieb-Aktortabelle waren schon in
  0.18.0 enthalten, nicht offen. Berichtigt in diesem Changelog, in `docs/STATUS.md` und in den Unterlagen unter
  `docs/ui-migration/`.
- **`docs/wohnung.md` beschrieb noch die alte Oberfläche** (fünf Reiter, Zeiträume 3 Tage). Sie ist für die neue
  Oberfläche neu geschrieben.
- **Das Glossar sprach noch von zwei Oberflächen.** Es gibt eine; das Profil der Gruppe trennt die Verwaltungsbereiche
  vom Wohnbereich, der Wochenplan hängt allein am Recht `schedule.manage`. Quelle und erzeugte Dateien
  (`docs/glossar.md`, `site/glossar.html`) sind angepasst.

---

## 0.18.0 — 2026-10-17

### Beim Upgrade zu wissen

- **Eine Migration** (Dashboard-Layouts je Benutzer, Alembic `a7c3e91d5b24`).
- **Das Abbild baut das Frontend selbst.** Node läuft nur in einer Build-Stufe, im Endabbild ist es nicht enthalten.
- **Alte Lesezeichen leiten weiter** (alle früheren GET-Pfade führen auf `/app`). Alte Formular-POSTs gibt es nicht mehr.
- **Der Kiosk-Link `/kiosk/{token}` bleibt gültig** und führt auf die neue Kioskansicht. Die braucht JavaScript; die
  alte Kioskseite lief ohne.
- **Home-Assistant-Ingress bleibt nutzbar** (Asset-Pfade relativ, der Präfix wird zur Laufzeit eingesetzt).
- **Noch nicht an der echten Anlage erprobt:** Passkey-Anmeldung mit echtem Authenticator, Touchgeräte und der Betrieb
  unter Home-Assistant-Ingress. Die Tests decken das nicht ab; bitte einmal von Hand durchgehen.
- **Zwei Funktionen, die bei der Freigabe als offen galten, sind enthalten:** Das Formular „Neue Zeit anlegen“ im
  Wochenplan legt einen Schaltpunkt (Tag, Uhrzeit, Modus) oder einen Zeitraum (Tag, Von, Bis, Modus) ohne Zeiger oder
  Touch an. Die Aktortabelle im Notbetrieb zeigt Takt-Phase, Taktquelle und Frist, der Sensor-Timeout steht je Raum
  darüber.
- **Offene Entscheidungen des Projektinhabers** bleiben unverändert (Impressum der öffentlichen Seite, Abschluss von
  Phase 2, Ablösung des Altsystems, Übernahme der MQTT-Zugangsdaten im Add-on, Rest des Sicherheitsstands); siehe
  [docs/STATUS.md](docs/STATUS.md). Ob die neue Oberfläche am Sicherheitsstand von 2026-09-04 etwas ändert, ist nicht
  neu bewertet.

### Neu

- **Komplett neue Weboberfläche (Svelte 5).** Eine gemeinsame Shell für Bewohner und Verwaltung; was sichtbar ist, folgt
  den Rechten. Sieben Menübereiche und eine Einstellungssuche.
- **Persönliches Dashboard** mit Galerie, Layout je Benutzer gespeichert.
- **Wochenplan-Editor:** Ziehen, Duplizieren mit Alt, Entf, Rückgängig/Wiederholen und ein Formular.
- **Verlauf** mit Maus-Zoom, Datentabelle und CSV-Export.
- **Gerätekarte und Anlagenbild**; **eigene Seite für die Sonnenabsenkung**.
- **Akzentfarben** und Darstellung Hell, Dunkel oder System.
- **Kiosk als eigene Ansicht.**
- **Ereignisse** mit Freitext, Raumfilter, CSV-Export und Detailansicht.
- **Passkey-Anmeldung** in der neuen Oberfläche.

### Geändert

- Die Weboberfläche spricht den Session-JSON-Vertrag `/ui-api` und für den Kiosk `/kiosk-api`. REST-API, MCP und MQTT
  sind unverändert.
- **Mieter-Konten können Wochenplan-Zeiten ihrer Räume bearbeiten**, weil allein das Recht `schedule.manage` je Raum
  entscheidet, nicht mehr das Oberflächenprofil.
- **Anmeldung und Konto:** Längengrenzen bei der Anmeldung, gedrosselter Passwortwechsel, `last_seen`/`last_used`
  werden höchstens einmal je Minute geschrieben.
- Antworten tragen die Header `nosniff` und `no-store`.
- Gerätekarte und Schaltprotokoll verbergen Geräte unsichtbarer Räume.
- Die Datumsfilter des Schaltprotokolls schneiden am lokalen Tag.
- Die Zeitplan-Schreibwege sperren die Zone; die Versionsprüfung ist auch auf MariaDB atomar.
- Die Tastenzuordnung verlangt das Recht in jeder Zone des Bediengeräts.

### Entfernt

- Die alte Jinja/HTMX/Bootstrap-Oberfläche samt aller Formular-POSTs, des `/login`-Formulars und von `POST /logout`.
- Die HTML-Passwortänderung ohne bisheriges Passwort. Das eigene Passwort ändert nur noch `PUT /ui-api/account/password`
  mit dem bisherigen Passwort.
- Bewusst serverseitig geblieben: OAuth-Zustimmung, Passkey-JSON-Routen und die Einlösung des Kiosk-Links.

---

## 0.17.1 — 2026-10-15

### Beim Upgrade zu wissen

- **Keine Migration**, keine neuen Einstellungen. Es ändert sich nur die Zuordnungskarte; die
  Regelung selbst verhält sich unverändert.

### Behoben

- **Zuordnungskarte, Thermostatventile:** Die Betriebsart folgt jetzt aus den gezogenen Linien. Die
  Zone hat die Ausgänge „Heizbefehl“, „Sollwert“ und „Raumtemperatur“. Nur Heizbefehl:
  „thermoctl schaltet“. Sollwert und Raumtemperatur: „Ventil regelt selbst“. Nur Raumtemperatur:
  „Nur Raumtemperatur melden“ (ohne Heizbefehl-Linie). Bisher zeichnete die Karte auch dort einen
  Heizbefehl, und ein Sensor ließ sich nicht an `remote_temperature` ziehen; der Sensor bleibt an
  der Messquelle der Zone, die Karte erklärt den Weg.
- Die Karte zeichnet nur Linien, die die Regelung wirklich ausführt (auch die Datenfluss-Seite:
  ein Ventil in „Ventil regelt selbst“ ohne beschreibbaren Sollwert bekommt gar keine Werte).
- Beim Zurückstufen von „Ventil regelt selbst“ auf „Nur Raumtemperatur melden“ weist die Karte
  darauf hin, dass der Sollwert am Gerät stehen bleibt.
- Zwei gleichzeitige Änderungen am selben Ventil überschreiben die Betriebsart nicht mehr still.

---

## 0.17.0 — 2026-10-15

### Beim Upgrade zu wissen

- **Keine Migration.** Nichts ist von Hand zu tun.
- **Ein Gerät kann nur noch Aktor einer Zone sein.** Eine Zone darf mehrere Ventile haben, ein Ventil
  aber nur einer Zone dienen: Zwei Zonen mit gegensätzlichem Bedarf würden dasselbe Ventil sonst
  abwechselnd schalten, an Hysterese und Mindestschaltdauer vorbei. Die Regel gilt für **neue**
  Zuordnungen (Zuordnungsseite, Gerätetausch, Karte). Ein Ventil, das schon zwei Zonen dient, bleibt
  wie es ist und lässt sich weiter bearbeiten und lösen; es wird nicht automatisch geändert.
- **Abgelaufene Sitzung führt jetzt zum Login:** Wer ohne Anmeldung eine Seite im Browser öffnet,
  landet auf der Anmeldung und kommt danach zur gewünschten Seite zurück. REST und MCP antworten
  unverändert mit 401.
- **Ein Aktor, der in der Karte oder auf der Zuordnungsseite gelöst wird, bekommt keinen
  Ausschaltbefehl** (wie bisher). Ein gerade geöffnetes Ventil behält seinen letzten Zustand.

### Neu

- **Seite „Zuordnungskarte“** (`/devices/map`, Navigation „System“, Recht `device.read`; Verbinden und
  Lösen mit `device.manage` je Zone): Geräte und Zonen sind frei verschiebbare Knoten auf einer
  Fläche mit Verschieben und Zoomen. Ausgänge (liefern einen Wert) liegen rechts, Eingänge (nehmen
  einen Wert oder Befehl an) links, farbig nach Wertart. Eine Linie von einem Ausgang auf einen Eingang
  ordnet zu: Temperatur an die Messquelle einer Zone, Kontakt als Fensterkontakt, der Heizbefehl
  einer Zone an das Schalt- oder Thermostat-Eingang eines Geräts. Unpassendes wird mit Begründung
  abgelehnt. Linien lassen sich anklicken und entfernen. Ein Fühler oder Kontakt darf mehreren Zonen
  dienen. Verbindungen von Gerät zu Gerät werden nur als Entwurf gezeichnet und nicht gespeichert.
  Bedienung mit Maus, Touch und Tastatur; ohne JavaScript bleibt eine Verbindungsliste. Die bisherige
  Zuordnungsseite bleibt.
- **Anmeldung merkt sich die Zielseite** (siehe oben), auch beim Anmelden mit Passkey. Das Ziel wird
  streng geprüft: nur ein eigener Pfad, nie ein fremder Host.

---

## 0.16.0 — 2026-10-14

### Beim Upgrade zu wissen

- **Eine Migration, läuft beim Start:** `d8e3a51c7f24` ersetzt `zone_device.self_regulating`
  (Ja/Nein) durch `zone_device.thermostat_mode` (kurzer Text). Bestehende Zuordnungen bleiben,
  was sie waren: `false` wird `controlled`, `true` wird `self_regulating`.
- **Rückwärts verlustbehaftet:** Ein Downgrade macht `reading_only` zu `self_regulating`, weil
  das alte Modell keine reine Istwert-Betriebsart kennt; thermoctl schreibt solchen Ventilen
  danach wieder einen Sollwert.

### Neu

- **Seite „Datenfluss“** (Analyse → Datenfluss, `/zones/data-flow`, je Zone `/zones/{id}/data-flow`,
  Recht `zone.manage`): ein Flussdiagramm je Zone, welcher Wert von welchem Gerät kommt (Messquelle,
  Fensterkontakte, aufgelöster Sollwert) und wohin er geschrieben würde — je Aktor nach Betriebsart
  (Ein/Aus, Sollwert und Istwert mit Frostschutz bei offenem Fenster, nur Istwert), mit dem Namen der
  Geräteeigenschaft; Fehlendes gestrichelt. Schalter zeigen ihren echten Kanal (Zigbee2MQTT `state`,
  Meross als Schaltbefehl), ein Thermostat im Modus „thermoctl schaltet“ Ein (Sollwert + Modus) und
  Aus (Modus aus bzw. Mindestsollwert), und der Frostschutz erscheint auch, wenn „Fenster offen“
  aus der Temperaturabfall-Erkennung stammt. Auf dem Handy scrollt das Bild seitlich statt zu schrumpfen. Mermaid 11.4.1 wird mitgeliefert (`static/vendor/mermaid`,
  MIT), kein CDN; ohne JavaScript bleiben Quelltext und Kantenliste lesbar. Ändert nichts an der Anlage.
- **Drei Betriebsarten je Thermostatventil** statt „Ventil regelt selbst“ ja/nein
  (`domain/thermostat_mode.py`): `controlled` (thermoctl schaltet, wie bisher),
  `self_regulating` (Soll- und Istwert, wie bisher) und neu `reading_only`: thermoctl schreibt
  **nur** die gemessene Raumtemperatur an das Ventil, nie einen Sollwert und kein Ein/Aus —
  auch nicht bei offenem Fenster oder als Frostschutz und nicht bei der Übergabe im Notbetrieb.
  Zeitplan, Übersteuerung und Boost wirken auf ein solches Ventil nicht. Die Auswahl steht auf der
  Seite „Geräte“ der Zone (drei Möglichkeiten mit je einer Erklärung); jede Umstellung steht im
  Audit-Log. Beim Gerätetausch bekommt die neue Zuordnung bewusst wieder `controlled`, nicht
  die Betriebsart des alten Geräts.

---

## 0.15.0 — 2026-10-11

### Beim Upgrade zu wissen

- **Eine Migration, läuft beim Start:** `c4a9e2f71b35` legt zwei Tabellen an, `change_log` und
  `change_log_field`. Von Hand ist nichts zu tun.
- **Die Protokollierung beginnt ab diesem Start.** Ältere Änderungen stehen nicht im
  Änderungsprotokoll und lassen sich nicht darüber zurücknehmen; das Audit-Log daneben bleibt
  unverändert.
- **Der Standard bleibt:** MCP aus (`THERMOCTL_MCP_MODE=off`), keine neue Einstellung.
- **Aufbewahrung:** Einträge werden 365 Tage lang vorgehalten und danach im Tageslauf gelöscht.

### Neu

- **MCP-Werkzeug `temperature_history`:** liefert den Temperaturverlauf einer Zone
  (gemessen, wirksamer Sollwert, Sollwert vor der Sonnenabsenkung, Sonnenabsenkung, Anteil der
  Messungen mit Heizanforderung) in Zeitfächern samt Zusammenfassung und im selben Aufruf das
  Schaltprotokoll dieser Zone im Zeitraum. Recht `zone.read`; das Protokoll gehört nur dazu,
  wenn das Token `audit.read` hat, sonst ist es `null` mit Hinweis. Lücken bleiben Lücken,
  Unbekanntes `null`.
- **Änderungsprotokoll mit Zurückrollen:** Jedes schreibende MCP-Werkzeug
  (`set_control_parameters`, `move_schedule_point`, `override`, `cancel_override`, `boost`,
  `vacation`, `cancel_vacation`, `force_dry_run`, `set_sensor_failure_defaults`,
  `set_sensor_failure_policy`) schreibt in derselben Transaktion einen Eintrag: wer (Nutzer und
  Token), wann, welche Zone, je Feld Vorher und Nachher. Die Antwort trägt `change_id`.
- **Zwei neue MCP-Werkzeuge:** `list_changes` (Lesen, Recht `audit.read`) und `revert_change`
  (nimmt eine Änderung zurück). Damit hat der MCP-Server 27 Werkzeuge.
- **Seite „Änderungsprotokoll“** unter Analyse (`/changes`), mit Rücknahme nach Bestätigung.
- **Konflikt:** Zurückgenommen wird nur, wenn der aktuelle Wert noch der ist, den die Änderung
  gesetzt hat. Sonst wird die Rücknahme abgewiesen; mit `force` lässt sie sich ausdrücklich
  erzwingen (in der Oberfläche mit gesonderter Bestätigung) und steht dann als `forced` im
  Protokoll.
- **Nicht zurücknehmbar:** `force_dry_run`, `cancel_override` und `cancel_vacation`. Eine
  beendete Übersteuerung oder ein beendeter Urlaub lässt sich nicht wiederherstellen (der
  Zeitraum ist vorbei, ein neuer Eintrag wäre eine andere Übersteuerung); `force_dry_run`
  bleibt bewusst unumkehrbar, weil seine Rücknahme das Scharfschalten über MCP wäre, das es
  nicht gibt.
- **Rechte:** Die Rücknahme verlangt die Rechte der ursprünglichen Änderung; Lesen des
  Protokolls braucht `audit.read`.

### Korrigiert

- **`set_control_parameters` schrieb die Token-Kennung nicht ins Audit-Log.** Der Eintrag
  trug den Nutzer, aber nicht, über welches Token die Änderung kam. Jetzt steht sie in jedem
  Eintrag.

---

## 0.14.2 — 2026-10-11

Beim Upgrade nichts zu tun: keine Migration, keine neue Einstellung.

### Korrigiert

- **OAuth-Zustimmung als normaler Seitenwechsel:** Die Zustimmungsseite der OAuth-Anmeldung
  schickte das Formular per HTMX-XHR ab; die Weiterleitung zum Client (z. B. claude.ai) wurde
  cross-origin per XHR verfolgt und scheiterte am Preflight, die Zustimmung kam nie beim Client
  an und der Code war verbraucht. Jetzt normaler Seitenwechsel. Betroffene mussten die
  Verbindung neu starten; Bearer-Token waren nicht betroffen.

---

## 0.14.1 — 2026-10-11

### Beim Upgrade zu wissen

- **Nichts zu tun:** keine Migration, und der Standard bleibt MCP aus
  (`THERMOCTL_MCP_MODE=off`). Wer das Abbild ohne Add-on betreibt, bemerkt keinen Unterschied.
- **Home-Assistant-Add-on:** Wer die Einstellungen aus 0.14.0 über das freie Feld `env`
  gesetzt hat, kann sie in die neuen Felder übernehmen; ein Eintrag in `env` gewinnt
  weiterhin gegen das Feld, beides nebeneinander ist also nicht falsch, nur unübersichtlich.

### Neu

- **Add-on-Felder für MCP über HTTP:** `mcp_mode` (`off`, `path`, `port`), `mcp_path`,
  `mcp_port`, `public_url` und `mcp_public_url` sind echte, in der Oberfläche
  beschriftete Felder und nicht mehr nur über `env` zu erreichen. Leere Felder setzen
  nichts; eine ausdrücklich gesetzte Umgebungsvariable gewinnt wie bei den übrigen Feldern.
  `tools/env_to_addon.py` überträgt die fünf `THERMOCTL_*`-Variablen aus einer `.env`
  entsprechend in diese Felder.

---

## 0.14.0 — 2026-10-11

### Beim Upgrade zu wissen

- **Zwei Migrationen**, laufen beim Start (`alembic upgrade head`):
  - `b7d2e5a40c18` legt das neue Recht `control.disarm` an und vergibt es an **alle Gruppen
    und Token, die anlagenweit `control.arm` haben**.
  - `b721e49c6a30` legt die OAuth-Tabellen an und ergänzt `api_token` um `source` und
    `oauth_client_id`. Bestehende Token bekommen die Quelle `bearer`.
- **Verhaltenswechsel:** `force_dry_run` (MCP) verlangt jetzt `control.disarm` statt
  `control.arm`. Wer ein Token nach dem Upgrade neu zusammenstellt, setzt den Haken an der
  richtigen Stelle; die Migration überträgt bestehende Rechte.
- **Neue Einstellungen, alle optional:** `THERMOCTL_MCP_MODE` (`off`, `path`, `port`),
  `THERMOCTL_MCP_PATH`, `THERMOCTL_MCP_PORT`, `THERMOCTL_PUBLIC_URL`,
  `THERMOCTL_MCP_PUBLIC_URL`. Die Vorgabe `MCP_MODE=off` bedeutet: **es ändert sich nichts.**
- **Downgrade** unter `b721e49c6a30` **löscht alle OAuth-Token** (sie ließen sich sonst nicht
  mehr von Bearer-Token unterscheiden und gälten als dauerhafte Token weiter).
- **Home-Assistant-Add-on:** Es gibt keine eigenen Felder für die neuen Einstellungen; sie
  werden über das freie Feld `env` gesetzt. Neu ist ein optionaler Port 8001 für den Modus
  `port`, standardmäßig nicht veröffentlicht.

### Neu

- **MCP über HTTP**, in zwei Betriebsarten: `path` (Pfad der Weboberfläche, Vorgabe `/mcp`)
  oder `port` (zweiter Prozess im Container auf eigenem Port). Anbindung zum Beispiel mit
  `claude mcp add --transport http thermoctl <Adresse>`. Pflichtangaben, Adressen und
  Reverse-Proxy-Hinweise in [docs/mcp.md](docs/mcp.md) und
  [docs/self-hosting.md](docs/self-hosting.md) (Abschnitt 8c). Das stdio-Verfahren
  (`THERMOCTL_MCP_TOKEN`) bleibt unverändert.
- **Anmeldung per Bearer-Token oder per OAuth.** Das Bearer-Token wird wie bisher unter
  `/tokens` ausgestellt. Per OAuth registriert sich der Client selbst, der Nutzer meldet sich
  an und wählt auf einer Zustimmungsseite die Rechte aus. Zugriffs-Token gelten 1 Stunde,
  Refresh-Token 30 Tage und rotieren; die Wiederverwendung eines Refresh-Tokens sperrt die
  ganze Familie. OAuth-Token gelten nur am MCP-Endpunkt, die REST-Schnittstelle weist sie mit
  `401` ab.
- **Rechte-Vorauswahl „Read-only“ und „Read-write“** im Token-Formular und auf der
  Zustimmungsseite. `control.arm` steckt in keinem von beiden; Read-write enthält
  `control.disarm`.
- **Neues Recht `control.disarm`** (zurück in den Trockenlauf) für `force_dry_run`.
- **Die Tokenliste zeigt Quelle (`bearer`/`oauth`) und Client**; OAuth-Token lassen sich dort
  widerrufen, was auch die Refresh-Familie sperrt.
- **Ablehnungsgründe stehen im Werkzeug-Ergebnis**; jeder Aufruf schreibt `mcp.tool` mit
  `key_prefix` und `outcome` ins Log, Zugangsprüfung und OAuth-Vorgänge `mcp.http.auth` und
  `oauth.*`.
- **Schutz der offenen Endpunkte:** Registrierung ohne Rechte, 20 je Stunde und Quelladresse
  (hinter einem Proxy die Adresse des Proxys, siehe `FORWARDED_ALLOW_IPS`), Grenzen für nie
  benutzte Clients und offene Anfragen, tägliches Aufräumen; die Zustimmungsseite ist nicht
  einbettbar.

---

## 0.13.0 — 2026-10-11

Beim Upgrade nichts zu tun: keine Migration, keine neue Einstellung, keine neuen Optionen.

### Neu

- **Neue Seite „Verlauf" in der Wohnungssicht** (`/temperature-history`, fünfter Eintrag der
  Mieter-Navigation, Verweis auf der Seite Heizzeit): der Temperaturverlauf **aller eigenen
  Räume** mit Zeitraum 24 Stunden, 3 oder 7 Tage, einer Kachel je Raum, Vollbild und den Werten
  am Mauszeiger. Es ist dieselbe Kachel und dieselbe Zeichnung wie in der Anlagensicht, aber in
  Alltagssprache: „Gemessen", „Zielwert ohne Sonnenabsenkung", „Tatsächlicher Zielwert",
  „Heizanforderung" (ohne Aussage über die Wirkung im Raum), Sonnenabsenkung in Grad und in einem Satz erklärt, Lücken als
  „keine Daten", Fachbegriffe mit Verweis ins Glossar. So ist zu sehen, warum bei einem Zeitplan
  von 20,5 °C und 19,5 °C im Raum noch nicht angefordert wurde: Das grüne Band zeigt die
  Sonnenabsenkung. **Rechte:** Ein Mieter sieht ausschließlich Kacheln seiner eigenen Räume
  (Leserecht für Zonen, dieselbe Prüfung wie die übrigen Wohnungsseiten, kein neues Recht); die
  Adresse der Kachel eines fremden Raums antwortet wie die eines nicht vorhandenen (404), auch bei
  ungültigem Zeitraum. Die Anlagenseiten `/zones/history` und `/zones/{id}/history` bleiben für
  Mieter gesperrt, die Wohnungsseiten für Verwaltungskonten. Im Hintergrund trägt die Domäne
  (`domain/zone_history_chart.py`) die Beschriftungen jetzt als austauschbare Fassung (`Wording`);
  die Anlagensicht bleibt Wort für Wort unverändert.
  Ist die Anlage noch nicht scharf gestellt, steht auf der Seite derselbe Hinweis wie bei der
  Heizzeit: Der Verlauf zeigt dann, was die Regelung entschieden hätte.
- **Werte am Mauszeiger im Temperaturverlauf:** Fährt man mit der Maus über das Diagramm (oder
  tippt bzw. zieht mit dem Finger, oder bedient es mit den Pfeiltasten links/rechts, Pos1/Ende,
  Umschalt für größere Schritte, Escape zum Ausblenden), erscheinen eine senkrechte Linie und
  eine Wertebox mit der Ortszeit (nach der eingestellten Zeitzone, auch über die
  Zeitumstellung), Ist, Sollwert vor der Absenkung, wirksamem Soll, Sonnenabsenkung und Heizanforderung an
  dieser Stelle. Die Box zeigt nur, was Zeilen belegen: In einer Lücke und nach dem letzten
  Eintrag steht „keine Daten" (mit der Dauer der Lücke), nichts wird interpoliert oder über
  eine Lücke hinweg angezeigt; Altzeilen ohne aufgezeichneten Sollwert vor der Absenkung stehen als
  „unbekannt", ohne Absenkungsangabe als „Absenkung unbekannt". Bei 3 und 7 Tagen zeigt die Box den
  Mittelwert des Abschnitts („Mittelwert aus 27 Messungen, Abschnitt bis zu 17 Minuten") mit
  kleinstem und größtem Wert. Funktioniert in der Karte und im Vollbild, in allen vier
  Zeichnungen und in beiden Farbmodi; ohne JavaScript bleibt das Diagramm wie bisher lesbar.
  Die Daten stehen kompakt einmal je Karte im Markup (rund 11 bis 14 Kilobyte bei 600
  Abschnitten, etwa ein Zehntel der Antwort).
- **Neue Seite „Verläufe aller Zonen"** (Analyse → Zonenverläufe, auch als „Alle Verläufe" auf
  der Zonenliste): je Zone eine Kachel mit demselben Diagramm, ein Zeitraum (24 Stunden, 3 oder
  7 Tage) für alle, jede Kachel mit eigenem Vollbild und Link zur Zone. Die Kacheln laden
  nacheinander nach, sobald sie ins Bild kommen. Angezeigt werden nur Zonen, die man verwalten
  darf (`zone.manage`, wie die Einzelkarte); ohne dieses Recht ist die Seite leer, wie die
  Zonenliste. Die Seite gehört nur zur Anlagensicht.

### Behoben

- **Text des Schaltprotokoll-Eintrags der Sonnenabsenkung korrigiert.** Er sagte „Sonnenabsenkung
  -2,0 K: Zeitplan 20,5 °C, wirksam 18,5 °C"; der Wert ist aber der Sollwert vor der Absenkung und
  folgt auch einer Übersteuerung, dem Urlaub, einer Abwesenheit und der Betriebsart Aus. Jetzt
  heißt es „Sonnenabsenkung -2,0 K: Sollwert vor Absenkung 20,5 °C, wirksam 18,5 °C" (ebenso bei
  „geändert auf …"); der Hinweistext der Seite Schaltprotokoll, `docs/api.md` und `docs/mcp.md` sind
  nachgezogen. Die Texte werden beim Lesen erzeugt, die Korrektur gilt deshalb auch für ältere
  Einträge; gespeicherte Daten und Zahlen ändern sich nicht.
- **Beschriftung korrigiert: „Zeitplan-Soll" im Temperaturverlauf der Anlagensicht heißt jetzt
  „Sollwert vor Sonnenabsenkung".** Die Linie zeigt den Sollwert, bevor die Sonnenabsenkung
  ihn senkt; der folgt außer dem Zeitplan auch einer Übersteuerung (Boost), dem Urlaub, einer
  Abwesenheit und der Betriebsart Aus. „Zeitplan-Soll" war dabei falsch, sobald eines davon
  galt. Geändert sind Legende, Zusammenfassung („Zuletzt Sollwert vor Sonnenabsenkung …",
  „(Sollwert vor Sonnenabsenkung unbekannt)") und die Anzeige am Mauszeiger; die Zahlen und die
  Zeichnung bleiben unverändert. Die Wohnungssicht („Zielwert ohne Sonnenabsenkung") war schon
  richtig.

---

## 0.12.0 — 2026-10-10

### Neu

- **Temperaturverlauf je Zone:** Die Zonendaten zeigen oben Ist-Temperatur, Zeitplan-Soll,
  wirksamen Sollwert, Heizanforderung und Sonnenabsenkung als Diagramm. Zeitraum 24 Stunden,
  3 oder 7 Tage, mit Vollbildansicht (auf dem Telefon hochformatig gefüllt). Die Achse ist auf
  runde Ortszeit-Stunden beschriftet, die Sonnenabsenkung als deutlich grünes Band mit Angabe
  der Absenkung (bei wechselndem Betrag als Bereich), die Heizanforderung als eigene Spur
  unter der Zeichnung. Gezeichnet wird nur, was Zeilen belegen: Band, Spur und Sollstufen
  bestehen aus den Zeitspannen der Zeilen, ohne Mindestbreite und ohne Überbrückung von
  Pausen; eine Absenkung, die kürzer als ein Bildpunkt ist, zeigt ein Dreieck über der
  Zeichnung (zusätzlich zu ihrem unverbreiterten Band, solange es sichtbar ist). Istkurve
  und Sollwertlinien reißen in jedem Zeitraum bei mehr als 10 Minuten ohne Zeile
  ab. Die Istkurve ist ein beschrifteter Mittelwert je Abschnitt (in der Legende „bis zu"
  so viele Minuten; ein Punkt kann aus einer einzigen Messung stammen) mit hellem Bereich
  für kleinsten bis größten Wert; besteht ein Zeitraum oder ein durch Lücken abgetrennter
  Teil nur aus einem einzigen Abschnitt, zeigt ein schmaler Balken den Ausschlag; in einer
  Kette von Abschnitten bekommt ein Abschnitt den Balken, dessen Extremwert um mehr als ein
  Zehntel der Zeichenhöhe über die Nachbarn hinausragt. Die „bis zu“-Angabe ist aufgerundet.
  Zeitplan-Soll und wirksamer Soll tragen bei veralteten Daten einen Stand-Zeitpunkt. Die
  Heizspur nennt in der Legende, was sie zeigt: den Anteil der Zeit (nach Sekunden gewichtet,
  wie die Prozentzahl der Zusammenfassung) mit Heizanforderung je Abschnitt, nicht den
  genauen Zeitpunkt. „Ist" in der Legende ist die letzte Messung mit
  Uhrzeit. Ältere Zeilen ohne aufgezeichneten Zeitplan-Sollwert und ohne Absenkungsangabe
  erscheinen als „Absenkung unbekannt (vor der Aufzeichnung)", nicht als „keine
  Absenkung"; in einem Fenster mit alten und neuen Zeilen gilt „keine Sonnenabsenkung"
  nur für den aufgezeichneten Teil. Eine Textzusammenfassung (Wertebereich, Heizanforderung, Sonnenabsenkung,
  erfasste Zeit, Zeit ohne Temperaturwert) steht unter dem Diagramm.

- **Die Sonnenabsenkung ist im Schaltprotokoll erkennbar.** Senkt sie den Sollwert einer Zone
  ab (etwa Zeitplan 20,5 °C, wirksam 18,5 °C), steht das jetzt mit Beginn, Änderung des
  Betrags und Ende als Eintrag der Art **Absenkung** im Schaltprotokoll — mit Zeitplan-Sollwert
  und wirksamem Sollwert, z. B. „Sonnenabsenkung -2,0 K: Zeitplan 20,5 °C, wirksam 18,5 °C".
  Bisher stand das nur im Begründungstext der Schattenentscheidung, und man suchte vergeblich,
  warum der wirksame Sollwert stundenlang unter dem Zeitplan lag. Ein Eintrag entsteht je Zustandswechsel einer
  Zone, nicht je Zyklus. Oberfläche, REST (`entry_kind: "absenkung"`) und MCP zeigen dasselbe;
  der Filter „Ergebnis" blendet diese Einträge wie die Notbetriebsentscheidungen aus. An der
  Regelung selbst ändert sich nichts.
  Die Zonenauswahl des Schaltprotokolls führt auch Zonen auf, die nur Absenkungseinträge und
  keinen Gerätebefehl haben; wählt man eine Zone dort, zeigt das Protokoll beides. Die
  Absenkungseinträge werden aus dem Schattenprotokoll (`shadow_decision`) abgeleitet, nicht
  gespeichert: Sie folgen dessen Aufbewahrungsfrist und dem heutigen Zonennamen, und am Anfang
  der verbleibenden Historie kann eine schon laufende Absenkung als neuer „Beginn" erscheinen.
- **Glossar der Fachbegriffe.** Unter `/glossar` erklärt die Oberfläche 54 Begriffe in
  einfachen Worten — Hysterese, Mindestschaltdauer, PI-Regelung, Sonnenabsenkung,
  Ersatzquelle, Echo-Regel, Ausgleichswert, Notbetrieb, Festtakt, Außenkennlinie,
  Rückkehrprüfung, Trockenlauf, Schattenbetrieb und weitere. Die Seite ist alphabetisch,
  hat Sprungmarken von A bis Z und ein Suchfeld und steht beiden Oberflächen offen
  (Anlagensicht: Seitenleiste unter „Hilfe", Wohnungssicht: Fußbereich). Neben neun
  erklärungsbedürftigen Stellen — Regelparameter der Zone, Regelvorgaben und Betriebsseite —
  führt ein kleines Fragezeichen direkt zum passenden Eintrag.
- **Eine einzige Quelle:** Die Begriffe stehen in `thermoctl/data/glossar.json`.
  [docs/glossar.md](docs/glossar.md) wird daraus mit `python -m tools.generate_glossary`
  erzeugt; ein Test schlägt fehl, wenn beide auseinanderlaufen.

- **Korrigierte Hinweise:** Die Doku zum Notbetrieb (`docs/bedienung.md`) und der Hinweis auf der
  Betriebsseite zum zweiten Riegel beim Scharfschalten (gilt für MQTT **und** Meross) sind gegen den
  Quelltext berichtigt. Die pauschale Aussage über die Häufigkeit der PI-Regelung steht nicht mehr
  in Oberfläche, README und API-Docs; die Zahlentabelle ist als Modellrechnung gekennzeichnet.
- **Öffentliche Seite** (`site/`, erzeugt aus `thermoctl/data/glossar.json` und den Demo-Screenshots
  mit `python -m tools.generate_landingpage`) und der Workflow `.github/workflows/pages.yml` für
  GitHub Pages. Für den laufenden Betrieb der Anwendung ohne Bedeutung.

### Beim Upgrade zu wissen

- **Eine Migration** (`f6c3a8d19b42`): zwei neue Spalten an `shadow_decision`
  (`scheduled_setpoint_c`, `solar_setback_k`) und ein Index darauf. Bestehende Zeilen bleiben
  leer — frühere Absenkungen werden nicht aus dem Text zurückgeraten und erscheinen deshalb
  nicht im Schaltprotokoll; es zählt ab dem ersten Regelzyklus nach dem Upgrade. Eine
  Absenkung, die beim Upgrade gerade läuft, erscheint mit ihrem Beginn zu diesem Zeitpunkt.
  Der Index wird auf großen Beständen (einige hunderttausend Zeilen) beim Start der Migration
  einmalig aufgebaut; das dauert Sekunden.
- Neue Werte in REST und MCP: `entry_kind: "absenkung"`, `source: "sonnenabsenkung"`,
  `outcome: "absenkung_beginn"` / `"absenkung_aenderung"` / `"absenkung_ende"`. Wer das
  Schaltprotokoll maschinell liest und unbekannte `entry_kind`-Werte nicht verträgt, muss sie
  berücksichtigen.

---

## 0.11.1 — 2026-10-04

Korrekturen zu 0.11.0, beim ersten Hinsehen auf die laufende Anlage gefunden. Beim Upgrade
nichts zu tun: keine Migration, keine neue Einstellung.

### Behoben

- **Ausgleichswerte der Notbetriebs-Thermostate gingen beim Speichern verloren.** Unter
  Zonen → Regelparameter blieb das Feld „Ausgleichswert" je Thermostat leer, auch wenn ein
  Wert gespeichert war; wer die Seite speicherte (Berechtigung `device.manage`), löschte
  damit still alle Ausgleichswerte der Zone. Das Feld zeigt den gespeicherten Wert jetzt an,
  ein Speichern ohne Änderung lässt ihn stehen, und nach einer abgewiesenen Eingabe bleibt
  der getippte Wert im Feld. Wer unter 0.11.0 Ausgleichswerte gesetzt und danach die Seite
  gespeichert hat, muss sie einmal neu eintragen. Ein leeres Feld entfernt den Wert weiterhin
  (die Zone rechnet dann wie mit 0 K); das steht jetzt als Hinweis am Feld.
- **Der Notbetriebs-Hinweis nannte bei Zonen mit Thermostat und Fußbodenkreis nur eines von
  beidem.** Er nennt jetzt beide, etwa „Thermostat regelt selbst; Fußboden taktet 10/20 min".
- **Schaltprotokoll:** Bei 1280 px liefen lange Ergebnis- und Begründungstexte über ihre
  Spalte hinaus; sie brechen jetzt an Trennstellen um.

### Geändert

- **Entscheidungsgründe lesen sich einheitlich:** Dezimalkomma, Leerzeichen vor der Einheit
  („Ist 19,9 °C … Hysterese 0,10 K"). Bei der PI-Regelung heißt es „Abweichung" statt
  „Fehler" und der Tastgrad steht gerundet in Prozent („3,6 %") statt mit siebzehn
  Nachkommastellen. Reine Textänderung, die Regelung selbst ist unverändert. Bereits
  gespeicherte Gründe im Verlauf behalten ihre alte Schreibweise.
- **Doku:** zwei neue Bilder (Regelvorgaben-Karte „Notbetrieb", Notbetrieb in den
  Regelparametern einer Zone), das Schaltprotokoll-Bild neu.

## 0.11.0 — 2026-10-03

Neu in 0.11.0: **Notbetrieb bei Sensorausfall.**

> ### ⚠ Verhaltensänderung beim Upgrade
>
> **Der Notbetrieb bei Sensorausfall wird für alle bestehenden Zonen automatisch
> aktiviert; neu angelegte Zonen starten ebenfalls damit.** Bis 0.10.1 tat `thermoctl`
> bei einem Sensorausfall nichts Eigenes, jetzt greift es ein:
>
> - Fällt in einer Zone der Temperatursensor aus — und gibt es keine brauchbare
>   Ersatzquelle über die Thermostat-Thermometer der Zone —, **takten Fußbodenkreise**
>   (Vorgabe 10 Minuten an, 20 Minuten aus; nach der Außentemperatur-Kennlinie, sobald
>   ein Außenwert vorliegt).
> - **Heizkörper-Thermostate werden einmal** auf `manual` und den Notsollwert
>   (Vorgabe 20 °C) gestellt und danach nicht mehr angesprochen. Sie regeln dann selbst.
> - **Bei Rückkehr** des Sensors wird der vorherige `operating_mode` des Thermostats
>   einmal zurückgeschrieben.
> - **Meldung** bei Beginn und bei Entwarnung (Schalter `notify_sensor_faults`).
>
> **Wer das für eine Zone nicht will:** unter „Parameter" der Zone (Zonen →
> Regelparameter) „Notbetrieb für diese Zone aktivieren" ausschalten.
>
> **Ein Downgrade** (Alembic `downgrade` unter `d4a81c6e5b29`) setzt den Notbetrieb für
> **alle** Zonen auf aus; wer ihn vorher von Hand für einzelne Zonen eingeschaltet hatte,
> muss ihn nach erneutem Upgrade selbst wieder setzen.

### Hinzugefügt

- **Ersatzquelle bei Sensorausfall.** Fällt der Wandfühler aus, nimmt die Zone die
  **kälteste** Messung der ihr zugeordneten Thermostat-Thermometer, korrigiert um einen
  Ausgleichswert je Thermostat (`korrigiert = roh − Ausgleich`, Vorgabe 0 K), und regelt
  damit weiter. **Echo-Regel (Bosch BTH-RA):** Solange `thermoctl` dem Thermostat eine
  externe Temperatur schreibt, ist dessen Messwert ein Echo und keine unabhängige
  Messung; er zählt erst, wenn er frühestens 30 Minuten nach dem letzten Sendeversuch
  entstanden ist. Erst wenn keine Quelle brauchbar ist, beginnt der Notbetrieb.
- **Notbetrieb: Takt der Fußbodenkreise.** Festtakt (Vorgabe 10 Minuten an / 20 Minuten
  aus) oder, mit Außenwert, eine Außentemperatur-Kennlinie (Vorgabe: −10 °C 20/10 Minuten,
  0 °C 10/20, ab 15 °C aus; als Zeilen bearbeitbar). Mindest-Ein-/Aus-Dauern des
  tatsächlichen Relaiszustands gelten über Ein- und Austritt hinweg.
- **Notbetrieb: Übergabe an Thermostate, einmal.** Genau ein Schreibvorgang je Episode
  (`manual` und Notsollwert), ein weiterer bei Rückkehr (gemeldeter Vorwert), sonst
  Schweigen — auch nach einem Neustart oder Absturz kein zweiter Versuch.
- **Betriebsseite (Anlagensicht → Betrieb):** je Zone Stufe, aktive Quelle,
  Rückkehrfortschritt, Takt-Phase und -Frist, Übergabe- und Rückstellungsstatus, plus ein
  **Vergleich Ersatzquelle ↔ Wandfühler** der letzten Tage mit vorgeschlagenem
  Ausgleichswert als Grundlage für die Kalibrierung.
- **Anzeige** des Notbetriebs auf Start, Wohnungssicht und Kiosk in Klartext ohne
  Fachbegriffe; das Schaltprotokoll zeigt Notbetriebsentscheidungen mit.
- **Konfiguration** über Oberfläche (Regelparameter der Zone, Karte „Notbetrieb bei
  Sensorausfall" unter Regelvorgaben), REST (`GET/PUT /api/v1/control/sensor-failure-defaults`,
  `GET/PUT /api/v1/zones/{id}/sensor-failure`, `GET /api/v1/zones/{id}/emergency-state`) und
  MCP (`read_emergency_state`, `read/set_sensor_failure_defaults`,
  `read/set_sensor_failure_policy`).
- **Meldungen:** je Störung eine Meldung beim Eintritt und eine Entwarnung; bricht der
  Dienst dazwischen ab, wird die Meldung genau einmal wiederholt (lieber doppelt als
  gar nicht). Vergleichs- und Entscheidungsdaten des Notbetriebs unterliegen der
  Aufbewahrungsfrist der Schattenentscheidungen.

### Behoben

- **Downgrade-Migrationen des Notbetriebs vertragen jetzt vorhandene Daten**; der Rückweg
  scheiterte zuvor an Zeilen mit den neuen Werten.
- **Das Notbetriebs-Formular speichert atomar:** ein ungültiger Wert verwirft die ganze
  Eingabe, statt einen Teil zu schreiben.
- **Unvollständige Kennlinienzeilen werden abgewiesen**, statt still ignoriert zu werden.

## 0.10.1 — 2026-09-27

### Behoben

- **Zonen → Regelparameter (`/zones/{id}/parameters`): zwei "Speichern"-Knöpfe für
  eine Seite, einer davon verlor die Änderung.** Der Schalter „Fenster aus
  Temperatursturz erkennen" stand in einem eigenen, zweiten `<form>` mit eigenem
  Knopf direkt unter dem Hauptformular (Regelparameter, Schutzlauf-Einstellungen,
  PI-Regelung).
  Wer den Schalter umlegte und dann den *anderen*, oben stehenden Knopf drückte,
  verlor die Änderung — für einen Betrachter sieht die Seite wie ein
  zusammenhängender Einstellungsbereich mit zwei gleichlautenden Knöpfen aus. Beide
  Formulare sind jetzt eins; der frühere eigene Endpunkt
  `/zones/{id}/window-temp-drop-detection` ist entfernt (nur von dieser Seite
  benutzt — REST und MCP haben dieses Feld nie exponiert und sind unverändert).
  Die Domänenregel selbst (`domain.zone_settings.set_window_temp_drop_detection`)
  bleibt unverändert und wird vom gemeinsamen Formular nur zusätzlich aufgerufen.
  Projektweite Suche nach demselben Muster (mehrere Formulare, die für den Nutzer
  wie ein Bereich aussehen): kein weiterer bestätigter Fall gefunden.

- **Die "−"/"+"-Sollwertknöpfe zeigten ihr Zeichen sichtbar zu tief** -- auf
  der Übersicht (`.tc-stage`), der Wohnungssicht-Startseite (`.tc-stepbtn`)
  und im Kiosk (`.kiosk-stage`, dort mit rund 2 px am stärksten). Ursache war
  eine Schriftmetrik-Eigenheit: die Zeilenbox eines Zeichens zentriert
  `display: flex`/`align-items: center` zuverlässig, die tatsächlich
  gezeichnete Tinte darin aber nicht -- deren Lage relativ zur Zeilenbox
  hängt von Ascent/Descent der jeweiligen Schrift ab, nicht vom Zeichen
  selbst. Behoben mit einem gemeinsamen Inline-SVG-Icon
  (`thermoctl/web/templates/icons.html`) statt der Textzeichen -- ein Pfad
  mit fester, zu seiner eigenen Fläche symmetrischer Geometrie lässt sich
  unabhängig von Schrift und Plattform zentrieren. Ein erster Versuch (ein an
  der macOS-Systemschrift kalibrierter, asymmetrischer `padding-block`-
  Ausgleich) überkorrigierte auf jeder anderen Schrift in die
  Gegenrichtung -- per Kreuzreview gefunden, bevor er veröffentlicht wurde.
  Beiläufig behoben: die Tippfläche auf der Übersicht war mit 32×34 px unter
  der sonst geltenden 44-px-Mindestgröße, jetzt 44×44 px. Neuer
  Regressionstest `browser_tests/test_icon_centering.py`, gegen vier
  unterschiedliche Schriften.

- **PI-Regelung: ein veralteter Messwert wurde von PI übersehen, wenn gleichzeitig
  eine Mindestschaltdauer geblockt hätte.** Sicherheitsrelevanter Fund aus dem
  Kreuzreview des Eintrags unten. `_pi_gate_reason()` erkannte einen veralteten
  Sensor bisher nur am Antwortcode von `decide()` -- der aber erst in Regel 6
  vergeben wird, während die gewöhnliche Mindestschaltdauer (Regel 5) davor liegt
  und den Zyklus mit einem anderen Code beenden kann, bevor Regel 6 je erreicht
  wird. Auf einem solchen Zyklus lief PI unbeirrt gegen den normalen Sollwert und
  den veralteten Messwert weiter, statt auf den Frostschutz-Sollwert
  zurückzufallen. **Was sich an der Anlage ändert:** Bei einem veralteten Messwert
  verhält sich eine PI-Zone jetzt in jedem Fall exakt wie eine reine
  Hysterese-Zone. Behoben durch einen eigenen, direkt aus der Situation berechneten
  Sensorstatus-Parameter, der nicht mehr durch eine andere Regel verdeckt werden
  kann.
- **PI-Regelung: eine unter Hysterese begonnene Phase konnte ihre eigene
  Mindestschaltdauer umgehen, sobald PI die Steuerung übernahm.** Betraf drei
  Fälle: den Übergang Hysterese→PI selbst (PI wird aktiviert oder wieder
  geeignet, während eine Phase noch innerhalb ihrer Hysterese-Mindestdauer
  gehalten wird); die Rückkehr aus einem vorübergehenden Zustand (Sensorausfall,
  offenes Fenster, Aus-Modus/Frostschutz, Wiederanlauf-Wartezeit nach einem
  Fenster) mitten in einer solchen Phase; und einen Sonderfall, in dem ein
  solcher Zustand sogar eine bereits laufende Warteperiode nach dem Aktivieren
  von PI löschen konnte. **Was sich an der Anlage ändert:** Eine Phase, die unter
  Hysterese begonnen hat, wird jetzt unter allen Umständen für die volle
  Hysterese-Mindestdauer gehalten -- unabhängig davon, wann oder auf welchem Weg
  PI danach übernimmt, und unabhängig davon, wie oft zwischenzeitlich ein
  vorübergehender Zustand zurückgesetzt hat. Eine von PI selbst begonnene Phase
  ist davon unberührt und folgt weiterhin PI's eigenen, kürzeren Mindestdauern.
- **PI-Regelung: der Schattenlauf berichtete die 300s-Hysterese-Mindestdauer,
  nicht PI's eigene, kürzere Mindestdauern.** `would_heat` selbst folgte schon
  immer PI's eigenen Werten (`pi_min_on_seconds`/`pi_min_off_seconds`) -- die
  hartverdrahtete 300s-Regel hat nie tatsächlich blockiert, wenn PI wirksamer
  Regler ist. Der Fehler saß in der protokollierten Begründung
  (`shadow_decision.outcome_code`/`.reason`): auf genau den Zyklen, auf denen
  PI eine Umschaltung entgegen der Hysterese-Mindestdauer durchgesetzt hat,
  stand dort weiterhin "gesperrt_mindestdauer" mit "Mindestdauer 300s ... die
  Heizanforderung bleibt unverändert" -- widersprüchlich zur tatsächlich
  geänderten Heizanforderung und irreführend, welche Mindestdauer wirklich
  galt. Betroffen davon: Betriebsseite, Schaltprotokoll, REST-API und
  MCP-Server (alle lesen dieselbe Spalte unverändert weiter). Behoben in
  `services/shadow_run.py::_process_zone`: Sobald PI der wirksame Regler ist
  und `decide()` selbst mit der Hysterese-Mindestdauer geblockt hätte, wird
  Grund und Code vollständig aus PI's eigener Entscheidung aufgebaut, nicht
  aus der dann unzutreffenden Hysterese-Antwort. Als Nebeneffekt behoben: der
  Ventilschutz-Marker wurde nicht geräumt, wenn PI eine solche Blockade
  überstimmt hat (dieselbe Ursache wie der 2026-09-02 behobene Fall für
  reine Hysterese-Zonen). Keine Migration, kein Verhalten am Schaltverhalten
  selbst geändert -- nur die Begründung stimmt jetzt.

## 0.10.0 — 2026-09-26

### Hinzugefügt

- **Kiosk: eine zweite, kompakte Ansicht für kleine Wandtabletts (480×480).**
  Die bisherige, scrollende Tafel-Darstellung blieb erhalten und ist weiterhin
  die Vorgabe für breitere Geräte; neu ist eine zweistufige Panel-Ansicht --
  ein festes 2-Spalten-Raster mit allen Zonen auf einen Blick, und ein
  flächendeckender Detailbereich je Zone, den ein Antippen der Kachel öffnet
  und der nach Zurück oder 45 s ohne Bedienung wieder schließt. Umschaltbar über
  `?ansicht=panel`/`?ansicht=tafel`/`?ansicht=auto` (Vorgabe: automatisch nach
  Bildschirmbreite), gemerkt in einem eigenen Cookie.

- **Bilder in der Doku.** Die README zeigt jetzt, wie thermoctl aussieht, und
  verweist auf zwei neue Anleitungen: `docs/bedienung.md` beschreibt beide
  Oberflächen für den Betreiber, `docs/wohnung.md` ist zum Weitergeben an
  Bewohner gedacht — nur die Wohnungssicht, ohne Technik. `self-hosting.md`,
  `inbetriebnahme-schattenbetrieb.md` und `scharfschalten.md` zeigen die Seite,
  um die es im jeweiligen Schritt geht.
- **Screenshots per Werkzeug.** `.venv/bin/python -m tools.screenshots --doku`
  startet einen eigenen Server mit erfundenen Demodaten und erzeugt die in der
  Doku eingebundenen Bilder neu; ohne `--doku` entstehen alle rund hundert
  Ansichten im ignorierten `var/bilder/`. Ein Test meldet jede neue Seite, die
  weder aufgenommen noch begründet ausgeschlossen ist.

### Geändert

- **SQLAlchemy auf `<2.1` gepinnt.** 2.1.1 brach mypy an fünf Stellen, ohne
  dass sich an den betroffenen Dateien etwas geändert hätte; die Testsuite
  selbst läuft mit 2.1.1 unverändert grün. Umstieg auf 2.1 folgt als eigener
  Auftrag, siehe `docs/STATUS.md`.
- **Im Kiosk fällt der Schriftzug „thermoctl" weg**, in beiden Formen. Ein
  Wandtablett zeigt die Räume, nicht den Produktnamen. Der Link „Quelltext
  (AGPL-3.0)" bleibt und steht in der Panel-Detailebene jetzt zusätzlich in
  deren Kopfzeile, weil der Dialog ihn vorher verdeckte.

### Behoben

- **Zwei schnelle Tipps auf "Sollwert anheben" konnten den zweiten Tipp
  wirkungslos verschwinden lassen, ohne Fehlermeldung.** Die drei Kiosk-
  Formulare (Sollwert, Boost, Übersteuerung aufheben) tauschten `#kiosk-body`
  vollständig aus; nichts hinderte einen zweiten Tipp daran, den Knopf noch
  vor dem Austausch erneut zu treffen. Der Knopf sperrt sich jetzt sichtbar
  für die Dauer der eigenen Anfrage (`hx-disabled-elt`, Bootstraps
  `fieldset:disabled .btn` ohne eigenes CSS) statt einen Tipp leise zu
  verwerfen -- ein gesperrter Tipp bleibt erkennbar, kein späterer geht
  dauerhaft verloren. Ohne JavaScript unverändert eine gewöhnliche,
  sequenzielle Formularübermittlung.

- **Auf „Bediengeräte" gingen gespeicherte Kanaleinstellungen beim nächsten
  Laden verloren.** Das Lese-Kanal-Formular zeigte die Kanalart immer als
  „Sollwert der Zone" an, egal was gespeichert war -- der nächste Speichern
  eines anderen Feldes schrieb diesen falschen Wert zurück. Im
  Schreib-Kanal-Formular fehlten alle fünf Felder (Kanalart, Quellgerät, Zone,
  fester Text, feste Zahl) nach dem Neuladen ganz. Zusätzlich leert das
  Speichern jetzt Felder, die zur gewählten Kanalart nicht passen, statt sie
  unsichtbar in der Datenbank stehen zu lassen. Eine feste Zahl mit mehr als
  einer Nachkommastelle (z. B. per API gesetzt) wird jetzt ungerundet
  angezeigt, ein unverändertes Speichern rundet sie nicht mehr ab.
- **`/tokens` und `/kiosk-tokens` stürzten mit Serverfehler ab**, wenn die
  Gültigkeitsdauer keine Zahl war, statt eine Fehlermeldung im Formular zu
  zeigen.
- Ein toter, abgeschalteter zweiter „Tastenbelegung"-Editor auf der
  Geräte-Zuordnung entfernt.

- **Zwei Knöpfe am Kiosk-Wandtablett waren knapp unter der Mindestgröße für ein
  Tippziel.** "Nächste Schaltung vorziehen" und "Übersteuerung aufheben" kamen
  auf 42 statt 44 px -- betraf jeden `.btn` im Programm, nicht nur diese zwei.

- **Das Bearbeitungsformular der Bediengeräte blieb meist verborgen.** Die
  Vorlage verglich eine Geräte-ID mit einer Menge von Zonen-IDs; ob ein Verwalter
  die Formulare sah, hing an der Nummerierung. Die Rechteprüfung beim Speichern
  war davon nie betroffen.
- **Der Raumfühler fehlte in der Auswahl der Temperaturquellen** auf
  „Bediengeräte" und scheiterte beim Speichern an „Quellgerät nicht gefunden".
- **Lange Raumnamen brachen in den Raumreitern mitten im Wort um.** Die Leiste
  scrollt jetzt seitlich. Dasselbe traf die Raumkarten der Wohnungssicht am
  Telefon.
- **Schaltprotokoll, Benutzer und Geräte liefen bei 1280 px aus ihren Spalten.**
  Im Schaltprotokoll überlappten Zeitpunkt und Quelle, und Wörter brachen mitten
  durch; bei den Benutzern brachen Schaltflächen um, bei den Geräten ragte der
  Statuschip aus seiner Spalte. Die Spaltenbreiten sind jetzt am Inhalt bemessen,
  mobil greift für alle drei dieselbe Kartenform.
- **Die mobile Navigation der Anlagensicht öffnete außerhalb des Sichtbereichs,
  wenn die Seite zuvor gescrollt war.** „Navigation" (Kopfzeile) und „Mehr"
  klappten dieselbe Seitenleiste im Seitenfluss auf; stand man weit unten, war
  sie danach unsichtbar. Der Kopfzeilen-Knopf ist entfernt, „Mehr" ist jetzt der
  einzige mobile Zugang und öffnet die Seitenleiste als feste Schublade über dem
  Inhalt (mit Hintergrund, Escape, Tippen daneben und eigenem Schließen-Knopf) --
  unabhängig von der Scrollposition. Am Desktop bleibt sie unverändert fest.
- **Mobile Zeilenumbrüche mitten im Wort** auf Zonen, Schnittstellen,
  Einstellungen, Gruppen, Tokens, Kiosk-Tokens, Audit-Protokoll, Bediengeräten
  und der Geräte-Zuordnung einer Zone behoben -- zu enge Tabellenspalten bzw.
  Formularzeilen ließen dort die globale Notbremse gegen überlange Namen
  (`overflow-wrap: anywhere`) auch gewöhnliche Beschriftungen zerreißen. Der
  Wochenplan bleibt als Woche nebeneinander, jetzt aber horizontal scrollbar
  statt bis zur Unlesbarkeit schrumpfend.
- **Mehrere Auswahlfelder auf `/controllers`, `/zones/{id}/devices` und in
  den Einstellungen (Außentemperaturquelle) saßen bei 390px nebeneinander
  statt gestapelt und zeigten nur ihren abgeschnittenen Text.** Bootstraps
  Zeilenraster gibt jedem Feld ohne eigene Breitenklasse volle Breite; die
  unqualifizierte Klasse hob das bei jeder Bildschirmbreite auf, nicht erst
  ab einem Umbruchpunkt. Am Desktop unverändert.

**Beim Upgrade beachten:** keine Migration. Neu ist das Cookie
`thermoctl_kiosk_ansicht` (merkt sich Tafel- oder Panel-Ansicht am
Kiosk-Wandtablett, ohne Einfluss auf Token, Rechte oder Sitzung) -- kein
Betreibereingriff nötig, es entsteht beim ersten Wechsel der Ansicht von
selbst.

---

## 0.9.5 — 2026-09-14

**An der Anwendung ändert sich nichts.** Diese Freigabe gibt es nur, damit das
Home-Assistant-Add-on eine neue Versionsnummer bekommt.

### Add-on

- **Der Eintrag in der Home-Assistant-Seitenleiste ist jetzt für alle Nutzer
  sichtbar, nicht nur für Administratoren.** Das Add-on setzt `panel_admin: false`.
  Bisher galt die Vorgabe des Supervisors (`true`): Wer in Home Assistant kein
  Administrator war, sah thermoctl gar nicht — obwohl thermoctl seine eigene
  Anmeldung hat und selbst entscheidet, wer was darf. Die Rechteprüfung liegt
  unverändert bei thermoctl; Home Assistant zeigt nur den Weg dorthin.
- Warum dafür eine Anwendungsversion nötig ist: Home Assistant übernimmt eine
  geänderte `config.yaml` erst mit einer neuen `version`, und die muss auf ein
  Abbild zeigen, das es auf ghcr.io wirklich gibt. Also `0.9.5` hier, `0.9.5`
  dort — mit demselben Inhalt wie 0.9.4.

Beim Upgrade nichts zu tun: keine Migration, keine neue Einstellung, keine
Änderung an Rechten oder Gruppen.

## 0.9.4 — 2026-09-11

**Wer Meross-Steckdosen schaltet, sollte aktualisieren.** Bis hierher konnte sich
thermoctl selbst aus der Meross-Cloud aussperren und kam ohne Zutun nicht wieder
heraus.

### Behoben

- **thermoctl hielt seine eigene Anmeldesperre aufrecht.** Ein gescheiterter
  Schaltbefehl verwarf die Cloud-Sitzung, der nächste Regelzyklus meldete sich
  neu an, die Cloud lehnte wegen zu häufiger Anmeldungen ab
  (`apiStatus=1301, Beyond Login Limit`), damit scheiterten **alle**
  Meross-Befehle — und von vorn, alle 32 Sekunden. An der Anlage des
  Projektinhabers sechzehn Versuche in acht Minuten. Die Sitzungsdauer von sechs
  Stunden griff dabei nie: der Fehlerpfad leerte den Zwischenspeicher, und ein
  leerer Zwischenspeicher hat keine Wartezeit. Es gab keinerlei Backoff.
  Jetzt wartet eine abgelehnte Anmeldung, verdoppelnd von einer Minute bis
  höchstens dreißig, zurückgesetzt durch die nächste erfolgreiche.
- **Falsche Zugangsdaten werden von einer Sperre unterschieden.** Das eine geht
  vorüber, das andere nie — falsche Zugangsdaten springen sofort auf die
  Obergrenze, statt zu klettern. Weiter versucht wird es trotzdem, damit ein
  Betreiber, der das Konto in Ordnung bringt, nicht zusätzlich neu starten muss.
- **Die Sitzung wird nur noch verworfen, wenn wirklich sie schuld ist.** Bisher
  tat das jeder gescheiterte Befehl, auch ein Gerät, das schlicht offline war.
- **Der Geräteabgleich meldete sich unabhängig an** und verdoppelte damit die
  Anmelderate gegen dieselbe Begrenzung. Er teilt sich jetzt Sitzung und
  Wartezeit mit dem Schaltweg: von rund 28 auf rund 4 Anmeldungen am Tag.
- **Der Grund steht jetzt im Schaltprotokoll**, nicht nur im Containerprotokoll.
  Er trägt ausschließlich, was die Cloud selbst gemeldet hat — nie Konto oder
  Passwort.
- **Im Schaltprotokoll brachen Wörter mitten durch** („Syste/m", „wohnzimme/r"),
  während rechts Platz übrig war, und der Aufklapper „Nutzlast anzeigen" brach
  über zwei Zeilen. Feste Spaltenbreiten beheben beides; die Seitenhöhe sinkt bei
  achtzehn Einträgen von 2434 auf 1948 Pixel, mobil von 13.473 auf 5868.

### Bewusst entschieden

Die Meross-Sitzung überlebt **keinen** Neustart, und die Sitzungsdauer bleibt bei
sechs Stunden. Ein gespeichertes Sitzungstoken wäre einem Passwort gleichwertig,
und bei vier Anmeldungen am Tag lohnt die größere Angriffsfläche der Datenbank
nicht.

## 0.9.3 — 2026-09-11

Nachtrag zu v0.9.2: dieselbe Ursache, die zweite Stelle. **Wer die Betriebsseite
benutzt, sollte aktualisieren.**

### Behoben

- **Die Betriebsseite `/control` las dieselbe Historie, die die Uebersicht in
  v0.9.2 schon losgeworden war.** Die Beschleunigung hatte eine zweite Fassung
  derselben Abfrage stehen lassen: `/control` holte weiterhin alle
  `shadow_decision`-Zeilen aller sichtbaren Raeume ohne `LIMIT`, nur um je Raum
  die neueste zu behalten. Gleiche Ursache, gleiche Groessenordnung — an zehn
  Raeumen mit dreissig Tagen Historie **5.111 ms fuer diese eine Abfrage, jetzt
  136 ms**.
- **Die Abfrage steht jetzt nur noch einmal.** Sie lag in der Vorlage der
  Uebersicht; dass die Betriebsseite sie dort nicht mitbekam, ist genau der
  Grund, warum die langsame Fassung ueberlebt hat. Sie ist in die Domaene
  gewandert und wird von beiden Seiten benutzt.

### Bewusst nicht geaendert

Die naechste Schaltzeit wird in der Wohnungssicht weiterhin je Raum gerechnet.
Die Messung zeigt, dass die Zeit nicht mit der Raumzahl waechst, sondern allein
mit der Entscheidungshistorie; eine Buendelung waere zusaetzliche Komplexitaet
in der Regelungsdomaene ohne messbaren Gewinn.

## 0.9.2 — 2026-09-11

Nachtrag zu v0.9.1: dieselbe Beschwerde, aber die zweite, groessere Haelfte der
Ursache. **Wer die Anlage laenger als ein paar Wochen betreibt, sollte
aktualisieren** — der Fehler wird mit jedem Betriebstag schlimmer.

### Behoben

- **Die Uebersicht las bei jedem Aufruf die gesamte Entscheidungshistorie.** Die
  Startseite holte alle `shadow_decision`-Zeilen aller sichtbaren Zonen ohne
  `LIMIT` ueber das Netz, nur um in Python je Zone die neueste zu behalten und den
  Rest wegzuwerfen. `shadow_decision_retention_days` steht vorgabemaessig auf 365,
  und die Regelschleife schreibt je Zone und Zyklus eine Zeile — nach Monaten
  Betrieb sind das Hunderttausende. Gemessen an zehn Zonen mit dreissig Tagen
  Historie (432.000 Zeilen): **5.111 ms vorher, 136 ms nachher**. Die Abfrage sucht
  jetzt je Zone nur den neuesten Eintrag ueber eine Gruppierung, die der bereits
  vorhandene Index beantwortet; eine neue Migration braucht es dafuer nicht.
  Warum das niemandem auffiel: mit SQLite und einer Handvoll Testzeilen kostet
  dieselbe Abfrage nichts. Der Fehler zeigt sich erst an einer Anlage, die laenger
  laeuft.
- **Je Zone wiederholte Abfragen des aufgeloesten Sollwerts gebuendelt.** Die
  Vorrangkette bleibt unveraendert — Betriebsart, laufende Uebersteuerung,
  Urlaubsabsenkung, Zeitplan, Frostschutz in genau dieser Reihenfolge; gebuendelt
  wird nur, woher die Daten kommen. Jeder andere Aufrufer, die Regelschleife
  eingeschlossen, geht unveraendert seinen bisherigen Weg.
- **Anzeige und Entscheidung konnten bei zwei Uebersteuerungen in derselben
  Sekunde auseinanderlaufen.** Das Banner sortierte ohne Tiebreak auf die Id, die
  tatsaechliche Aufloesung mit; MariaDBs `DATETIME` hat nur Sekundenaufloesung.
  Beide lesen jetzt dieselbe Abfrage.

## 0.9.1 — 2026-09-10

Reine Fehlerbehebungs-Freigabe, am selben Tag wie v0.9.0: der Projektinhaber hat die
Oberfläche zum ersten Mal wirklich geöffnet und vier Dinge gemeldet. **Wer v0.9.0 im
Browser offen hatte oder benutzt hat, sollte aktualisieren** — das veraltete CSS traf
genau diese Fassung.

### Behoben

- **Veraltetes CSS nach dem Update.** `StaticFiles` schickte weder `Cache-Control` noch
  `Expires`, nur einen ETag; ohne Cache-Vorgabe cachen Browser heuristisch und liefern
  ohne Rückfrage aus. v0.9.0 hat `thermoctl.css` stark umgeschrieben, und wer die alte
  Fassung im Cache hatte, bekam neues HTML mit alten Regeln. Jede Asset-URL trägt jetzt
  `?v=`, gebildet aus Versionsnummer **und** einem SHA-256 über alle ausgelieferten
  Dateien; `/static` antwortet nur auf die passende Kennung mit
  `public, max-age=31536000, immutable`, auf jede andere mit `no-cache`. Dazu ein Riegel
  für Tabs, die ein Server-Update überstehen: trägt eine Antwort eine andere
  Assets-Kennung, erzwingt `htmx:beforeSwap` eine echte Navigation statt eines
  Teil-Swaps.
- **Zähes Laden der Oberfläche.** Jede Seite lud alle neun Skripte, auch die sechs, die
  nur je eine Seite braucht. `page_scripts.js` steht jetzt als einziger Lader im
  bleibenden Kopf und holt ein Funktionsskript nur, wenn sein CSS-Selektor auf der Seite
  wirklich vorkommt.
- **Source-Map-Ladefehler aus den Vendor-Dateien.** Die mitgelieferten Bibliotheken
  verwiesen auf `.map`-Dateien, die nie mitgeliefert wurden; jeder Browser mit offenen
  Entwicklerwerkzeugen holte sie und bekam 404. Verweise entfernt, in `HERKUNFT.md`
  vermerkt.
- **Die Geräteliste sah aus wie vierzehn Zonenkacheln.** Sie trug die Klasse der
  Zonenkachel vom Dashboard statt einer eigenen Tabelle; dazu eine Seitenleiste, die auf
  Fensterhöhe abriss, statt der ganzen Seite zu folgen, und eine Kopfleiste, die auf
  mobilen Geräten umbrach. Geräteliste jetzt als echte Tabelle mit Kopfzeile,
  ausgerichteten Spalten und Zebrastreifen; Seitenleiste und Kopfleiste korrigiert.
- Eine versehentlich mit v0.9.0 veröffentlichte Coverage-Datei (`.coverage.review`)
  wurde aus dem Repository genommen; `.gitignore` erfasst jetzt auch die Nebendateien
  parallelisierter Coverage-Läufe.

## 0.9.0 — 2026-09-10

### Hinzugefügt

- **Zwei Weboberflächen statt einer: Anlage und Wohnung.** Eine Gruppe trägt jetzt
  ein UI-Profil (`access_group.ui_profile`, `admin` oder `tenant`), das entscheidet,
  **welche** Oberfläche ihre Mitglieder bekommen. Ausdrücklich **keine**
  Berechtigung: was jemand darf, steht weiterhin allein in seinen Rechten, und jede
  vorhandene Prüfung im Endpunkt bleibt bestehen. Beim Upgrade bekommen alle
  bestehenden Gruppen `admin` — auch eine, die „Mieter“ heißt; ein Name ist kein
  Modell, und eine Anlage, die nach `alembic upgrade head` ihre Verwaltung verliert,
  wäre der teuerste denkbare Migrationsfehler. Die Einrichtung legt zusätzlich die
  Vorlage „Wohnung“ an: Mieterprofil, aber kein einziges Recht.
- **Die Wohnungssicht.** Startseite mit einer Karte je eigenem Raum (Temperatur samt
  Alter, Modus, Sollwert mit verständlicher Begründung, Tagesverlauf, „Als
  Nächstes“), dazu Wochenplan (`/schedule`) und Heizzeit (`/heating-time`). Alltags-
  sprache statt Anlagenbegriffen: kein MQTT, kein Broker, keine Aktorfreigabe, keine
  Verbundrolle. Ein Problem wird als **Wirkung** erklärt, nicht als Ursache.
- **Ein vereinfachter Zeitplan-Editor für Mieter.** Zwei Schaltzeiten je Tag lassen
  sich über „Bearbeiten“ verschieben; ein leerer Tag lässt sich mit „Einrichten“
  selbst anlegen. Dafür müssen zwei Temperaturen im Raum hinterlegt
  sein: der Server wählt die beiden wärmsten Sollwerte außer Frostschutz. Die
  Wochenansicht öffnet bevorzugt einen bearbeitbaren Raum; bei einem nur lesbaren
  Raum erklärt sie die Einschränkung und nennt die bearbeitbaren Räume.
- **„Zur nächsten Schaltzeit springen“.** Die nächste reguläre Zeitplanphase gilt
  sofort — aber nur bis zu dem Moment, an dem sie regulär begonnen hätte. Der
  Wochenplan bleibt unverändert, danach läuft alles von selbst normal weiter.
  Gerechnet in der Domäne (`domain/schedule.py::jump_to_next_switch`), nicht im
  Browser. Läuft schon eine Übersteuerung, wird sie angezeigt statt still verdoppelt;
  ersetzen ist eine ausdrückliche zweite Aktion.
- **Abwesenheit für die eigenen Räume.** Ein Zeitraum, in dem die eigenen Räume
  sparsamer geregelt werden, umgesetzt über die vorhandene Übersteuerungs-Domäne mit
  der neuen Tabelle `absence` als Klammer. Welche Räume betroffen sind, entscheidet
  ausschließlich der Server. Alles oder nichts — eine halb abgesenkte Wohnung, die
  niemand mehr auflösen kann, ist ausgeschlossen. Ausdrücklich **nicht** der
  anlagenweite Urlaubsbetrieb: der senkt auch die Räume anderer Mieter ab.
- **„Problem melden“ — echt, nicht als Attrappe.** Die Meldung geht über dieselbe,
  vom Betreiber konfigurierte Meldekette wie jede Störungsmeldung und steht im Audit.
  Eigenes zonenbezogenes Recht **`report.create`**, das die Migration keiner
  bestehenden Gruppe automatisch gibt: eine Wirkung nach außen darf nicht aus einem
  Leserecht folgen. Sechster Meldungsschalter unter *Regelvorgaben*. Ohne
  eingerichteten Webhook wird die Meldung trotzdem protokolliert, und der Melder
  erfährt genau das — statt eines stillen Erfolgs.
- **Ein persönlicher Bereich `/account`** für beide Oberflächen: eigenes Passwort,
  andere Sitzungen beenden, Passkeys, Hilfe, Abmelden. Ohne Recht, weil das eigene
  Konto kein privilegierter Vorgang ist; bis hierher lagen die beiden Funktionen auf
  der Benutzerverwaltungsseite und wären für ein Mieterprofil unerreichbar gewesen.

### Behoben

- **Zwei schnelle Klicks am Thermostat wurden zu einem Schritt.** Der Sollwertschritt
  las den Wert, rechnete und schrieb zurück; zwei gleichzeitige Anfragen lasen beide
  denselben Wert. Ohne Fehlermeldung, mit einem um ein halbes Grad zu niedrigen
  Sollwert als Folge. Der Schritt ist jetzt eine einzige Anweisung, mit den Grenzen
  darin.
- **Eine abgelaufene Übersteuerung verdrängte eine ältere, noch laufende dauerhaft.**
  Lief über einer langen Absenkung kurz eine zweite und endete sie, fiel die Regelung
  auf den Zeitplan statt auf die weiterhin gültige Absenkung zurück — wer während
  seiner Abwesenheit einen Raum kurz aufheizte, bekam ihn danach für den Rest der
  Abwesenheit normal beheizt.
- **Die Seed-Revision der Rechtetabelle schnitt positionell in eine lebende Liste.**
  `3685e30419a4` spielte den Rechtestand seiner Zeit als `PERMISSIONS[:15]` ein. Das ging
  gut, solange neue Rechte hinten angehängt wurden; `report.create` steht in der Mitte und
  schob `audit.read` aus dem Schnitt — eine frisch eingerichtete Anlage hätte danach kein
  Konto mehr gehabt, das Protokoll, Schaltprotokoll oder Relaisverschleiß öffnen kann.
  Die Revision schreibt ihren Stand jetzt aus, statt ihn zu schneiden, und ist damit
  gegen jedes künftige Recht unempfindlich. Betrifft nur neu eingerichtete Anlagen;
  eine bestehende hatte den Schnitt längst hinter sich.
- **Zonen anlegen und speichern ging hinter dem Home-Assistant-Ingress ins Leere.**
  Das Zonenformular war das einzige ohne Pfadpräfix; als Add-on endete es beim
  Wurzelpfad des Hosts. Ein Wächtertest prüft das jetzt für alle Vorlagen.
- **Vier wirkungslose Gestaltungsregeln am Kiosk.** Reste der Umbenennung ins
  Englische (`--schrift-instrument`, `--gedämpft`, `--tinte`, `--wärme`); eine
  CSS-Eigenschaft mit unbekannter Variable wird ohne Fehlermeldung verworfen. Die Uhr
  des Wandtabletts lief seither in der Fließtext- statt in der Instrumentschrift.

### Geändert

- **Die Gestaltung folgt jetzt den Demos.** Blau als Primärfarbe in der
  Anlagensicht, gedämpftes Grün in der Wohnungssicht, weiche Ecken, getragene
  Schatten, Zustandsmarken als Pillen, Zonen als Kartenraster. Temperaturflächen
  zeigen Wärme weiterhin in Orange und Kühle in Blau. Alle drei Ansichten desselben
  Zeitplans benutzen dieselbe Skala.
- **Die Anlagenoberfläche hat eine Seitenleiste** (mobil eine reduzierte Fußleiste)
  statt der Kopfleiste, geordnet nach Hauptbereich, Analyse, System und Zugängen.
  Gemeinsamer Kern in `base_core.html`, darauf `base_admin.html` und
  `base_tenant.html`; `base.html` ist entfallen. Der Kiosk bleibt unberührt daneben.
- **Die drei Betriebsriegel stehen auf der Startseite getrennt nebeneinander** —
  Aktorfreigabe, MQTT-Ausgabe und Rolle im Verbund. Sie beantworten drei
  verschiedene Fragen und dürfen nicht zu einem „System OK“ verschmelzen; die
  gewachsenen Formulierungen sind Wort für Wort erhalten.
- **Keine Emojis und keine emojiartigen Piktogramme mehr** in der Oberfläche. Das
  Bleistiftsymbol im Wochenplan ist jetzt das Wort „ändern“, die Übernahme-Marke eine
  gezeichnete Ecke. Ein Wächtertest hält das fest. Einfache Richtungspfeile im
  ASCII-Anlagenbild bleiben — sie tragen keine Aussage, die ein Vorlesewerkzeug
  falsch benennen könnte.
- Die drei Auswertungszeiträume (7/30/90 Tage) stehen jetzt einmal in der Domäne
  (`domain/statistics.py::PERIODS`) statt zweimal in der Weboberfläche.

### Nicht enthalten

- **Persönliche Störungsbenachrichtigungen je Mieter.** thermoctl hat keinen
  individuellen Zustellkanal — der Webhook ist anlagenweit und geht an den Betreiber.
  Ein Schalter dafür wäre eine funktionslose Einstellung; die Hinweise erscheinen
  stattdessen in der Oberfläche selbst.
## 0.8.2 — 2026-09-07

### Behoben

- **Die Anlage schaltete überhaupt nichts mehr.** Der beim Prozessstart einmalig
  gesetzte Riegel (`app.state.sending_allowed`) las `switching_allowed()` — und die
  Funktion prüft seit 0.7.0 zusätzlich, ob dieser Prozess den Aktiv-Bereitschafts-
  Anspruch hält. An dieser Stelle im Lifespan hat der Prozess ihn aber noch nie
  gestellt: die Schattenschleife startet erst danach. Der Riegel war deshalb **immer**
  zu, und weil er nur einmal je Prozess gelesen wird, ging er auch durch keinen
  Neustart wieder auf. Folgen an der echten Anlage: der MQTT-Client wies jede
  Veröffentlichung ab (Meldung „Schaltbefehl gescheitert" je Aktor), die Oberfläche
  zeigte dauerhaft „Scharf, Neustart fehlt". Behoben durch `control_armed_at_startup()`
  in `integrations/actuators.py`, die nur die Frage beantwortet, die der eingefrorene
  Riegel stellen soll — *war die Anlage scharf, als dieser Prozess startete*. Die
  Verbundführung bleibt, wo sie hingehört: `switching_allowed()` selbst ist
  unverändert und wird vor jedem einzelnen Sendevorgang frisch geprüft, ebenso wie die
  Schattenschleife den ganzen Durchlauf weiterhin überspringt, wenn sie nicht führt.
  Eine Instanz in Bereitschaft schaltet also weiterhin nichts.
- **Nach jedem Neustart eine Runde Bereitschaft.** `_shadow_loop` schlief das volle
  Intervall ab, bevor es zum ersten Mal um den Anspruch bat; die Startseite meldete
  so lange „Bereitschaft", und es lief kein Regelzyklus. Der Anspruch wird jetzt vor
  dem ersten Schlafen gestellt — abgesichert durch ein eigenes `try`, damit ein
  Datenbankfehler beim Start die Schleife nicht ohne Wiederholungsversuch beendet.
  Die Kadenz „schlafen, dann ein Durchlauf" ist unverändert; eine Übernahme nach
  einem Absturz wird nicht beschleunigt (ohne gesetztes `THERMOCTL_INSTANCE_ID` ist
  der neue Prozess ein anderer Anspruchsinhaber und wartet weiterhin das Ablaufdatum
  ab).
- **Falsches Passwort in der Arbeitsanweisung.** `CLAUDE.md` nannte das MariaDB-
  Testpasswort als `prüfen`; Container und CI benutzen `pruefen`. Jeder Agent lief
  damit einmal in einen Fehlschlag.

### Warum die Tests das nicht gefunden haben

Die Suite baut ihr Schema über `Base.metadata.create_all()`. Die Migration
`bb4a0ff63b2d` legt in jeder echten Anlage genau eine `cluster_claim`-Zeile an,
`create_all()` tut das nicht — und `cluster.is_leader` fällt bei fehlender Zeile
bewusst offen aus. `switching_allowed()` lieferte im Test also `True` und in der
Anlage `False`; kein einziger Test konnte den Fehler sehen. `tests/test_migrations.py::
test_migrated_cluster_claim_does_not_freeze_the_startup_bolt_closed` schließt diese
Kluft: echtes Schema über `alembic upgrade head`, echter `_lifespan`, echter erster
Regelzyklus. Der Test ist auf dem alten Stand nachweislich rot.

---

## 0.8.1 — 2026-09-07

### Behoben

- **SQLite-Sperrfehler im Verbund-Anspruch.** Zwei Instanzen (oder zwei Threads in
  der Testsuite), die gleichzeitig um den Aktiv-Bereitschafts-Anspruch
  (`services/cluster.py::try_become_leader`) konkurrierten, konnten unter SQLite
  statt der erwarteten, sauber entschiedenen Niederlage einen
  `OperationalError: database is locked` bekommen — auf der CI zeitweise
  reproduzierbar, lokal selten. Ursache: die Funktion las vor dem Schreiben
  (Existenzprüfung, Datenbankzeit); eine solche Transaktion hält unter SQLite nur
  eine SHARED-Sperre und muss beim anschließenden Schreiben auf eine RESERVED
  hochstufen — lesen zwei Verbindungen gleichzeitig zuerst, geraten beide beim
  Hochstufen in einen Fall, den SQLites Busy-Handler grundsätzlich nicht auflöst
  (`busy_timeout` eingeschlossen), sondern sofort mit einem Fehler beantwortet.
  `try_become_leader` schreibt jetzt zuerst und liest nur noch bei Bedarf
  nachträglich. Zusätzlich `db/engine.py`: expliziter `busy_timeout` (macht das
  bisherige Verhalten unabhängig vom Vorgabewert des Treibers) und WAL-
  Journalmodus für dateibasierte SQLite-Datenbanken. Einzelheiten in
  [docs/STATUS.md](docs/STATUS.md).

---

## 0.8.0 — 2026-09-07

### Hinzugefügt

- **Fenster-Erkennung aus einem Temperatursturz.** Eine Zone ohne zugeordneten
  Fensterkontakt kann jetzt trotzdem ein offenes Fenster erkennen — an einem
  hinreichend steilen Abfall der eigenen Raumtemperatur
  (`domain/window_temperature_drop.py`). Je Zone einschaltbar
  (`Zone.window_temp_drop_detection_enabled`, Vorgabe **aus**); ein zugeordneter
  Fensterkontakt hat immer Vorrang und wird nicht durch die Temperatur ersetzt,
  auch nicht während er gerade unbekannt ist. Kriterium: der Referenzwert im
  Verlauf der letzten `window_temp_drop_window_minutes` (Vorgabe 15) **vor**
  dem aktuellen Wert (deren Maximum, ab drei Vorwerten deren zweithöchster
  Wert) minus dem aktuellen Wert erreicht `window_temp_drop_threshold_k`
  (Vorgabe 1,5 K, ein begründeter, aber ausdrücklich nicht anlagenspezifischer
  Schätzwert) — spiegelbildlich zu `domain.fault.stuck_reading`. Ein reines Sturzkriterium kennt kein Ende:
  einmal ausgelöst, gilt die Vermutung gebunden für
  `window_temp_drop_hold_minutes` (Vorgabe 30) und fällt danach von selbst
  wieder ab, sofern kein neuer Sturz auftritt — eine temperaturbasierte
  Rücknahme über „die Temperatur steigt wieder" wäre zirkulär, weil die
  Erkennung selbst das Heizen abschaltet. Wirkt **wie ein echter
  Fensterkontakt** auf `domain/control_loop.py` (unverändert, da beide
  Quellen `zone_state.window_open` gleich setzen) und auf den Kälte-Alarm
  (`domain/window_alarm.py`, ebenfalls unverändert und mit eigenem Test
  bestätigt statt nur angenommen). Bleibt im Protokoll und in der Oberfläche
  **unterscheidbar** von einem echten Kontakt (`zone_state.
  window_open_by_temperature`, eigener Hinweis in `shadow_decision.reason` und
  eigener Status-Chip auf der Startseite, Grundsatz 5). Sichtbar in der
  Oberfläche (Regelparameter-Seite je Zone, Regelvorgaben-Seite anlagenweit)
  und in Home Assistant (`state/window_open_by_temperature`, eigene
  Diagnose-Entität je Zone). **Bewusst nicht in REST, MCP oder Homebridge** —
  ausdrückliche Vorgabe des Projektinhabers für alles Neue rund ums Fenster,
  dieselbe Grenze wie beim Fenster-Alarm. Migration `e741133296d2`.

  **Kreuzreview-Nacharbeit (2026-09-06), erste Runde:** zwei reale Schwächen
  behoben, nicht nur dokumentiert (Grundsatz 7). Erstens, Ausreisser nach
  oben: das Kriterium verglich ursprünglich gegen den größten Wert im
  Fenster, und ein einzelner verrauschter Messwert (Funkstörung,
  Zigbee-Reporting-Aussetzer) konnte diesen aufblähen und einen Sturz
  vortäuschen — ersetzt durch den Median aller Werte vor dem aktuellen.
  Zweitens, Rückkopplung nach Ablauf des Halts: die Vermutung konnte sich
  durch ihre eigene Wirkung immer wieder neu auslösen. Erster
  Behebungsversuch: `window_temp_drop_max_suspected_minutes` (Vorgabe 90,
  drei Halte) als Obergrenze für eine ununterbrochene Vermutungssträhne,
  danach eine Zwangspause von `window_temp_drop_silence_minutes` (Vorgabe
  60). Migration `1b7bad26c13a`.

  **Zweite Kreuzreview-Runde (2026-09-07), am laufenden Code durchgespielt,
  beide Behebungen griffen zu kurz.** Der Median braucht eine **Mehrheit** an
  Vorwerten nach Sturzbeginn, um ihn widerzuspiegeln — rückwärts für ein
  kurzes Fenster, in dem kurz nach dem Öffnen erst ein oder zwei Messwerte
  den Sturz zeigen können. Reviewer-Beispiel `[20.00, 20.10, 18.60]`: 1,50 K
  gegen das Maximum (erkannt), nur 1,45 K gegen den Median von zwei Vorwerten
  (verpasst) — genau der Moment, in dem schnelle Erkennung am wichtigsten
  wäre; der zuvor ersetzte Test verdeckte das mit einer bequemen Mehrheit
  gleicher Plateauwerte. Jetzt: Referenzwert das Maximum der Vorwerte, ab
  drei Vorwerten deren zweithöchster — robust gegen einen einzelnen
  Ausreisser, ohne die Mehrheitsanforderung des Medians; bei ein bis zwei
  Vorwerten bleibt die Lücke bewusst offen und mit eigenem Test festgehalten,
  statt sie stillschweigend zu verlieren. Und die Obergrenze hing an
  `zone_state.window_open_since`, derselben Uhr, die bei jedem Zyklus ohne
  erkannten Sturz auf `NULL` gesetzt wird — genau am Rand des Halts, durch
  das Messrauschen, das der Schwellenwert selbst einkalkuliert. 20 simulierte
  Durchläufe über 420 Minuten liessen die Zwangspause kein einziges Mal
  feuern. Behoben durch eine kumulative Zählung auf einer eigenen Uhr
  (`zone_state.window_temp_drop_streak_started_at`/`_last_detected_at`): ein
  frischer Sturz setzt die Strähne fort, wenn die Lücke seit der letzten
  Erkennung höchstens `window_temp_drop_gap_tolerance_minutes` (Vorgabe 10)
  beträgt — kurz genug für einen einzelnen Ausreisser, deutlich kürzer als
  der Halt. Bewusst bleibende Lücke: eine tatsächlich längere Unterbrechung
  beendet die Strähne weiterhin, ein späteres Auslösen zählt dann wieder bei
  null. Migration `43aa18ba1c12`.

  **Dritte Kreuzreview-Runde (2026-09-07), freigegeben unter Auflage.**
  Erstens, bisher nirgends benannt: zwei gleichzeitige Ausreisser hebeln den
  zweithöchsten Wert aus, da er dann selbst einer der Ausreisser ist —
  Reviewer-Beispiel `[21.0, 30.0, 29.0]`, aktuell `21.0`, Referenz 29.0, Sturz
  8,0 K, Fehlalarm ohne jede reale Änderung; mit vier Vorwerten genauso.
  Behoben mit einer harten Plausibilitätsgrenze auf den berechneten Sturz
  selbst (`WINDOW_TEMP_DROP_MAX_PLAUSIBLE_DROP_K`, 6,0 K, ein Kelvin über der
  bereits bestehenden, höchsten einstellbaren Sturzschwelle von 5,0 K) —
  schließt die ganze Fehlerklasse statt nur den nächsten Einzelfall, und
  gefährdet keine legitime Einstellung, da nichts, was dieses Merkmal
  überhaupt erkennen soll, je mehr als 5,0 K verlangt. Zweitens: die bereits
  dokumentierte, bewusst bleibende Lücke der Zehn-Minuten-Toleranz (eine
  Erholung, die knapp darüber liegt, lässt jede Strähne bei null neu
  beginnen) war nur Prosa, kein Test — anders als die gleichwertige Lücke bei
  ein bis zwei Vorwerten. Jetzt mit eigenem Test verankert
  (`test_a_recovery_just_over_the_tolerance_lets_every_streak_restart`), der
  fehlschlägt, sollte ein künftiger Umbau das unbemerkt verschlimmern.

- **Außentemperatur und Fenster-Alarm.** Erstmals ein Begriff von Außentemperatur:
  eine anlagenweite Quelle (`setting.outdoor_temperature_source_device_id`),
  ausgewählt aus den bekannten Zigbee2MQTT-Geräten wie die Messquelle einer Zone,
  über denselben Ingest-Pfad wie jeder andere Messwert (`domain/outdoor.py`).
  Darauf ein Alarm, wenn ein Fenster einer Zone länger als
  `window_alarm_open_minutes` (Vorgabe 30 Minuten) offen steht und die
  Außentemperatur unter `window_alarm_outdoor_threshold_c` (Vorgabe 5,0 °C) liegt
  (`domain/window_alarm.py`) — eine fünfte, eigene Meldungsart
  (`notify_window_alarm`) neben den bestehenden vier, gemeldet nur beim Übergang,
  samt Entwarnung. Fehlt die Außentemperatur oder ist sie veraltet, ist das
  Ergebnis ausdrücklich unbekannt statt „kein Alarm" oder „Entwarnung"
  (`zone_state.window_alarm`, tri-state). Sichtbar auf der Startseite und unter
  `/settings`, per MQTT als eigene Home-Assistant-Entität je Zone bzw. für die
  ganze Anlage. **Bewusst nicht in REST, MCP oder Homebridge** — ausdrückliche
  Vorgabe des Projektinhabers. `domain/control_loop.py` und
  `services/shadow_run.py` blieben unangetastet: der Alarm ist eine Meldung, kein
  Eingriff in die Regelung. Migration `f18d4dcb3f5d`.

- **Urlaubsbetrieb.** Ein einziger Absenkwert für die ganze Anlage über ein
  Zeitfenster mit fest eingegebenem Beginn und Ende (lokale Kalendertage, beide
  eingeschlossen); danach läuft der Zeitplan von selbst weiter, vorzeitiges Beenden
  ist jederzeit möglich. Wirkt wie eine Übersteuerung über alle Zonen, ohne die
  bestehende Vorrangkette in `control_loop.decide()` anzufassen: eine laufende, von
  Hand gesetzte Übersteuerung einer einzelnen Zone geht dabei nicht verloren, und
  eine Zone in Betriebsart „Aus" bleibt aus. Neue Seite `/vacation`, ein Hinweis auf
  der Startseite solange ein Urlaub läuft oder erst geplant ist, sowie REST
  (`GET`/`POST`/`DELETE /api/v1/vacation`) und MCP (`read_vacation`, `vacation`,
  `cancel_vacation`). Eigenes Recht `vacation.manage`. Migration `4bfefd4c10a4`. Der
  eingegebene Absenkwert wird je Zone auf deren eigenen Frostschutz gedeckelt —
  derselbe absolute Boden, den die solare Nachführung schon durchsetzt —, mit
  entsprechend angepasster Begründung, falls der Frostschutz greift.
- **Erkennung eines festhängenden Messwerts.** Ein Sensor, der zuverlässig alle paar
  Minuten dieselbe Zahl schickt, galt bisher dauerhaft als `ok` — die
  Störungserkennung prüfte nur das Alter der letzten Meldung. Jetzt gilt ein Messwert
  auch als `festhängend`, wenn seine Spanne über `stuck_reading_hours` (Vorgabe 12
  Stunden, anlagenweit) unter einer kleinen Schwelle bleibt — ein Sensor, der zwischen
  zwei Auflösungsschritten pendelt, zählt nicht dazu. **Die Zone regelt dabei
  unverändert mit diesem Wert weiter**, es findet kein Wechsel in den Frostschutz
  statt (`domain/fault.py::stuck_reading`, `services/ingest.py::advance_zone_state`,
  neue Spalte `zone_state.sensor_stuck`). Gemeldet wird nur der Übergang, samt
  Entwarnung, als eigene, vierte Meldungsart (`notify_stuck_sensor`) neben den
  bestehenden drei — eine Sensorstörung und ein festhängender Messwert schließen sich
  gegenseitig aus und teilen sich deshalb bewusst keinen Schalter. Sichtbar auf der
  Startseite, im Kiosk und über `sensor_stuck` in REST- und MCP-Zonenzustand.
  Migration `afb9832fba99`.
- **Liveaktualisierung der Startseite.** Ist-Wert, Sollwert samt Begründung,
  Sensorzustand und letzte Entscheidung je Zone aktualisieren sich jetzt von selbst,
  ohne Neuladen — im Stil des Kiosks (`hx-get` auf sich selbst, `hx-select`/
  `hx-swap="outerHTML"`), statt mit neuer Technik. Drei Abweichungen vom Kiosk:
  - Das Intervall ist aus `setting.shadow_interval_seconds` abgeleitet
    (`poll_interval_seconds` in `start_views.py`) statt fest eingetragen — häufiger
    abzufragen als sich ein Wert ändern kann, wäre verschwendete Last, insbesondere
    hinter dem Ingress-Proxy.
  - `hx-trigger="every …s [!document.hidden]"` lässt den Abruf pausieren, solange der
    Tab im Hintergrund liegt.
  - Ein offener Übersteuern-Bereich und eine schon begonnene Eingabe überstehen den
    Austausch unverändert (`hx-preserve` auf Formular und Auf/Zu-Knopf) — ein
    gewöhnlicher Austausch hätte beides mitten im Tippen verworfen.
  - `loading_indicator.js` blendet den globalen Ladebalken für genau diesen
    selbstauslösenden Abruf aus (`data-tc-quiet-poll`, geprüft am auslösenden
    Element, nicht an dessen Vorfahren) — ein Balken, der jede Minute von selbst
    aufblitzt, wäre Unruhe statt Information. Ein POST aus einem Formular innerhalb
    des Bereichs (Übersteuern, Sollwert stellen) bleibt weiterhin sichtbar.
  - Nachgewiesen in `browser_tests/test_start_page_live.py`: ein geänderter Wert
    aktualisiert sich ohne Zutun, ein aufgeklappter Bereich samt begonnener Eingabe
    übersteht eine Aktualisierung, und der Ladebalken bleibt dabei stumm — auch unter
    einer künstlich verzögerten Antwort, die ohne die Ausnahme sichtbar würde.
- **Zeitplan-Vorschau.** Die Zeitplanseite zeigt jetzt je Zone eine Leiste über die
  nächsten 24 Stunden: Uhrzeit, Modus und der Sollwert, der dann gilt, mit dem
  laufenden Abschnitt hervorgehoben. Sichtbar mit `zone.read` allein — Ansehen setzt
  keine Änderungsrechte voraus. Die Berechnung (`thermoctl.domain.schedule.
  schedule_forecast`) berücksichtigt eine laufende Übersteuerung bis zu ihrem Ende,
  die Betriebsart Aus (Frostschutz für das gesamte Fenster) und den Tagesübergang über
  Mitternacht in einen anderen Wochentag; sie rechnet in UTC-Instanzen, nicht in
  Ortszeit-Arithmetik, und bleibt deshalb auch an den beiden Sommerzeit-Umstellungen
  exakt (23- bzw. 25-Stunden-Tag).

- **Aktiv-Bereitschafts-Verbund.** Zwei Instanzen können jetzt dieselbe Datenbank und
  denselben MQTT-Broker teilen — eine regelt, die andere steht bereit und übernimmt
  atomar, wenn die aktive Instanz fünf Regelzyklen lang keine Erneuerung mehr
  schreibt (einstellbar, `setting.cluster_takeover_cycles`). Der Anspruch wechselt
  über eine einzige atomare Datenbank-`UPDATE`-Anweisung, geprüft und geschrieben
  gegen die Uhr der Datenbank, nie gegen die eines der beiden Rechner. Ein
  drittes Schaltverbot (`integrations/actuators.py::switching_allowed`) sorgt
  dafür, dass eine Bereitschaft keinen Aktor erreicht, egal über welchen Pfad
  (Zigbee2MQTT wie Meross); ein geordneter Neustart der aktiven Instanz gibt den
  Anspruch sofort frei, statt die Bereitschaft die volle Frist warten zu lassen.
  Sichtbar auf der Startseite als eigener "Bereitschaft"-Chip. Details zur
  Einrichtung in `docs/self-hosting.md`, Abschnitt 6d.
- **Anleitungen für den Verbund unter Docker Swarm und Kubernetes**
  (`docs/docker-swarm.md`, `docs/kubernetes.md`), mit lauffähigen Beispieldateien
  unter `docker/` bzw. `k8s/`.

### Geändert

- **Fenster: Frostschutz schlägt das offene Fenster, EIN/AUS-Aktoren schalten nicht
  mehr ab.** Zwei Entscheidungen des Projektinhabers an `domain/control_loop.py::
  decide()`. Bisher schaltete ein offenes Fenster bedingungslos ab (Regel 3) — ein
  Raum konnte dabei unter den Frostschutz fallen. Fällt die Zone trotz offenem
  Fenster unter ihren Frostschutzwert, heizt sie jetzt wieder, mit derselben
  Hysterese wie sonst und weiterhin unter der Mindestschaltdauer, eigener
  `reason_code` `frostschutz_trotz_fenster_offen`. Zweitens: Zonen, deren Aktoren
  ausschließlich EIN/AUS-Ventile sind (kein `Device.self_regulating`, etwa
  Fußbodenheizung) schaltet das Fenster gar nicht mehr ab — zu träge, als dass es
  etwas brächte. Gemischte Zonen (mindestens ein selbstregelndes Ventil) bleiben
  beim bisherigen Verhalten. Fenstererkennung, -protokollierung und der Kälte-Alarm
  bleiben in beiden Fällen unverändert; PI ist mitgezogen (`services/shadow_run.py::
  _pi_gate_reason`). Kreuzreview-Nacharbeit: `shadow_decision.reason` und
  `.setpoint_reason` sind jetzt `Text` statt `String(255)` (der zugrundeliegende
  Überlauf lag schon auf `main`), und die Ausnahme wird nicht mehr fälschlich einem
  gerade laufenden Ventilschutzlauf zugeschrieben, der zufällig mit offenem Fenster
  und einer Temperatur im Frostband zusammenfällt. Details in `docs/STATUS.md`.

---

## 0.7.4 — 2026-09-05

### Behoben

- **Zwei Fehler in der Homebridge-Konfiguration aus dem echten Betrieb.** Ein Wechsel
  von Aus auf Automatik kam bei thermoctl nie an, und eine Zone ohne Messwert liess
  HomeKit mit `characteristic was supplied illegal value: number 0 exceeded minimum of
  10` abstürzen.
  - `mqtt-thing`s `multiCharacteristic` reicht beim Setzen den **Listenwert** aus
    `heatingCoolingStateValues` an `apply` weiter, nicht HomeKits Zahl, und schlägt
    beim Lesen `apply`s Rückgabe in derselben Liste nach. Die bisherigen `apply`-
    Funktionen rechneten stattdessen mit HomeKit-Zahlen und trafen deshalb nie zu —
    `mqtt-thing` brach das Veröffentlichen beim Setzen ab und verwarf die Meldung beim
    Lesen. Die Konfiguration setzt `heatingCoolingStateValues` jetzt direkt auf
    thermoctls eigenes Vokabular (`off`/`manual`/`auto`, Index 2 als bewusst
    unerreichbarer Platzhalter); Ziel-Zustand braucht dadurch kein `apply` mehr, nur
    der Ist-Zustand (`would_heat`) noch eines — und das ruft jetzt `message.toString()`
    auf, weil `apply` den rohen `Buffer` bekommt, gegen den ein bloßes `=== 'true'`
    nie zutrifft.
  - Eine Zone ohne Messwert veröffentlicht bewusst eine leere Nutzlast
    (`services/publishing.py::_as_text(None)`) — für Home Assistant richtig, das eine
    leere Nutzlast ausdrücklich ignoriert. `mqtt-thing`s eigener Fliesskommaparser
    macht daraus stattdessen `NaN`, HomeKit lehnt den daraus entstehenden Wert unter
    `minTemperature` ab. `getCurrentTemperature` bekommt deshalb ein `apply`, das bei
    leerer Nutzlast `undefined` liefert, statt einen ungültigen Wert durchzureichen.
  - Betroffen: `thermoctl/domain/interfaces.py::homebridge_zone_configs` und
    `docs/homebridge.md`, die dieselbe Konfiguration erzeugen bzw. beschreiben.

### Zu beachten beim Umstieg

- **Keine Schemaänderung**, keine neue Migration. Die Änderung betrifft ausschliesslich
  die Homebridge-Konfiguration: Wer sie schon eingerichtet hat, holt sich den Block auf
  der Schnittstellen-Seite neu und ersetzt den alten. An thermoctls eigenen Topics
  ändert sich nichts, Home Assistant ist nicht betroffen.

---

## 0.7.3 — 2026-09-05

### Hinzugefügt

- **Die Schnittstellen-Seite liefert die Homebridge-Konfiguration je Zone**, fertig zum
  Kopieren. Der Block trägt die echten Topics der Zone und das tatsächlich konfigurierte
  MQTT-Präfix; gebaut werden sie von derselben Funktion, die sie auch veröffentlicht, und
  ein Wächtertest hält das gerenderte HTML dagegen. Jede Zone steckt in einem
  zugeklappten Abschnitt, damit acht Zonen die Seite nicht füllen.
- **Zugangsdaten stehen nie darin.** Homebridge braucht einen eigenen Broker-Zugang mit
  engen Rechten; die Erzeugung liest die eigenen MQTT-Zugangsdaten gar nicht erst. Der
  Abschnitt zeigt ausserdem nur Zonen, für die zusätzlich `zone.read` vorliegt.
- Der Kopierknopf kommt ohne Bibliothek aus. Die Zwischenablage des Browsers verlangt
  einen sicheren Kontext, den ein Heimnetz über schlichtes HTTP nicht bietet — dort
  greift ein Rückfallweg, und scheitert auch der, sagt der Knopf es, statt stumm zu
  bleiben.

### Zu beachten beim Umstieg

- **Keine Schemaänderung**, keine neue Migration.

---

## 0.7.2 — 2026-09-05

### Hinzugefügt

- Das Home-Assistant-Add-on bekommt vier bislang nur über das freie `env`-Feld
  erreichbare Einstellungen als eigene Felder: `passkey_rp_id`, `passkey_rp_name`,
  `passkey_origin` und `mcp_token`. `docs/self-hosting.md` erklärt zu den Passkey-Feldern
  den Sonderfall hinter Ingress — welcher Hostname dort gilt und wann Passkeys dort
  grundsätzlich nicht funktionieren — und zu `mcp_token`, wofür es da ist.

### Zu beachten beim Umstieg

- **Keine Schemaänderung**, keine neue Migration.
- Die vier neuen Felder erscheinen erst nach einer Aktualisierung des Add-ons auf
  diese Fassung. Wer sie bisher über das freie `env`-Feld gesetzt hat, kann sie dort
  stehen lassen — eine ausdrücklich gesetzte Umgebungsvariable gewinnt weiterhin
  gegen die Felder — oder sie in die eigenen Felder übertragen.

---

## 0.7.1 — 2026-09-05

### Geändert

- Der Ingress-/Reverse-Proxy-Präfix wird jetzt **pro Anfrage** bestimmt statt einmal
  für den ganzen Prozess: Läuft `thermoctl` als Home-Assistant-Add-on und ist der
  freigegebene Container-Port zusätzlich über einen eigenen Reverse-Proxy direkt
  erreichbar, funktionieren beide Zugänge gleichzeitig. Eine Anfrage über Ingress
  trägt die Kopfzeile `X-Ingress-Path`, die Home Assistant selbst zuverlässig setzt;
  stimmt sie exakt mit dem beim Start vom Supervisor ermittelten Pfad überein, gilt
  der Präfix für diese Anfrage — sonst nicht. Näheres in
  [docs/self-hosting.md](docs/self-hosting.md#6c-gleichzeitig-über-ingress-und-direkt-erreichbar).

### Behoben

- **Die Testmeldung an den Webhook schrieb „Keine Stoerung liegt vor".** Beim Umbau auf
  echte Umlaute war der Satz ausgelassen worden, weil daneben der Schwere-*Wert*
  `stoerung` steht — der bleibt bewusst ASCII, weil er in Vergleichen benutzt wird. Der
  Satz ist Text und trägt jetzt den Umlaut, ebenso die Antwort „Ungültiges CSRF-Token".
- Ein Browsertest suchte die Beschriftung der Kiosk-Checkbox in ihrer alten Fassung und
  lief in einen Zeitablauf. Browsertests laufen ausschliesslich örtlich und sind nicht
  Teil der CI — aufgefallen ist es beiläufig, nicht durch ein Tor.

### Zu beachten beim Umstieg

- **Keine Schemaänderung**, keine neue Migration.
- **Der Container-Port ist im Add-on jetzt freigegeben** (`8000/tcp`), damit ein eigener
  Reverse Proxy direkt auf thermoctl zeigen kann. In Home Assistant unter *Add-on →
  Konfiguration → Netzwerk* änderbar oder leerzusetzen — dann bleibt es beim Ingress.
  Wer diesen Weg nutzt, geht an der Anmeldung von Home Assistant vorbei; die eigene
  Anmeldung von thermoctl gilt weiterhin, die Verbindung ist aber unverschlüsseltes
  HTTP, solange kein Proxy davor TLS beendet.
- **Passkeys** hängen an einem einzigen Hostnamen: Ist thermoctl über zwei verschiedene
  Namen erreichbar, funktionieren sie nur unter dem konfigurierten. Die Anmeldung mit
  Passwort geht unter beiden.

---

## 0.7.0 — 2026-09-04

### Geändert

- Umlaute, die noch als `ae`/`oe`/`ue` umschrieben waren, sind jetzt echte Umlaute
  (`ä`/`ö`/`ü`) bzw. `ß` wo passend — in Dokumentation, Kommentaren, Log- und
  Fehlermeldungen, Oberflächentexten und Tests. Bezeichner (Funktions-, Variablen-,
  Klassen-, Feld- und Spaltennamen), maschinell gelesene Schlüssel (YAML/JSON,
  Umgebungsvariablen, Migrationskennungen) und Dateinamen blieben unangetastet.

### Hinzugefügt

- **Dezente Ladeanzeige** für laufende Anfragen: ein schmaler Balken über dem Inhalt,
  global auf jeder angemeldeten Seite und der Anmeldung/Einrichtung. Erscheint erst nach
  400 ms (kein Aufblitzen bei schnellen Antworten), verschwindet auch nach einem
  Fehlschlag zuverlässig, respektiert `prefers-reduced-motion` und beide Farbschemata.
  Anlass: der zusätzliche Proxy-Sprung im Home-Assistant-Add-on-Betrieb macht die
  Oberfläche spürbar träger — die Latenz lässt sich nicht wegnehmen, aber sichtbar machen.
  Der Webhook-Testknopf unter „Einstellungen" sperrt sich zusätzlich für die Dauer der
  Anfrage. Bewusst nicht am Kiosk-Dashboard: dessen einzige htmx-Anfrage ist der
  selbsttätige 20-Sekunden-Nachlader, den ein aufblitzender Balken eher stören würde.
- **[docs/homebridge.md](docs/homebridge.md)**: Anleitung, Zonen über den
  `mqtt-thing`-Zusatz gegen dieselben MQTT-Topics wie Home Assistant in Apple Home
  anzuzeigen und zu bedienen — keine eigene thermoctl-Integration nötig. Mit
  Wächtertests gegen den Topic-Vertrag.

### Behoben

- **Eine per Boost ausgelöste Übersteuerung liess sich nicht aufheben.** Boosten kann
  man an drei Stellen — Kiosk, Home Assistant über MQTT, REST und MCP —, aufheben
  konnte man bisher nur auf der Startseite der angemeldeten Oberfläche. Wer am
  Wandtablett boostete, kam dort nicht mehr davon los. Das Kiosk hat jetzt einen
  Knopf „Übersteuerung aufheben" (nur sichtbar, solange eine läuft), Home Assistant
  einen Befehl samt Knopf, und der neue Zustand `state/override_active` zeigt dort
  überhaupt erst an, ob es etwas aufzuheben gibt. REST und MCP konnten es bereits.

### Zu beachten beim Umstieg

- **Keine neue Migration seit `v0.6.4`** — die einzige Migration dieser Fassung
  (`67e794059830`, sechs neue Spalten auf `setting` für Meldungsart-Schalter und
  Zustellzustand) war bereits Teil von `v0.6.3`.
- Sonst rein additiv: keine Einstellung wurde entfernt oder umbenannt, kein bestehendes
  Verhalten geändert.

## 0.6.4 — 2026-09-04

### Behoben

- **Das Home-Assistant-Add-on kam nicht mehr hoch**: `/data/options.json nicht lesbar:
  [Errno 13] Permission denied`. Der Supervisor legt diese Datei root:root, nur für root
  lesbar, an; das Abbild lief aber unprivilegiert (`USER thermoctl`). Das Abbild startet
  jetzt als root, liest die Optionsdatei und macht `/data` beschreibbar, gibt die Rechte
  aber über `setpriv` an den unprivilegierten Benutzer ab, bevor Migration und Dienst
  laufen -- der laufende Dienst bleibt also unprivilegiert. Der gewöhnliche
  docker-compose-Betrieb mit explizit gesetztem `user:` ist unverändert.

### Zu beachten beim Umstieg

- **Keine Schemaänderung**, keine neue Migration.
- **Wer das Abbild mit eigenem `user:` betreibt, merkt nichts** — der Rechteabgabe-Block
  greift nur, wenn der Container als `root` startet. Ohne `user:` läuft er kurz als
  `root` und fällt vor `alembic` auf den unprivilegierten Benutzer zurück; der laufende
  Dienst ist in beiden Fällen unverändert unprivilegiert.

---

## 0.6.3 — 2026-09-04

### Hinzugefügt

- **Störungsmeldungen lassen sich einzeln abschalten**, anlagenweit unter
  „Einstellungen": Sensorstörung samt Entwarnung, Brücke oder Broker weg, und neu
  **Schaltbefehl gescheitert**. Alle drei sind ab Werk an — wer heute Meldungen
  bekommt, bekommt sie weiter. Die neue Art meldet nur den *Übergang* in einen
  fehlschlagenden Schaltversuch und dessen Entwarnung, nicht jeden Zyklus; bisher
  stand ein gescheiterter Befehl ausschließlich im Schaltprotokoll.
- **Ein Testknopf für den Webhook.** Er schickt eine als Test gekennzeichnete Meldung
  über denselben Weg wie eine echte und zeigt Statuscode, Dauer und im Fehlerfall den
  Grund unmittelbar auf der Seite — ein Tippfehler in der Adresse fällt damit sofort
  auf, statt erst beim nächsten echten Sensorausfall. Ohne hinterlegten Webhook wird
  der Knopf nicht angeboten.
- **Der Zustellzustand ist sichtbar**: wann zuletzt versucht und mit welchem Ergebnis.
  „Noch nie versucht" ist ein eigener Zustand und sieht nicht wie ein Fehlschlag aus.
  Dazu sechs neue Spalten auf `setting` und Migration `67e794059830`.
- Das **Kiosk-Dashboard** trägt jetzt ebenfalls den AGPL-§13-Quelltextverweis — knapp
  in der Kopfzeile statt als Fußzeile, und in einem neuen Tab, damit ein Antippen das
  Wandtablett nicht von der Anzeige wegführt.
- Neues Werkzeug `tools/env_to_addon.py`: liest eine bestehende `.env` und erzeugt
  daraus die YAML-Konfiguration für das Home-Assistant-Add-on — für den Umstieg von
  `docker compose` auf das Add-on, ohne jede Einstellung von Hand zu übertragen. Siehe
  [docs/self-hosting.md](docs/self-hosting.md#6b-umstieg-von-docker-compose-auf-das-home-assistant-add-on).
- `env_to_addon.py`: neuer Schalter `--ohne-datenbank`, der alle `database_*`-Felder
  aus der Ausgabe weglässt — für den Fall, dass im Add-on bereits eine Datenbank
  eingetragen ist (typischerweise MariaDB) und die `.env` unangetastet bleiben soll.
  Ohne den Schalter gewinnt eine auskommentierte
  `THERMOCTL_DATABASE_URL=mysql+pymysql://...`-Zeile jetzt gegen eine aktive
  SQLite-URL, statt dass SQLite sie stillschweigend übertönt.

### Zu beachten beim Umstieg

- **Eine Migration** (`67e794059830`) legt sechs Spalten auf `setting` an: die drei
  Schalter für die Meldungsarten (alle auf `true`, also unverändertes Verhalten) und
  den Zustellzustand des Webhooks. Das Container-Abbild führt sie beim Start selbst
  aus. Der Rückweg auf 0.6.2 braucht wie immer vorher einen einmaligen
  `alembic downgrade` mit dem **neuen** Abbild — eine Revision zurück, auf
  `635612893955`:

  ```bash
  docker compose stop thermoctl
  docker compose run --rm --no-deps --entrypoint alembic thermoctl downgrade 635612893955
  ```

- **Es ändert sich nichts an dem, was gemeldet wird**, solange niemand einen der drei
  Schalter umlegt.

---

## 0.6.2 — 2026-09-04

### Hinzugefügt

- thermoctl läuft jetzt unter einem konfigurierbaren Pfadpräfix (`THERMOCTL_ROOT_PATH`)
  — Voraussetzung für den Betrieb als Home-Assistant-Add-on hinter dessen Ingress-Proxy.
  Weiterleitungen, Cookies, Vorlagen, eigenes JavaScript und statische Dateien tragen
  den Präfix durchgehend; ohne gesetztes Präfix ändert sich nichts.
- Das Docker-Abbild wird für `linux/amd64` **und** `linux/arm64` gebaut, damit das
  Add-on auch auf einem Raspberry Pi läuft. `armv7` bewusst nicht.
- `docker/entrypoint.sh` übersetzt eine vorhandene `/data/options.json` (so legt der
  Home-Assistant-Supervisor die Einstellungen ab) in `THERMOCTL_*`-Umgebungsvariablen.
  Ohne die Datei ändert sich am gewöhnlichen `docker compose`-Betrieb nichts, und eine
  vom Betreiber gesetzte Variable hat immer Vorrang.
- Neue freie Add-on-Option `env`: Inhalt einer `.env`-Datei (eine Zuweisung je Zeile,
  Kommentare mit `#`, `export ` am Zeilenanfang geduldet, umschließende
  Anführungszeichen fallen weg). Damit erreicht ein Betreiber jede `THERMOCTL_*`-Variable,
  auch eine ohne eigenes Add-on-Feld, ohne auf eine neue Add-on-Fassung zu warten. Gilt
  nach den dedizierten Feldern und darf sie überschreiben; eine echte, vom Betreiber
  gesetzte Umgebungsvariable gewinnt weiterhin gegen beides. Eine ungültige Zeile wird
  verworfen, nie geloggt.

### Geändert

- **Das Add-on-Optionsschema ist jetzt vollständig flach**, keine verschachtelten
  Gruppen mehr (`database_type`/`database_host`/… statt `database.type`/`database.host`,
  `mqtt_enabled` statt `mqtt.enabled`, usw.). Grund: der Supervisor prüft die
  *abgeschickte* Konfiguration, und die Add-on-Oberfläche lässt eine Gruppe, in der
  niemand etwas ausgefüllt hat, beim Speichern weg — Ergebnis war
  `Missing option 'notify' in root`, auch mit einer leeren Gruppe als Vorgabe, und der
  Projektinhaber kam dadurch dreimal nicht durch die Konfiguration. `meross_api_base`
  hat dabei kein eigenes Feld mehr (nur noch über `env` erreichbar) — eine
  Regionswahl, die praktisch nie vom Standardwert abweicht.

### Behoben

- Die Optionsübersetzung des Add-ons kannte die **MQTT-Client-ID** nicht. An einem
  Broker mit Rechteverwaltung, der seine Regeln an die Client-ID bindet, kam thermoctl
  dadurch gar nicht erst durch. `mqtt.client_id`, `mqtt.ca_cert` und `log_format`
  werden jetzt mit übersetzt; ein Wächtertest vergleicht die Übersetzung gegen
  `thermoctl.config.Settings` und schlägt fehl, sobald eine Einstellung weder
  abgebildet noch ausdrücklich ausgelassen ist.
- Der Wächter, der jeden Verweis in einer Vorlage auf Erreichbarkeit prüft, war durch
  die Präfix-Umstellung **stillschweigend abgeschaltet** — er fand null statt 58
  Verweise und blieb grün. Er versteht jetzt beide Schreibweisen und fällt durch, wenn
  er unerwartet wenige findet.
- Konfliktmarken eines Merges standen unbemerkt im Changelog. Ein Wächtertest sucht sie
  jetzt in allen verfolgten Dateien.

## 0.6.1 — 2026-09-04

**Die erste Fassung, die Fremde zu Gesicht bekommen.** Sie macht das Repository
veröffentlichbar — vor allem, weil es jetzt überhaupt eine Lizenz hat — und räumt eine
Reihe von Spuren aus der Entwicklung beim Projektinhaber aus Oberfläche und Dokumentation.
Am Regelverhalten selbst ändert diese Fassung nur eine protokollierte Begründung, keine
Entscheidung.

### thermoctl steht unter der AGPL-3.0

Bisher hatte das Projekt gar keine Lizenz — damit galt striktes Urheberrecht, und niemand
hätte die Software rechtmäßig benutzen dürfen. Das war der einzige harte Blocker vor einer
Veröffentlichung. Die Wahl fällt auf die AGPL, weil `thermoctl` eine Weboberfläche ist:
Ohne den Netzwerk-Zusatz aus §13 könnte jemand den Code nehmen, eine gehostete
Heizungssteuerung als Bezahldienst betreiben und nie etwas zurückgeben — unter MIT wie
unter gewöhnlicher GPL gleichermaßen zulässig, weil die Software dabei nie weitergegeben
wird. `LICENSE` ist der unveränderte Wortlaut von gnu.org; `pyproject.toml` trägt die
Lizenzangabe nach PEP 639, und das gebaute Paket weist `License-Expression:
AGPL-3.0-only` nach. Dazu, wie es §13 AGPL für netzseitig genutzte Software verlangt: Die
Grundvorlagen `base.html` und `base_plain.html` tragen jetzt eine Fußzeile mit
Lizenzangabe und der Repository-Adresse — sichtbar auf jeder Seite, die eine der beiden
Vorlagen nutzt, einschließlich der Anmeldeseite. **Offen:** Das eigenständige
Kiosk-Dashboard (`kiosk.html`) erbt keine der beiden Grundvorlagen und hat noch keinen
eigenen Hinweis.

### Fix: die protokollierte Begründung bei „unverändert" nannte oft nicht den echten Sachverhalt

Beide Zweige der Entscheidung `unverändert` in `decide()` schrieben unabhängig vom
tatsächlichen Abstand denselben Satz „... innerhalb der Hysterese um Soll ... ± hK ... —
Zustand bleibt.", wurden aber auch dann erreicht, wenn der Messwert weit jenseits der
*gegenüberliegenden* Bandkante lag — die Entscheidung (Zustand halten) war dabei stets
richtig, nur der Text falsch. An 18.527 echten `unverändert`-Entscheidungen lag keine
einzige tatsächlich im Band; mittlerer Abstand 5,90K, größter 11,40K. Die Begründung
unterscheidet jetzt „echt im Band" von „jenseits der gegenüberliegenden Kante, Zustand
bleibt, weil er schon lief bzw. schon aus war". **Keine Entscheidung hat sich geändert**
(unveränderte 2.376-Kombinationen-Tabelle in `tests/test_control_loop_state_table.py`).
**Alteinträge im Schattenprotokoll behalten den bisherigen, falschen Text** — sie werden
nicht nachträglich korrigiert. Wer ältere `unverändert`-Einträge liest, muss das wissen:
Der protokollierte Grund war dort systematisch falsch, die getroffene Entscheidung nicht.

### Oberfläche von Umstiegs-Jargon bereinigt

`control.html` nannte den Trockenlauf-Vergleich einmal „gegen das Altsystem" und einmal
„Schattenbetrieb", und die Checkliste vor dem Scharfschalten versprach, das Altsystem bleibe
Rückfallebene — für einen Betreiber ohne Altsystem alles ohne Bedeutung. Beide Stellen nennen
den Zustand jetzt einheitlich „Trockenlauf"; der Altsystem-Punkt ist ersatzlos gestrichen, der
Vergleichssatz durch eine für jeden Betreiber gültige Aussage ersetzt (Entscheidungen lassen
sich beobachten, bevor sie etwas schalten). Der nie erreichte Schnittstellen-Zustand
`not_built` ist aus Domänenlogik, Vorlage und Test entfernt. Zusätzlich ist der reale
Rechnername des Altsystems (`vm130-nginx`) aus allen Fundstellen in der Dokumentation
durch eine neutrale Umschreibung ersetzt.

### Wirkungswächter erkennt deutsche Komposita ohne Trennzeichen

`tests/test_user_visible_effect_texts.py` prüfte deutsche Komposita bisher nur, wenn sie
namentlich im Vokabular standen — die führende Wortgrenze (`\b`) vor jedem Substantiv
verhinderte, dass „Zirkulationspumpe" oder „Ölbrenner" als Treffer für „pumpe" bzw.
„brenner" erkannt wurden. Die führende Grenze fällt jetzt bei den Substantiven, die
typischerweise als Zweitglied auftreten (Ventil, Aktor, Heizkörper, Heizkreis,
Fußbodenheizung, Stellantrieb, Boiler, Brenner, Pumpe) sowie bei den Verb-/Adjektivstämmen
`heiz`, `wärm`/`wärm` und `warm`, sodass ein Teilstring-Treffer jedes Kompositum fängt.
`schalt` und `geschaltet` behalten ihre führende Grenze bewusst — ohne sie würde
„Schaltfläche" (eine UI-Schaltfläche, keine physische Schaltbehauptung) mitgefangen. Die
dadurch neu gemeldeten 27 Fundstellen wurden durchgesehen und in
`tests/approved_physical_vocabulary.json` eingetragen; keine davon war eine falsche
Wirkbehauptung. **Außerdem:** Der Wächter durchsuchte bisher das Dateisystem statt die
Versionsverfolgung — als die Bauprozess-Dokumentation und die Altsystem-Bestandsaufnahme
das Repository verliessen (siehe unten), meldete er deren Vorkommen fälschlich als
ungeprüft, statt sie als nicht mehr vorhanden zu behandeln. Er fragt jetzt `git`, was
tatsächlich verfolgt wird, und fällt ohne `git` darauf zurück, alles zu prüfen statt
stillschweigend nichts.

### Bauprozess-Dokumentation und Altsystem-Bestandsaufnahme verlassen das Repository

Verlauf, getroffene Entscheidungen, Spezifikationen, Pläne und das interne
Umbenennungswerkzeug beschreiben ausschließlich den eigenen Bauprozess; die
Altsystem-Bestandsaufnahme beschreibt ein fremdes, reales System mit vollständigem
Schema, MQTT-Topic-Vertrag und einer privaten IP-Adresse. Beides eignet sich nicht für
ein öffentliches Repository und ist entfernt — die Dateien bleiben lokal liegen und
stehen in `.gitignore`. Rund fünfzig Verweise darauf im übrigen Repository sind aufgelöst,
statt auf nicht mehr vorhandene Dateien zu zeigen.

### Bekannt: Teilprojekt 2 gilt an der echten Anlage noch nicht als abgenommen

Ein Abgleich der eigenen Anlage des Projektinhabers gegen die drei Abnahmekriterien aus
`docs/inbetriebnahme-schattenbetrieb.md` (Bericht: `docs/phase-2-abnahme.md`) ergab: Der
mehrtägige Schattenbetrieb vor dem Scharfschalten wurde für fünf von sechs Zonen
tatsächlich übersprungen, sodass Teilprojekt 2 auf dieser Grundlage formal nicht als
abgenommen gilt. Betroffen ist die Nachweisführung, nicht die Regellogik — in keinem
geprüften Fall hat die Regelung falsch entschieden; der oben beschriebene
Begründungstext-Fehler wurde bei genau dieser Auswertung gefunden.

### Zu beachten beim Umstieg

- **Keine Schemaänderung.** Diese Fassung bringt keine neue Migration mit; `alembic
  upgrade head` bleibt bei der letzten Revision aus 0.6.0 (`635612893955`) stehen. Ein
  Rückweg auf 0.6.0 braucht deshalb keinen Datenbank-Downgrade.

---

## 0.6.0 — 2026-09-03

**Nacharbeiten an der PI-Regelung aus 0.5.0**, ausgelöst durch eine reale Anlage des
Projektinhabers: ein Raum mit einem selbstregelnden Heizkörperthermostat neben einer
Meross-Steckdose.

### PI-Eignungsprüfung ist jetzt gerätegenau

Bisher schloss ein einziges selbstregelndes Thermostatventil in einer Zone PI für die
ganze Zone aus, unabhängig davon, was sonst noch daran hing. Ein selbstregelndes Ventil
bekommt seinen Sollwert aber über einen eigenen Weg und sieht die PI-Entscheidung nie —
`switch_commands()` und `thermostat_commands()` filtern beide mit
`ZoneDevice.self_regulating.is_(False)`, ein selbstregelndes Ventil taucht in keiner der
beiden Befehlslisten auf. **Ein selbstregelndes Ventil darf jetzt neben einem
Schaltaktor in derselben Zone stehen**; PI steuert dann nur noch den Schaltaktor.

**Was weiterhin ausschließt:** ein Thermostatventil **ohne** eigene Regelung. Das
bekommt die PI-Entscheidung sehr wohl, als Sollwertsprünge aus „heizen ja/nein" — dafür
wäre die schnelle Taktung von PI falsch.

### Angenommene Relaislebensdauer ist einstellbar

Bisher stand die Zahl fest im Code, mit 100.000 Schaltungen. Jetzt eine anlagenweite
Einstellung, Vorgabe **500.000**, Grenzen 1.000 bis 10.000.000. Der Warnhinweis am
PI-Schalter rechnet live gegen den eingestellten Wert: Aus „rund 2,6 Relaislebensdauern
im Jahr" im ungünstigsten Fall werden bei der neuen Vorgabe rund 0,53.

**Die Zahl bleibt ausdrücklich eine Annahme, keine Herstellerangabe** — öffentliche
Meross-Daten nennen keine Lebensdauer. Gerade weil sie jetzt einstellbar ist, bleibt
wichtig, dass hier eine Annahme geändert wird und keine Messung.

### Zu beachten beim Umstieg

- **Eine Migration** (`635612893955`) legt die neue Einstellung an und setzt sie auf
  500.000. Das Container-Abbild führt sie beim Start selbst aus. Der Rückweg auf 0.5.0
  braucht wie immer vorher einen einmaligen `alembic downgrade` mit dem neuen Abbild —
  eine Revision zurück, auf `d2f4a7c91e63`:

  ```bash
  docker compose stop thermoctl
  docker compose run --rm --no-deps --entrypoint alembic thermoctl downgrade d2f4a7c91e63
  ```

  Danach in `compose.yml` die Marke des Dienstes von `:latest` auf `:0.5.0` ändern und
  starten — siehe [„Aktualisieren und zurückgehen"](docs/self-hosting.md#6-aktualisieren-und-zurückgehen).
- **Nichts schaltet sich von selbst ein.** PI bleibt je Zone aus.

### Dokumentation nachgezogen

PI und Relaisverschleiß standen bisher nur in `STATUS.md`. README, `docs/api.md`,
`docs/mcp.md` und `docs/self-hosting.md` kennen sie jetzt.

### Browsertests (nur örtlich)

Dreizehn Playwright-Tests prüfen, was ein HTTP-Test nicht sieht — Stylesheet-Wirkung,
Browserkonsole, Anmeldung über hx-boost, Zeitplan-Zeichnen, den PI-Schalter, Sichtbarkeit
von Menüpunkten nach Recht, das Kiosk-Dashboard. Anlass war `CLAUDE.md`: Zweimal sind
grundlegende Fehler durch alle Tests gerutscht und erst beim Öffnen der Seite aufgefallen.
**Sie laufen nicht in der CI und nicht in der gewöhnlichen Suite** — wer nichts tut, merkt
nichts davon, zahlt aber auch keine Startzeit. In der Oberfläche selbst wurde dabei kein
Fehler gefunden.

---

## 0.5.0 — 2026-09-02

**Die Fassung mit der PI-Regelung — als Beta, je Zone einschaltbar, aus als Vorgabe.**
Wer nichts einschaltet, bekommt exakt das Verhalten von 0.4.0: Die PI-Entscheidung wird
für eine Zone ohne den Schalter nicht einmal berechnet, und die Regelkette darunter ist
unverändert.

### PI-Regelung (Beta)

Ein Zweipunktregler pendelt um den Sollwert; der Integralanteil beseitigt genau das. Das
ist der ehrliche Nutzen, und alles andere, was man sich davon erhofft — weniger
Verbrauch, schnelleres Aufheizen — folgt daraus nicht.

- **Nur für gewöhnliche Schaltaktoren.** Thermostatventile und selbstregelnde Ventile
  bleiben ausgeschlossen: Sie haben einen eigenen Regler, und PI darüber wären zwei
  Integratoren auf derselben Regelstrecke. Eine Zone, die sich nicht eignet, sagt das
  **vor** dem Einschalten mit Grund, statt still auf Hysterese zurückzufallen.
- **Zeitproportional**, mit eigenen, kürzeren Mindestschaltdauern. Der Projektinhaber hat
  entschieden, dass für PI die Genauigkeit die Mindestdauer überbieten darf — eine lange
  Mindestdauer rundet einen kleinen Tastgrad sonst um 25 Prozent hoch (0,05 wird zu
  0,0625). Mit 60 Sekunden wird er exakt getroffen.
- **Die sieben Vorrangregeln behalten absoluten Vorrang.** Fenster offen, Frostschutz,
  Sensorausfall, Übersteuerung, Boost, Ventilschutz — jede sagt weiterhin „nicht heizen",
  und der Integrator wird je Regel einzeln behandelt, damit kein Windup entsteht. Ein
  Wächtertest zwingt jeden Ergebniscode der Regelkette zu einer ausdrücklichen
  Einordnung, damit ein künftig ergänzter nicht stillschweigend durchfällt.
- **Ausschalten neutralisiert den Reglerzustand vollständig.** Ein späteres
  Wiedereinschalten beginnt nicht mit Werten aus einem früheren Versuch.

**Der Preis steht in der Oberfläche, am Schalter und nicht in einer Fußnote:** PI schaltet
deutlich häufiger und verkürzt die Lebensdauer des Schaltaktors spürbar. Hinter einem
Info-Zeichen die Rechnung — ungünstigster Fall 262.800 Schaltspiele im Jahr, bei
30 Prozent Tastgrad simulierte 157.680, Hysterese höchstens 52.560. Mit einer
ausdrücklich austauschbaren Annahme von 100.000 Betätigungen sind das rund 2,6
Relaislebensdauern im Jahr; eine Meross-Herstellerangabe dazu gibt es nicht, und das
steht dabei. Für einen Kessel oder Verdichter ohne eigenen Taktschutz ist PI ungeeignet.

### Relaisverschleiß

Eine neue Seite unter `/relay-wear` zeigt Schaltspiele je Gerät und Tag mit
Jahreshochrechnung — auch ohne PI nützlich, denn Verschleiß entsteht auch durch
Hysterese, nur langsamer. Gezählt wird der **bestätigte Zustandswechsel**; ein Befehl,
der denselben Zustand nochmal setzt, ist keiner, und ein gescheiterter Befehl zählt
nicht, weil niemand weiß, ob er Hardware bewegt hat. Das ergibt eine belastbare
Untergrenze statt eines unsicheren Versuchs, der wie gemessener Verschleiß aussieht.
Die Seite verlangt `audit.read` und zeigt nur Geräte aus lesbaren Zonen.

### Zu beachten beim Umstieg

- **Eine Migration** (`d2f4a7c91e63`) legt die PI-Felder an und setzt jede bestehende
  Zone auf „PI aus". Das Container-Abbild führt sie beim Start selbst aus. Der Rückweg
  auf 0.4.0 braucht wie immer vorher einen einmaligen `alembic downgrade` mit dem neuen
  Abbild — siehe [„Aktualisieren und zurückgehen"](docs/self-hosting.md).
- **Nichts schaltet sich von selbst ein.** PI ist je Zone aus, bis jemand es einschaltet.

### Prüfkraft

`domain/pi_control.py` wurde mit `cosmic-ray` gemessen: 664 Mutanten, zunächst 53
Überlebende, nach dem Schließen von 45 echten Testlücken noch 8 — jeder einzeln als
gleichwertig begründet. Dabei kam eine Falle heraus, die alle Mutationsläufe betraf: Die
Konfigurationen verweisen relativ auf `.venv/bin/python`, das es in einem Worktree nicht
gibt, und ein vollständig gescheiterter Lauf meldete daraufhin **null Überlebende** — ein
perfektes Ergebnis, das keines war. Jede Konfiguration warnt jetzt davor.

---

## 0.4.0 — 2026-09-02

**Wer 0.3.0 scharf betreibt, sollte aktualisieren.** Diese Fassung behebt die ersten
beiden echten Fehler in der Regelkette. Beide lagen an der Grenze zwischen Ventilschutz
und Mindestschaltdauern, beide konnten das Verhalten von Relais und Ventilen verändern,
und beide wurden erst gefunden, nachdem die Anlage bereits an einer echten Heizung lief.

### Das Wichtigste zuerst

- **Ein gesetzter Ventilschutz-Marker hob die Mindestschaltdauern auch dann noch auf,
  wenn der Schutzlauf gar nicht mehr entschied.** Das betraf Zonen mit eingeschaltetem
  Ventilschutz, wenn eine Übersteuerung, die Betriebsart „aus“ oder ein Sensorausfall
  einen laufenden Schutzlauf verdrängte. Bis zum Ende der voreingestellten zehn Minuten
  konnte ein Relais dadurch ohne seinen Taktschutz umschalten; bei einer Minute
  Zykluszeit waren bis zu zehn Schaltvorgänge möglich. Jetzt gilt die Ausnahme nur,
  solange der Ventilschutz den Ein-Zustand tatsächlich verlangt.
- **Ein Ventilschutzlauf konnte danach zu regulärem Heizen werden.** Das betrifft nur
  eine Zone, deren Mindest-Einschaltdauer **länger** ist als ihr Ventilschutzlauf: Nach
  dem Lauf hielt die Mindestdauer das Ventil offen, danach übernahm die Hysterese den
  Ein-Zustand als gewöhnliches Heizen. Mit den Vorgabewerten ist die Anlage von diesem
  zweiten Fehler **nicht betroffen**: 300 Sekunden Mindest-EIN sind kürzer als der
  600 Sekunden lange Schutzlauf. Wer die Werte umgekehrt eingestellt hat, ist betroffen
  und sollte aktualisieren. Ein Schutzlauf endet jetzt mit seiner eigenen Laufdauer;
  die Mindest-Einschaltdauer für reguläres Heizen bleibt erhalten.

Beide Fehler sind durch eine vollständige Zustandstabelle der Regelkette abgesichert.
Sie prüft 2.376 erreichbare Kombinationen aus den Vorrangregeln, statt nur einzelne
Beispiele nachzustellen.

### Zu beachten beim Umstieg

- **Zwei Migrationen** laufen im Container beim Start von selbst: Die erste ersetzt den
  Index der Schattenhistorie, die zweite (`f6a9d4c12b70`) ergänzt die Aufbewahrungsfrist.
  Der Rückweg auf 0.3.0 braucht vor dem Wechsel des Abbilds einen einmaligen manuellen
  Downgrade; die kopierbare Reihenfolge steht unter
  [„Aktualisieren und zurückgehen“](docs/self-hosting.md#6-aktualisieren-und-zurückgehen).
- **Das Schattenprotokoll wird jetzt voreingestellt 365 Tage aufbewahrt.** Wer eine
  andere Frist braucht, stellt sie vor der ersten täglichen Bereinigung um. Bei zehn
  Zonen und einem Zyklus je Minute entspricht ein Jahr gemessen rund 811 MiB.

### Neu

- **Eigene Aufbewahrungsfrist für das Schattenprotokoll.** Der bisher unbegrenzt
  wachsende Entscheidungsverlauf wird täglich und blockweise bereinigt; einstellbar sind
  1 bis 3.650 Tage, Vorgabe sind 365. Messwerte behalten ihre unabhängige Frist,
  Audit- und Schaltprotokoll bleiben unbegrenzt. Der verdichtete Heiznachweis für den
  Ventilschutz bleibt erhalten, sodass gelöschte Einzelentscheidungen dessen Fälligkeit
  nicht verändern. Diese neue Betriebseinstellung ist der Grund für 0.4.0 statt 0.3.1.

### Sicherheit und Rechte

- **Vier Wege reichten für zonenbeschränkte Personen weiter als erlaubt.** Über einen
  Bediengerätekanal ließ sich eine fremde Zone verändern; die Tastenbelegung eines
  geteilten Reglers wirkte auch in nicht erlaubten Zonen; ein Kiosk-Token galt außerhalb
  der engen Kioskoberfläche als vollwertiges REST- und MCP-Token; und die
  Bediengeräteseite zeigte die gesamte Geräteliste auch ohne `device.read`. Alle vier
  Wege verlangen jetzt die Rechte für das tatsächlich betroffene Ziel.
- **Anmeldeversuche halten den Regelzyklus nicht mehr an.** Wartezeit und teure
  Passwortprüfung blockierten zuvor dieselbe Ereignisschleife wie die Heizentscheidung;
  der Fehlversuchsspeicher ist nun außerdem begrenzt.
- **Ein Passwortwechsel beendet jetzt alle anderen Sitzungen.** Die aktuelle Sitzung
  bleibt bestehen. Unter `/users` gibt es zusätzlich „Andere Sitzungen beenden“, ohne
  dass dafür das Passwort geändert werden muss.
- **Das Einrichtungs-Token läuft nach einer Stunde ab.** Ein altes oder weitergegebenes
  Log kann damit nicht Wochen später noch zur Einrichtung des ersten Verwalters dienen;
  nach Ablauf erzeugt ein Neustart ein neues Token.
- **Meross-Antworten werden nicht mehr allein anhand der Nachrichtenkennung als Erfolg
  verbucht.** Signatur und Befehlsart müssen passen; enthält die Antwort Kanal und
  Schaltzustand, müssen auch sie dem gesendeten Befehl entsprechen. Ein Fehlschlag wird
  im nächsten Zyklus erneut versucht. Eine leere `SETACK`-Antwort bleibt gültig, weil
  die echte Hardware so antwortet; eine zusätzliche Zustandsabfrage ist nicht gebaut.
- **Der Webhook folgt keiner Weiterleitung mehr.** Damit kann ein übernommenes Ziel den
  Bearer-Token nicht per HTTP-Weiterleitung zu einem anderen Host oder einer internen
  Adresse mitnehmen.
- **Ein Wächter prüft jeden neuen Sitzungscookie auf die Einstellung für sichere
  Cookies.** `THERMOCTL_SECURE_COOKIES` bleibt aus Rücksicht auf die Ersteinrichtung per
  HTTP in der Vorgabe auf `false`; hinter TLS gehört es ausdrücklich auf `true`.

### Betrieb und Einordnung

- **Ein passender Index verkürzt den Regelzyklus bei großer Schattenhistorie deutlich.**
  Gemessen mit 20 Zonen und einem Jahr Historie sank er unter SQLite von 3.656 auf
  891 ms. Der alte Einzelindex auf dem Zeitpunkt fiel weg, weil keine Betriebsabfrage
  ihn ohne gleichzeitige Eingrenzung auf eine Zone benutzt.
- **Diese Korrekturdichte ist das Ergebnis eines Komplettreviews in sieben Runden.**
  Geprüft wurden unter anderem Zusicherungen, wiederkehrende Fehlermuster, Rechte,
  Sicherheitsgrenzen, Datenbankabfragen und die Aussagekraft der Tests. Die Aufzählung
  oben ist deshalb kein Bündel zufälliger Einzelkorrekturen, sondern der Ertrag dieses
  Reviews.

### Bekannte Einschränkungen

- **Der MQTT-Befehlsbaum ist ein vollwertiger Steuerweg ohne thermoctls Rechtemodell.**
  Wer dort veröffentlichen darf, kann die ganze Anlage steuern; die Absicherung liegt
  beim Broker. [docs/mqtt.md](docs/mqtt.md#den-broker-absichern-er-ist-eine-vertrauensgrenze)
  enthält die benötigten Topic-Rechte und ein EMQX-Beispiel. Das ist benannt, nicht im
  Dienst behoben.
- **Sichere Cookies sind weiterhin nicht die Vorgabe.** Wer thermoctl hinter TLS
  betreibt, muss `THERMOCTL_SECURE_COOKIES=true` selbst setzen. Der Dienst warnt beim
  Start vor einer unsicheren Netzbindung, kann die richtige Einstellung aber nicht
  erraten.

## 0.3.0 — 2026-09-02

**Die Fassung, in der thermoctl anfängt zu schalten.** Bis 0.2.2 landete jede
Regelentscheidung im Schattenprotokoll und sonst nirgends — die Adapter waren gebaut,
getestet und mit nichts verbunden. Jetzt sind alle vier Aktorwege verdrahtet:
Zigbee2MQTT-Schalter, Zigbee-Thermostatventile, Meross-Steckdosen und selbstregelnde
Ventile.

**Der Trockenlauf bleibt die Vorgabe.** Wer schalten will, öffnet `/control/arm` (eigenes
Recht `control.arm`) **und startet den Dienst neu** — der zweite Riegel wird beim
Prozessstart gebaut. Erst danach geht etwas hinaus.

### Zu beachten beim Umstieg

- **Zwei Migrationen** laufen im Container beim Start von selbst; ein örtlich gestarteter
  Dienst verweigert bei altem Schema den Start und will `alembic upgrade head`.
- **Nach dem Scharfschalten sendet der erste Zyklus für jedes Gerät einmal unbedingt.**
  Was ein Gerät gerade tut, ist nach einem Neustart nicht bekannt, und ein Relais, das
  offen ist, bleibt offen, wenn niemand es anspricht.
- **Ein gescheiterter Befehl wird in jedem Zyklus erneut versucht**, ohne Backoff. Ins
  Protokoll kommt er nur beim Wechsel des Ergebnisses — sonst wäre es nach einem Tag
  unlesbar.
- **Die Navigation zeigt nur noch, wofür jemand das Recht hat.** Wer bisher Einträge sah,
  die ihn abwiesen, sieht sie nicht mehr. Das ist keine Rechteänderung, nur eine ehrliche
  Anzeige.
- **Es gibt eine Anleitung für die erste scharfe Nacht:**
  [docs/scharfschalten.md](docs/scharfschalten.md). Wer den Vergleichsbetrieb überspringt,
  sollte sie gelesen haben.

### Neu

- **Alle vier Aktorwege verdrahtet.** Ein selbstregelndes Ventil bekommt nie zusätzlich
  einen Ein/Aus-Befehl; ein Gerät mit beiden Fähigkeiten läuft über den Schalterweg, nicht
  über beide. Ein Thermostatventil ohne `system_mode` geht über seinen Mindestsollwert aus
  und regelt dann auf fünf Grad weiter — eines mit `system_mode` schließt wirklich. Der
  Unterschied wird aus dem Datenmodell gelesen, nicht geraten.
- **Schaltprotokoll.** Jeder Befehl an ein Gerät: wann, welches Gerät, welche Zone, was
  gesendet, mit welchem Ergebnis, warum, wodurch ausgelöst. Es überlebt das Löschen von
  Zone und Gerät und unterliegt bewusst keiner Aufbewahrungsfrist. Lesbar in der
  Oberfläche, über REST und über MCP.
- **Sensorstörungen melden sich an Home Assistant**, mit einer eigenen Problem-Entität je
  Zone, zusätzlich zum bestehenden Webhook. Der Text nennt jetzt die Folge samt Zahl:
  „Die Zone regelt die Heizung bis auf Weiteres gegen den Frostschutz-Sollwert von
  16 °C." Die Meldung geht auch im Trockenlauf hinaus — sonst erführe niemand von einer
  Störung, solange die Anlage noch nicht scharf ist.
- **Die Gruppe eines Benutzers lässt sich ändern**, mit Audit-Eintrag und einem Riegel
  gegen das Aussperren des letzten Verwalters.

### Behoben

- **Ein gescheiterter Schaltbefehl wurde nie wiederholt.** Der Zwischenspeicher merkte
  sich Entscheidung und Riegel, nicht das Ergebnis. Ein einziger Netzfehler hätte eine
  Zone bis zur nächsten Änderung der Heizentscheidung kalt gelassen — bei einer
  unterversorgten Zone also unbegrenzt. Gefunden im Kreuzreview.
- **Die Entwertung der Meross-Sitzung war nie verdrahtet**: Eine tote Verbindung galt bis
  zu sechs Stunden als gültig. Zusammen mit dem vorigen Punkt hätte ein Netzfehler alle
  Meross-Aktoren stundenlang stillgelegt.
- **Der Meross-Weg hatte nur einen Riegel** statt zwei. Jetzt trägt er denselben beim
  Start eingefrorenen Wert wie der MQTT-Client.
- **Die Statistik schnitt Tage an UTC-Mitternacht**, der Protokollfilter ebenso — keine
  Anzeigefragen, sondern falsche Gruppierungen. Eine laufende Übersteuerung erschien als
  „gerade eben" statt „noch 42 Minuten".
- **Meross-Geräte galten dauerhaft als „hat sich noch nie gemeldet".**
- **Die Navigation zeigte Einträge, die den Benutzer abwiesen.**

### Bekannte Einschränkung

- Der Wirkungswächter erkennt deutsche Komposita ohne Trennzeichen nicht
  (`Zirkulationspumpe`, `Ölbrenner`) und kennt reine Temperaturaussagen nicht. Keiner
  dieser Begriffe kommt heute im Projekt vor; es ist eine Lücke im Prüfnetz für künftige
  Texte.
- **Kein Vergleichsbetrieb.** Der mehrtägige Schattenbetrieb gegen das Altsystem wurde auf
  Wunsch des Projektinhabers übersprungen. Dieser Code läuft als Erstes an einer echten
  Heizung.

### Im Einzelnen

**Vier gemeldete Anzeigefehler behoben — einer davon eine falsche Aussage, nicht nur
eine unschöne.** Ein Meross-Gerät stand dauerhaft als „hat sich noch nie gemeldet",
obwohl der stündliche Abgleich es regelmäßig fand: Die Geräteübersicht sah nur
`device_health.last_payload_at` an, das ausschließlich die Zigbee2MQTT-Aufnahme
schreibt — ein Meross-Gerät schickt nie eine MQTT-Nachricht. Sie liest jetzt für
Meross-Geräte `device.last_seen_at` und wählt die passende Formulierung
(„abgeglichen" statt „gemeldet"), mit einer eigenen, großzügigeren Stille-Schwelle
für den stündlichen Abgleich (`MEROSS_SILENT_AFTER_SECONDS`, zwei Abgleichzyklen)
statt der für einen selbstberichtenden Sensor gedachten. Die Statistik und der
Datumsfilter des Auditprotokolls schnitten Tage an UTC-Mitternacht — ein lokaler Tag
begann dadurch um 01:00 oder 02:00 in `Europe/Berlin`; beide benutzen jetzt
`domain/time.py::local_day_start_utc` und sind gegen die Sommerzeit getestet (ein
Tag mit 23 beziehungsweise 25 Stunden). Die Startseite beschrieb das Ende einer noch
laufenden Übersteuerung mit dem Vergangenheitsfilter `age` und zeigte „gerade eben"
statt der verbleibenden Zeit; `age` unterscheidet jetzt Vergangenheit („vor 3
Minuten") von Zukunft („noch 42 Minuten").

**Kreuzreview der Aktorverdrahtung: drei Befunde, alle behoben.** Vor dem ersten
scharfen Betrieb an einer echten Heizung prüfte ein Kreuzreview gezielt, ob geschaltet
wird, wenn es soll — mit „Nein" beantwortet, zwei der drei Befunde in der gefährlichen
Richtung. **Ein gescheiterter Aktorbefehl wurde nie wiederholt:** Der Zwischenspeicher
„nur bei Änderung senden" trug das Ergebnis nicht im Schlüssel, sodass ein gescheiterter
Versuch beim nächsten Zyklus mit unveränderter Entscheidung komplett übersprungen wurde
— kein neuer Versuch, kein neuer Log-Eintrag. Bei einer kalten, dauerhaft
unterversorgten Zone (deren Entscheidung sich gerade nicht ändert) hätte das im Januar
ein eingefrorenes Rohr bedeutet; jetzt wird jeden scharfen Zyklus erneut versucht, aber
nur einmal pro Ausfallepisode geloggt. **Die Entwertung der Meross-Sitzung war nie
verdrahtet:** `app.py` übergab `meross_transport`, aber nicht `meross_session_cache`, an
den Veröffentlichungszyklus, sodass eine tote Verbindung bis zu sechs Stunden als
„gültig" stehen blieb; jetzt durchgereicht. **Der Meross-Weg hatte nur einen Riegel:**
`MerossSwitch` prüft jetzt zusätzlich denselben beim Start eingefrorenen Riegel wie der
MQTT-Client. Zusätzlich abgesichert:
eine Regression, bei der der Meross-Anmeldeaufruf in eine offene Schreibtransaktion
verschoben wird (der Fehler, der einmal die SQLite-Datei 40 Sekunden gesperrt hatte) —
ein neuer Test prüft jetzt die Eigenschaft selbst, nicht die Aufrufreihenfolge.

**Meross und Zigbee2MQTT-Thermostatventile sind jetzt verdrahtet — beide zuvor offenen
Fälle.** Ein Meross-Aktor bekommt seinen Befehl über eine bei Bedarf erneuerte,
zwischengespeicherte Cloud-Sitzung (`services/meross_session.py`), signiert **außerhalb**
jeder Datenbanktransaktion — genau die Stelle, an der eine frühere Fassung die SQLite-Datei
bis zu 40 Sekunden gesperrt hatte. Lehnt die Cloud die Anmeldung ab, bekommt jeder
betroffene Aktor diesen Zyklus einen `failed`-Eintrag im Schaltprotokoll, ohne den Zyklus
selbst anzuhalten. Ein Zigbee2MQTT-Thermostatventil ohne `self_regulating` (Fähigkeit
`thermostat` statt `switch`, von thermoctls eigener Hysterese statt eigener Regelung
gesteuert) bekommt jetzt über `Zigbee2MqttThermostat` den aufgelösten Zonensollwert und,
wo das Gerät `system_mode` als beschreibbar meldet, `heat`/`off` dazu — ein Gerät ohne
`system_mode` (Bosch BTH-RA) wird stattdessen auf seinen niedrigsten Sollwert gefahren.
Beide Wege gehen durch dieselben zwei Riegel und dasselbe Schaltprotokoll wie der
bestehende Zigbee2MQTT-Schaltweg.

**Gewöhnliche Aktoren sind jetzt mit dem Regelkreis verdrahtet.** Bisher erreichte eine
Ein/Aus-Entscheidung kein Gerät: `Zigbee2MqttValve` und `MerossSwitch` waren gebaut,
getestet und nirgends im Produktivcode konstruiert. Jetzt schaltet ein Zigbee2MQTT-Aktor
(Rolle `actuator`, ohne `self_regulating`, mit der Fähigkeit `switch`) das, was die
Regelung zuletzt für seine Zone entschieden hat — hinter denselben zwei Riegeln wie der
Sollwert-Weg (`setting.control_armed` und der beim Start gebaute MQTT-Riegel), nur bei
einer Änderung gesendet, und mit einem Eintrag im Schaltprotokoll für jeden Versuch.
**Meross ist davon ausdrücklich nicht erfasst** — das Schalten dort braucht eine Anmeldung
gegen die Meross-Cloud, die nicht aus einer offenen Datenbanktransaktion heraus abgewartet
werden darf (genau dieser Fehler hat in dieser Fassung schon einmal die ganze
SQLite-Datei gesperrt); ein Meross-Aktor bekommt bis auf Weiteres einen `failed`-Eintrag
im Schaltprotokoll statt eines Befehls. Ein weiterer, zu diesem Zeitpunkt noch offener
Fall: ein Zigbee2MQTT-Thermostatventil ohne `self_regulating`.

**Neu: das Schaltprotokoll.** Bislang gab es zwei Aufzeichnungen — was die Regelung
entschieden hat (`shadow_decision`) und was ein Mensch getan hat (`audit_event`) —, aber
keine für das Dritte: was wirklich an ein Gerät hinausging. Die neue Ansicht unter
„Einstellungen → Schaltprotokoll" (`/device-commands`) zeigt zu jedem gesendeten Befehl
Zeitpunkt, Zone, Gerät, Nutzlast, Ergebnis (ausgeführt, im Trockenlauf unterdrückt,
gescheitert) und die Begründung der Regelung, gefiltert nach Zone, Ergebnis und Zeitraum.
Der bestehende Sollwert-Weg an selbstregelnde Thermostatventile schreibt jetzt dorthin,
statt nur ins flüchtige Anwendungsprotokoll. Anders als das Schattenprotokoll überlebt ein
Eintrag das Löschen oder Umbenennen seiner Zone oder seines Geräts, weil ein Schaltbefehl
selten und einzeln beweiskräftig ist und deshalb nicht mit der Zone verschwinden soll.

---

## 0.2.2 — 2026-08-31

Eine Fassung, die vor allem geradezieht, was 0.2.0 behauptet hat: Meross ist jetzt
wirklich angebunden statt halb, die Sonnenabsenkung lässt sich wieder einschalten, und
zwei Fehler, die dem Bedienenden als Zufall erschienen (willkürliches Abgemeldetwerden,
eine Seite, aus der es keinen Ausweg gab), sind gefunden und behoben. Dazu ein neues
Stück Funktion: der Ventilschutz.

**Der Trockenlauf ist die Vorgabe und wird von zwei Riegeln gehalten.** Was danach
passiert, ist mehrfach zu grob beschrieben worden — hier genau:

- In einer neuen Anlage steht `setting.control_armed` auf `false`; jeder Weg zu einem
  Aktor ist zu.
- `/control/arm` kann das öffnen, mit eigenem Recht `control.arm`. „Geschaltet wird
  weiterhin nichts" war deshalb eine Zusicherung ohne Deckung und stand hier zu Unrecht.
- Der MQTT-Client trägt einen zweiten Riegel, der **beim Start** gebaut wird. Ohne
  Neustart geht auch danach nichts hinaus.
- Sind der gespeicherte Riegel und der beim Start gebaute MQTT-Riegel offen, bekommen
  **selbstregelnde Thermostatventile** ihren Sollwert veröffentlicht. **Normale
  Ein/Aus-Entscheidungen gehen nirgendwohin** — weder
  `Zigbee2MqttValve` noch `MerossSwitch` werden im Produktivcode konstruiert. Das ist die
  offene Arbeit von Phase 4.

### Zu beachten beim Umstieg

- **Im Container läuft eine Migration beim Start von selbst** (Ventilschutz je Zone samt
  der Betriebszeitstempel dazu). Ein örtlich gestarteter Dienst migriert nicht selbst und
  verweigert mit einem alten Schema den Start. Der Weg von 0.2.0 aufwärts ist gegen SQLite
  und MariaDB durchgespielt.
- **Wer Meross-Zugangsdaten hinterlegt hat, bekommt jetzt Geräte** — der Abgleich läuft
  im ersten Schattenzyklus nach dem Start (also nach dem eingestellten Intervall, Vorgabe
  eine Minute) und danach stündlich. Es entstehen Gerätezeilen, die es vorher nicht gab.
- **Der Schattenzyklus startet nun auch ohne `THERMOCTL_MQTT_ENABLED=true`**, wenn ein
  vollständiges Meross-Konto hinterlegt ist. Wer beides nicht nutzt, merkt keinen
  Unterschied.
- **Eine fremde Seite kann einen angemeldeten Besucher jetzt abmelden.** Bewusster Tausch
  dafür, dass eine veraltete Seite keine Sackgasse mehr ist; ein Konto wird damit nicht
  übernommen. Siehe *Behoben*.

### Neu

- **Ventilschutz je Zone.** Nach einer einstellbaren Zeit ohne reguläres Heizen erzeugt
  die Regelkette für eine einstellbare Dauer eine `Decision(heating=True)` und hält sie im
  Schattenprotokoll fest. Dafür ist kein Ein/Aus-Aktor verdrahtet; die Funktion bewegt
  derzeit kein Ventil. Sie ist standardmäßig aus; Konfiguration gibt es in Oberfläche,
  REST und MCP.

- **Meross-Anbindung, beide Hälften.** Bisher gab es nur einen Schaltadapter und kein
  Gerät, auf das er gepasst hätte — Geräte entstanden ausschließlich aus der
  Zigbee2MQTT-Liste, eine Meross-Steckdose konnte in der Anlage gar nicht auftauchen.
  Jetzt gleicht der Schattenzyklus die Geräteliste des Kontos stündlich ab und legt
  gefundene Steckdosen an. Die Zuordnung hängt an der `uuid`, nicht am Namen: Wer in der
  Meross-App umbenennt, verliert seine Zuordnung nicht. Gelöscht wird nie — ein Gerät,
  das die Wolke gerade nicht nennt, ist meist offline.

### Behoben

- **Rückgängig erkennt jetzt auch gewöhnliche Schaltpunktänderungen.** Die Revision
  eines Zonenzeitplans umfasst neben Malen, Tagesübertragung und Übernahme auch Anlegen,
  Verschieben, Löschen und Moduswechsel einzelner Punkte. Dadurch wird ein alter
  Schnappschuss auch nach einem Moduswechsel A→B→A sicher abgewiesen.

- **Ändernde Formulare funktionieren ohne JavaScript.** Alle POST- und `hx-post`-Formulare
  erhalten ein verstecktes CSRF-Feld; zuvor schlug unter anderem „Schaltpunkt anlegen“
  ohne den von JavaScript gesetzten Header mit 403 fehl. Ein Wächtertest schützt alle
  gegenwärtigen und künftigen Formulare vor derselben Lücke.

- **Die Sonnenabsenkung verwendet wieder die beabsichtigten CSS-Klassen.** Zwei deutsche
  Umbenennungsreste hatten keine Regel und veränderten die Darstellung still. Ein
  projektweiter Test gleicht nun alle vollständigen `t-`-/`tc-`-Vorlagenklassen mit
  `thermoctl.css` ab.

- **Reguläres Heizen verliert nach einem Ventilschutzlauf nicht mehr seine Hysterese.**
  Sobald die normale Regelung das Heizen übernimmt, wird der Schutzmarker beendet. Ein
  folgender Messwert innerhalb der Hysterese lässt die Ein-Entscheidung damit wie
  vorgesehen bestehen; reine Schutzläufe behalten den Marker bis zu ihrem regulären Ende.

- **Angezeigte Uhrzeiten verwenden die konfigurierte Zeitzone.** Die Kiosk-Uhr,
  die Jetztmarkierung des Tagesplans auf der Startseite sowie Ablaufzeiten von API-
  und Kiosk-Tokens rechnen die intern als naive UTC geführte Zeit erst für die
  Anzeige um; Sommerzeit und abweichende Zeitzonen werden dabei berücksichtigt.
- **SQLite sperrt Bedienanfragen nicht mehr während externer Netzabrufe.** Anmeldung und
  Geräteliste von Meross werden jetzt ohne offene Datenbanksitzung geholt und erst danach
  kurz gespeichert. Auch Open-Meteo wird nicht mehr aus der bereits schreibenden
  Sitzung des Schattenzyklus abgewartet. Damit kann die Fortschreibung einer
  Bedienersitzung parallel committen, statt mit `database is locked` in 401 oder 500 zu
  enden.
- **Ventilschutz hält nun exakt die eingestellte Dauer ein.** Die Mindest-Einschaltdauer
  wird nicht mehr als regulärer Heiznachweis missverstanden und verlängert oder verkürzt
  keinen Schutzlauf. Der nächste Abstand beginnt am tatsächlichen Abschluss; gleiche
  Dauer und gleicher Abstand erzeugen deshalb keinen endlosen Lauf. Betriebszeitstempel
  behalten auch unter MariaDB ihre Mikrosekunden, und leere Alt-Historien werden nur
  einmal verdichtet. Gemeinsame Obergrenzen gelten nun in Web, REST und MCP.
- **Die Sonnenabsenkung liess sich nicht einschalten.** Das Formular schickt seit 0.2.0
  `value="yes"`, die Auswertung verglich weiter gegen `"on"` — den Vorgabewert eines
  Browsers für eine Checkbox ohne `value`. Der Haken wurde gesetzt, gespeichert und war
  danach wieder weg. Gemeldet aus dem Betrieb.
- **Der Meross-Schaltweg war falsch geraten.** Der Adapter postete an
  `/v1/Device/devControl` — diesen Pfad gibt es nicht, die Wolke antwortet mit 404. Auch
  die Anmeldung lag daneben: Sie verlangt einen signierten Umschlag, kein Formular, und
  das Passwort MD5-gehasht statt im Klartext. Beides ist ersetzt und gegen ein echtes
  Konto geprüft; geschaltet wird über MQTT, wie Meross es tatsächlich tut.

### Geändert

- **Die Schnittstellenseite meldet Meross nicht mehr als „noch nicht gebaut".** Sie sagt
  jetzt, was geprüft ist (Anmeldung, Geräteliste, das Lesen und Schalten eines
  Gerätezustands über `SETACK`) und was noch nicht kommt (die Verdrahtung in den
  Regelkreis, Teilprojekt 4). „running" zeigt sie erst, wenn ein Abgleich tatsächlich
  ein Gerät gefunden hat — Zugangsdaten allein zeigen „configured".

### Kreuzreview der Meross-Anbindung

- **Nicht mehr jedes Meross-Gerät gilt als Schalter.** Nur die `mss`-Modellfamilie
  (Steckdosen) bekommt die Fähigkeit `switch`; Hubs, Lampen, Thermostatventile und
  Sensoren im selben Konto erscheinen weiter als Gerätezeile, aber ohne diesen
  Anspruch. Die gemeldete Kanalzahl wird jetzt mitgeführt statt verworfen.
- **Der Meross-Abgleich hält den Schattenzyklus nicht mehr auf.** Er läuft entkoppelt
  in einer eigenen Sitzung statt innerhalb der Transaktion des Zyklus.
- **Der Meross-Abgleich läuft jetzt auch ohne lokales MQTT** — vorausgesetzt, ein
  vollständiges Konto (E-Mail und Passwort) ist hinterlegt.

### Bekannte Einschränkung

- **Der Wirkungswächter erkennt deutsche Komposita ohne Trennzeichen nicht** —
  `Zirkulationspumpe`, `Ölbrenner` — und kennt reine Temperaturaussagen („die
  Raumtemperatur steigt") nicht. Heute kommt keiner dieser Begriffe im Projekt vor; es
  ist eine Lücke im Prüfnetz für künftige Texte, kein falscher Text im jetzigen Stand.

### Bedienung

- **Zeitpläne lassen sich als Zeiträume malen.** Über dem Wochenraster steht eine Palette
  der Modi; man überstreicht einen Zeitraum in einer Tagesspalte, und er bekommt diesen
  Modus. Dazu „auf Mo–Fr" und „auf alle Tage" je Tagesspalte und ein einstufiges
  Rückgängig. Das bisherige Ziehen von Schaltpunkten bleibt vollständig erhalten — die
  Palette schaltet zwischen beiden um. Ohne JavaScript bleibt alles über das Formular
  darunter bedienbar.
- **Der Modus eines Schaltpunkts lässt sich direkt im Zeitplan ändern**, statt den Punkt
  zu löschen und neu anzulegen. Die Liste nennt den Modus jetzt überhaupt erst; der
  Punkt behält seine Kennung, und das Protokoll bekommt einen Eintrag „Modus geändert"
  statt zweier unzusammenhängender.
- **Eine veraltete Seite ist keine Sackgasse mehr.** Vorher wies der CSRF-Schutz alles
  ab — auch das Abmelden, und nach dem Löschen der Cookies auch das Anmelden. Sichtbar
  wurde das als rohes `{"detail":"Ungültiges CSRF-Token"}`. Jetzt räumen Anmelden und
  Abmelden die Cookies und führen auf das Anmeldeformular, gewöhnliche Formulare
  bekommen eine lesbare Seite, und Bedienelemente mit htmx zeigen einen Hinweis mit
  Knopf zum Neuladen. Am Schutz selbst ändert sich nichts.
- **`APP_SECRET` heißt jetzt zutreffend, was er ist**: öffentlich seit Jahren durch
  Reverse Engineering, keine vom Hersteller dokumentierte Konstante.

## 0.2.0 — 2026-08-31

Der Sprung von „Fundament" zu „im Alltag benutzbar". Räume, Geräte, Sollwerte und
Zeitpläne lassen sich vollständig über die Oberfläche pflegen; REST, MCP und Home
Assistant sprechen dieselbe Domänenlogik.

**Geschaltet wird weiterhin nichts.** Der Trockenlauf steht, und das ist Absicht: Erst
kommt der Vergleichsbetrieb gegen die bestehende Anlage.

### Zu beachten beim Umstieg

- **`THERMOCTL_MQTT_PRAEFIX` heißt jetzt `THERMOCTL_MQTT_PREFIX`.** Wer die Variable in
  seiner `.env` stehen hat, zieht sie nach — sonst greift stillschweigend die Vorgabe
  `thermoctl`, und der Dienst veröffentlicht unter einem anderen Topic-Zweig als bisher.
- **Der MQTT-Themenbaum ist englisch**: `thermoctl/zones/<id>/state/…` statt
  `thermoctl/zonen/<id>/zustand/…`, ebenso `command` statt `befehl` und
  `availability` statt `verfügbarkeit`. Wer eigene Abonnenten gebaut hat, passt sie an.
  Dasselbe gilt für die Web-Endpunkte (`/zones` statt `/zonen`) und die REST-Pfade.
- **Das MCP-Werkzeug heißt `override`**, nicht `override_zone`; die Dokumentation nannte
  zeitweise den falschen Namen.
- **15 Migrationen** laufen beim Start von selbst. Der Weg von 0.1.0 aufwärts ist gegen
  SQLite und MariaDB durchgespielt.
- **Abbilder vor 0.2.0 waren unbrauchbar** — ihnen fehlten alle Vorlagen und statischen
  Dateien (siehe *Behoben*). Wer 0.1.0 nie zum Laufen bekam: Das war der Grund.

### Neu

- **Konfigurations-Oberfläche.** Zonen, Geräte, Sollwert-Modi, Zeitpläne, Regelparameter,
  Benutzer, Gruppen, Tokens und das Audit-Protokoll — alles ohne SQL-Client.
- **Geräte per Ziehen und Ablegen** zuordnen, und wieder heraus. Dazu ein Anlagenbild,
  das zeigt, welches Gerät wo etwas tut, und benennt, was einer Zone fehlt.
- **Zeitplan-Editor** mit Wochenansicht; Schaltpunkte lassen sich ziehen, ein Klick
  belegt das Anlegeformular vor. Zeitpläne sind von anderen Zonen übernehmbar.
- **Zigbee-Heizkörperthermostate** (WT-A03E, BTH-RA) als Aktor. Ein Thermostatventil ist
  kein Schalter: Es wird über Sollwert und, wo vorhanden, `system_mode` gefahren.
- **Selbstregelnde Ventile.** Wahlweise regelt das Thermostat selbst, und thermoctl
  schreibt ihm nur Soll- und — wo das Gerät es annimmt — die anderswo gemessene
  Ist-Temperatur. Der eigene Fühler eines Thermostats sitzt am Heizkörper und misst
  mehrere Grad zu warm; mit einem Wandfühler regelt es gegen den Raum.
- **Bediengeräte frei konfigurierbar.** Tastendrücke aufzeichnen und belegen, Merkmale
  eines beliebigen Zigbee2MQTT-Geräts auf Zonenwerte legen oder von dort lesen.
- **Sonnenprognose-Absenkung** (optional, ab Werk aus). Verspricht die Vorhersage Sonne
  in den nächsten Stunden, sinkt der Sollwert — je Zone gewichtet, begrenzt, und niemals
  unter den Frostschutz.
- **Wandtablet-Dashboard** unter `/kiosk`, hinter einem widerrufbaren Kiosk-Token mit
  engem Rechtesatz statt ohne Anmeldung.
- **Home-Assistant-Anbindung** über MQTT-Discovery: je Zone ein eigenes Gerät mit
  Thermostat, Boost, Sollwert je Modus und den Regelparametern.
- **REST-Schnittstelle und MCP-Server** auf demselben Stand wie die Oberfläche, mit
  Swagger unter `/docs`.
- **Passkey-Anmeldung** zusätzlich zum Passwort.
- **Schattenlauf**: für jede Zone wird protokolliert, was geschaltet **würde** und warum.
- **Störungserkennung** bei ausbleibenden Messwerten, gemeldet ins Log und optional an
  einen Webhook.

### Bekannte Lücke

- **Meross-Schaltsteckdosen sind nicht nutzbar.** Gebaut ist nur die schaltende Hälfte:
  Der Adapter kann eine bekannte Steckdose ein- und ausschalten, aber es gibt keine
  Geräteerkennung für Meross. Geräte entstehen ausschließlich aus der
  Zigbee2MQTT-Geräteliste, und von Hand anlegen lässt sich keines — eine Meross-Steckdose
  taucht also gar nicht erst auf. Die Schnittstellenseite sagt das jetzt auch so, statt
  „Eingerichtet" zu melden, sobald Zugangsdaten hinterlegt sind.

### Behoben

- **Das Container-Abbild enthielt die halbe Anwendung nicht.** Ohne `package-data`
  installiert setuptools nur `.py`-Dateien; alle Vorlagen und statischen Dateien fehlten,
  und der Dienst startete gar nicht erst. Der CI-Schritt „Docker-Image-Build" weist das
  nicht nach — er beweist, dass sich ein Abbild bauen lässt, nicht dass es läuft.
- **Die Navigationsleiste zeigte auf jeder Seite ins Leere.** `/zonen`, `/geraete` und
  `/steuerung` waren nach der Endpunkt-Umstellung 404; die Anwendung sah in Ordnung aus,
  solange man Adressen direkt eintippte.
- **Ein doppelt genanntes Gerätemerkmal legte die ganze Geräteliste lahm.** Nach dem
  Fehler kam kein Gerät der Brücke mehr an.
- **Nach dem Zurückgehen im Browser ließ sich nichts mehr ziehen.** htmx stellt die Seite
  aus seinem Verlaufsspeicher wieder her — Attribute überleben das, Ereignisbehandler
  nicht.
- Das Scharfschalt-Formular, die Übersteuerung, die Token-Gültigkeit und die Modusauswahl
  im Zeitplan schickten Feldnamen oder Werte, die ihre View nicht mehr kannte.
- Die Knöpfe im Kiosk-Dashboard wurden mit „Ungültiges CSRF-Token" abgewiesen.
- Der Frostschutz greift jetzt auch in einer echten Anlage; das Schattenprotokoll folgt
  der Zone beim Löschen; ein Schema-Vergleich beim Start ersetzt den Traceback aus der
  Tiefe.
- **Die MQTT-Wiederverbindung bremst wieder.** Der Abstand wurde zurückgesetzt, sobald
  irgendeine Nachricht ankam — und Zigbee2MQTT stellt auf `bridge/state` eine retained
  Nachricht bei *jedem* Verbindungsaufbau zu. Wer gleich danach hinausgeworfen wurde,
  verband sich im Sekundentakt neu, mit vollem Traceback je Versuch. Jetzt entscheidet,
  wie lange eine Verbindung gehalten hat. Bricht sie dreimal sofort ab, schreibt der
  Dienst die häufigste Ursache aus: zwei Clients mit derselben Kennung.

### Geändert

- **Alles außer der Prosa ist englisch**: Bezeichner, Datei- und Modulnamen, Endpunkte,
  MQTT-Topics, Vorlagen, CSS-Klassen, Kommentare und Testnamen. Der sichtbare Text bleibt
  deutsch.
- **Der Sollwert aus Home Assistant verstellt den geltenden Modus**, nicht mehr eine
  Übersteuerung — sonst spränge der Regler nach dem nächsten Schaltpunkt scheinbar von
  selbst zurück.
- Sollwerte dürfen bis −20 °C, und die Grenze steht nur noch an einer Stelle.
- Die Testabdeckung liegt bei 100 %: jede Zeile geprüft oder mit begründeter Ausnahme im
  Quelltext. Die CI-Schwelle steht entsprechend.

---

## 0.1.0 — 2026-08-28

Fundament. Datenmodell, Migrationen für SQLite und MariaDB, Authentifizierung und
Rechtemodell, Konfiguration, strukturiertes Logging, Container und CI.

Nach außen war davon nichts zu sehen — alles Weitere hängt daran.
