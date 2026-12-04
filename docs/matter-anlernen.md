# Matter-Geräte direkt anlernen – Entwurf (Schritt 1)

Stand 2026-12-04, Karte 0A9E8D1D. **Entwurf, nichts davon ist gebaut.** Die offenen
Entscheidungen stehen [am Ende](#offene-entscheidungen).

thermoctl soll Matter-Geräte selbst anlernen (als Matter-**Controller**) und wie
Zigbee-Geräte in Räumen verwenden. Die bestehende [Matter-Bridge](matter.md) ist die
Gegenrichtung (thermoctl **als** Gerät für Apple Home) und bleibt unverändert.

## Rolle: eigener Fabric, bei Bedarf zusätzlich zu Apple Home (Multi-Admin)

thermoctl führt einen **eigenen Fabric** mit eigenem Wurzelzertifikat. Beides, „eigener
Fabric“ und „Multi-Admin“, ist damit derselbe Bau; es unterscheidet sich nur der Weg
des Geräts dorthin:

| Weg | Ablauf | Voraussetzung | Schritt 2 |
| --- | --- | --- | --- |
| **Teilen** (Multi-Admin) | Gerät ist in Apple Home (oder Google Home, Home Assistant). Dort ein Kopplungsfenster öffnen, den angezeigten Code in thermoctl eingeben. | Gerät schon im IP-Netz. | ja |
| **Direkt, Gerät schon im Netz** (Ethernet, vorkonfiguriert) | Werkscode in thermoctl eingeben. | mDNS-Erreichbarkeit. | ja (gleicher Codeweg) |
| **Direkt, fabrikneu WLAN/Thread** | Netzwerkdaten müssen per Bluetooth aufs Gerät. | BLE-Adapter im Container, WLAN-Zugangsdaten bzw. eigener Thread Border Router. | nein |

Das passt zum [Thread-Abschnitt im Rust-Konzept](konzept-rust.md#matter-over-thread-mit-dem-dongle-max):
auch dort ist thermoctl Controller in eigener Fabric. BLE und eigener Border Router
gehören zum Gateway und nicht in diesen Entwurf.

Beim Teilen bleibt das Gerät in Apple Home bedienbar. Folge: Zwei Controller können
einen Aktor schalten. thermoctl behandelt das wie fremde Eingriffe bei Zigbee: Der
Zustand wird gelesen und angezeigt, der nächste Regelbefehl überschreibt. Ob
thermoctl eine Abweichung sofort korrigiert, entspricht dem heutigen Zigbee-Verhalten.

**Thread-Geräte über Teilen:** Sie sind nur erreichbar, wenn der Rechner die IPv6-Route
ins Thread-Netz des Apple-Border-Routers annimmt (Host-Netz; unter Linux
`accept_ra` und `accept_ra_rt_info_max_plen`). Am echten Netz ungeprüft; fällt der
Border Router aus, fällt das Gerät aus.

**Keine Schleife:** Die eigene thermoctl-Bridge (und die einer zweiten Instanz) darf
nicht als Gerät angelernt werden, sonst regelt thermoctl auf seinen eigenen Werten.
Erkennung an den [Herkunftsangaben](../matter-bridge/README.md#herkunftsangaben),
Ablehnung beim Anlernen.

## Datenfluss

```
Matter-Gerät ── Matter/IP ── Brücken-Dienst (Node, Matter.js: Bridge + Controller)
                                 │  MQTT, Format wie Zigbee2MQTT
                                 │  <präfix>/matter-devices/…
                                 ▼
                      thermoctl (Ingest → Regelung → Adapter, wie bei Zigbee)

PWA ── /ui-api ── thermoctl ── lokaler Control-Socket ── Brücken-Dienst  (anlernen, entfernen)
```

**Brücken-Dienst:** Der Controller läuft im vorhandenen Node-Prozess `matter-bridge/`
als zweiter Matter.js-Knoten (`ControllerBehavior`, so wie der Testcontroller in
`matter-bridge/test/matter.mjs`), mit eigenem UDP-Port. Kein neuer Dienst, kein neues
Abbild, kein neues npm-Paket (ob 0.18.0 alles Nötige exportiert, zeigt der erste
Test). Start: Die Bridge (Gegenrichtung) und der Controller sind getrennt schaltbar;
der Controller braucht keine Zonen. Das heutige Startskript startet ohne Zonen nicht,
das muss für den reinen Controllerbetrieb weg.

**Bezug auf die Verwaltung aus 9B82F340/0e4a16c8:** Anlernen und Entfernen gehen über
denselben lokalen Control-Socket (`control.mjs`, `domain/matter_bridge.py`) und
dieselbe Seite „Verbindungen“, mit denselben Regeln: `setting.manage` mit
Anlagensicht, Bestätigung, Audit ohne Code, `no-store`. Kopplungscodes laufen **nie**
über MQTT, Logs oder die Datenbank.

**Übergabe per MQTT:** Der Controller spricht den Zigbee2MQTT-Vertrag unter eigenem
Basistopic. Damit gelten Geräteliste, Fähigkeitserkennung, Ingest, Sensorausfall,
Aktoradapter und Schaltprotokoll unverändert; ein zweites Gerätemodell entfällt.

| Topic unter `<präfix>/matter-devices/` | Richtung | Inhalt |
| --- | --- | --- |
| `bridge/devices` (retained) | Dienst → thermoctl | Geräteliste mit `friendly_name`, Modell, `exposes` |
| `bridge/state` | Dienst → thermoctl | Controller läuft / läuft nicht (mit Last Will) |
| `<name>` (**nicht** retained) | Dienst → thermoctl | Zustand als JSON |
| `<name>/availability` | Dienst → thermoctl | `online` / `offline` |
| `<name>/set` | thermoctl → Dienst | Stellbefehl, **nie** retained; retained empfangene werden verworfen |

`<name>` ist `matter-<NodeId>-<Endpunkt>` und bleibt stabil. Ein Gerät mit mehreren
Funktionen (Multisensor, Doppelschalter) erscheint je Endpunkt einzeln.

Nötige Änderungen in thermoctl (Schritt 2):

- Nachschlagezeile `matter` in `integration` (ergänzende Migration, N−1-verträglich;
  die Vorgängerversion sieht die Geräte, empfängt und schaltet sie aber nicht).
- Ingest: Anbindung und Basistopic als Parameter statt fest `zigbee2mqtt`. Den vom
  Nutzer vergebenen Anzeigenamen nicht bei jeder Geräteliste überschreiben.
- Publishing: Client und Basistopic je Gerät wählen (heute einer für alle, mit der
  Ausnahme externes Zigbee2MQTT). Gilt auch für Notübergabe und Rückkehr.
- Die Sperren bleiben, wo sie sind: `switching_allowed`, Startsperre und Führung im
  Verbund gelten für Matter-Befehle genauso. Der Controller selbst entscheidet nichts.
- Beide Instanzen eines Verbunds dürfen nicht denselben Matter-Speicher betreiben;
  Matter ist in Schritt 2 nur auf einer Instanz an.

**Broker-Rechte:** Nur der Dienst schreibt unter `matter-devices/` die Zustände, nur
thermoctl schreibt `+/set`. Wer dort Zustände fälschen kann, steuert die Heizung.

## Gerätearten und Abbildung

| Matter-Gerät (Cluster) | Felder im Zustand | In thermoctl |
| --- | --- | --- |
| Temperature Sensor (`TemperatureMeasurement`, 0,01 °C) | `temperature` | Raumfühler oder Außenfühler |
| Humidity Sensor (`RelativeHumidityMeasurement`, 0,01 %) | `humidity` | Feuchtewert |
| Contact Sensor (`BooleanState`, `true` = geschlossen) | `contact` | Fensterkontakt |
| Thermostat (`Thermostat`) | `local_temperature`, `occupied_heating_setpoint`, `system_mode`, `running_state`; `position`, falls gemeldet | Aktor (Thermostatventil), optional Fühler |
| On/Off Plug-in Unit oder Relais (`OnOff`) | `state` | Schaltaktor |
| `PowerSource` (an allen) | `battery` | Batteriestand |

- Ein `null`-Messwert wird weggelassen, nie als 0 gesendet.
- Thermostat: Sollwert 5–30 °C in 0,5-K-Schritten wie heute, zusätzlich auf
  `Min/MaxHeatSetpointLimit` des Geräts begrenzt; ein Wert außerhalb wird abgelehnt.
  „Aus“ ist `SystemMode = Off`, ohne Off-Unterstützung der Mindestsollwert. Reine
  Kühlgeräte werden nicht angeboten.
- Matter hat **kein** genormtes Schreiben einer externen Raumtemperatur. Die
  Betriebsart „selbstregelnd mit Istwertvorgabe“ gibt es für Matter-Ventile deshalb
  nicht; „gesteuert“ und „nur lesen“ gibt es.
- Notübergabe: `operating_mode: manual` ist herstellerspezifisch. Bei Matter wird
  daraus `SystemMode = Heat` mit Notsollwert; geräteeigene Zeitpläne schaltet der
  Controller nicht um. Ob ein konkretes Ventil den Sollwert dann hält, ist je Modell
  zu prüfen.
- Alles andere (Licht, Taster, Schloss) wird beim Anlernen als „nicht unterstützt“
  angezeigt und nicht gesteuert.

## Speicher der Fabric-Schlüssel

- Ort: Unterverzeichnis `thermoctl-controller/` im vorhandenen Speicher der Bridge
  (`<Datenverzeichnis>/matter-bridge`), Rechte wie dort, eine Instanz je Speicher
  (bestehende Sperre). Enthält Wurzelschlüssel, Betriebszertifikate, Knotenliste.
- **Nicht** in der thermoctl-Datenbank (Grundsatz 2), nicht über MQTT, API, MCP oder
  Logs; Diagnoseexporte enthalten ihn nicht.
- Datenpunkt und Sicherung: `datenpunkt --matter` kopiert das Verzeichnis mit. Die
  SQLite-Sonderbehandlung kennt heute nur `thermoctl-bridge/storage.db` und muss die
  Controller-Datenbank einschließen.
- Verlust des Speichers = alle Geräte neu anlernen (beim Teilen: in Apple Home den
  verwaisten thermoctl-Eintrag entfernen). Start mit beschädigtem Speicher bricht ab
  und legt **nie** still einen neuen Fabric an.
- Wiederherstellen eines alten Stands: seither angelernte Geräte fehlen, seither
  entfernte stehen als unerreichbar da. Wirkung auf Sitzungen am echten Gerät ungeprüft.
- Wie bei der Bridge: Test-Hersteller-ID `0xFFF1`, nicht zertifiziert. Manche Geräte
  oder Apps können das Teilen verweigern; ungeprüft.

## Ausfallverhalten

Grundregel: Der Controller meldet nur, was er gerade vom Gerät weiß. Es gibt keine
neue Notbetriebslogik; Frostschutz, Ersatzquelle und Notbetrieb greifen wie bei Zigbee.

**Frische.** thermoctl stempelt Werte beim Empfang. Deshalb:

- kein retained Zustand, nach Neustart des Dienstes keine Werte aus dem Zwischenspeicher;
- veröffentlicht wird bei jedem Attributbericht und, **nur solange die Subscription
  nachweislich lebt**, wiederholt im Abstand ihres Höchstintervalls (Matter meldet
  unveränderte Werte nicht neu);
- reißt die Subscription ab: sofort `offline`, keine weiteren Werte. Der Fühler
  veraltet nach `sensor_timeout_seconds`.

Grenze: Bei batteriebetriebenen Geräten (ICD) wird ein Ausfall erst nach dem
ausgehandelten Intervall bemerkt. Höchstintervall deutlich unter dem Sensor-Timeout
anfordern; lässt das Gerät das nicht zu, beim Anlernen anzeigen. Die Erkennung
„Messwert steht fest“ bekommt durch Wiederholungen mehr gleiche Werte und ist im Test
mit abzudecken.

| Ausfall | Verhalten |
| --- | --- |
| Fühler weg | `offline`, Wert veraltet → Ersatzquelle, sonst Notbetrieb |
| Kontaktsensor weg | wie ein ausgefallener Zigbee-Kontakt heute; in Schritt 2 mit Test festhalten |
| Aktor weg | Befehl scheitert → bestehende Meldung „Schaltbefehl gescheitert“; Wiederholung im nächsten Zyklus. Der Dienst **puffert keine** Befehle für später |
| Controller-Prozess oder Broker weg | alle Matter-Werte veralten → wie oben; thermoctl läuft weiter |
| thermoctl weg | Aktor behält seinen letzten Zustand (wie bei Zigbee heute) |

Befehle werden erst als ausgeführt sichtbar, wenn der Zustand sie zurückmeldet; die
MQTT-Annahme allein belegt am Gerät nichts. Ein gescheiterter Matter-Schreibvorgang
muss deshalb zurück nach thermoctl (Zustand erneut melden, Fehler als Meldung),
sonst bliebe die Wiederholung durch die Duplikaterkennung aus. Das ist ein Prüfpunkt
mit Vorrang in Schritt 2.

Ein Relais, das beim Ausfall eingeschaltet bleibt, heizt weiter. Beim Anlernen setzt
der Controller `StartUpOnOff = Off` (Zustand nach Stromausfall), wo das Gerät es
anbietet.

## Testplan Schritt 2 (virtuelles Matter-Netz, ohne Linos Anlage)

Aufbau wie `matter-bridge/npm test`: `NetworkSimulator`, UDP-Sperre (`no-udp.mjs`),
Aedes auf Loopback. Neu sind virtuelle **Geräte** (je Art ein `ServerNode`). Test
zuerst rot.

1. **Anlernen:** je Geräteart per Code; falscher Code, abgelaufenes Fenster, nicht
   unterstützte Art, eigene Bridge → Ablehnung ohne halb angelegten Eintrag.
2. **Multi-Admin:** erster Controller (Rolle Apple Home) koppelt, öffnet ein Fenster,
   thermoctl tritt bei; beide lesen; Entfernen aus einem Fabric lässt den anderen.
3. **Abbildung:** Einheiten, `null`, Kontakt-Polarität, Grenzwerte des Thermostats.
4. **Befehle:** Schalten und Sollwert kommen am Gerät an; retained und unbekannte
   Befehle werden verworfen; Schreibfehler wird zurückgemeldet.
5. **Frische und Ausfall:** Gerät aus → `offline`, keine Wiederholungen; Neustart des
   Dienstes ohne Gerät veröffentlicht keine alten Werte; unveränderter Wert bleibt frisch.
6. **Persistenz:** Neustart behält Fabric und Namen; zweite Instanz und beschädigter
   Speicher brechen ab; Datenpunkt sichern und wiederherstellen.
7. **Geheimnisse:** Kopplungscode und Schlüssel weder in Log noch MQTT noch Audit.
8. **Ende-zu-Ende mit Python** (Muster `tests/test_matter_bridge_integration.py`),
   SQLite und MariaDB: virtueller Fühler → Raumwert → Regelentscheidung → virtuelles
   Relais; Trockenlauf sendet **nichts**; Fühlerausfall führt in den Notbetrieb.
9. **PWA:** Anlernen und Entfernen im Browsertest, hell und dunkel.

Nicht abgedeckt, nur an echter Hardware prüfbar (eigene Testinstallation): mDNS und
IPv6 im Heimnetz, Teilen aus Apple Home, Thread über Apple-Border-Router,
Schlafverhalten, herstellerspezifisches Ventilverhalten.

## Offene Entscheidungen

| Nr. | Frage | Empfehlung | Alternativen |
| --- | --- | --- | --- |
| E1 | Welche Anlernwege in Schritt 2? | Nur über IP (Teilen aus Apple Home, Geräte schon im Netz). BLE später mit dem Gateway. | zusätzlich BLE direkt |
| E2 | Wo läuft der Controller? | Im bestehenden Brücken-Dienst, getrennt schaltbar. Preis: Ein Absturz trifft Bridge und Controller. | zweiter Node-Prozess im selben Abbild (getrennte Ausfälle, mehr Speicher) |
| E3 | Übergabeformat | Zigbee2MQTT-Format unter eigenem Basistopic. | eigener Matter-Vertrag |
| E4 | Welche Geräte zuerst? | Fühler (Temperatur, Feuchte) und Kontakt; Schaltaktor und Ventil erst, wenn die Tests zu Befehlsfehlern grün sind. | alle vier Arten zugleich |
| E5 | Matter-Aktoren scharf schalten? | Erst nach Prüfung mit einem echten Gerät je Modellart; bis dahin Beta mit Hinweis in der Zuordnung. | ohne Sonderregel, nur die globale Scharfschaltung |
| E6 | Start-/Ausfallzustand von Relais | `StartUpOnOff = Off` setzen. Eine Totmannschaltung (`OnWithTimedOff`) erst später: Zigbee hat sie heute auch nicht. | Gerät unverändert lassen; Totmann sofort |

Noch von Lino für Schritt 2 zu nennen wäre außerdem, welche echten Geräte vorhanden
oder geplant sind; ohne das bleibt die Hardwareprüfung offen (blockiert die Umsetzung nicht).
