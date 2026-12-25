# MQTT: was gelesen, was gesendet und was entgegengenommen wird

Drei getrennte Dinge:

- **Lesen** — Sensordaten aus Zigbee2MQTT aufnehmen. Läuft, sobald MQTT eingeschaltet ist.
- **Senden** — den eigenen Zustand veröffentlichen und die Zonen bei Home Assistant
  anmelden. Läuft ebenfalls, sobald MQTT eingeschaltet ist — **auch im Trockenlauf.**
- **Entgegennehmen** — Sollwert, Betriebsart, Boost, die Solltemperatur je Modus und die
  Regelparameter, die aus Home Assistant kommen. Auch das im Trockenlauf: Der Wunsch wird
  übernommen, nur bewegt sich kein Ventil.

Dass Senden und Entgegennehmen im Trockenlauf laufen, ist Absicht. Eine Zustandsmeldung
bewegt nichts, und eine Anbindung, die man erst nach dem Scharfschalten ausprobieren kann,
lässt sich genau dann nicht mehr gefahrlos prüfen, wenn ein Fehler noch folgenlos wäre.

Der `binary_sensor` **Regelung scharf** zeigt den gespeicherten ersten Riegel des ganzen
Dienstes. Nach dem Scharfschalten bleiben die beim Start gebauten zweiten Riegel bis zum
Neustart zu. Erst danach gehen Sollwerte an selbstregelnde Thermostatventile sowie
Ein/Aus-Befehle an Zigbee2MQTT- und Meross-Aktoren hinaus.

Bis August 2026 stand der Trockenlauf stattdessen als `(Trockenlauf)` im *Namen* jeder
Zone. Das war gut sichtbar und genau deshalb falsch: Home Assistant leitet die
Entitätskennung beim ersten Auftauchen aus dem Namen ab, und eine Zone, die zuerst im
Trockenlauf erschien, hieß danach für immer `climate.thermoctl_zone_1_trockenlauf` — auch
scharf geschaltet. Die Kennung bleibt jetzt über den ganzen Umstieg dieselbe; die
Discovery-Nutzlast ist im Trockenlauf und scharf **Byte für Byte gleich**.

## Den Broker absichern: Er ist eine Vertrauensgrenze

Der MQTT-Befehlsbaum ist ein vollwertiger Steuerweg neben Oberfläche, REST und MCP,
aber ohne deren Benutzer- und Rechtemodell. Eine Nachricht auf
`<präfix>/zones/<id>/command/...` wird keiner angemeldeten Person zugeordnet und nicht
gegen deren Zonenrechte geprüft. Wer auf diese Topics veröffentlichen darf, darf daher
Betriebsart, Sollwerte, Boost und Regelparameter **jeder** Zone ändern. Im scharfen
Betrieb kann ein zu weit berechtigter Broker-Zugang damit die ganze Heizungsanlage
steuern. Gefälschte Nachrichten im Zigbee2MQTT-Zweig sind dieselbe Art von Problem:
thermoctl vertraut darauf, dass der Broker nur dem echten Zigbee2MQTT-Client erlaubt,
dort Gerätezustände zu veröffentlichen.

`THERMOCTL_MQTT_USERNAME` und `THERMOCTL_MQTT_PASSWORD` sind deshalb bei aktiviertem
MQTT keine Komfortoption. Der Broker muss Clients authentifizieren und standardmäßig
abweisen, was keine Rechteregel ausdrücklich erlaubt. thermoctl und Home Assistant
brauchen getrennte Zugänge: thermoctl muss Sensorzustände lesen, eigene Zustände und
Gerätebefehle veröffentlichen sowie den eigenen Befehlsbaum abonnieren; Home Assistant
muss diese Zustände lesen, darf in thermoctls Zweig aber ausschließlich Befehle
veröffentlichen. Zigbee2MQTT bekommt ebenfalls einen eigenen Zugang. Ein gemeinsamer
Benutzer würde diese Grenzen wieder zusammenlegen.

Die folgende Aufstellung ist aus den Topic-Erzeugern in
`thermoctl/integrations/mqtt/zigbee2mqtt.py`,
`thermoctl/integrations/mqtt/commands.py`,
`thermoctl/domain/mqtt_topics.py` und `thermoctl/integrations/mqtt/publication.py` sowie den Veröffentlichungsstellen in
`thermoctl/services/publishing.py` und `thermoctl/integrations/actuators.py` abgeleitet.
`<basis>` bedeutet `THERMOCTL_MQTT_BASE_TOPIC`, `<präfix>` bedeutet
`THERMOCTL_MQTT_PREFIX`.

| Zugang | Operation | Topics, die der aktuelle Code tatsächlich braucht |
|---|---|---|
| thermoctl | abonnieren | `<basis>/bridge/devices`, `<basis>/bridge/state`, `<basis>/+`, `<basis>/+/availability`, `<basis>/bridge/response/networkmap` |
| thermoctl (Gateway-Updateprüfung für Zigbee) | abonnieren | `<basis>/bridge/response/health_check` |
| thermoctl (Gateway-Updateprüfung für Zigbee) | veröffentlichen | `<basis>/bridge/request/health_check` |
| thermoctl | abonnieren | `<präfix>/zones/+/command/+`, `<präfix>/zones/+/command/+/+` |
| thermoctl (Wasserzähler) | abonnieren | `zaehlerfunk/+`, `homeassistant/sensor/+/total/config` |
| Board `zaehlerfunk` (Wasserzähler) | veröffentlichen | `zaehlerfunk/+`, `homeassistant/sensor/+/+/config` |
| thermoctl | veröffentlichen | `<präfix>/availability`, `<präfix>/state/armed`, `<präfix>/state/outdoor_temperature`, `<präfix>/zones/+/state/#`, `<präfix>/matter/config` (welche Funktionen die Matter-Bridge anbietet, retained; die Bridge muss es abonnieren dürfen) |
| thermoctl | veröffentlichen | `<basis>/+/set` für Anzeige-, Sollwert- und Schaltbefehle an Zigbee2MQTT-Geräte |
| thermoctl | veröffentlichen | `<basis>/bridge/request/networkmap` (Anfrage der Zigbee-Netzkarte, nur auf Knopfdruck, höchstens alle 5 Minuten; ein Schaltbefehl ist das nicht) |
| thermoctl | veröffentlichen | `homeassistant/climate/+/config`, `homeassistant/button/+/config`, `homeassistant/binary_sensor/+/config`, `homeassistant/sensor/+/config`, `homeassistant/number/+/config` |
| Home Assistant | abonnieren | `<präfix>/availability`, `<präfix>/state/armed`, `<präfix>/state/outdoor_temperature`, `<präfix>/zones/+/state/#` und für Discovery `homeassistant/#` |
| Home Assistant | veröffentlichen | nur `<präfix>/zones/+/command/+` und `<präfix>/zones/+/command/+/+` |

`<präfix>/matter/config` enthält das vollständige JSON-Objekt mit `version: 1`, `zones`
und `plant`. `zones` ordnet jeder aktuell existierenden Raum-ID ihre freigegebenen
Funktionscodes zu, auch wenn die Liste leer ist. Sobald die Bridge eine gültige Konfiguration
übernommen hat, bietet sie für fehlende IDs keine Geräte an. Die Bridge akzeptiert
MQTT-Nutzlasten bis 1 MiB.

Der Zustandsbaum umfasst die acht einfachen Zonenwerte
`current_temperature`, `setpoint`, `operating_mode`, `sensor_state`, `would_heat`,
`last_switch`, `next_switch`, `override_active` und `window_open_by_temperature`,
außerdem `sensor_fault` und `window_alarm` je samt eigenem `attributes`,
`mode/<mode_id>` und `parameter/<name>`. `sensor_fault` und `window_alarm` sind
bewusst getrennte Entitäten -- ein Fenster-Alarm kann gelten, während der Sensor
der Zone einwandfrei meldet, und die beiden dürfen sich deshalb nie gegenseitig
überschreiben. `window_open_by_temperature` meldet den virtuellen Fensterkontakt
ab dem erkannten Temperatursturz. Für die Regelung zählen die einstellbare
Abschaltverzögerung und eine verwertbare Raumtemperatur.
Die Zonenoption ist ab Werk ausgeschaltet.
`<präfix>/state/outdoor_temperature` liegt außerhalb des
Zonenbaums: es gibt genau eine Außentemperatur für die ganze Anlage, keine je
Zone. Der Befehlsbaum nimmt genau
`setpoint`, `temporary_setpoint`, `operating_mode`, `boost`, `cancel_override`,
`mode/<mode_id>` und `parameter/<name>` entgegen. Die beiden Abonnementmuster sind absichtlich getrennt:
MQTT-`+` steht für genau eine Ebene.

### Kurzes EMQX-Beispiel

Für die Vorgabewerte `<basis> = zigbee2mqtt` und `<präfix> = thermoctl` kann die
dateibasierte EMQX-Autorisierung so aussehen. Die Benutzernamen bezeichnen getrennte,
zuvor in der EMQX-Authentifizierung angelegte Konten; Zugangsdaten gehören nicht in
diese Datei. EMQX wertet diese Regeln von oben nach unten aus, die letzte Zeile sperrt
alles nicht ausdrücklich Erlaubte:

```erlang
{allow, {username, "thermoctl"}, subscribe, [
  "zigbee2mqtt/bridge/devices", "zigbee2mqtt/bridge/state",
  "zigbee2mqtt/+", "zigbee2mqtt/+/availability",
  "zigbee2mqtt/bridge/response/networkmap",
  "thermoctl/zones/+/command/+", "thermoctl/zones/+/command/+/+",
  "zaehlerfunk/+", "homeassistant/sensor/+/total/config"
]}.
{allow, {username, "thermoctl"}, publish, [
  "thermoctl/availability", "thermoctl/state/armed",
  "thermoctl/state/outdoor_temperature",
  "thermoctl/zones/+/state/#", "thermoctl/matter/config", "zigbee2mqtt/+/set",
  "zigbee2mqtt/bridge/request/networkmap",
  "homeassistant/climate/+/config", "homeassistant/button/+/config",
  "homeassistant/binary_sensor/+/config", "homeassistant/sensor/+/config",
  "homeassistant/number/+/config"
]}.
{allow, {username, "homeassistant"}, subscribe, [
  "thermoctl/availability", "thermoctl/state/armed",
  "thermoctl/state/outdoor_temperature",
  "thermoctl/zones/+/state/#", "homeassistant/#"
]}.
{allow, {username, "homeassistant"}, publish, [
  "thermoctl/zones/+/command/+", "thermoctl/zones/+/command/+/+"
]}.
{allow, {username, "zaehlerfunk"}, publish, [
  "zaehlerfunk/+", "homeassistant/sensor/+/+/config"
]}.
{deny, all}.
```

Das Beispiel ist bewusst ein ACL-Ausschnitt, keine vollständige EMQX-Konfiguration:
Authentifizierungsquelle, Passwortablage und die nötigen Rechte des eigenen
Zigbee2MQTT-Kontos hängen von der Installation ab. Auch die Stelle, an der die Regel
eingetragen wird, unterscheidet sich zwischen EMQX-Versionen; maßgeblich ist die
[EMQX-Dokumentation zum ACL-Dateiformat](https://docs.emqx.com/en/emqx/latest/access-control/authz/file.html).
Entscheidend sind getrennte Konten, die gezeigten Aktionen und ein abschließendes
`deny`; eine globale Freigabe für `#` hebt die ganze Aufstellung auf. Nach dem Einrichten
sollte jede erlaubte und mindestens eine verbotene Veröffentlichung mit den jeweiligen
Konten praktisch geprüft werden.

TLS löst ein anderes Problem als die Rechteregeln: Es schützt Zugangsdaten und
Nachrichten auf dem Transportweg. Der HTTPS-Reverse-Proxy vor der Weboberfläche schützt
MQTT nicht automatisch, denn MQTT läuft über einen eigenen TCP-Listener. Sobald der Weg
zum Broker nicht vollständig in einem gleichermaßen vertrauenswürdigen, abgeschotteten
Netz liegt, braucht EMQX einen TLS-Listener oder einen ausdrücklich für MQTT
eingerichteten TCP/TLS-Proxy; thermoctl verbindet sich dann mit
`THERMOCTL_MQTT_TLS=true`, üblicherweise über Port 8883. Bei einer eigenen CA verweist
`THERMOCTL_MQTT_CA_CERT` auf deren Zertifikat. TLS ersetzt weder Authentifizierung noch
Topic-Rechte, und Topic-Rechte ersetzen keine Transportverschlüsselung.

## Externe Zigbee2MQTT-Instanz

In Docker und auf dem Gateway übernimmt der thermoctl-Container die folgenden Werte aus
seiner Umgebung, zum Beispiel per Compose-`env_file`. Im Home-Assistant-Add-on werden
dieselben Zeilen in das freie Feld `env` eingetragen. Änderungen werden beim nächsten
Start des thermoctl-Containers wirksam.

| Variable | Wert |
|---|---|
| `THERMOCTL_Z2M_EXTERNAL_HOST` | DNS-Name oder IP des MQTT-Brokers von Zigbee2MQTT. Leer lässt die bisherige MQTT-Konfiguration unverändert. |
| `THERMOCTL_Z2M_EXTERNAL_PORT` | Broker-Port, Vorgabe `1883`. Bei TLS häufig `8883`. |
| `THERMOCTL_Z2M_EXTERNAL_TLS` | `true` für TLS mit Zertifikatsprüfung. |
| `THERMOCTL_Z2M_EXTERNAL_CA_CERT` | Optionaler Pfad zum CA-Zertifikat im Container, etwa für eine private CA. |
| `THERMOCTL_Z2M_EXTERNAL_USERNAME` | Eigenes Broker-Konto für thermoctl. |
| `THERMOCTL_Z2M_EXTERNAL_PASSWORD_FILE` | Lesbarer Pfad zu einem gemounteten Secret. Alternativ `THERMOCTL_Z2M_EXTERNAL_PASSWORD` aus der geschützten Startkonfiguration. Ist beides gesetzt, hat der direkte Wert Vorrang. |
| `THERMOCTL_Z2M_EXTERNAL_CLIENT_ID` | Optional. Vorgabe ist die bisherige MQTT-Kennung mit `-z2m` am Ende. Auf demselben Broker braucht jeder Client eine eigene Kennung. |
| `THERMOCTL_Z2M_EXTERNAL_BASE_TOPIC` | Basis-Topic der externen Instanz, Vorgabe `zigbee2mqtt`. Bei aktiviertem primärem MQTT muss es vom `THERMOCTL_MQTT_PREFIX` getrennt sein. |
| `THERMOCTL_Z2M_EXTERNAL_DEVICES` | JSON-Liste exakter Zigbee2MQTT-Gerätenamen, z. B. `["Fühler Wohnzimmer","Ventil Wohnzimmer"]`. Die Vorgabe `[]` wählt kein Gerät aus. |
| `THERMOCTL_Z2M_EXTERNAL_ALLOW_SWITCHING` | Vorgabe `false` (nur lesen). Bei `true` dürfen ausgewählte, in thermoctl als Aktoren zugeordnete Geräte über den scharf gestarteten Regler geschaltet werden. |

Der externe Broker ist eine Vertrauensgrenze. Das thermoctl-Konto erhält Leserechte nur für
`<basis>/bridge/devices`, `<basis>/bridge/state`, die ausgewählten `<basis>/<gerät>` und
deren `/availability`. Bei aktivierter Gateway-Updateprüfung kommen die beiden
Health-Topics aus der Tabelle hinzu, mit Schreibrecht für thermoctl auf der Anfrage und
für Zigbee2MQTT auf der Antwort. Für Schaltbetrieb erhält thermoctl zusätzlich Schreibrechte auf
`<basis>/<aktor>/set` der ausgewählten Aktoren. Nur Zigbee2MQTT darf die Gerätezustände und
Brückenmeldungen schreiben. Die Zertifikatsprüfung erwartet, dass der konfigurierte DNS-Name
bzw. die IP im Zertifikat eingetragen ist.

Die externe Quelle ersetzt in dieser thermoctl-Instanz den lokalen Zigbee2MQTT-Empfang.
Geräte der externen Quelle haben eigene Identitäten pro Broker-Adresse, Port und Basis-Topic.
Home Assistant und Matter verwenden weiter den primären MQTT-Broker aus `THERMOCTL_MQTT_*`.
Für eine Installation ohne diese Integrationen genügt die externe Quelle. Die vorhandenen
Sensor-Ausfallregeln greifen nach Ablauf des eingestellten Messwertalters.
**Verbindungen → Zigbee2MQTT (extern)** zeigt den Status von Broker und Brücke getrennt an.
Nach der Wiederverbindung sendet ein scharf gestarteter, führender Regler freigegebene
Aktorbefehle erneut.

### Wechsel einer vorhandenen Installation

1. Datenbank sichern und die Regelung in den Trockenlauf versetzen.
2. Externen Broker und nur die gewünschten Geräte freigeben. Die vorhandenen
   Raumzuordnungen und Messreihen gehören weiter zu den bisherigen Geräten.
3. Container im Lesebetrieb starten. Unter **Geräte** die Einträge mit Zusatz „(extern)“
   als Sensoren oder Aktoren den Räumen zuordnen. Alte Zuordnungen können bei Bedarf
   entfernt werden. Unter **Verbindungen** den Brokerstatus und in den Räumen frische
   Werte prüfen. Ein Wechsel von Broker-Adresse, Port oder Basis-Topic erzeugt neue
   Geräte-Einträge und erfordert erneut eine Zuordnung.
4. Zum Schalten gegebenenfalls Broker-Schreibrechte und Schreibfreigabe ergänzen. Es gelten
   weiter Scharfschaltung, Neustart und die Freigabe des führenden Reglers. Zur Rückkehr
   die bisherigen Geräte wieder zuordnen, externe Startparameter entfernen und den
   Container neu starten.

Die Schema-Migration behält die Herkunft vorhandener Geräte als lokal bei. Nach dem
Import externer Geräte stellt ein Rückgang auf die vorherige Softwareversion die
Datenbanksicherung aus Schritt 1 wieder her. Damit interpretiert die ältere Version
externe Zuordnungen nicht als lokale.

ThermoctlOS verwendet für einen Pilot-Gateway-Container dieselben Startparameter. Ein lokaler
Administrator hinterlegt sie am thermoctl-Dienst und bindet das Broker-Passwort als Secret ein.
Der Fleet-Desired-State verteilt zurzeit Image-Referenzen und Aktualisierungsfenster. Eine
zentrale Verteilung dieser Geräte- und Secret-Konfiguration ist ein eigener Fleet-Schritt.

## 1. Lesen: Zigbee2MQTT

Konfiguriert wird über `.env` (siehe [self-hosting.md](self-hosting.md)). Abonniert werden
genau fünf Topics:

| Topic | Wozu |
|---|---|
| `<basis>/bridge/devices` | Geräteliste samt Fähigkeiten — daraus entsteht die Geräteerkennung |
| `<basis>/bridge/state` | Ist die Brücke erreichbar? Ein Wechsel löst eine Meldung aus |
| `<basis>/+` | Zustandsnachricht eines Geräts (Temperatur, Feuchte, Batterie, …) |
| `<basis>/+/availability` | Erreichbarkeit eines einzelnen Geräts |
| `<basis>/bridge/response/networkmap` | Antwort auf die Netzkarten-Anfrage (siehe unten); sie gelangt nie in die Messwerte |

**Zigbee-Netzkarte.** Die Seite „Zigbee-Netz" der Weboberfläche fragt Zigbee2MQTT auf
Knopfdruck (`device.manage`) mit `{"type":"raw","routes":false}` an
`<basis>/bridge/request/networkmap` und liest die Antwort auf
`<basis>/bridge/response/networkmap`. Das ist eine Anfrage, kein Schaltbefehl: Sie geht
auch im Trockenlauf hinaus und verändert nichts an der Anlage. Zwischen zwei Anfragen liegen
mindestens 300 Sekunden; die Karte steht nur im Speicher des jeweiligen Prozesses.
Zigbee2MQTT liefert dabei nur die Verbindungsqualität (LQI, 0 bis 255), kein RSSI. Wer
das Konto von thermoctl per ACL einschränkt, muss das Abo der Antwort **und** das
Veröffentlichen der Anfrage freigeben (siehe die Regeln oben); sonst bleibt die Seite
bei „angefragt", ohne dass sonst etwas ausfällt.
Bleibt die Antwort länger als 180 Sekunden aus, fällt `state` wieder auf `ok` (mit
älterer Karte) bzw. `none` zurück; das Feld `request_timed_out` in der Antwort von
`GET /ui-api/zigbee-map` ist dann `true`, bis wieder eine Antwort eingeht.

`<basis>` ist `THERMOCTL_MQTT_BASE_TOPIC`, standardmäßig `zigbee2mqtt`.

**Nicht abonniert wird `heizung/#`** — die Topics des Altsystems. Lesen wäre gefahrlos
und läge nicht im Weg des Trockenlaufs, aber der Vergleichsbetrieb gegen das Altsystem
gehört zu Phase 4 und bekommt dort sein eigenes Datenmodell (Abweichungsbericht); Daten
schon jetzt mitzuschreiben, die niemand auswertet, wäre Ballast.

Ein Gerätename mit Schrägstrich entginge dem `+`-Platzhalter. In der Anlage kommt keiner
vor; der Fall wird protokolliert statt stillschweigend verschluckt.

### Bediengeräte: Tastendrücke

Ein Bediengerät an der Wand — etwa ein Aqara W100 — schickt seine Tastendrücke als Feld
`action` in derselben Zustandsnachricht. Der Dienst legt jeden davon als Messwert ab und
führt aus, was für diese Taste **belegt** ist.

**Die Belegung steht in der Datenbank, nicht im Quelltext.** Wie ein Gerät seine Tasten
nennt, entscheidet Zigbee2MQTT je Modell: der eine schickt `single_plus`, der nächste
`button_1_single`, der übernächste `up_open`. Eine Tabelle dieser Namen im Code wäre genau
die harte Verdrahtung, gegen die dieses Projekt gebaut ist (Grundsatz 1) — und für jedes
Gerät falsch, das noch nicht darin steht.

Statt zu raten, wird zugehört: Unter *Zone → Geräte → Tastenbelegung* steht, welche
Aktionen dieses Gerät **wirklich** geschickt hat. Wer ein neues Modell anschließt, drückt
einmal jede Taste, lädt die Seite neu und ordnet zu, was er sieht. Ein Datenblatt braucht
dafür niemand.

Belegbar sind fünf Dinge — bewusst wenige, weil man an einem Knopf im Vorbeigehen nicht
sieht, was man tut: **Wärmer**, **Kälter** (Schrittweite je Taste einstellbar, Standard
0,5 K), **nächste Schaltung vorziehen**, **Betriebsart Aus**, **Betriebsart Automatik**.
Wärmer und kälter verstellen dabei den Sollwert des Modus, der gerade gilt — dasselbe wie
der Thermostat in Home Assistant. Als Übersteuerung wäre der Wert nach dem nächsten
Schaltpunkt weg, und der Raum kühlte ohne Zutun wieder aus.

**Derselbe Tastendruck wirkt nur einmal.** Eine behaltene Nachricht wird bei jeder
Neuverbindung erneut zugestellt; ohne diesen Schutz löste ein Wackelkontakt in der
Netzverbindung denselben Druck immer wieder aus, und ein Boost, den niemand gedrückt hat,
fiele erst auf, wenn es im Raum zu warm ist. Verglichen wird der Messzeitpunkt gegen den
zuletzt verarbeiteten.

Was **nicht** gebaut ist: das Display eines Bediengeräts mit Werten aus thermoctl zu
speisen. Der W100 kann eine externe Temperatur anzeigen, aber unter welchem Schlüssel
Zigbee2MQTT sie entgegennimmt, ist ohne das Gerät in der Hand nicht zu verifizieren — und
eine geratene Nutzlast wäre eine Zusage, die niemand geprüft hat.

### Wasserzähler vom Funkempfänger

Das Board [zaehlerfunk](https://github.com/MagicalWig34653/zaehlerfunk) empfängt die Funkzähler, entschlüsselt sie
selbst und meldet die eigenen per MQTT. thermoctl empfängt nur, einen Schlüssel kennt es nie. Abonniert wird auf dem
primären Broker, sobald `THERMOCTL_MQTT_ENABLED` an ist; eine Einstellung dafür gibt es nicht.

| Topic | Wozu |
|---|---|
| `zaehlerfunk/status` | `online`/`offline`: Ist der Empfänger da? Nur im Arbeitsspeicher |
| `zaehlerfunk/<Nummer>` | Zählerstand `total`, dazu `month`, `flow`, `state`, `signal` |
| `homeassistant/sensor/zaehlerfunk_<Nummer>/total/config` | Zählerart und Einheit; die Wert-Nachricht nennt beides nicht |

- Angeboten werden nur Kalt- und Warmwasserzähler in m³.
- Eine **retained zugestellte** Nachricht ist die Kopie des Brokers von früher. Sie zählt nie als frischer Empfang und
  wird nicht gespeichert.
- Nach einer neuen Verbindung und nach dem Umbenennen eines Zählers **wiederholt das Board** seinen letzten Stand, egal
  wie alt, als gewöhnliche Nachricht. Davor meldet es den Zähler neu an. Deshalb zählt auch der erste live empfangene
  Wert nach einer Anmeldung nicht; gebucht wird erst der nächste. Das gilt auch für eine retained zugestellte
  Anmeldung (Broker-Neustart): Nach einem Neustart von thermoctl zählt also je Zähler erst der zweite neue Wert.
- Gespeichert wird nur ein übernommener Zähler, und nur von der führenden Instanz (`services/metering.py`). Alle anderen
  stehen bis zum Neustart im Arbeitsspeicher. Zum Übernehmen gibt es noch keine Oberfläche, REST- oder MCP-Funktion.
- Das Protokoll nennt weder Zählernummer noch Stand.
- Ein Broker mit Rechten braucht ein Konto für das Board und die Leserechte oben
  ([Vorlage für Mosquitto](gateway-mosquitto.acl)).

## 2. Senden: die eigene Struktur

Angeschlossen. Sie ersetzt die gewachsene, nicht entworfene Topic-Struktur des Altsystems
(unter anderem ein unübliches `.../get`-Suffix an jedem State-Topic, keine
Home-Assistant-Discovery) durch eine eigene, saubere Struktur mit echter Discovery.

```
thermoctl/availability                              online  (retained)
thermoctl/state/armed                               true | false
thermoctl/state/outdoor_temperature                 °C, eine Quelle für die ganze Anlage
thermoctl/zones/<id>/state/current_temperature
thermoctl/zones/<id>/state/setpoint
thermoctl/zones/<id>/state/operating_mode
thermoctl/zones/<id>/state/sensor_state
thermoctl/zones/<id>/state/would_heat
thermoctl/zones/<id>/state/last_switch              ISO-8601 mit Zeitzone
thermoctl/zones/<id>/state/next_switch              ISO-8601 mit Zeitzone
thermoctl/zones/<id>/state/override_active           true | false
thermoctl/zones/<id>/state/window_open_by_temperature true | false, virtueller Fensterkontakt
thermoctl/zones/<id>/state/sensor_fault             ON | OFF, samt .../attributes
thermoctl/zones/<id>/state/window_alarm             ON | OFF, samt .../attributes -- eigene Entität, teilt sich nichts mit sensor_fault
thermoctl/zones/<id>/state/mode/<mode_id>           Solltemperatur dieses Modus
thermoctl/zones/<id>/state/parameter/<name>         wirksamer Regelparameter
thermoctl/zones/<id>/command/setpoint              ändert die Solltemperatur des geltenden Modus (dauerhaft) -- Home Assistant
thermoctl/zones/<id>/command/temporary_setpoint     befristete Übersteuerung (Sollwertrad) -- für Brücken wie Matter
thermoctl/zones/<id>/command/operating_mode
thermoctl/zones/<id>/command/boost                  zieht die nächste Schaltung vor
thermoctl/zones/<id>/command/cancel_override        hebt eine laufende Übersteuerung auf
thermoctl/zones/<id>/command/mode/<mode_id>
thermoctl/zones/<id>/command/parameter/<name>
```

Die Discovery-Nutzlasten kennen zwar auch `offline`, der aktuelle MQTT-Client richtet
aber keinen Last Will ein und veröffentlicht diesen Wert daher nicht. Das ist eine
offene Abweichung zwischen beabsichtigter Verfügbarkeitsanzeige und Implementierung,
nicht etwas, das eine Broker-Rechteregel ergänzen könnte.

**Befehle an thermoctl ohne retain-Flag senden.** Einen vom Broker gespeicherten Befehl führt
thermoctl nicht aus und nennt ihn im Protokoll.

**Alles Bleibende geht mit dem retain-Flag hinaus** — Anmeldungen wie Zustände. Ohne das
steht in Home Assistant nach jedem Neustart eine leere Karte, bis dieser Dienst das nächste
Mal sendet. `retain` gehört dabei an das Senden und **nicht** in die Discovery-Nutzlast:
Der gleichnamige Schlüssel dort heißt in Home Assistant „sende *Befehle* mit retain-Flag",
und ein behaltener Befehl würde bei jeder Neuverbindung erneut zugestellt und erneut
ausgeführt.

**Abonniert werden zwei Muster**, `.../command/+` und `.../command/+/+`: `+` trifft in MQTT
genau eine Ebene, nie null und nie zwei. Mit nur dem ersten käme `command/mode/3` nie an.

Was ein Befehl bewirkt, steht in `domain/remote_control.py` — dieselben Funktionen, die auch
die Oberfläche benutzt, mit denselben Grenzen:

- **Sollwert** verstellt die Solltemperatur des Modus, der gerade gilt — nicht „jetzt
  gerade". Als Übersteuerung wäre der Wert nach dem nächsten Schaltpunkt wieder weg, und
  der Regler spränge scheinbar von selbst zurück. Läuft eine Übersteuerung mit fester
  Temperatur, gibt es keinen Modus, den man verstellen könnte — dann wird sie selbst
  gesetzt. Steht die Zone auf *Aus*, gilt der Frostschutz, und der Regler verstellt
  folgerichtig dessen Sollwert: Verstellt wird immer der Wert, der angezeigt wird.
- **Befristeter Sollwert** (`temporary_setpoint`) ist das Sollwertrad einer Brücke wie der
  Matter-Brücke (Apple Home, Google Home); **Home Assistant nutzt weiterhin `setpoint`** und
  bekommt `temporary_setpoint` nicht in seiner Discovery. Die Nutzlast ist eine Dezimalzahl in
  °C wie bei `setpoint` (ein Punkt, ein Komma wird ebenfalls gelesen), ohne Unterschlüssel.
  Der Befehl legt eine **Übersteuerung** an, die von selbst endet -- danach gilt wieder der
  Zeitplan; die Modus-Temperaturen bleiben unverändert (Domänenfunktion
  `set_temporary_setpoint`). Verhalten im Einzelnen:
  - **Ende** nach einer Einstellung der Anlage (Regelvorgaben, global): standardmäßig an der
    nächsten Schaltung des Zeitplans, alternativ nach einer festen Dauer in Minuten. Gibt es
    keine nächste Schaltung (Raum ohne Zeitplan), gilt dieselbe Minutenzahl als Ersatzfrist --
    die Übersteuerung ist nie unbefristet. Standard 120 Minuten, erlaubt 5 bis 1440.
  - **Ersetzt statt zu stapeln:** Jeder Befehl beendet die gerade laufenden Übersteuerungen
    des Raums und legt eine neue an; drei Radumdrehungen hinterlassen genau eine. Ein
    „Übersteuerung beenden“ (`cancel_override`) führt dann zum Zeitplan zurück, nicht zum
    vorigen Radwert. Die Absenkung einer laufenden **Abwesenheit** bleibt unberührt und gilt
    nach Ablauf der kurzen Übersteuerung wieder.
  - **Betriebsart `off` wird abgelehnt:** Die Betriebsart Aus geht jeder Übersteuerung vor,
    der Wert bliebe wirkungslos. Ebenso abgelehnt: Werte außerhalb der Temperaturgrenzen und
    mehr als eine Nachkommastelle.
  - **Auch nach einer Ablehnung wird der unveränderte Zustand zurückgemeldet** (nur die
    führende Instanz antwortet, siehe [self-hosting.md](self-hosting.md), Abschnitt 6d), damit ein Gerät, das den abgelehnten Wert eben gesendet
    hat, auf den wirklichen zurückfällt. Das gilt für jeden Befehl, nicht nur für diesen.
    Nutzlast, die keine Zahl ist, und eine unbekannte Zone werden verworfen, ohne Rückmeldung.
- **Boost** zieht die nächste Schaltung vor. Was als Nächstes ohnehin käme, gilt ab
  sofort — und genau bis zu dem Zeitpunkt, an dem es planmäßig gekommen wäre. Danach läuft
  der Plan weiter, als wäre nichts gewesen. Ein Boost auf einen festen Wert müsste dagegen
  raten, wie warm und wie lange.
  Technisch ist ein Boost dieselbe Art Eintrag wie eine über `override` gesetzte
  Übersteuerung, nur mit vorherbestimmtem Wert und Ende.
- **`cancel_override`** beendet die laufende Übersteuerung, gleich ob sie durch `override`
  oder durch `boost` entstand — dieselbe Domänenfunktion (`cancel_override`), die auch die
  Oberfläche für den Knopf „Übersteuerung aufheben" und REST/MCP für ihr `DELETE`/
  `cancel_override` benutzen. Läuft gerade keine, tut der Befehl nichts — kein Fehler, denn
  ein Knopfdruck, der nichts vorfindet, ist kein abgelehnter Befehl. Die Nutzlast wird nicht
  ausgewertet, wie bei `boost` auch: Ein Knopf hat keinen Wert, nur ein Ereignis.
- **Regelparameter** werden als Zonenabweichung festgeschrieben. Eine `number`-Entität kann
  nicht leer sein, es gibt dort also kein „erbt vom globalen Standard"; wer die Vererbung
  zurückwill, leert das Feld in der Oberfläche.

`state/override_active` zeigt, ob gerade eine Übersteuerung läuft — ein Boost eingerechnet.
Ohne diesen Wert hätte, wer in Home Assistant den Knopf „Übersteuerung aufheben" sieht,
keine Möglichkeit zu erkennen, ob es dort gerade etwas aufzuheben gibt.

`state/window_open_by_temperature` meldet `true` ab der Temperatursturz-Erkennung
einer Zone ohne zugeordneten Fensterkontakt. Der virtuelle Kontakt meldet `false`,
sobald ein beteiligter Fühler eine anhaltende Erholung zeigt oder die Höchstdauer
abläuft (Vorgabe 120 Minuten, danach Erkennungspause). Nach einer Erholung
muss ein Fühler sowohl den normalen Auslöser als auch einen neuen Sturz seit
dem Schließen zeigen. Dazu speichert `zone_state` den Zeitpunkt
des Schließens und vergleicht die bestätigte aktuelle Temperatur mit dem
höchsten geglätteten Niveau dieses Fühlers seit dem Schließen. Sobald alle
Vergleichsminuten des normalen Auslösers nach dem Schließen liegen, genügt
wieder dieser Auslöser. Die von der Regelung
ausgewertete Fensterlage wird nach der einstellbaren Abschaltverzögerung
(Vorgabe 60 Minuten) nur bei verwertbarer Raumtemperatur wirksam. Fällt die
Raumtemperatur aus, kann der Kontakt weiterhin offen melden. Die Fensterwirkung
endet und die Alarmdauer beginnt mit der nächsten wirksamen Offenphase neu.
Die Abschaltverzögerung zählt weiterhin ab der ursprünglichen Erkennung.

Je Zone entsteht in Home Assistant ein eigenes Gerät (`via_device` auf den Dienst) mit
Thermostat, Boost-Knopf, dem Knopf „Übersteuerung aufheben", den Diagnosewerten
„Übersteuerung aktiv" und „Fenster vermutlich offen (Temperatur)", zwei Zeitstempeln,
je Modus einer Solltemperatur und je Regelparameter einer Zahleneingabe.

Drei Entscheidungen darin, jede mit Grund:

- **Kein `/get`-Suffix an Zustands-Topics.** Das Altsystem hängt es an; es liest sich wie
  eine Aufforderung, ist aber eine Aussage.
- **`state` und `command` in getrennten Teilbäumen.** Ein Abonnent, der den Zustandsbaum
  hört, bekommt nie seine eigenen Befehle zurück — der klassische Weg in eine
  Rückkopplung.
- **Im Topic steht die Kennung der Zone, nicht ihr Name.** Namen dürfen Leerzeichen und
  Umlaute enthalten (`Über Küche`) und sich ändern; ein Topic, das sich beim Umbenennen
  ändert, verliert alle Abonnenten. Der Name steht in der Discovery-Nutzlast, wo er
  hingehört.

Das Präfix `thermoctl` ist einstellbar, damit zwei Instanzen an einem Broker möglich sind.

Wer eine Zone in Homebridge als Thermostat einbinden will (Plugin `mqtt-thing`), findet
die vollständige Konfiguration samt Wertzuordnung in [homebridge.md](homebridge.md).

## 3. Home-Assistant-Discovery

Je Zone eine Nachricht auf `homeassistant/climate/thermoctl_zone_<id>/config`, die auf die
Topics oben zeigt. Alle Zonen erscheinen als ein Gerät `thermoctl` mit je einer
Climate-Entität.

**Die Abmeldung gehört dazu**: Eine gelöschte Zone bekommt eine leere Nutzlast auf allen
ihren Config-Topics (Thermostat, Knöpfe, Sensoren, Zahlen; Abschnitt 6). Ohne sie bleibt
sie in Home Assistant als Leiche stehen — der Teil, den man beim ersten Bauen vergisst.

Je Zone kommen außerdem drei `binary_sensor`-Entitäten hinzu: `sensor_fault`
(„Sensorstörung", bereits vorhanden), `window_alarm` („Fenster vergessen offen",
eigenes Topic, eigene Entität, teilt sich nichts mit `sensor_fault`, weil
beide Zustände gleichzeitig gelten können) und `window_open_by_temperature`
(„Fenster vermutlich offen (Temperatur)", `device_class: window`, `entity_category: diagnostic` wie
„Übersteuerung aktiv" — ein laufend gesendeter Zustand, keine eigene Meldungsart mit
Zustellprotokoll wie die beiden anderen). Anlagenweit, nicht je Zone, kommt eine
`sensor`-Entität „Außentemperatur" hinzu, registriert einmalig zusammen mit der
Entität „Regelung scharf".

## 4. Was Home Assistant bekommt

**Eine Climate-Entität je Zone — nicht je Gerät.** Alle Zonen erscheinen als ein einziges
Gerät namens `thermoctl` mit je einem Thermostat darunter. Die einzelnen Ventile, Sensoren
und Fensterkontakte meldet `thermoctl` *nicht* an: Die stehen in Home Assistant ohnehin
schon, wenn es an demselben Broker hängt — Zigbee2MQTT meldet sie selbst an. Zweimal
dasselbe Gerät anzumelden brächte nur zwei Einträge, die sich widersprechen können.

Je Zone trägt der Thermostat:

| In Home Assistant | Kommt von / geht nach |
|---|---|
| Ist-Temperatur | `<präfix>/zones/<id>/state/current_temperature` |
| Soll-Temperatur (lesen und **setzen**) | `.../state/setpoint`, `.../command/setpoint` |
| Betriebsart `auto`/`heat`/`off` (lesen und **setzen**) | `.../state/operating_mode`, `.../command/operating_mode` |
| Anzeige „heizt / bereit" | `.../state/would_heat` |
| Erreichbarkeit | `<präfix>/availability` |

Grenzen: −20 bis 35 °C, Schrittweite 0,5 K. Sie stehen in der Discovery-Nutzlast **und** in
der Domäne — Home Assistant zeigt sie an, abgewiesen wird an derselben Stelle wie ein
Klick in der Oberfläche.

Was ein eingehender Befehl bewirkt:

- **Soll-Temperatur** → die Solltemperatur des Modus, der gerade gilt. Nicht eine
  Übersteuerung: Die wäre nach dem nächsten Schaltpunkt wieder weg, und der Regler spränge
  scheinbar von selbst zurück. Läuft eine Übersteuerung mit fester Temperatur, gibt es
  keinen Modus zum Verstellen — dann wird sie selbst gesetzt. Dieselbe Regel wie in
  Abschnitt 2; sie steht an einer Stelle im Code (`domain/remote_control.py`) und wird von
  Oberfläche, REST, MCP und Home Assistant gleichermaßen benutzt.
- **Betriebsart** → die Betriebsart der Zone (`auto`, `manual`, `off`).

Beides läuft über dieselben Domänenfunktionen wie Oberfläche, REST und MCP und steht mit
der Quelle `system` im Audit-Protokoll — niemand hat sich dafür angemeldet, und das soll
dort auch so dastehen.

## 4a. Schreiben an Geräte: der Zigbee2MQTT-Zweig

Neben der eigenen Struktur schreibt der Dienst auch direkt an Geräte, und zwar in deren
Zweig — `<basis>/<gerät>/set`, also dort, wo Zigbee2MQTT zuhört. Drei Fälle, und sie
unterscheiden sich genau darin, ob etwas Physisches passiert:

| Was | Nutzlast | `switches` |
|---|---|---|
| Anzeige auf einem Bediengerät | z. B. `{"external_temperature": 21.5}` | `False` |
| Schaltbefehl an ein Ventil | `{"state": "ON"}` bzw. `{"state": "OFF"}` | `True` |
| Sollwert an ein selbstregelndes Thermostatventil | `{"occupied_heating_setpoint": 21.0}`, dazu die gemessene Raumtemperatur, wo das Gerät sie annimmt | `True` |

**Die dritte Zeile ist die, bei der man sich vertun kann.** Ein Sollwert sieht aus wie ein
Anzeigewert — es ist eine Zahl, die auf einem Display landet. Er bewegt aber einen
Ventilmotor, und deshalb trägt er `switches=True` und geht durch beide Riegel. Wäre er als
Anzeige eingestuft, hätte der Trockenlauf ein Loch in genau der Größe dieser Funktion.

Die zweite Zeile hat ihr Gegenstück für Thermostatventile: Die kennen kein `state`, sie
werden über `system_mode` und `occupied_heating_setpoint` gefahren. Ein Ventil ohne
`system_mode` — ein Bosch BTH-RA etwa — wird ausgeschaltet, indem sein Sollwert auf den
niedrigsten Wert gesetzt wird, den es annimmt.

Geschrieben wird nur, was das Gerät als beschreibbar meldet und was innerhalb der Grenzen
liegt, die es angibt. Zigbee2MQTT verwirft eine Nutzlast außerhalb dieser Grenzen **ohne
Fehler** — und verwirft die ganze Nachricht, nicht das einzelne Feld. Ein ungeprüfter
Messwert hätte also auch den Sollwert gekostet.

## 5. Die beiden Riegel — und was sie *nicht* sperren

Sie gelten dem **Schalten**, nicht dem Melden:

1. **Beim Bau des Clients**, aus `setting.control_armed` gelesen — einmal, beim Start.
2. **Bei jedem Schaltbefehl**, ebenfalls aus `setting.control_armed`
   (`integrations/actuators.py`).

Der zweite wirkt sofort, der erste erst nach einem Neustart. Wer die Anlage im laufenden
Betrieb scharf schaltet, hat bis dahin einen Zustand, in dem scharf entschieden und
trotzdem kein Ventil bewegt wird; die Betriebsseite sagt das ausdrücklich.

Zustandsmeldungen, die Home-Assistant-Anmeldung und Anzeigewerte auf Bediengeräten gehen an
beiden vorbei — sie bewegen nichts. Der Sollwert an ein **selbstregelndes** Ventil dagegen
nicht: Er bewegt einen Ventilmotor und liegt deshalb hinter denselben zwei Riegeln wie ein
Schaltbefehl (Abschnitt 4a). Der Parameter am Client heißt deshalb `switches` und beschreibt, was eine Nachricht
**bewirkt**, nicht wie dringend ein Aufrufer sie meint.

## 6. Abgemeldet wird nur, was es nicht mehr gibt

Eine gelöschte Zone bekommt im nächsten Regelzyklus eine leere, aufbewahrte Nutzlast auf
jedem ihrer Config-Topics. War der Broker nicht erreichbar oder der Dienst beim Löschen
schon neu gestartet, wird das nachgeholt: Welche Zonen gelöscht wurden, steht im
Audit-Protokoll, und jeder Dienststart sendet deren Abmeldung einmal erneut.

Drei Grenzen:

- Abmeldungen gehen mit QoS 0 hinaus. Geht die Verbindung unbemerkt beim Senden verloren, holt erst
  der nächste Dienststart die Abmeldung nach.
- War der Dienst seit dem Löschen eines **Modus** neu gestartet, ist dessen Zahleneingabe
  einer gelöschten Zone nicht mehr ableitbar und bleibt am Broker liegen.
- Wurde das MQTT-Präfix geändert, werden die unter dem alten Präfix angemeldeten Einträge
  nicht abgemeldet.

Der Wechsel zurück
in den Trockenlauf meldet dagegen **nicht** ab — er benennt nur um. Abmelden und
Neuanmelden bei jedem Umschalten ließe die Entität in Home Assistant kurz verschwinden, und
Verlaufsdaten und Automatisierungen liefen dort ins Leere.


## Zigbee-Netzkarte für Fleet

Auf einem registrierten Fleet-Gateway kann thermoctl die zuletzt empfangene Zigbee-Topologie
für den lokalen Gateway-Agenten ablegen. Setze dazu `THERMOCTL_FLEET_ZIGBEE_SNAPSHOT` auf eine
Datei im bereits gemeinsam eingebundenen Datenverzeichnis. Ist das Hostverzeichnis
`/var/lib/thermoctl` in thermoctl unter `/data` eingehängt, trägt die Variable den Wert
`/data/zigbee-topology.json`. Der Gateway-Agent liest dieselbe Datei standardmäßig unter
`/var/lib/thermoctl/zigbee-topology.json`. thermoctl benötigt Schreibrechte, der Agent Lese-
und Zugriffsrechte auf das Verzeichnis.

Mit dieser Einstellung fragt thermoctl das Netz stündlich beim konfigurierten Zigbee2MQTT ab.
Der automatische und der manuelle Abruf verwenden dieselbe Sperre von 300 Sekunden je Prozess.
Bei Ausfall des Brokers bleibt der Zeitpunkt des letzten erfolgreichen Abrufs sichtbar.
Der Agent überträgt die anonymen Rollen, Entfernungen und LQI-Werte sowie die Verbindungen per
bestehender Gateway-Authentifizierung. Die Nummer eines Geräts ist nur innerhalb einer Karte
gültig. Namen, Adressen, Modelle, Räume und letzte Gerätemeldungen bleiben in thermoctl.
