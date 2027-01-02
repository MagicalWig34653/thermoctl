# Konzept: Wasserzähler in thermoctl

Stand 24.12.2026, dritte Fassung mit der Antwort des Projektinhabers, Karte F5A3ABA8 (Ideenkarten E37936FE und
F399D819). **Gebaut sind bisher Speicherung, Rechenkern, Empfang über MQTT, Rechte, REST und MCP sowie die Seite „Zähler“** ([STATUS.md](STATUS.md)). Kurzfassung mit Bildern und den acht Fragen: [PDF](konzept-wasserzaehler.pdf)
(Quelle `konzept-wasserzaehler.typ`). Diese Datei ist die Langfassung für den Bau.

Alle Verbrauchswerte und Zählernummern hier und in den Bildern sind erfunden. Die Bilder zeigen Entwürfe in der echten
Oberfläche (Wegwerfkopie mit Demo-Daten, der Code ist nicht im Repository).

## Antwort des Projektinhabers (Review 3ABD745C, 24.12.2026 01:41)

Wörtlich:

> „Passt, mein Gateway wird das Board direkt per USB dran gesteckt damit es auch ohne MQTT auskommt. Für jetzt reicht der Weg über MQTT“

- **Jetzt:** Bau über MQTT.
- **Später:** Das Board steckt per USB direkt am Gateway, thermoctl kommt dann auch ohne MQTT aus (Abschnitt 1).
- **Lesart des Koordinators, nicht Wortlaut des Projektinhabers:** Das Konzept gilt samt den acht Empfehlungen, es gibt
  keine weitere Konzeptrunde.

## Feste Vorgaben

- Nur empfangen. AES-Schlüssel bleiben auf dem Board: nie in thermoctl, Repository, Karte oder Log.
- Fremde Zähler werden nie gespeichert.
- Am Board und an seiner Firmware ([zaehlerfunk](https://github.com/MagicalWig34653/zaehlerfunk)) ändert dieses
  Vorhaben nichts. Wünsche gehen an den Chat „Wasserzähler“.
- Keine Abrechnung.

## 1. Quelle

Gelesener Stand der Firmware: Commit `6bc398c`.

| Topic | Inhalt |
| --- | --- |
| `zaehlerfunk/status` | `online`/`offline`, retained, auch als Last Will |
| `zaehlerfunk/<Nummer>` | JSON mit `total`, `month`, `flow` (nur Wasser, L/h), `state` (deutscher Text), `signal` (dBm); retained, QoS 1 |
| `homeassistant/sensor/zaehlerfunk_<Nummer>/<key>/config` | Discovery: Einheit, `device_class` (`water`/`energy`), `device.model` (Zählerart als deutscher Text) |

Gesendet werden nur Zähler, die am Board als eigene markiert sind und einen Schlüssel haben.

**Gewählt: MQTT.** REST verlangt das Board-Passwort und liefert mit `GET /api/meters` auch die Nummern fremder
Zähler. Ein eigener Funkempfang im
Gateway (Stick, Antenne außerhalb des Metallkastens) ist damit nicht vorgesehen.

Naht: Jede Quelle liefert dem Fachkern denselben Datensatz.

```
MeterReading: source, external_id, kind, unit, value, received_at | None, month_end_value | None,
              month_end_date | None, flow | None, fault | None, signal | None
```

`kind` ist eine feste Kennung (`cold_water`, `hot_water`, `heat`, `heat_cost_allocator`); den deutschen Text des Boards
übersetzt nur der Adapter, Unbekanntes wird nicht angeboten.

**Späterer Weg: Board per USB am Gateway.** Dasselbe Board, direkt angesteckt, ohne MQTT-Server. Es entschlüsselt
weiter selbst, thermoctl kennt nie einen Schlüssel. Dafür braucht es später eine USB-Ausgabe der Firmware (Wunsch an den
Chat „Wasserzähler“; ob es sie schon gibt, ist nicht geprüft) und in thermoctl einen zweiten Adapter, der denselben
`MeterReading` liefert. Nicht Teil des jetzigen Baus; Fachkern, Tabellen und Oberfläche dürfen MQTT deshalb nicht
voraussetzen.

**Alter der Werte:** Die Nachricht enthält keine Empfangszeit. Das Board sendet nach jeder neuen MQTT-Verbindung alle
letzten Werte erneut, auch alte. Eine retained zugestellte Nachricht gilt deshalb nie als frischer Empfang. Bei einer
erneut gesendeten Nachricht mit unverändertem Stand ist das Alter nicht bekannt. Erkennbar ist die Wiederholung an der
Anmeldung des Zählers, die das Board direkt davor sendet; der erste neue Wert nach einer Anmeldung wird deshalb nicht
gebucht.

Wünsche an das Board, keiner nötig für den Start:

1. Empfangszeit oder Alter in jeder Nachricht.
2. Datum zum Monatsendstand (`month_date` gibt es bisher nur per REST).
3. Zählerart und Zustand als feste Kennung.

## 2. Zählerarten, Zuordnung, Tausch

| Art | Einheit | Wann |
| --- | --- | --- |
| Kalt- und Warmwasser | m³, Anzeige in Litern | erster Schritt |
| Wärmezähler | kWh | später, auf einer eigenen Seite neben „Wasser“; das Board liest sie schon |
| Heizkostenverteiler | einheitenlos, nie als kWh zeigen | erst, wenn das Board sie entschlüsselt |

Die **Messstelle** („Kaltwasser Bad“) trägt den Verlauf, der **Zähler** ist austauschbar:

- `meter_point`: Art, Name, Raum (optional, ohne Raum gilt er für die Wohnung), Stichtag.
- `meter`: Messstelle, Quelle, Nummer, eingebaut/ausgebaut am, Anfangsstand, Endstand.

Ein neu gesehener Zähler steht nur im Arbeitsspeicher, bis ihn jemand übernimmt. „Nicht übernehmen“ blendet ihn bis zum
Neustart aus und speichert nichts; dauerhaft weg ist er, wenn die Markierung am Board entfernt wird.

Tausch: Datum, Endstand (vorbelegt mit dem letzten Stand), neuer Zähler, Anfangsstand. Verbrauch = Summe je Zähler aus
Endstand minus Anfangsstand. Entfernen fragt, ob die Werte bleiben oder mitgelöscht werden.

## 3. Speicherung

| Tabelle | Inhalt | Vorgabe Aufbewahrung |
| --- | --- | --- |
| `meter_reading` | letzter Stand je Stunde und Zähler | 30 Tage |
| `meter_day` | Verbrauch je Ortszeit-Tag und Messstelle, Merkmal „geschätzt“ | 3 Jahre (1.095 Tage) |
| `meter_month` | Verbrauch und Endstand je Monat | dauerhaft |

- Stände als `Numeric(14, 3)`, Zeitpunkte UTC, Tagesgrenzen in der Zeitzone der Anlage (23- und 25-Stunden-Tage testen).
- Kein `ENUM`, keine JSON-Spalten; die Migration ergänzt nur (N−1-Regel).
- Lücke: Differenz über die Lücke gleichmäßig auf die Tage verteilen, als geschätzt kennzeichnen.
- Rücksprung: nicht buchen, Hinweis „Wurde der Zähler getauscht?“. Kein negativer Verbrauch.
- Sprung nach oben über einer Plausibilitätsgrenze: zurückhalten, bis spätere Werte ihn bestätigen. Das Board prüft
  Sprünge bereits fünf Minuten lang.
- Stichtag: Vorgabe 31.12., Stand dauerhaft in `meter_month`.
- Zwei-Instanz-Betrieb: Nur die führende Instanz schreibt, wie bei den Messwerten zu prüfen.
- Menge: 2 Zähler × 24 × 30 = 1.440 Stundenwerte, 2 × 365 × 3 = 2.190 Tageswerte.

## 4. Oberfläche

**Gilt (Variante A):** Seite „Wasser“ unter „Auswertung“, Kachel „Wasser heute“ in der Übersicht, Verwaltung unter „Geräte →
Zähler“. Alternativen: B eigener Hauptpunkt „Verbrauch“, C nur auf der Raumseite.

![Seite „Wasser“ am Rechner](bilder/wasserzaehler/verbrauch-desktop-hell.png)

- Zeiträume Heute, Monat, Jahr; vor dem Bau ergänzen: Blättern zu früheren Zeiträumen (im Entwurf nicht gezeigt).
- Vergleich nur über volle Tage mit demselben Abschnitt des Vormonats bzw. Vorjahrs. Ohne Vorzeitraum steht das da.
  „Üblich bis 19 Uhr“ ist der Mittelwert der letzten 14 vollen Tage bis zur selben Uhrzeit.
- Die große Zahl reicht bis jetzt und nennt ihren Zeitraum („1. bis 23. Dezember, 19 Uhr“). Darunter stehen getrennt die
  vollen Tage mit eigener Summe und dem Vergleich.
- Laden: Überschriften und Zeitraum-Knöpfe stehen sofort, Platzhalter haben Aufbau und Höhe der fertigen Seite.
- „Werte als Tabelle“ klappt dieselben Zahlen auf.
- **Dauerlauf:** Der Stand steigt in jeder der letzten 6 Stunden. Einstellbar 1 bis 48 Stunden, abschaltbar. „Alles in
  Ordnung“ gilt, bis eine Stunde ohne Verbrauch war. „Morgen wieder erinnern“ schweigt 24 Stunden. Fehlt in einer der
  Stunden der Empfang, wird kein Dauerlauf behauptet.
- **Kein Empfang:** Zähler 24 Stunden still oder Board eine Stunde `offline`. Bewohner lesen „Du musst nichts tun“, die
  Verwaltung bekommt den nächsten Schritt. Summen und Zählerstände enden beim letzten Empfang und nennen ihn. Tage ohne
  Werte sind grau hinterlegt, ein angebrochener Tag gilt als unvollständig. Geschätzt wird erst, wenn wieder ein Stand da
  ist. „Heute“ und die Kachel zeigen dann keine Null, sondern „Heute sind noch keine Werte angekommen“.
- Meldung an die Adresse unter „Meldungen“ über den vorhandenen Weg (`services/notice_routing.py`), einzeln abschaltbar.
  Der Text verrät etwas über Anwesenheit; darauf weist der Schalter hin.
- **Seite „Zähler“** (Recht `meter.manage`), der einzige Ort zum Verwalten:
  - oben der Stand der Verbindung zum Zähler-Empfänger (aus `zaehlerfunk/status`) und der letzte Empfang;
  - gefundene Zähler übernehmen oder nicht; je Messstelle umbenennen, Raum, Tausch, Entfernen;
  - „Wer den Verbrauch sieht“ zeigt die Gruppen mit `meter.read` und führt zu „Personen & Rechte“. Geändert wird nur dort.
    Hat es noch niemand, steht hier „Noch niemand darf den Verbrauch sehen“;
  - „Hinweise und Aufbewahrung“: Dauerlauf an/aus und Stunden, Stichtag, Stunden- und Tageswerte;
  - verbunden, aber kein Zähler: Anleitung in drei Schritten (Seite des Empfängers öffnen, Zähler als eigene markieren und
    Schlüssel dort eintragen, zurückkommen);
  - nicht verbunden: Strom und WLAN prüfen, denselben MQTT-Server eintragen, Link zu „Verbindungen“.
- Keine Fachwörter: nicht „wM-Bus“, „Telegramm“, „RSSI“. Empfang heißt „gut“, „schwach“ oder „kein Empfang“.
- thermoctl sperrt kein Wasser ab und verspricht keinen Schutz vor Wasserschäden.

Vor dem Bau messen: Sendeabstand und kleinste Zählstufe der Zähler. Davon hängt ab, ob ein tropfender Hahn je Stunde
sichtbar wird und ob 6 und 24 Stunden passen. Bisher ist beides nicht über längere Zeit gemessen.

## 5. REST, MCP, Rechte, Datenschutz

| Funktion | REST (`/api/v1`) | MCP | Recht |
| --- | --- | --- | --- |
| Messstellen und Stände | `GET /meter-points`, `GET /meter-points/{id}` | `list_meter_points` | `meter.read` |
| Verbrauch | `GET /meter-points/{id}/consumption` | `read_consumption` | `meter.read` |
| Dauerlauf bestätigen | `POST /meter-points/{id}/acknowledge-flow` | `acknowledge_flow` | `meter.read` |
| Gefundene Zähler | `GET /meters/discovered` | `list_discovered_meters` | `meter.manage` |
| Fund ausblenden („Nicht übernehmen“) | `POST /meters/discovered/{id}/dismiss` | `dismiss_discovered_meter` | `meter.manage` |
| Übernehmen, ändern | `POST /meter-points`, `PUT /meter-points/{id}` | `adopt_meter`, `update_meter_point` | `meter.manage` |
| Tauschen | `POST /meter-points/{id}/replace` | `replace_meter` | `meter.manage` |
| Entfernen | `DELETE /meter-points/{id}` | `remove_meter_point` | `meter.manage` |
| Vorgaben | `GET`, `PUT /meter-settings` | `read_meter_settings`, `set_meter_settings` | `meter.manage` |

- `meter.manage` allein zeigt Nummer, Raum und Empfang, aber keinen Verbrauch. Der Tauschdialog braucht den letzten
  Stand; wer nur `meter.manage` hat, trägt ihn selbst ein.
- `meter.read` kommt bei der Aktualisierung in keine Gruppe von selbst. Die Seite „Zähler“ weist darauf hin, vergeben wird
  es unter „Personen & Rechte“, vorgeschlagen für die Bewohner. Wer Gruppen verwaltet, kann es sich jederzeit selbst geben.
- Das Recht gilt je Raum wie `zone.read`; eine Messstelle ohne Raum braucht es anlagenweit.
- Token-Vorauswahlen (`domain/token_presets.py`) enthalten `meter.read` nicht.
- Wandtablett: kein Verbrauch.
- **Fleet:** höchstens „Zähler-Empfang in Ordnung/gestört“, keine Werte, keine Nummern (`services/health_report.py`).
  Verschlüsselte Sicherungen enthalten die Datenbank und damit auch die Zählerwerte.
- Logs: keine Stände, keine vollständige Zählernummer.
- Außerhalb von thermoctl: Wer am MQTT-Server lesen darf, sieht die Werte; Home Assistant bekommt sie direkt vom Board.

## 6. Python jetzt oder Rust-Stufe 3

Nach der ersten Fassung wurden die Rust-Stufen 2 bis 4 beauftragt (Karte D17F92A0, Stand: [STATUS.md](STATUS.md));
Regelkern, Datenbankschicht, Rechte und Geräteadapter sind in Arbeit oder portiert, Python bleibt im Betrieb.

**Gilt: jetzt in Python, klein.** Svelte-Seiten, Tabellen und Testdaten bleiben beim Umbau. Übertragen werden
Adapter, Rechenkern und Endpunkte. Damit das günstig bleibt: Rechenkern ohne Datenbank und Netz, dazu Fälle unter
`contracts/` (Lücke, Rücksprung, Tausch, Zeitumstellung, Dauerlauf); OpenAPI, MCP-Liste und Schema dort neu erzeugen.
Das neue Schema und die neuen Rechte sind in `rust/crates/db` und `rust/crates/auth` nachzuziehen.

Grob geschätzt, nicht gemessen: rund 2 Stunden Bauzeit für einen Agenten mit Tests, dazu Kreuzprüfung und Abnahme; rund
1 Stunde für die spätere Übertragung. Wer wartet, spart diese Stunde und hat den Verbrauch bis dahin nur in Home
Assistant. Der Regelkern bleibt in beiden Fällen unverändert.

## 7. Rechtliche Grenze

Nicht Teil des Vorhabens und nicht geprüft: Eichfrist der Zähler und Heizkostenverordnung. thermoctl zeigt Werte zur
Information, die Seite sagt „keine Abrechnung“. Vor jeder Nutzung für eine Abrechnung ist das eigens zu klären.

## Stand der acht Fragen

Quelle: MQTT (wörtlich beantwortet). Ort, Sichtbarkeit, Zeitpunkt, Aufbewahrung, Dauerlauf, Fleet und Zählerarten: wie
empfohlen (Lesart, siehe oben).
