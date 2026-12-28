# REST-Schnittstelle

`thermoctl` hat drei Adapter über derselben Domänenlogik: die Weboberfläche, diese
REST-Schnittstelle und den [MCP-Server](mcp.md). Gemeinsame Fähigkeiten benutzen dieselbe
Domänenlogik; die Adapter bieten aber nicht denselben Umfang. Beispielsweise lassen sich
Geräte derzeit in der Oberfläche, nicht über REST, anlegen und ändern.

Grundadresse: `/api/v1`.

## Zum Ausprobieren: `/docs`

Der laufende Dienst liefert die Beschreibung maschinenlesbar unter `/openapi.json` und als
Swagger-Oberfläche unter **`/docs`** — dort lässt sich jeder Weg anklicken und ausprobieren.

Oben rechts steht **Authorize**: Dort einmal das API-Token eintragen (nur den Token selbst,
ohne `Bearer `), danach schickt jeder Aufruf es mit.

Drei Dinge, die dabei bewusst so sind:

- **Die Oberfläche liegt vollständig im Dienst**, nicht in einem CDN. Sonst bliebe sie in
  einem Heimnetz ohne Internetzugang leer, und jeder Aufruf verriete einem Dritten, wann
  jemand die Heizungssteuerung öffnet. Herkunft und Prüfsummen der mitgelieferten Dateien
  stehen in `thermoctl/web/static/HERKUNFT.md`.
- **Beschrieben ist nur diese Schnittstelle**, nicht die HTML-Seiten der Oberfläche. Sonst
  stünde neben jedem echten Endpunkt ein Formularweg, dessen „Try it out" eine echte
  Änderung auslöst.
- **`/docs` selbst verlangt keine Anmeldung.** Die Beschreibung verrät, welche Wege es
  gibt, aber keinen einzigen Wert — und dasselbe steht ohnehin in dieser Datei. Ausprobieren
  lässt sich von dort nichts ohne Token; jeder Aufruf durchläuft dieselbe Prüfung wie sonst.

ReDoc (`/redoc`) gibt es nicht: dasselbe CDN-Problem, und `/docs` deckt dieselbe
Beschreibung ab.

## Anmeldung

Ausschließlich über ein API-Token im `Authorization`-Header:

```
Authorization: Bearer <token>
```

Ein Token hat die Form `tctl_<achtstelliges Präfix>_<Geheimnis>`. Der Klartext erscheint
**genau einmal**, beim Ausstellen; gespeichert wird nur der SHA-256-Hash des Geheimnisses.
Wer ihn verliert, stellt ein neues aus.

Ausgestellt und widerrufen werden Tokens unter `/tokens` in der Oberfläche.

**OAuth-Token gelten hier nicht:** Ein über den MCP-Zugang per OAuth ausgestelltes Token
(Quelle `oauth` unter `/tokens`, siehe [MCP über HTTP](mcp.md)) wird mit `401` abgewiesen; nur
Bearer-Token von `/tokens` gelten in dieser Schnittstelle.

Diese Schnittstelle nimmt **kein Sitzungscookie** an. Das ist Absicht und keine Lücke: Ein
Cookie würde bei jedem Aufruf aus dem Browser automatisch mitgeschickt und die
Schnittstelle damit von jeder fremden Seite aus aufrufbar machen. Weil nur der Header zählt,
braucht sie umgekehrt keinen CSRF-Schutz. Ein Test hält beides nach.

Ein Token trägt eigene Rechte, höchstens die seines Besitzers. Ein Token für ein
Anzeigetafel-Skript bekommt `zone.read` und sonst nichts — und kann dann auch nichts
anderes, selbst wenn sein Besitzer Verwalter ist.

## Antworten auf Fehler

| Status | Bedeutung |
|---|---|
| `401` | Kein, unbekanntes, abgelaufenes oder widerrufenes Token |
| `403` | Token gültig, Recht fehlt |
| `404` | Objekt gibt es nicht **oder** dieses Token darf es nicht sehen |
| `422` | Eingabe passt nicht zum Schema (Feld fehlt, Wert außerhalb der Grenzen) |

`404` statt `403` für fremde Zonen ist Absicht: Sonst verriete die Antwort, welche Zonen
es gibt.

## Endpunkte

### `GET /api/v1/zones` — Zonen auflisten

Recht: `zone.read`. Liefert **nur** die für dieses Token sichtbaren Zonen; ein auf eine
Zone eingeschränktes Recht ergibt eine einelementige Liste.

```json
[{"id": 1, "name": "wohnzimmer", "display_name": "Wohnzimmer", "solar_gain_factor": "0.00",
  "fault_notifications_enabled": true}]
```

`fault_notifications_enabled` ist der Raum-Schalter „Ausfallbenachrichtigungen“ (Vorgabe `true`),
siehe unten.

### `GET /api/v1/zones/{zone_id}` — eine Zone

Recht: `zone.read`. `404`, wenn es sie nicht gibt oder das Token sie nicht sehen darf.

### Zonen verwalten

`POST /api/v1/zones`, `PUT /api/v1/zones/{zone_id}` und
`DELETE /api/v1/zones/{zone_id}` benötigen `zone.manage`. Anlegen antwortet mit `201`,
Löschen mit `204`. Ein neuer Raum wird in die gespeicherten Übersichten eingetragen; werden diese im
selben Moment geändert, antwortet Anlegen mit `409`, nichts ist angelegt, und die Anfrage kann
wiederholt werden.

```json
{"name": "bad", "display_name": "Bad", "operating_mode_id": 1,
 "sort_order": 10, "temperature_source_device_ids": [12, 13]}
```

`temperature_source_device_ids` sind die Eingabe-Temperaturfühler der Zone (beliebig viele;
reine Fühler mit Temperaturmessung, kein Thermostat). Fehlt das Feld oder ist es `null`,
bleiben die Fühler unverändert; eine Liste ersetzt sie vollständig, `[]` löst alle. Ein
unbekanntes, doppeltes oder ungeeignetes Gerät wird mit `422` abgelehnt, ohne dass etwas
geschrieben wird; ein Gerät, das nur in Zonen ohne `device.read` für das Token hängt, gilt als unbekannt. Eine
geänderte Liste verlangt zusätzlich `device.manage` (sonst `403`); die bisherige Liste
unverändert mitzuschicken nicht.

`fault_notifications_enabled` (Wahrheitswert) legt fest, ob die Ausfallbenachrichtigungen dieser
Zone gelten (`true`) oder entfallen (`false`). Fehlt das Feld oder ist es `null`, bleibt der Schalter unverändert (beim Anlegen:
an). Er braucht kein eigenes Recht; wer die Zone mit `zone.manage` ändern darf, darf ihn
umlegen. Ein Wert, der kein Wahrheitswert ist, wird mit `422` abgelehnt. Er betrifft **nur die
Zustellung** (Webhook) der Störungsmeldungen dieser Zone — Sensorstörung, Notbetrieb, festhängender
Messwert, Fenster vergessen offen und gescheiterter Schaltbefehl an ein Gerät dieser Zone. Die
Störung selbst bleibt in der Oberfläche, im Schaltprotokoll und im Home-Assistant-Problemsensor
sichtbar; das Audit-Log verzeichnet die unterdrückte Meldung weiter, als `notification.suppressed`.
Anlagenweite Meldungen (Brücke/Broker) und Problemmeldungen aus einer Wohnung bleiben unberührt;
die anlagenweiten Schalter unter Meldungen gelten zusätzlich (beide müssen an sein). Gehört ein Gerät
zu mehreren Zonen, wird die Meldung zu seinem Schaltbefehl nur unterdrückt, wenn **alle** seine
Zonen abgeschaltet sind.

### Modi und Sollwerte

`GET /api/v1/modes` benötigt `zone.read`; `POST /api/v1/modes` benötigt `mode.manage`.

```json
{"code": "urlaub", "name": "Urlaub", "sort_order": 30}
```

`GET /api/v1/zones/{zone_id}/setpoints` benötigt `zone.read`,
`PUT /api/v1/zones/{zone_id}/setpoints` benötigt `setpoint.write`.

```json
{"setpoints": [{"mode_id": 2, "temperature_c": "20.5"}]}
```

0 °C für den Frostschutzmodus wird mit 422 und Hinweis abgelehnt, auch wenn 0 schon gespeichert ist; aus der
Liste wird dann nichts übernommen. Bei einer gespeicherten 0 steht der Hinweis in der Antwort unter `notice`.

### Zeitplan

`GET /api/v1/zones/{zone_id}/schedule` benötigt `zone.read`. Einen Punkt legt
`POST /api/v1/zones/{zone_id}/schedule` mit `schedule.manage` an; gelöscht wird er über
`DELETE /api/v1/zones/{zone_id}/schedule/{point_id}` mit demselben Recht.

```json
{"weekday": 1, "minute_of_day": 360, "mode_id": 2}
```

`PUT /api/v1/zones/{zone_id}/schedule/{point_id}` verschiebt einen vorhandenen Punkt
(`schedule.manage`) — das Gegenstück zum Ziehen in der Wochenansicht. Der Punkt **behält
seine Kennung**, damit ein Aufrufer ihn weiterverfolgen kann, und das Audit-Protokoll
zeigt eine Verschiebung statt eines Löschens mit anschließendem Anlegen.

```json
{"weekday": 4, "minute_of_day": 480}
```

Ein bereits belegter Zeitpunkt wird mit `422` abgelehnt.

### `GET /api/v1/health` — Betriebszustand (`health.read`)

Für eine Fernüberwachung (der Fleet-Agent). `health.read` ist anlagenweit und das einzige
Recht, das ein solches Token braucht; es öffnet nichts anderes. `/healthz` bleibt die
anonyme Lebensprüfung.

```json
{
  "version": "0.34.0",
  "mode": "armed",
  "control": {"last_decision": "2026-12-04T07:29:00Z", "zones": 6,
              "zones_with_heat_demand": 2, "zones_without_reading": 0},
  "devices": {"zigbee_bridge": "connected", "weakest_battery_percent": 62,
              "worst_signal_quality": 47, "silent_devices": 0,
              "per_device": [{"device_id": "0x00124b0012345678",
                              "battery_percent": 62, "signal_quality": 47}]},
  "open_faults": [{"kind": "sensor_fault", "since": "2026-12-03T06:12:00Z", "zone": "Bad"}]
}
```

- `mode`: `armed` oder `dry_run`.
- Unbekanntes ist `null` (`last_decision` ohne Entscheidung, Batterie und Funk ohne Gerät).
- `zigbee_bridge`: `connected`, `disconnected`, `unknown`.
- `worst_signal_quality`: LQI (0–255) auf 0–100 umgerechnet. `per_device` nennt nur
  Zigbee-Adressen, nie Gerätenamen.
- `open_faults`: `sensor_fault` (veralteter Messwert), `bridge_fault` (`zone` leer),
  `command_failure`. Hängender Messwert, Fensteralarm und Mietermeldung werden nicht gemeldet.
- Keine Temperaturen, Sollwerte, Zeitpläne.

### `POST /api/v1/control-probe`, `GET /api/v1/control-probe` — Stellprobe (`control.probe`)

Für die Wartung aus der Ferne (der Fleet-Agent, Werkzeug `control_probe` von
thermoctl-fleet-mcp). Schaltet **einen** gewöhnlichen Ein/Aus-Ausgang für höchstens
5 Minuten ein; danach entscheidet die Regelung wieder — ohne weiteren Aufruf, auch nach einem
Neustart. Der Befehl selbst geht im gewöhnlichen Sendezyklus hinaus, mit denselben Riegeln
und im Schaltprotokoll.

```json
{"output": 17, "person": "Techniker A", "grant_id": "0123456789abcdef0123456789abcdef"}
```

Antwort immer `200` (auch bei Ablehnung), ohne Messwerte und ohne Namen:

```json
{"accepted": true, "rejection": null, "ends_at": "2026-12-04T07:35:00Z"}
```

- `output`: Nummer des Ausgangs (Geräte-Id), wie sie `GET` unter `outputs` nennt.
- `rejection`: `trockenlauf`, `unbekannter_ausgang`, `probe_laeuft`, `pause` (10 Minuten
  nach dem Ende der letzten Probe), `notbetrieb`, `keine_entscheidung`, `bereits_an`,
  `mindestdauer` (Mindest-Ausschaltdauer noch nicht um oder Mindest-Einschaltdauer länger
  als die Probe).
- Start und Ablehnung stehen im Audit-Protokoll der Zone (für den Mieter lesbar), mit
  Person, Freigabe und Ausgangsnummer.

`GET` liefert `{"outputs": [17, 23], "active_output": 17, "active_until": "…",
"last_switch": "executed"}`; `last_switch` ist das Ergebnis des EIN der letzten Probe
(`executed`, `failed`, `suppressed`, `pending`).

### Steuerung

`GET /api/v1/control` (`zone.read`) liefert den Betriebszustand der Anlage und die
globalen Vorgaben, von denen jede Zone erbt.

```json
{"control_armed": false, "timezone": "Europe/Berlin", "shadow_interval_seconds": 60, "…": "…"}
```

`PUT /api/v1/control/armed` legt den Riegel um, den die Datenbank hält. Das braucht
**`control.arm`**, ein eigenes Recht — nicht `setting.manage`: Wer Zeitzone und
Aufbewahrungsdauer pflegen darf, soll die Heizung nicht nebenbei scharf schalten können.

```json
{"armed": true, "reason": "Vier Tage Schattenlauf gegen das Altsystem verglichen"}
```

`reason` ist beim Scharfschalten Pflicht und geht ins Audit-Protokoll; beim
Zurücknehmen in den Trockenlauf ist sie freiwillig, weil das der Weg ist, den jemand in
Eile geht. Fehlt sie beim Scharfschalten, antwortet der Dienst mit `422`.

**Scharfschalten hebt nur den Riegel, den die Datenbank hält.** Der zweite Riegel —
`MqttClient(switching_allowed=…)`, beim Bau des Clients gesetzt — bleibt davon unberührt.

`PUT /api/v1/control/defaults` (`setting.manage`) schreibt die globalen Vorgaben. Alle
Felder aus der Antwort von `GET /api/v1/control` außer `control_armed` sind Pflicht; die
Grenzen prüft die Domäne, ein Verstoß ist `422`.

Die einzelnen Felder, mit ihren Grenzen aus `domain/plant_settings.py::LIMITS`:

| Feld | Bedeutung | Grenzen | Vorgabe |
|---|---|---|---|
| `polling_interval_seconds` | Abfrageintervall (Sekunden) | 5 – 3.600 | 30 |
| `shadow_interval_seconds` | Regelzyklus (Sekunden) | 5 – 3.600 | 60 |
| `default_hysteresis_k` | Hysterese (K), Schritt 0,0001 | 0,0001 – 5,0 | 0,30 |
| `default_min_on_seconds` | Mindest-Einschaltdauer (Sekunden) | 30 – 7.200 | 300 |
| `default_min_off_seconds` | Mindest-Ausschaltdauer (Sekunden) | 30 – 7.200 | 300 |
| `default_sensor_timeout_seconds` | Sensor gilt als ausgefallen nach (Sekunden) | 60 – 86.400 | 1.800 |
| `default_window_resume_delay_seconds` | Nachlauf nach Fensterschluss (Sekunden) | 0 – 3.600 | 120 |
| `stuck_reading_hours` | Messwert gilt als festhängend nach (Stunden) | 1 – 168 | 12 |
| `measurement_retention_days` | Messwerte aufbewahren (Tage) | 1 – 3.650 | 30 |
| `shadow_decision_retention_days` | Schattenentscheidungen aufbewahren (Tage) | 1 – 3.650 | 365 |
| `command_log_retention_days` | Schaltprotokoll aufbewahren (Tage) | 1 – 3.650 | 1.095 (3 Jahre) |
| `command_log_max_mb` | Schaltprotokoll, höchstens (MB, geschätzt; die ältesten Einträge fallen zuerst weg) | 10 – 1.048.576 | 2.048 (2 GiB) |
| `session_lifetime_seconds` | Sitzungsdauer (Sekunden) | 300 – 31.536.000 | 1.209.600 (14 Tage) |
| `assumed_relay_lifetime_operations` | angenommene Relais-Lebensdauer (Schaltspiele), Grundlage für die Verschleiß-Hochrechnung unter `/relay-wear` | 1.000 – 10.000.000 | 500.000 |
| `default_solar_setback_max_k` | Sonnenabsenkung, Obergrenze (K) | 0,0 – 10,0 | 2,0 |
| `solar_setback_lookahead_hours` | Sonnenabsenkung, Vorschau (Stunden) | 1 – 12 | 3 |

**`assumed_relay_lifetime_operations` ist eine Annahme, keine Herstellerangabe** —
öffentliche Meross-Daten nennen keine Relaislebensdauer. Sie geht in die
Verschleiß-Hochrechnung unter `/relay-wear` und in den Warnhinweis beim Einschalten der
PI-Regelung ein; wer sie ändert, ändert eine Annahme, keine Messung.

### Sonnenabsenkung

`PUT /api/v1/control/solar-location` (`setting.manage`) setzt Schalter und Standort für
die Sonnenprognose. Die Koordinaten sind **Text**, nicht Zahlen: Die Grenzen prüft die
Domäne, damit sie nur an einer Stelle stehen.

```json
{"enabled": true, "latitude": "52.520", "longitude": "13.405"}
```

Eine leere Koordinate ist eine gültige Antwort und heißt „kein Standort" — eine
Vorgabe gibt es hier bewusst nicht (Grundsatz 1). Die Antwort ist dieselbe wie bei
`GET /api/v1/control`; darin stehen `solar_forecast_enabled`,
`solar_forecast_latitude` und `solar_forecast_longitude`, dazu
`default_solar_setback_max_k` und `solar_setback_lookahead_hours`.

Wie stark eine einzelne Zone von Sonne profitiert, steht als `solar_gain_factor`
(0 bis 1) an der Zone selbst und wird über `POST`/`PUT /api/v1/zones` mitgeschrieben.
**Fehlt das Feld, gilt 0** — ein Aufrufer, der die Absenkung nicht kennt, schaltet sie
für diese Zone damit aus statt sie versehentlich ein.

### Notbetrieb bei Sensorausfall

`GET /api/v1/control/sensor-failure-defaults` benötigt `zone.read`,
`PUT /api/v1/control/sensor-failure-defaults` benötigt `setting.manage`. Beschreibt das
anlagenweite Notbetriebsprofil (Festtakt, Rückkehrprüfung, Außenkennlinie) und den
anlagenweiten Notsollwert, den jede Zone erbt, die keinen eigenen gesetzt hat. Die
Domäne prüft Profil und Notsollwert zusammen, bevor eines von beiden geschrieben wird —
ein abgelehntes Feld lässt das andere unverändert.

```json
{"fixed_on_seconds": 600, "fixed_off_seconds": 1200, "recovery_seconds": 60,
 "recovery_samples": 2, "warm_restart_hysteresis_k": "1.00",
 "curve_points": [{"outdoor_c": "-10.00", "on_seconds": 1200, "off_seconds": 600},
                   {"outdoor_c": "15.00", "on_seconds": 0, "off_seconds": 1800}],
 "emergency_setpoint_c": "16.00"}
```

`curve_points` leer bedeutet Festtakt: die Außenkennlinie ist optional, mindestens
zwei Zeilen sind aber nötig, sobald eine erste da ist (eine davon mit `on_seconds: 0`,
der wärmste Punkt, Heizen aus).

`GET /api/v1/zones/{zone_id}/sensor-failure` benötigt `zone.read`,
`PUT /api/v1/zones/{zone_id}/sensor-failure` benötigt `zone.manage` — zusätzlich
`device.manage`, sobald `backup_offsets` mitgeschickt wird. Zone-Überschreibung von
Aktivierung, Profil und Notsollwert, dazu die Ausgleichswerte der
Thermostat-Aktor-Zuordnungen dieser Zone (Zonenisolation gilt wie überall: eine
fremde Zuordnungs-ID in `backup_offsets` ergibt `404`).

```json
{"enabled": true, "profile_id": null, "emergency_setpoint_c": "18.00",
 "backup_offsets": {"7": "1.50", "9": null}}
```

`profile_id`/`emergency_setpoint_c` als `null` heißt „von der Anlage erben"; ein Wert
in `backup_offsets` auf `null` setzt den Ausgleich dieser Zuordnung zurück. Die Antwort
nennt zusätzlich die wirksamen Werte (`effective_profile_id`, `profile_source`,
`effective_emergency_setpoint_c`, `setpoint_source`) — dieselben drei Herkunftsstufen
wie überall sonst in diesem Modul: Zone, Anlage, Vorgabe.

Neu angelegte Zonen starten mit `enabled: true` (Profil und Notsollwert geerbt). Beim
Upgrade auf 0.11 hat eine Migration den Notbetrieb außerdem für alle bestehenden Zonen
aktiviert; dieser Endpunkt aktiviert oder deaktiviert ihn je Zone.

### I-Anteil (PI-Regler)

`GET /api/v1/zones/{zone_id}/pi-state` benötigt `zone.read`,
`POST /api/v1/zones/{zone_id}/pi-state/reset` und
`PUT /api/v1/zones/{zone_id}/pi-state/integral` benötigen `zone.manage` dieser Zone. Alle drei
gibt es nur in der Anlagensicht: Wohnungskonten bekommen `403`, auch mit `zone.manage`.

```json
{"value": "0.35"}
```

`value` liegt zwischen 0 und 1 (sechs Nachkommastellen; sonst `422`). Beide Schreibaufrufe merken
nur eine Anforderung vor (`pending`: `reason` = `manuell_reset` oder `manuell_gesetzt`, `integral`)
und schreiben einen Audit-Eintrag (Quelle `api`); `integral` bleibt der bisherige Wert. Der
**nächste Regelzyklus** übernimmt die Anforderung und schreibt Grund und Wert ins
Schaltprotokoll. Tore und sicherer Anlauf gelten unverändert. Ein Raum ohne PI-Regler oder ohne
gespeicherten Zustand antwortet `409`, ebenso eine gerade belegte Datenbank (nichts geändert,
erneut versuchen). Dieselben Werkzeuge gibt es über MCP
(`read_pi_state`, `reset_pi_integral`, `set_pi_integral`). Die CSV-Auswertung der
Weboberfläche (`/ui-api/history.csv`) trägt in der Anlagensicht die Spalte `pi_integral`.

### Wasserzähler

Zwei Rechte: `meter.read` zeigt den Verbrauch und gilt je Raum (eine Messstelle ohne Raum braucht es anlagenweit);
`meter.manage` verwaltet die Zähler und zeigt **keinen Verbrauch**. `meter.read` bekommt niemand von selbst: keine
Beispielgruppe, keine Token-Vorauswahl. Vergeben wird es unter „Personen & Rechte“.

| Aufruf | Recht |
| --- | --- |
| `GET /api/v1/meter-points` | `meter.read` oder `meter.manage` |
| `GET /api/v1/meter-points/{point_id}` | `meter.read` oder `meter.manage` |
| `GET /api/v1/meter-points/{point_id}/consumption` (`?period=day\|month\|year&date=JJJJ-MM-TT`) | `meter.read` |
| `POST /api/v1/meter-points/{point_id}/acknowledge-flow` `{"answer": "all_ok"}` | `meter.read` |
| `GET /api/v1/meters/discovered` | `meter.manage` |
| `POST /api/v1/meters/discovered/{discovered_id}/dismiss` | `meter.manage` |
| `POST /api/v1/meter-points` `{"discovered_id", "name", "zone_id", "start_value"}` | `meter.manage` |
| `PUT /api/v1/meter-points/{point_id}` `{"name", "zone_id"}` | `meter.manage` |
| `POST /api/v1/meter-points/{point_id}/replace` `{"discovered_id", "end_value", "start_value", "at"}` | `meter.manage` |
| `DELETE /api/v1/meter-points/{point_id}` (`?keep_values=true\|false`) | `meter.manage` |
| `GET /api/v1/meter-settings` | `meter.manage` |
| `PUT /api/v1/meter-settings` | `meter.manage` |

- Ohne `meter.read` sind `reading`, `continuous_flow` und `flow_alert` `null` und `consumption_visible` ist `false`.
  Eine Messstelle, die man weder sehen noch verwalten darf, antwortet `404`.
- Stände und Verbrauch sind m³ als Zeichenkette. `total: null` heißt: keine Werte angekommen, nicht null Verbrauch.
  `day` liefert Stunden (UTC; ohne Vorwert bleibt eine Stunde leer), `month` Tage, `year` Monate.
- `id` eines Fundes ist eine zufällige Kennung, nicht die Zählernummer, und gilt bis zum Neustart. Ohne
  `start_value` zählt der Verbrauch ab dem gemeldeten Stand.
- Ein Fund zeigt Nummer, Art und Empfang, keinen Stand. Empfang ist `good`, `weak` (unter −90 dBm) oder `none`
  (24 Stunden kein Wert oder Empfänger seit einer Stunde offline).
- `all_ok` gilt, bis eine Stunde ohne Verbrauch war, `remind_tomorrow` 24 Stunden.
- Der Stichtag in den Vorgaben wird auf alle Messstellen geschrieben. Bereiche: Dauerlauf 1 bis 48 Stunden,
  Stundenwerte 3 bis 365 Tage, Tageswerte 31 bis 3650 Tage; Monate bleiben.
- Verschieben in einen Raum, dessen Verbrauch man sieht, verlangt `meter.read` auch für den bisherigen Raum.
- `409`: Zähler schon zugeordnet, Messstelle schon entfernt oder Datenbank gerade belegt (nichts geändert).
- Tausch: Mit `meter.read` wird ein Endstand unter dem letzten Stand abgelehnt. Ohne `meter.read` wird er auf den
  letzten Stand angehoben (nichts wird nachgebucht), damit die Antwort den Stand nicht verrät.
- Bekannte Grenze: Wer `meter.manage` und `meter.read` für einen Raum hat, kann einen Zähler aus einem anderen Raum
  entfernen und in seinen übernehmen; er sieht dann dessen Stand und neuen Verbrauch, nicht den Verlauf.
- Dauerlauf: „Alles in Ordnung“ braucht die Stundenwerte seit der Antwort; läuft es länger als deren
  Aufbewahrung, wird erneut gewarnt.

### Regelparameter

`GET /api/v1/zones/{zone_id}/parameters` benötigt `zone.read`,
`PUT /api/v1/zones/{zone_id}/parameters` benötigt `zone.manage`. `null` stellt die Vererbung des globalen Standards wieder her.

```json
{"hysteresis_k": "0.30", "min_on_seconds": 300, "min_off_seconds": null,
 "sensor_timeout_seconds": null, "temperature_offset_k": "0.00",
 "window_resume_delay_seconds": null,
 "pi_enabled": false, "pi_gain_per_k": "0.25", "pi_integral_time_minutes": 180,
 "pi_min_on_seconds": 60, "pi_min_off_seconds": 60,
 "pi_surplus_decay_factor": "1.00", "pi_integral_separation_k": "0.0",
 "pi_feedforward_enabled": false, "pi_feedforward_gain": "0.020",
 "pi_feedforward_smoothing_hours": 3, "pi_pulse_guard_enabled": false}
```

Die `pi_*`-Werte gehören zur **PI-Regelung (Beta)**, seit 0.5.0. `pi_enabled` ist je
Zone aus als Vorgabe und lässt sich nur setzen, wenn die Zone dafür taugt. Die Prüfung ist
gerätegenau, nicht zonenweit: Ein Gerät mit der Fähigkeit `thermostat`, das nicht
selbstregelnd ist, schließt PI aus — es bekäme die Entscheidung als Sollwertsprung
weitergereicht —, ebenso eine Zone ganz ohne gewöhnlichen Schaltaktor. Ein
**selbstregelndes** Ventil dagegen schließt die Zone nicht aus: Es bekommt seinen
Sollwert über einen eigenen Weg und sieht die PI-Entscheidung nie, sodass es neben einem
gewöhnlichen Schaltaktor stehen darf — PI steuert dann nur diesen Schaltaktor an. Der
Versuch wird bei fehlender Eignung mit einer Begründung abgewiesen, statt still auf
Hysterese zurückzufallen.

`pi_min_on_seconds` und `pi_min_off_seconds` sind **weiche** Untergrenzen: Die Genauigkeit
des Tastgrads darf sie unterschreiten. Das ist eine bewusste Entscheidung; sie kann je nach Einstellung
zu mehr Schaltspielen führen als bei der Hysterese. Eine Modellrechnung dazu steht am Schalter
in der Oberfläche und im Eintrag zu 0.5.0 im [CHANGELOG](../CHANGELOG.md).

`pi_gain_per_k` (Kp) darf von 0,05 bis 3,00 in Schritten von 0,05 liegen. Ein Wert über 0,5
erhöht die Schwingneigung des Reglers; die Oberfläche warnt davor und empfiehlt ab 1,0 eine
Nachstellzeit von mindestens 180 Minuten. Die Vorgabe 0,25 ist unverändert. Dieselbe
Empfehlung gilt für Aufrufe über REST und MCP, auch wenn dort keine Warnung erscheint.
`pi_surplus_decay_factor` = 0 lässt den Integralanteil zur Ratsche werden: Er kann im
Messrauschen nur steigen.

Sechs weitere Werte sind Beta-Erweiterungen, deren Vorgaben das bisherige Verhalten lassen:

| Feld | Bereich | Vorgabe | Bedeutung |
|---|---|---|---|
| `pi_surplus_decay_factor` | 0,00 bis 1,00, Schritt 0,05 | 1,00 | Skaliert den Abbau des Integralanteils, solange der Raum über dem Sollwert liegt. 1 = wie bisher, 0 = kein Abbau. |
| `pi_integral_separation_k` | 0,0 bis 2,0 K, Schritt 0,1 | 0,0 (aus) | Liegt der Raum um mehr als diesen Wert unter dem Sollwert, wird der Integralanteil nicht weiter aufgebaut. |
| `pi_feedforward_enabled` | an/aus | aus | Vorsteuerung mit der Außentemperatur. |
| `pi_feedforward_gain` | 0,005 bis 0,050 je K, Schritt 0,001 | 0,020 | Vorsteuerung = dieser Wert mal (Plan-Sollwert minus geglättete Außentemperatur), begrenzt auf 0 bis 1. |
| `pi_feedforward_smoothing_hours` | 1 bis 12 h, ganzzahlig | 3 | Fenster des gleitenden Mittels der Außentemperatur. |
| `pi_pulse_guard_enabled` | an/aus | aus | Impulsschutz: ab 0,1 K über dem Sollwert startet kein Heizimpuls, der Tastgrad gilt je Zyklus statt je Viertelstunde, und ein Impuls startet erst, wenn die geschuldete Heizzeit die Mindest-Einschaltdauer deckt. Aus = bisheriges Verhalten. |

Die Vorsteuerung liest die Außentemperatur der anlagenweiten Außenfühler-Quelle
(Einstellung „Außenfühler“). Der Plan-Sollwert ist der Sollwert vor der Sonnenabsenkung,
damit die Sonne nicht doppelt wirkt. Ohne gültigen Außenwert, nach mehr als drei Stunden
ohne gültigen Wert oder ohne Quelle entfällt der Anteil. Alle vier Regeln wirken nur, wenn
PI für die Zone wirksam ist; Ein/Aus-Betrieb und Rückfälle bleiben unverändert.

`PUT /api/v1/zones/{zone_id}/parameters/{name}` setzt **einen** Parameter und lässt die
übrigen, wie sie sind — auch die geerbten. Neben dem PUT auf alle, nicht statt seiner: Wer
nur die Hysterese ändern will, müsste sonst erst alle sechs lesen und wieder mitschicken
und schriebe dabei jeden geerbten Wert als Zonenabweichung fest. Recht: `zone.manage`.

```json
{"value": "0.40"}
```

Gültige Namen sind die sechs Felder oben. Ein anderer ergibt `404` samt der Liste der
gültigen; ein Wert außerhalb der Grenzen `422`. Die Grenzen stehen in
`domain/zone_settings.PARAMETER` und gelten für jeden Weg gleich.

### `POST /api/v1/zones/{zone_id}/boost` — die nächste Schaltung vorziehen

Recht: **`override.create`** — es *ist* eine Übersteuerung, nur eine, deren Wert und Ende
der Zeitplan bestimmt statt der Aufrufer. Was als Nächstes ohnehin käme, gilt ab sofort und
genau bis zu dem Zeitpunkt, an dem es planmäßig gekommen wäre; danach läuft der Plan weiter,
als wäre nichts gewesen.

```json
{"zone_id": 1, "mode_code": "nacht", "temperature_c": "18.0",
 "valid_until": "2026-08-31T20:00:00"}
```

Ohne Zeitplan oder ohne hinterlegte Temperatur für den nächsten Modus gibt es nichts
vorzuziehen: `409` mit dem Grund im Klartext. Der Body ist leer — es gibt nichts zu wählen.

Bei allen zonenbezogenen Wegen ergibt eine fremde Zone `404` statt `403`, damit die
Antwort nicht verrät, dass diese Zone existiert.

### `GET /api/v1/zones/{zone_id}/state` — Zonenzustand

Recht: `zone.read`. Liefert Ist-Temperatur, Messzeitpunkt, Sensorzustand,
Fensterzustand und Aktualisierungszeitpunkt. Fehlende Werte sind `null`; insbesondere
bedeutet eine fehlende Temperatur nicht 0 °C. `404`, wenn die Zone nicht sichtbar ist
oder noch keinen abgeleiteten Zustand hat.

`sensor_stuck` steht unabhängig von `sensor_status`: `true` nur, solange der Messwert
sonst `ok` ist, sich aber seit mindestens `stuck_reading_hours` nicht bewegt hat — die
Zone regelt in diesem Fall unverändert mit diesem Wert weiter, es ist kein Ausfall
(siehe `domain/fault_notice.py::stuck_sensor_notice`).

```json
{"zone_id": 1, "temperature_c": "20.25", "measured_at": "2026-08-29T08:15:00",
 "sensor_status": "ok", "sensor_stuck": false, "window_open": false,
 "updated_at": "2026-08-29T08:15:02"}
```

### `GET /api/v1/zones/{zone_id}/emergency-state` — Notbetrieb-Zustand lesen

Recht: `zone.read`, dieselbe Zonensicht wie bei `/state` oben — `404`, wenn die Zone
nicht sichtbar ist. **Nur lesend.** Liefert Stufe (`normal`, `ersatzquelle`,
`notbetrieb`, `rueckkehrpruefung`), aktive Ersatzquelle, Rückkehrfortschritt,
Außenwertqualität, je Aktor Takt-Phase/-Frist und Übergabe-/Rückstellungsstatus
(`"versucht, Ergebnis unbekannt"` ist ein eigener, sichtbarer Zustand, kein
Fehlschlag) sowie die Ersatzquelle-gegen-Wandfühler-Vergleichsauswertung der letzten
Tage samt Ausgleichsvorschlag (`mean_deviation_k = raw − wall_probe`, dieselbe
Richtung wie `temperature_backup_offset_k`: ein Thermostat, das 1 K zu warm misst,
bekommt `+1.0 K` vorgeschlagen, denn `korrigiert = raw − offset_k` muss wieder auf
den Wandfühler fallen). Dieselbe Datengrundlage wie die Betriebsseite
(`services/emergency_state.py`) — Grundsatz 6.

```json
{"zone_id": 1, "zone_name": "Wohnzimmer", "stage": "notbetrieb",
 "stage_label": "Notbetrieb", "episode_id": 7,
 "failure_started_at": "2026-08-29T06:00:00", "active_source_device_id": null,
 "active_source_device_name": null, "source_measured_at": null,
 "sensor_timeout_seconds": 1800, "recovery_started_at": null,
 "recovery_sample_count": 0, "recovery_samples": 2,
 "emergency_setpoint_c": "20", "outdoor_c": "-2.5", "outdoor_status": "ok",
 "banner_headline": "Notbetrieb: Fußboden taktet 10/20 min",
 "banner_detail": "Kein Temperaturwert verfügbar. …",
 "actuators": [{"device_id": 4, "device_name": "Heizkreis Wohnzimmer",
   "kind": "switch", "phase": "ein", "phase_deadline_at": "2026-08-29T06:10:00",
   "on_seconds": 600, "off_seconds": 1200, "cycle_source": "festtakt",
   "handover_attempted": false, "handover_result": null,
   "handover_status_text": "nicht versucht", "restore_attempted": false,
   "restore_result": null, "restore_status_text": "nicht versucht"}],
 "comparisons": [{"device_id": 9, "device_name": "Thermostat Küche",
   "sample_count": 4, "mean_deviation_k": "0.75",
   "suggested_offset_text": "vorgeschlagener Ausgleichswert ≈ +0.75 K"}]}
```

### `GET /api/v1/devices` — Geräte auflisten

Recht: `device.read`. Liefert Anzeigename, externe Kennung, Anbindung, Modell,
Gruppenkennzeichen, Fähigkeiten, Lebenszeichen und zugeordnete Zonen. Noch nicht
gemeldete Gesundheitswerte sind `null`, Zuordnungen und Fähigkeiten gegebenenfalls leer.

```json
[{"id": 4, "external_id": "geraet-a", "display_name": "Gerät A",
  "integration": "zigbee2mqtt", "model": null, "is_group": false,
  "capabilities": ["temperature"], "last_payload_at": null,
  "battery_percent": null, "link_quality": null, "availability": null,
  "zones": ["zone-a"]}]
```

### `GET /api/v1/device-commands` — Schaltprotokoll lesen

Recht: `audit.read` — dasselbe wie unter „Auswertung → Ereignisse → Schaltprotokoll" in der
Oberfläche. Das Recht ist raumbezogen: anlagenweit vergeben zeigt es das Protokoll der
ganzen Anlage (auch Einträge ohne Raum, etwa eines gelöschten Raums); nur für bestimmte
Räume vergeben, zeigt es ausschließlich die Einträge dieser Räume (Befehle, Notbetriebs-
entscheidungen, Sonnenabsenkungen). Der Filter wirkt vor der Begrenzung durch `limit`.
Ein Token hat höchstens den Bereich seines Besitzers. **Nur lesend** — ein
Protokoll, das sich über eine Schnittstelle ändern liesse, wäre keins.

```json
[{"id": 42, "sent_at": "2026-08-29T08:15:02Z", "source": "system",
  "zone": "wohnzimmer", "device": "ventil-wohnzimmer", "command": "setpoint",
  "payload": "{\"occupied_heating_setpoint\": 21.0}", "outcome": "executed",
  "error": null, "reason": "Zeitplan", "entry_kind": "befehl", "simulated": false}]
```

`entry_kind` unterscheidet einen echten Sendeversuch (`"befehl"`) von einer
Notbetriebsentscheidung ohne eigenen Sendeversuch (`"entscheidung"`, z. B. „bewusst
nicht gesendet", Übergabe, Rückstellung — aus `actuator_decision`, `action != "normal"`).
`simulated` ist für `"befehl"`-Zeilen immer `false` und spiegelt für
`"entscheidung"`-Zeilen, ob sie aus dem Trockenlauf stammen.

`"absenkung"` kennzeichnet einen Zustandswechsel der **Sonnenabsenkung** einer Zone — kein
Sendeversuch, sondern der Hinweis, dass der wirksame Sollwert unter dem Sollwert vor der Absenkung
liegt (die Regelung also gegen den niedrigeren Wert arbeitet). Der Sollwert vor der Absenkung
folgt außer dem Zeitplan auch einer Übersteuerung, dem Urlaub, einer Abwesenheit und der
Betriebsart Aus; der Text nennt ihn deshalb nicht „Zeitplan". Es gibt je Zone einen Eintrag bei
Beginn, bei Änderung des Betrags und bei Ende, nicht je Regelzyklus. Abgeleitet wird er
aus aufeinanderfolgenden Schattenentscheidungen derselben Zone
(`shadow_decision.solar_setback_k` und `scheduled_setpoint_c`); Zeilen aus der Zeit vor
der Migration `f6c3a8d19b42` tragen diese Angaben nicht und erzeugen keine Einträge. Belegung der Felder:
`source` ist `"sonnenabsenkung"`, `command` ebenfalls `"sonnenabsenkung"`, `device` leer,
`payload` leer, `outcome` eines von `"absenkung_beginn"`, `"absenkung_aenderung"`,
`"absenkung_ende"`, `reason` der Klartext mit den Zahlen, `simulated` immer `false`.

```json
{"id": 570123, "sent_at": "2026-10-09T06:12:01Z", "source": "sonnenabsenkung",
 "zone": "wohnzimmer", "device": "", "command": "sonnenabsenkung", "payload": "",
 "outcome": "absenkung_beginn", "error": null,
 "reason": "Sonnenabsenkung -2,0 K: Sollwert vor Absenkung 20,5 °C, wirksam 18,5 °C",
 "entry_kind": "absenkung", "simulated": false}
```

Der Filter `outcome` schließt `"entscheidung"`- wie `"absenkung"`-Einträge aus: Beide haben
kein Sendeergebnis.

| Parameter | Bedeutung |
|---|---|
| `zone` | Zonenname, gegen die Namens-Momentaufnahme geprüft — findet auch Einträge einer inzwischen gelöschten Zone |
| `outcome` | `executed`, `suppressed` oder `failed` |
| `from_at`, `to_at` | Zeitpunkte, ISO 8601; ohne Zeitzonenangabe als UTC gelesen |
| `limit` | höchstens 500, Vorgabe 100 |

Diese Tabelle unterliegt bewusst keiner automatischen Aufbewahrungsfrist — anders als
Messwerte ist ein Schaltbefehl selten und einzeln beweiskräftig, und eine automatische
Löschung würde ausgerechnet den Beleg entfernen, für den das Protokoll gebaut wurde.
Sie wächst dadurch unbegrenzt; `limit` ist deshalb keine Bequemlichkeit, sondern eine
Obergrenze je Abfrage. Ein Wert außerhalb von 1 bis 500 ergibt `422`.

`sent_at` trägt immer die Zeitzone (`Z`, also UTC), obwohl intern alles naives UTC ist:
ein naiver Wert würde bei einem Aufrufer in einer anderen Zeitzone als Ortszeit gelesen.

### `GET /api/v1/me` — das eigene Token

Recht: `token.self`. Nützlich, um in einem Skript zu prüfen, ob ein Token noch gilt und
wann es abläuft.

```json
{"id": 3, "name": "Anzeigetafel", "prefix": "a1b2c3d4", "user_id": 1,
 "expires_at": "2027-01-01T00:00:00"}
```

`prefix` ist der mittlere, öffentliche Teil des Tokens — genug, um zwei Tokens
auseinanderzuhalten, und für sich genommen wertlos: Geprüft wird nur der dritte Teil.

### `POST /api/v1/zones/{zone_id}/override` — übersteuern

Recht: `override.create` (für diese Zone). Antwort `201`.

```json
{"temperature_c": 21.5, "duration_minutes": 120}
```

| Feld | Bedeutung |
|---|---|
| `temperature_c` | Pflicht, −20 bis 35 °C, eine Nachkommastelle |
| `duration_minutes` | Ende in Minuten ab jetzt |
| `until_next_switch` | `true` = bis zum nächsten Punkt des Zeitplans |

Ohne beides gilt die Übersteuerung **dauerhaft**, bis jemand sie aufhebt.

Das Ende wird beim Anlegen als Zeitpunkt ausgerechnet und abgelegt, nicht als Regel. Eine
spätere Änderung des Zeitplans verschiebt eine laufende Übersteuerung deshalb nicht
rückwirkend.

### `DELETE /api/v1/zones/{zone_id}/override` — Übersteuerung aufheben

Recht: `override.cancel`. Antwort `204`. Beendet die jüngste noch laufende Übersteuerung.
Gab es keine, ist der Aufruf trotzdem erfolgreich — er stellt einen Zustand her, keine
Aktion. Ein tatsächliches Ende steht im Änderungsprotokoll.

Übersteuerungen werden nie gelöscht, nur beendet: Sie sind die Historie, und ohne sie ist
Wochen später nicht mehr zu klären, warum ein Raum in einer bestimmten Nacht warm war.

### `GET /api/v1/vacation` — laufenden oder geplanten Urlaub abfragen

Recht: `zone.read`. Antwort `200` mit dem Urlaub, oder `null`, wenn keiner läuft oder
ansteht. Anders als bei der Übersteuerung gibt es hier keine Zonen-Angabe im Pfad — ein
Urlaub gilt für die ganze Anlage, siehe unten.

### `POST /api/v1/vacation` — Urlaub ansetzen

Recht: `vacation.manage` — anlagenweit, nicht `override.create`, obwohl ein Urlaub sich
wie eine Übersteuerung über alle Zonen auswirkt (siehe `domain/schedule.py`):
`override.create` gilt je Zone, ein Urlaub nie nur für eine. Antwort `201`.

```json
{"start_date": "2026-12-23", "end_date": "2027-01-02", "setback_temperature_c": 15.0}
```

| Feld | Bedeutung |
|---|---|
| `start_date`, `end_date` | Pflicht, lokale Kalendertage, beide eingeschlossen |
| `setback_temperature_c` | Pflicht, −20 bis 35 °C, eine Nachkommastelle, gilt für jede Zone |

Beginn und Ende werden über die konfigurierte Zeitzone der Anlage in UTC umgerechnet —
`start_date` beginnt um lokal Mitternacht, `end_date` endet mit lokal Mitternacht des
folgenden Tages. Nur ein Urlaub darf gleichzeitig laufen oder geplant sein; ein zweiter
Aufruf während eines bestehenden schlägt mit `422` fehl, bis der erste beendet ist. Eine
Zone in Betriebsart „Aus" bleibt während des Urlaubs aus, und eine bereits laufende, von
Hand gesetzte Übersteuerung einer einzelnen Zone gilt weiter, bis sie selbst endet — der
Urlaub übernimmt für diese Zone erst danach.

`setback_temperature_c` gilt zwar für jede Zone gleich, wird aber je Zone gegen deren
eigenen Frostschutz geprüft: unterschreitet der eingegebene Wert den Frostschutz einer
Zone, regelt diese Zone auf ihren Frostschutz statt auf den eingegebenen Wert —
derselbe absolute Frostschutz-Boden, den auch die solare Nachführung nie unterschreitet
(siehe `domain/solar_setback.py`). Zonen mit unterschiedlichem Frostschutz können
während desselben Urlaubs also auf unterschiedliche Temperaturen geregelt werden.

### `DELETE /api/v1/vacation` — Urlaub vorzeitig beenden

Recht: `vacation.manage`. Antwort `204`. Beendet den laufenden oder noch nicht
begonnenen Urlaub. Gab es keinen, ist der Aufruf trotzdem erfolgreich.

Urlaube werden nie gelöscht, nur beendet — dieselbe Historie wie bei Übersteuerungen.

## Beispiel

```bash
TOKEN=<das ausgestellte Token>
BASIS=http://127.0.0.1:8000/api/v1

curl -sH "Authorization: Bearer $TOKEN" "$BASIS/zones"

curl -sX POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
     -d '{"temperature_c": 21.5, "until_next_switch": true}' \
     "$BASIS/zones/1/override"

curl -sX DELETE -H "Authorization: Bearer $TOKEN" "$BASIS/zones/1/override"
```

## Was noch fehlt

Die Schnittstelle wächst mit den Phasen. Solange eine Fähigkeit in der Domänenlogik fehlt,
fehlt sie hier ebenfalls — das ist der Preis dafür, dass es keine zweite Umsetzung derselben
Regel gibt.

Noch nicht vorhanden: Messwerte sowie Geräte über REST anlegen und ändern. Der Stand steht
in der [Roadmap](roadmap.md).

## Stabilität

`v1` im Pfad ist eine Zusage: Was dokumentiert ist, verschwindet innerhalb von `v1` nicht
und ändert seine Bedeutung nicht. Neue Felder in Antworten können hinzukommen — ein
Aufrufer sollte unbekannte Felder deshalb überspringen statt daran zu scheitern.
