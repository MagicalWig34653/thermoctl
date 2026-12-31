# thermoctl Matter-Bridge (optional)

Ein **optionaler** Node-Dienst, der thermoctl-Funktionen über MQTT als Matter-Geräte in Apple Home,
Home Assistant und Google Home bereitstellt. Er ist ein Feature von thermoctl und steckt im
thermoctl-Abbild (`ghcr.io/magicalwig34653/thermoctl`): Node 22 und die Bridge liegen unter `/opt/matter-bridge`
und starten nur, wenn `THERMOCTL_MATTER_BRIDGE=on` gesetzt ist (Standard: aus). Es gibt kein eigenes Abbild und
keinen eigenen Container. Die Bridge spricht mit thermoctl nur per MQTT, nie über dessen Datenbank; wer sie nicht
einschaltet, lädt trotzdem die Node-Laufzeit mit dem Abbild.

**Nicht zertifiziert.** Die Bridge verwendet die Matter-Test-Hersteller-ID `0xFFF1` und behauptet keine
Matter-Zertifizierung. Apple Home fragt beim Hinzufügen deshalb nach („Trotzdem hinzufügen“ / *Add Anyway*);
Google Home verlangt für Test-Hersteller-IDs ein Entwicklerkonto und Googles Testverfahren
([Pairing und Test-VID](https://developers.home.google.com/matter/integration/pair)).
**Nicht an einer echten Apple-Home-, Home-Assistant- oder Google-Home-Installation geprüft.**
Der [Matter-Abgleich](../docs/matter.md) beschreibt die Plattformgrenzen und die Geräteprüfung.

## Was die Bridge tut

Ohne Funktionskonfiguration entsteht je konfigurierter Zone ein Thermostat unter einem Matter-Aggregator.
Der Thermostat bietet **Aus** und **Heizen**. Matter-„Auto“ benötigt zusätzlich einen Kühl-Sollwert und ein Totband.

| Matter | MQTT (Präfix `thermoctl`, Standard) |
|---|---|
| Betriebsart **Aus** | `thermoctl/zones/<id>/command/operating_mode` = `off` |
| Betriebsart **Heizen** | `thermoctl/zones/<id>/command/operating_mode` = `auto` (fest, nicht einstellbar; in thermoctl verhalten sich `manual` und `auto` gleich) |
| Sollwertrad | `thermoctl/zones/<id>/command/temporary_setpoint`, Dezimalzahl in °C mit höchstens einer Nachkommastelle (`21.5`), QoS 1, kein Retain |
| Anzeige Ist | `state/current_temperature` |
| Anzeige Soll | `state/setpoint` |
| Anzeige Betriebsart | `state/operating_mode`: `off` wird Aus, `manual` und `auto` werden Heizen |
| Anzeige „heizt“ | `state/would_heat` |

- **Das Sollwertrad ist eine befristete Übersteuerung.** Es ändert nie die dauerhafte Modus-Temperatur; danach
  gilt wieder der Zeitplan. Wie lange sie dauert (Standard: bis zur nächsten Schaltung), stellt man in thermoctl
  ein, nicht in der Bridge. Die Bridge sendet **nie** `command/setpoint`.
- **Voraussetzung auf der thermoctl-Seite:** der Befehl `command/temporary_setpoint` muss dort implementiert
  sein. Diese Bridge liefert nur die Matter-Seite; ohne ihn bleibt jeder Radschritt wirkungslos (das Rad springt
  nach 500 ms auf den gemeldeten Sollwert zurück).
- **Sollwert-Writes bei Matter-Modus Aus werden abgelehnt**, ebenso Werte außerhalb der Grenzen, Werte, die
  nicht auf einem Zehntelgrad liegen, Kühlmodi und Auto. Die Grenzen sind standardmäßig die von thermoctl
  (−20 bis 35 °C, `thermoctl/domain/modes.py`) und lassen sich nur **einengen**. Meldet thermoctl einen Sollwert
  außerhalb der eingestellten Grenzen, gilt die Zone als nicht erreichbar und die Bridge warnt.
  Direkt nach „Heizen“ gilt ein Sollwert noch 500 ms, auch wenn thermoctl „off“ noch nicht quittiert hat. Meldet
  thermoctl in dieser Frist ein „off“, das nicht die Quittung eines eigenen „Aus“ sein kann (Weboberfläche, API,
  Home Assistant), endet sie sofort und der Sollwert wird abgelehnt. Ein fremdes „off“ direkt nach einem eigenen
  „Aus“ ist von dessen Quittung nicht zu unterscheiden und beendet die Frist nicht. Umgekehrt gilt auch ein „off“
  aus einem Regelzyklus von thermoctl, das knapp vor der Verarbeitung von „Heizen“ veröffentlicht wurde (thermoctl
  sendet je Zone alle Zustände im Zyklus und nach Befehlen), als fremdes: Der Sollwert wird dann abgelehnt, das
  folgende „auto“ stellt die Anzeige richtig.
- **Zustand kommt nur aus MQTT.** Nach einem Write vergleicht die Bridge nach 500 ms mit dem zuletzt empfangenen
  Zustand: Ein von thermoctl abgelehntes Rad springt zurück, ein angenommenes ist dann längst bestätigt. Es gibt
  kein Echo: Die Bridge sendet nur, was ein Matter-Controller geschrieben hat, nie, was sie über MQTT empfängt.
  Reihenfolge der empfangenen Zustände entscheidet; ein Zustand, der unmittelbar nach einem Write eintrifft,
  aber noch vor der Verarbeitung entstanden ist, kann das Rad für etwa eine Sekunde kurz zurückspringen lassen.
- **Entprellung (200 ms, letzter Wert gewinnt).** Apple Home schreibt je Radschritt einen Wert. Ohne Entprellung
  würde jeder Zwischenwert in thermoctl eine eigene befristete Übersteuerung mit Audit-Eintrag erzeugen. Betriebsart-
  Wechsel werden nicht entprellt.
- **Erreichbarkeit.** Verliert die Bridge die MQTT-Verbindung, wird der Cache geleert, alle Zonen melden
  *nicht erreichbar* (Matter `Reachable=false`, Temperatur leer), Writes werden abgelehnt, und nach der
  Wiederverbindung gleicht die Bridge neu ab. **Periodische Zustände aus retained Nachrichten gelten nicht als frisch.** Sie tragen keinen
  Zeitstempel und könnten aus der Zeit vor einem Ausfall von thermoctl stammen. Die Bridge wartet auf den
  nächsten live veröffentlichten Zustand.
- **Maximalalter (`MATTER_BRIDGE_MAX_AGE_SECONDS`, Standard 300).** thermoctl veröffentlicht die aktuellen Mess- und Betriebswerte **in
  jedem Regelzyklus** (Standard 60 s, Einstellung `shadow_interval_seconds`), auch unveränderte, nicht nur bei
  Änderung (`thermoctl/services/publishing.py`). Ein Wert, der länger als das Maximalalter nicht erneuert wurde,
  gilt deshalb als veraltet: Sollwert oder Betriebsart veraltet → Zone nicht erreichbar; Istwert oder Heizbedarf
  veraltet → nur dieser Wert fehlt. thermoctl veröffentlicht einen leeren Wert **nicht** (ein Fühlerausfall zeigt
  sich daher nur durch das Ausbleiben des Istwerts); so wird das Fehlen nach dem Maximalalter sichtbar. **Das
  Maximalalter muss mindestens das Dreifache des Regelzyklus betragen**, sonst flackern die Zonen. Nach einem
  Start der Bridge dauert es bis zu einen Zyklus, bis die Zonen erreichbar werden.
- **Ein Zonenfehler stört die anderen nicht.** Jede Zone hat eigenen Cache, eigene Entprellung und eigenen Abgleich.
- **Feindliche oder kaputte Nutzlasten** (`NaN`, `Infinity`, `21.00`, Hexadezimal, Exponent, Nicht-ASCII-Ziffern,
  Binärdaten, 10 MB) werden verworfen, nie umgerechnet. Ein ungültiger Sollwert oder eine ungültige Betriebsart
  macht die Zone nicht erreichbar, ein ungültiger Istwert zeigt „keine Temperatur“, ein ungültiger Heizbedarf
  „heizt nicht“. Je Übergang steht eine Warnung im Log, ohne den Inhalt zu nennen.

## Herkunftsangaben

Controller lesen aus Matter, woher die Geräte stammen (`identity.mjs`):

| Attribut | Bridge | Jedes gebrückte Gerät |
|---|---|---|
| VendorName | `thermoctl` | `thermoctl` |
| VendorID / ProductID | `0xFFF1` / `0x8000` (Test-Kennungen) | -- |
| ProductName | `Matter Bridge` (auch ProductLabel) | `Heizzone`, `Fensterkontakt`, `Temperatursensor`, `Boost-Schalter`, `Störungsmelder`, `Fensteralarm`, `Außentemperatursensor`, `Regelungsstatus` |
| ProductURL | `https://github.com/MagicalWig34653/thermoctl` | -- |
| SerialNumber | 32 Zeichen je Installation | 32 Zeichen je Gerät |
| HardwareVersionString | `Home-Assistant-Add-on`, `Docker` oder `Node.js` | -- |
| SoftwareVersionString / SoftwareVersion | thermoctl-Version, z. B. `0.28.0` / `28000` | ebenso |

- Matter kennt eine Produktseite (ProductURL), aber **keine Hersteller-URL**.
- Seriennummern sind aus dem Instanzschlüssel abgeleitet (HMAC; der Schlüssel ist daraus nicht zu gewinnen). Sie
  bleiben über Neustarts und Updates gleich, solange der Matter-Speicher erhalten bleibt. Neue Installationen
  leiten auch die UniqueID der Bridge daraus ab; bestehende behalten ihre bisherige. Die UniqueIDs und
  Endpunktnummern der Geräte ändern sich nicht.
- Die Version stammt allein aus `pyproject.toml` (im Abbild `/opt/pyproject.toml`), nicht aus der `package.json` der
  Bridge. Aus `Major.Minor.Patch` wird die Zahl `Major × 1000000 + Minor × 1000 + Patch`. Minor und Patch
  dürfen je höchstens 999 sein, und das Ergebnis muss in eine vorzeichenlose 32-Bit-Zahl passen.
- Die Betriebsart meldet `docker/entrypoint.sh` über `MATTER_BRIDGE_RUNTIME` (keine Betreiber-Einstellung, wird
  überschrieben). `Docker` heißt: das thermoctl-Abbild ohne Add-on-Optionsdatei, gleich mit welcher
  Container-Laufzeit. `Node.js` heißt: ohne den Entrypoint gestartet.
- Bereits gekoppelte Installationen bekommen die Angaben nach dem Update ohne neues Koppeln. Ob und wann eine
  Home-App ihre Anzeige erneuert, ist nicht an echten Geräten geprüft.

## Funktionen zur Laufzeit

In der PWA unter **System & Betrieb → Verbindungen → Matter (Apple Home)** lassen sich die Funktionen freigeben.
Die Bridge empfängt den vollständigen Satz über `<prefix>/matter/config` (MQTT retained; thermoctl veröffentlicht mit QoS 0, die Bridge abonniert mit
QoS 1, zugestellt wird also mit QoS 0), zum Beispiel:

```json
{"version":1,"zones":{"1":["thermostat","window_contact"],"2":[]},"plant":["outdoor_temperature"]}
```

Solange noch keine gültige Konfiguration angekommen ist (auch nicht aus dem Matter-Speicher), bietet jede
konfigurierte Zone ihren Thermostat an. Danach gilt der Satz vollständig: Eine darin fehlende konfigurierte Zone
bietet nichts mehr an, ihre Geräte werden entfernt. Eine leere Liste schaltet ebenfalls alle Funktionen dieser
Zone aus. Gültige unbekannte Zonen-IDs und Funktionscodes werden ignoriert. Die Bridge prüft das Format,
UTF-8, die Größe (maximal 1 MiB), positive sichere Ganzzahl-IDs und Duplikate. Ungültige Nachrichten
lassen die bisherige Auswahl bestehen. Die Warnung enthält keine Nutzlast.

| Code | Matter-Gerät | MQTT-State relativ zu `<prefix>/zones/<id>/state/` bzw. `<prefix>/state/` für die Anlage |
| --- | --- | --- |
| `thermostat` | Thermostat | Istwert, Sollwert, Modus und Heizbedarf wie oben |
| `window_contact` | `<Raum> Fenster`, Kontakt | `window_open_by_temperature`, `true` = offen |
| `temperature` | `<Raum> Temperatur`, Temperatursensor | `current_temperature`, °C |
| `boost` | `<Raum> Boost`, On/Off Plug-in Unit | `override_active`, `true` = Übersteuerung läuft |
| `sensor_fault` | `<Raum> Störung`, Kontakt | `sensor_fault`, `ON` = offen |
| `window_alarm` | `<Raum> Fensteralarm`, Kontakt | `window_alarm`, `ON` = offen |
| `outdoor_temperature` | „Außentemperatur“, Temperatursensor | `outdoor_temperature`, °C |
| `armed` | „Regelung nur zur Probe“, Kontakt | `armed`, `false` = offen |

Ein geschlossener Kontakt hat in Matter `BooleanState.stateValue = true`. Fehlen frische Werte, ist das
jeweilige Gerät nicht erreichbar. Fehlende Temperaturen erscheinen als `null`. Sensorstörung und Fensteralarm
übernehmen retained Übergänge ohne Altersgrenze. Ohne bisherige Meldung sind sie geschlossen. Ihre Erreichbarkeit
folgt den frischen Daten für Sollwert und Betriebsart der Zone.

Boost sendet für Aus → Ein `command/boost` mit `boost` und für Ein → Aus `command/cancel_override` mit
`cancel_override`. Die Laufzeit bis zur nächsten Schaltung bestimmt thermoctl. Ein Matter-`OnWithTimedOff`
kann Boost einschalten und startet keinen separaten Timer. Abgleich oder Reconnect lösen selbst keine
Befehle aus. Bei Ablehnung springt die Anzeige zum zuletzt gemeldeten Zustand zurück. Solange der Zustand
fehlt oder veraltet ist, werden Befehle abgewiesen.

Die letzte angewendete Konfiguration steht in `instance.json` und gilt bereits beim Start vor dem
Brokerkontakt. Funktionen lassen sich ohne Neustart und ohne neue Kopplung aus- und wieder einblenden.
Die Bridge gibt für ein erneut eingeblendetes Gerät dieselbe Endpunktnummer und UniqueID aus. Wie schnell
eine Home-App ihre Geräteliste aktualisiert, ist an den echten Apps noch zu prüfen.

## Konfiguration

Umgebungsvariablen haben Vorrang vor der optionalen JSON-Datei (`MATTER_BRIDGE_CONFIG=/pfad/bridge.json`, Felder
in der Tabelle in Klammern). Ungültige Konfiguration bricht den Start mit einer klaren Meldung ab; das Passwort
steht in keiner Meldung.

| Variable (JSON-Feld) | Standard | Bedeutung |
|---|---|---|
| `MATTER_BRIDGE_MQTT_URL` (`mqttUrl`) | **Pflicht** | `mqtt://host:1883` oder `mqtts://host:8883`, ohne Zugangsdaten in der URL |
| `MATTER_BRIDGE_MQTT_USERNAME` (`mqttUsername`) | -- | Benutzer; ein eigenes Konto mit eingeschränkten Rechten ist empfohlen |
| `MATTER_BRIDGE_MQTT_PASSWORD` (`mqttPassword`) | -- | Passwort (nie in Logs); setzt einen Benutzer voraus |
| `MATTER_BRIDGE_TOPIC_PREFIX` (`topicPrefix`) | `thermoctl` | wie `THERMOCTL_MQTT_PREFIX` in thermoctl |
| `MATTER_BRIDGE_ZONES` (`zones`) | **Pflicht** | JSON-Liste `[{"id": 1, "name": "Wohnzimmer"}]`; `id` ist die thermoctl-Zonen-ID (positive Ganzzahl, eindeutig), `name` die Anzeige in Home (1 bis 32 UTF-8-Bytes) |
| `MATTER_BRIDGE_MIN_SETPOINT` / `_MAX_SETPOINT` (`minSetpoint`, `maxSetpoint`) | `-20` / `35` | Sollwertgrenzen in °C, Zehntelgrad, innerhalb −20 bis 35 |
| `MATTER_BRIDGE_MAX_AGE_SECONDS` (`maxAgeSeconds`) | `300` | Maximalalter eines Zustands, siehe oben |
| `MATTER_BRIDGE_MATTER_PORT` (`matterPort`) | `5540` | Matter-Port (TCP und UDP) |
| `MATTER_BRIDGE_STORAGE_DIR` (`storageDir`) | `./matter-storage` (im thermoctl-Abbild `/data/matter-bridge`, vom Entrypoint gesetzt) | Speicherverzeichnis, siehe „Persistenz“ |
| `MATTER_BRIDGE_LOG_LEVEL` (`logLevel`) | `info` | `error`, `warn`, `info`, `debug`; Matter.js-Meldungen kommen bei `info` ab `warn` |

Namen sind keine Identität: Zonen werden über die ID erkannt. Eine Zone **umzubenennen** ändert nur den
angezeigten Namen (beim nächsten Start). Eine aus der Startkonfiguration entfernte Zone und ihre Funktionen fehlen nach dem nächsten Start
im Matter-Gerätebaum. Eine neue Zone erhält eine neue Nummer. Wird eine Zone später wieder eingetragen,
erhalten ihre Geräte ihre ursprünglichen Nummern und Identitäten zurück.

Meldungen der Bridge **und** die Logausgabe von Matter.js gehen nach stderr (bei jedem `LOG_LEVEL`, auch `debug`); auf
stdout steht ausschließlich der Kopplungscode, und der genau einmal. Das Präfix darf keine leeren Ebenen (`a//b`) und
kein führendes `$` haben (strenger als thermoctl, das nur Wildcards und leere Präfixe ablehnt; ein Präfix mit mehreren
Ebenen verarbeitet thermoctls Befehlsparser ohnehin nicht, siehe `commands.py`: eine Ebene).

### Home-Assistant-Add-on ab 0.27.0

MQTT einschalten, Broker-Daten eintragen und mindestens eine Zone in thermoctl anlegen.
Im Add-on `matter_bridge` aktivieren (Vorgabe aus) und neu starten. Die Bridge übernimmt
alle Zonen mit ihren Anzeigenamen. Nach Zonenänderungen das Add-on neu starten.
`MATTER_BRIDGE_ZONES` im freien Feld `env` schaltet die automatische Zonenliste ab.
Mit `MATTER_BRIDGE_CONFIG` leitet das Add-on weder Zonen noch MQTT-Einstellungen ab:
Die Datei muss beides selbst nennen, `matter_port` gilt weiterhin. Eigene
`MATTER_BRIDGE_*`-Umgebungsvariablen haben Vorrang. Antwortet die Zonenabfrage nicht
innerhalb von 60 Sekunden, bleibt die Bridge aus und meldet das im Protokoll.

Der Kopplungscode steht beim ersten Start mit neuem Matter-Speicher im Add-on-Protokoll;
ab 0.28.0 zeigt ihn die Weboberfläche unter System & Betrieb → Verbindungen samt QR-Code.
Gekoppelte Controller können den Sollwert befristet übersteuern und zwischen Aus und
Heizen wechseln (Heizen setzt die Betriebsart auf Automatik). Die Bridge verwendet
standardmäßig den MQTT-Zugang von thermoctl. Für einen eigenen Zugang
`MATTER_BRIDGE_MQTT_USERNAME` und `MATTER_BRIDGE_MQTT_PASSWORD` im Feld `env` setzen.
Bei einer eigenen `MATTER_BRIDGE_MQTT_URL` übernimmt sie keine thermoctl-Zugangsdaten.
Für MQTT mit TLS ist `mqtt_ca_cert` der Pfad zur CA-Datei im Container.

Das Add-on nutzt das Host-Netz auch bei ausgeschalteter Bridge. Web (8000) und im
MCP-Portmodus `mcp_port` lauschen direkt am Host. Ingress bleibt verfügbar. Details
zur Umstellung und zur Sicherheitsbewertung stehen in der Add-on-Dokumentation.
Ist der Matter-Port 5540 bereits belegt, im Add-on `matter_port` setzen.
`/data/matter-bridge` enthält die Kopplungsschlüssel, gehört zu Add-on-Backups und
wird bei der Deinstallation gelöscht. Ein kompromittierter Bridge-Prozess könnte
`/data` lesen, weil beide Prozesse denselben Container und Benutzer teilen.

## Kopplung

Beim **ersten Start** (nicht gekoppelt) schreibt die Bridge **genau einmal** auf stdout:

```
Matter-Kopplungscode: 12345678901
```

Der Code steht danach nie wieder in Logs oder Fehlermeldungen (auch nicht bei `debug`; die Standardausgabe von
Matter.js dafür ist abgeschaltet). Im Container also einmal `docker logs <container>` lesen (die Zeile steht zwischen den Zeilen von thermoctl).

1. **Apple Home:** *Gerät hinzufügen* → *Weitere Optionen* → Code eingeben → bei der Warnung zu nicht
   zertifiziertem Zubehör *Trotzdem hinzufügen*. Ein Home-Hub (HomePod, Apple TV) wird für die Fernsteuerung
   außer Haus gebraucht.
2. **Google Home (zweiter Controller, Multi-Admin):** Der Standard-Kopplungscode gilt nur für die **erste**
   Kopplung. Für weitere Controller öffnet der erste Controller selbst ein Kopplungsfenster an der Bridge
   (je App-Version „Pairing-Modus“, „Zubehör teilen“ bzw. in Google Home „Verknüpfte Apps“; die genauen
   Bezeichnungen sind nicht geprüft). Das ist reines Matter (`OpenCommissioningWindow`); die Bridge gibt dafür keinen
   weiteren Code aus und braucht keine eigene Funktion. Im Test mit zwei Controllern an der Bridge nachgewiesen
   (`test/multiadmin.test.mjs`, virtuelles Netz); mit echtem Apple Home und Google Home nicht geprüft.
3. **Code verloren, noch nie gekoppelt:** Speicherverzeichnis leeren und neu starten (es gibt nichts zu
   verlieren; ein neuer Code erscheint). **Schon gekoppelt und aus allen Home-Apps entfernt:** ebenso.
   **Niemals** das Verzeichnis leeren, solange noch ein Controller gekoppelt ist -- dessen Fabric wäre danach
   tot, und das Zubehör müsste in Home neu angelegt werden.

### Lokaler Steuer-Socket

`control.sock` liegt neben `health.sock` im Matter-Speicherverzeichnis und ist nur für den
Bridge-Benutzer zugänglich. Pro Verbindung liest die Bridge eine mit LF abgeschlossene Zeile
(höchstens 64 UTF-8-Bytes inklusive LF, Zeitgrenze 2 s). Sie antwortet mit einer JSON-Zeile und
schließt die Verbindung. Unbekannte oder zu lange Anfragen erhalten
`{"ok":false,"error":"unknown_command"}`.

| Kommando | Wirkung |
| --- | --- |
| `status` | Liefert Betriebsstatus, MQTT-Verbindung, Port, Zonen, angebotene Geräte, Fabrics und Kopplungsfenster. |
| `open-window` | Öffnet bei gekoppelter Bridge für 900 s ein zusätzliches Kopplungsfenster. Bei ungekoppelter Bridge gilt das initiale Fenster mit dem Standardcode. |
| `close-window` | Schließt ein zusätzliches Kopplungsfenster vorzeitig. |
| `remove-fabric <index>` | Entfernt die angegebene Fabric. Für einen unbekannten Index lautet der Fehler `unknown_fabric`. |
| `reset-pairing` | Entfernt alle Fabrics und öffnet das initiale Fenster mit dem bisherigen Standardcode. |

Alle erfolgreichen Kommandos liefern den aktuellen Status. `entities` enthält die tatsächlich angebotenen
Geräte als Objekte, z. B. `{"function":"thermostat","zoneId":1,"name":"Bad"}` und
`{"function":"outdoor_temperature","zoneId":null,"name":"Außentemperatur"}`. `fabrics` enthält je Fabric Index,
Label und Hersteller-ID samt bekanntem Herstellernamen. `window` enthält `open`, `kind`
(`initial`, `additional` oder `null`) und `expiresAt`. `pairing` enthält QR-Payload und
manuellen Code, wenn die Bridge die Codes des offenen Fensters kennt. Bei einem Fenster, das eine
Home-App per Matter geöffnet hat, kommen Code und Ablaufanzeige aus dieser App.

Das lokale Zusatzfenster verwendet das Enhanced Commissioning von Matter.js 0.18. Für jedes
Fenster erzeugt der Dienst einen zufälligen Passcode, einen eigenen Discriminator und einen
SPAKE2+-Verifier mit zufälligem Salt. Damit bleibt der Standardcode auf die initiale Kopplung
beschränkt. Ein virtueller Matter-Controller hat sich mit den Codes des Zusatzfensters verbunden.
Die Kopplung über dieses Fenster mit Apple Home, Home Assistant und Google Home steht noch aus.

Beim Reset räumt `Fabric.leave()` die Fabric-Daten einschließlich der Schlüssel und Sessions auf.
Nach der letzten Fabric öffnet die Bridge das initiale Fenster erneut. Instanzschlüssel, Endpunktnummern
und die gespeicherte Kopplungsidentität bleiben erhalten. Der laufende Prozess kann direkt wieder
koppeln. Nur der erste Start einer neuen Identität gibt den Standardcode einmal auf stdout aus.

Fehlgeschlagene Starts hinterlegen nach Möglichkeit `last-error.json` mit Zeitstempel und
bereinigter Meldung (Modus `0600`). Ein erfolgreicher Start entfernt die Datei.

## Persistenz und Backup

Das Speicherverzeichnis (im Abbild `/data/matter-bridge`, im selben Volume wie die SQLite-Datenbank von thermoctl) enthält Passcode, Discriminator, Fabrics (die Schlüssel der gekoppelten
Controller) und das Identitätsregister `instance.json` (Instanzschlüssel, Thermostatnummern, getrenntes Register für
zusätzliche Geräte, zuletzt angewendete Funktionskonfiguration). Die Thermostatnummern bleiben `Index + 2`.
Zusätzliche Geräte erhalten Nummern im Bereich 32768–65534, absteigend und kollisionsfrei zu den
bestehenden Thermostatnummern. Der Speicherstand von 0.28.0 bleibt verwendbar. **Wie einen
privaten Schlüssel behandeln:** nur für den Benutzer lesbar (der Entrypoint legt es mit Modus 700 an), nicht in ein
öffentliches Repository, nicht ungeschützt sichern. Wer `/data` sichert, sichert damit auch diese Schlüssel. Gesichert wird das **ganze** Verzeichnis im Ruhezustand (Container
anhalten); ein Teilstand aus `storage.db` ohne `instance.json` wird nicht übernommen.

Bei beschädigtem, fehlendem, fremdem oder nicht beschreibbarem Speicher **bricht die Bridge klar ab und ändert
nichts**. Sie legt nie stillschweigend einen neuen Speicher an, denn eine neue Kopplungsidentität würde jede
bestehende Fabric entwerten. Ein zweiter Prozess auf demselben Verzeichnis wird abgewiesen. Der Speicher nutzt
`node:sqlite` (in Node 22 als experimentell markiert; im Abbild ist die Warnung für den Bridge-Prozess abgeschaltet).

## Netzwerk

Matter findet Geräte über mDNS (UDP 5353, Multicast) und spricht dann auf dem Matter-Port (Standard 5540,
TCP und UDP). Daraus folgt:

- **Host-Netz oder macvlan.** Ein Docker-Bridge-Netz leitet keinen Multicast weiter; Apple Home findet die Bridge
  dort nicht. Unter Linux `network_mode: host` (oder ein macvlan-Netz) verwenden. **Achtung:** Im Host-Netz gilt
  `ports:` nicht mehr, der ganze Container hängt direkt am Host-Netz: thermoctl (Port 8000, ggf. MCP-Port) lauscht
  dann auf den Adressen aus `THERMOCTL_BIND_HOST` (Standard `0.0.0.0`). Wer die Oberfläche nicht im Heimnetz haben
  will, setzt `THERMOCTL_BIND_HOST=127.0.0.1` und stellt einen Reverse-Proxy davor.
- **Docker Desktop auf dem Mac ist nicht geeignet** (läuft in einer VM ohne Multicast ins LAN). Auf dem Mac nur
  zum Entwickeln der Tests.
- Matter braucht IPv6. Bridge und die Home-Hubs/Apps müssen im selben Layer-2-Netz (VLAN) liegen oder mDNS wird dorthin gespiegelt.
- Firewall: UDP 5353 und der Matter-Port (UDP und TCP) eingehend vom Heimnetz.
- Kein Thread und kein Thread-Border-Router nötig (IP-Bridge über Ethernet/WLAN).

## Broker: Rechte

Ein **eigenes** MQTT-Konto für die Bridge sollte nur die vorgesehenen Zustands- und Konfigurationstopics
lesen und die vier zugelassenen Befehle schreiben dürfen. `command/setpoint` bleibt gesperrt.
Das Schreiben von `thermoctl/matter/config` gehört zum Zugang von thermoctl. Beispiel für die
dateibasierte EMQX-Autorisierung (Präfix `thermoctl`, Zugangsdaten gehören nicht in die Datei; zur Einordnung
siehe `docs/mqtt.md`, Abschnitt „Den Broker absichern“):

```erlang
{allow, {username, "matter-bridge"}, subscribe, [
  "thermoctl/zones/+/state/current_temperature",
  "thermoctl/zones/+/state/setpoint",
  "thermoctl/zones/+/state/operating_mode",
  "thermoctl/zones/+/state/would_heat",
  "thermoctl/zones/+/state/override_active",
  "thermoctl/zones/+/state/window_open_by_temperature",
  "thermoctl/zones/+/state/sensor_fault",
  "thermoctl/zones/+/state/window_alarm",
  "thermoctl/state/outdoor_temperature",
  "thermoctl/state/armed",
  "thermoctl/matter/config"
]}.
{allow, {username, "matter-bridge"}, publish, [
  "thermoctl/zones/+/command/operating_mode",
  "thermoctl/zones/+/command/temporary_setpoint",
  "thermoctl/zones/+/command/boost",
  "thermoctl/zones/+/command/cancel_override"
]}.
{deny, {username, "matter-bridge"}, all, ["#"]}.
```

Mosquitto (`acl_file`):

```
user matter-bridge
topic read thermoctl/zones/+/state/current_temperature
topic read thermoctl/zones/+/state/setpoint
topic read thermoctl/zones/+/state/operating_mode
topic read thermoctl/zones/+/state/would_heat
topic read thermoctl/zones/+/state/override_active
topic read thermoctl/zones/+/state/window_open_by_temperature
topic read thermoctl/zones/+/state/sensor_fault
topic read thermoctl/zones/+/state/window_alarm
topic read thermoctl/state/outdoor_temperature
topic read thermoctl/state/armed
topic read thermoctl/matter/config
topic write thermoctl/zones/+/command/operating_mode
topic write thermoctl/zones/+/command/temporary_setpoint
topic write thermoctl/zones/+/command/boost
topic write thermoctl/zones/+/command/cancel_override
```

Fehlt ein Leserecht, steht im Log „MQTT-Abonnement fehlgeschlagen. Broker-ACLs prüfen“. Die Bridge abonniert
diese Topics einzeln, ohne Wildcard-Abonnements. Sie liest auch die Zustände deaktivierter Funktionen,
damit diese beim Einschalten unmittelbar den zuletzt empfangenen Zustand übernehmen können. Über das Netz gelten die Hinweise in `docs/mqtt.md` (TLS, getrennte Konten).

## Betrieb (im thermoctl-Abbild)

Die Bridge läuft als zusätzlicher Prozess im thermoctl-Container (`docker/entrypoint.sh`), unter demselben
unprivilegierten Benutzer wie thermoctl. Einschalten:

- `THERMOCTL_MATTER_BRIDGE=on` (Standard `off`; ein anderer Wert wird mit einer Warnung im Log wie `off` behandelt).
- Die `MATTER_BRIDGE_*`-Einstellungen aus „Konfiguration“ in dieselbe Umgebung (`.env`/`environment:`), mindestens
  `MATTER_BRIDGE_MQTT_URL` und `MATTER_BRIDGE_ZONES`. Das Beispiel steht auskommentiert in
  `docker/compose.beispiel.yml`.
- Der Bridge-Prozess sieht **nur** die `MATTER_BRIDGE_*`-Variablen (plus `PATH`, `HOME` usw.), keine
  `THERMOCTL_*`-Variable und kein Supervisor-Token; thermoctl gibt ihm Schlüssel und Datenbank-URL nicht mit.
  Das MQTT-Passwort der Bridge steht in keinem Log.
- **Keine Abschottung:** Die Bridge läuft unter demselben Benutzer wie thermoctl. Wer den Bridge-Prozess (er ist
  im Netz erreichbar) übernimmt, kann in der Regel auch `/data` samt SQLite-Datenbank und die Umgebung des
  thermoctl-Prozesses lesen. Das Entfernen der Variablen verhindert nur die versehentliche Weitergabe. Wer das
  nicht will, lässt `THERMOCTL_MATTER_BRIDGE` aus.

**Eine Störung der Bridge stoppt thermoctl nicht.** Endet die Bridge (falsche Konfiguration, Absturz, Speicher nicht
beschreibbar), steht im Log `thermoctl: Matter-Bridge beendet (Code N); thermoctl läuft weiter ...` samt der
Fehlermeldung der Bridge davor; thermoctl und der Regelbetrieb laufen unverändert weiter. **Es gibt keinen
automatischen Neustart** (eine falsche MQTT-Adresse würde sonst im Sekundentakt das Log füllen): Ursache beheben,
Container neu starten. Das ist anders als beim MCP-Dienst im Portmodus, dessen Ende den Container beendet. Beim
Stoppen des Containers (SIGTERM) werden thermoctl und die Bridge beendet.

Der **Docker-Healthcheck** des Abbilds prüft nur thermoctl (`/healthz`); der Zustand der Bridge steht dort nicht.
Den Healthcheck der Bridge (Matter-Knoten online und MQTT verbunden) ruft man von Hand auf:

```
docker exec -u thermoctl -e MATTER_BRIDGE_STORAGE_DIR=/data/matter-bridge \
  -e MATTER_BRIDGE_MQTT_URL=mqtt://localhost -e 'MATTER_BRIDGE_ZONES=[{"id":1,"name":"Zone"}]' \
  <container> node /opt/matter-bridge/healthcheck.mjs
```

Der Client prüft den Socket im Speicherverzeichnis. URL und Zone im Beispiel erfüllen
die Konfigurationsprüfung des Clients; er verwendet sie nicht für eine MQTT-Verbindung.
Exit-Code `0` heißt gesund. Nicht erreichbare Zonen (thermoctl schweigt) zählen nicht: ein Neustart der Bridge würde daran
nichts ändern. Beenden mit SIGTERM schließt MQTT, Matter-Knoten und Speicher sauber.

Bridge-Version und Node-Version sind mit dem Abbild festgelegt: Node kommt aus `node:22-trixie-slim` (nicht per
Digest gepinnt: ein Neubau übernimmt das aktuelle 22er-Abbild samt Sicherheitsupdates), die Matter.js-Version aus
`matter-bridge/package-lock.json` (`npm ci`). Das Abbild ist für `linux/amd64` und `linux/arm64` gebaut; ein Smoke
beider Architekturen (`docker/abbild-smoke.sh`: `node --version`, Abhängigkeiten laden, Konfigurationsfehler ohne
Konfiguration, Fehlerisolation im ganzen Container und Add-on-Start mit und ohne Bridge) läuft in der CI
und vor der Veröffentlichung. Der Add-on-Test verwendet einen Mosquitto-Broker mit Passwort und prüft
Zonenübernahme, Matter-Port, Bridge-Healthcheck und einmalige Code-Ausgabe über einen Neustart hinweg.
Wird `/data` als **Bind-Mount** statt als Volume eingebunden, muss das Host-Verzeichnis dem Benutzer `thermoctl`
(UID 10001) gehören.

## Tests

```
cd matter-bridge
npm ci
npm test               # Standardlauf, ohne OS-Netz
npm run test:network   # Stufe 2, nur macOS, nur Loopback unter sandbox-exec
```

**`npm test`** nutzt das virtuelle Matter-Netz von Matter.js (In-Memory-Transport; PASE, CASE, Subscriptions
laufen vollständig), eine **UDP-Sperre** (`dgram.createSocket` wirft, damit kein mDNS-Paket das Netz erreichen
kann) und einen echten MQTT-Broker (Aedes) auf `127.0.0.1` mit zufälligem Port. Der Broker zeichnet jede
Veröffentlichung und jedes Abonnement der Bridge auf; die Tests prüfen, die erlaubten Befehle und Abonnements
sowie Lesen und Schalten der Endpunkte, stabile Identitäten, persistierte Konfiguration und dynamische Topologie.
`tests/test_matter_bridge_integration.py` prüft zusätzlich den echten MQTT-Befehlsweg in thermoctl mit
SQLite und Aedes, einschließlich Boost und dessen Abbruch sowie der von thermoctl gesendeten Sensorzustände.

**`npm run test:network`** startet `main.mjs` als echten Prozess mit echtem UDP-Stack, aber nur in einer
`sandbox-exec`-Hülle, die alles außer localhost verbietet (auch mDNS-Multicast); ohne Hülle (und auf anderen
Systemen) weigert sich der Test zu starten. Er belegt: Prozessstart und sauberes Beenden per SIGTERM, Kopplungscode
genau einmal auf stdout, Healthcheck, PASE, Attestierung, CSR und AddNOC über echte Loopback-UDP-Sockets, Neustart
mit demselben Speicher ohne zweiten Code. **Der operative Schritt (CASE) braucht mDNS und ist in der Hülle
gesperrt;** die Kopplung scheitert dort erwartungsgemäß. mDNS im Heimnetz wurde bewusst nicht versucht.

**Was die Tests nicht beweisen:**

- Der Simulator ersetzt thermoctl. Er bildet nur den hier beschriebenen Vertrag nach: **nicht** den Python-
  Befehlsweg (`commands.py`, `remote_control.py`), **nicht** die echte Domäne (Zeitplan, Übersteuerung, Frostschutz,
  Audit) und **nicht** den echten Broker (ACLs, Retained-Verhalten über Neustarts, Last Will).
- Kein Test mit Apple Home, Google Home oder einem anderen echten Controller, kein mDNS im echten Netz, keine
  Test-Hersteller-ID-Annahme durch die Apps.
- Das Zurückspringen des Rads beruht auf dem Abgleich nach 500 ms; ein *fachliches* Quittungssignal von thermoctl gibt
  es nicht (MQTT-PUBACK bestätigt nur den Transport zum Broker).
- Der Schreibpfad hängt an einer internen Matter.js-Schnittstelle (`openForWrite` des Protokoll-Clusters, nötig, damit
  auch ein Write mit unverändertem Wert, etwa „Heizen“ bei angezeigtem Heizen, einen Befehl auslöst). Matter.js ist
  deshalb exakt auf 0.18.0 gepinnt; bei einem Versionssprung brechen die Tests laut, nicht still.

## Geräteprüfung (offen)

Die [Apple-Home-Prüfliste](../docs/matter.md#geräteprüfung-in-apple-home) deckt auch die dynamischen Geräte ab.

Vor dem produktiven Einsatz mit einer **getrennten Testinstallation** (Test-Broker, Test-Home, keine
Produktivanlage) prüfen und festhalten (App-Version, UI-Modus, angebotene Grenzen, Meldungen zur Zertifizierung):

1. iPhone/Apple Home: Kopplung mit „Trotzdem hinzufügen“, Kachel, Aus/Heizen, Sollwertgrenzen, leere Temperatur,
   Änderungen aus beiden Richtungen, Neustart der Bridge, Umbenennen, zwei Zonen getrennt, Verhalten ohne MQTT.
2. Google Home: Test-VID/Entwicklerkonto, zweites Kopplungsfenster, Darstellung eines Heat-only-Thermostats unter
   einem Aggregator.
3. mDNS im echten Netz (Host-Netz/macvlan, VLAN, Firewall), Wiederfinden nach Neustart und IP-Wechsel.
4. Moduswechsel und Sollwert: Ob Apple Home oder Google Home beim Wechsel Aus → Heizen zusätzlich den Sollwert
   mitschreiben, ist an echten Geräten nicht beobachtet. Die Bridge ist dagegen abgesichert: In den 2 s nach dem
   Einschalten verwirft sie einen Sollwert, der dem beim Einschalten angezeigten oder dem inzwischen gemeldeten
   entspricht; ein anderer Wert und jeder relative Schritt (`SetpointRaiseLower`) gehen als befristete Übersteuerung durch.
   Grenze: Wer in diesen 2 s bewusst genau den alten Wert wählt, muss ihn danach erneut wählen. Ebenfalls offen:
   Schreibt ein Controller Modus und Sollwert in **einem** Write, wird der Sollwert abgelehnt (Zone steht noch auf Aus),
   und eine verspätete MQTT-Meldung `off` kann einen gerade gesendeten Heizwunsch in der Anzeige überholen. Am Gerät prüfen: Nach Aus → Heizen zeigt
   thermoctl **keine** Übersteuerung. Der Moduswechsel selbst wird weiterhin auch bei schon angezeigtem Heizen gesendet.
5. Zusammenspiel mit der echten thermoctl-Domäne (`command/temporary_setpoint`, Dauer der Übersteuerung) und den
   echten Broker-ACLs.
