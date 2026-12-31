# Matter in thermoctl

Die Matter-Bridge stellt die in der PWA freigegebenen Funktionen als einzelne Geräte unter einer gemeinsamen Bridge bereit. In **System & Betrieb → Verbindungen → Matter (Apple Home)** sind je Raum Thermostat und Fensterkontakt und für die Anlage die Außentemperatur voreingestellt. Raumtemperatur als eigener Sensor, Boost, Sensorstörung, Fensteralarm und „Regelung nur zur Probe“ sind zunächst aus. Bis zur ersten gültigen Konfiguration von thermoctl bietet die Bridge für die beim Start eingelesenen Räume nur Thermostate an. Danach gilt die zuletzt übernommene Freigabe auch nach einem Neustart. Fehlt ein Raum darin, etwa nach seiner Löschung in thermoctl, entfernt die Bridge seine Geräte.

Für einen virtuellen Fensterkontakt braucht der Raum einen zugeordneten Temperaturfühler und die aktive Temperatursturz-Erkennung. Ein zugeordneter echter Fensterkontakt hat Vorrang.

Die Freigaben wirken zur Laufzeit. Die Kopplungen, die Matter-Endpunktnummern und die Identitäten bleiben beim Aus- und Wiedereinschalten erhalten. Je Raum wird jede Funktion als eigenes Gerät angeboten. Der Thermostat trägt den Raumnamen, weitere Geräte tragen ihn als Präfix, etwa „Bad Fenster“ und „Bad Boost“. Die Bridge kürzt bei Bedarf das Präfix auf insgesamt 32 UTF-8-Bytes einschließlich Suffix. „Außentemperatur“ und „Regelung nur zur Probe“ gehören zur Anlage. Räume und Zubehör ordnet der Nutzer in Apple Home zu. Ob die App die Namen und Zuordnungen nach erneutem Einblenden automatisch übernimmt, ist nicht an echtem Gerät geprüft.

## Abgleich mit MQTT und Home Assistant

Die Tabelle umfasst die MQTT-Discovery aus [`_discovery_messages`](../thermoctl/services/publishing.py) sowie die beiden Anlagen-Entitäten. Die Spalte „Home Assistant“ beschreibt den Import **über Matter**. Für Home Assistant über MQTT gilt weiterhin die vollständige [MQTT-Integration](mqtt.md).

„Unterstützt“ heißt, dass die Plattform den Gerätetyp dokumentiert bzw. der Home-Assistant-Code ihn abbildet. „Eingeschränkt“ kennzeichnet eine Abweichung von der MQTT-Funktion oder ihrer Darstellung. „Nicht möglich“ heißt hier, dass die Bridge keine semantisch passende Matter-Funktion für diese Plattform anbietet. Sämtliche Darstellungen dieser Bridge in den drei Plattformen sind **nicht an echtem Gerät geprüft**, ebenso das Aktualisieren der Geräteliste im laufenden Betrieb. Der virtuelle Matter-Controller prüft Geräteliste sowie Attribut- und Befehlsverhalten. [Apple-Gerätetypen](https://support.apple.com/de-at/102135), [Google-Gerätetypen](https://developers.home.google.com/matter/supported-devices), [Home Assistant Matter](https://www.home-assistant.io/integrations/matter/), [HA-Thermostat](https://github.com/home-assistant/core/blob/dev/homeassistant/components/matter/climate.py), [HA-Kontaktsensor](https://github.com/home-assistant/core/blob/dev/homeassistant/components/matter/binary_sensor.py), [HA-Temperatursensor](https://github.com/home-assistant/core/blob/dev/homeassistant/components/matter/sensor.py), [HA-Steckdose](https://github.com/home-assistant/core/blob/dev/homeassistant/components/matter/switch.py)

| MQTT-Entität oder Bestandteil | Matter-Gerät / Cluster | Apple Home | Home Assistant | Google Home | Bedeutung und weitere Zugänge |
| --- | --- | --- | --- | --- | --- |
| Raumregelung (`climate`) | Thermostat / Thermostat | eingeschränkt · Thermostat | eingeschränkt · `climate` | eingeschränkt · Thermostat | Ist-/Solltemperatur, Heizbedarf, Aus und Heizen. Heizen setzt thermoctl auf Automatik. Das Matter-Sollwertrad legt eine befristete Übersteuerung an. Das MQTT-Sollwertrad ändert den Modus-Sollwert, sofern gerade ein Modus wirksam ist. Ist eine feste Übersteuerung wirksam, passt MQTT deren Zieltemperatur an. MQTT bietet Automatik und Manuell getrennt. Zeitpläne sind über PWA und REST konfigurierbar, dauerhafte Modus-Sollwerte zusätzlich über MQTT. |
| Raumtemperatur (Istwert aus `climate`) | Temperature Sensor / Temperature Measurement | unterstützt · Temperatursensor | unterstützt · Temperatursensor | unterstützt · Temperatursensor | Optionaler eigener Lesewert aus `state/current_temperature`. |
| Nächste Schaltung vorziehen (`button`) | On/Off Plug-in Unit / On/Off | eingeschränkt · Steckdose | eingeschränkt · `switch` (Steckdose) | eingeschränkt · Steckdose | Ein startet Boost bei inaktiver Übersteuerung und übernimmt den nächsten Planwert bis zur nächsten Schaltung. MQTT bietet eine eigene Taste. |
| Übersteuerung beenden (`button`) | Derselbe On/Off-Endpunkt | eingeschränkt · Aus | eingeschränkt · Aus | eingeschränkt · Aus | Aus beendet die aktuell laufende Übersteuerung wie der MQTT-Befehl `cancel_override`. |
| Übersteuerung aktiv (`binary_sensor`) | Derselbe On/Off-Endpunkt | eingeschränkt · Schalterzustand | eingeschränkt · Schalterzustand | eingeschränkt · Schalterzustand | Ein zeigt jede von thermoctl gemeldete laufende Übersteuerung an, auch eine über das Sollwertrad gesetzte. Es gibt keinen zusätzlichen Diagnosesensor. |
| Fenster vermutlich offen (Temperatur) (`binary_sensor`) | Contact Sensor / Boolean State | unterstützt · Kontakt | unterstützt · binärer Kontaktsensor | unterstützt · Kontakt | Virtueller Fensterkontakt aus `state/window_open_by_temperature`. Das ist die aus der Raumtemperatur abgeleitete Erkennung. |
| Sensorstörung (`binary_sensor`) | Contact Sensor / Boolean State | eingeschränkt · Kontakt offen | eingeschränkt · binärer Kontaktsensor | eingeschränkt · Kontakt offen | Offen zeigt Störung, geschlossen Entwarnung. Details bleiben über PWA und MQTT verfügbar. |
| Fensteralarm (`binary_sensor`) | Contact Sensor / Boolean State | eingeschränkt · Kontakt offen | eingeschränkt · binärer Kontaktsensor | eingeschränkt · Kontakt offen | Offen zeigt den Alarm an. Der Alarm und der virtuelle Fensterkontakt haben verschiedene Quellen. Details bleiben über PWA und MQTT verfügbar. |
| Letzte Schaltung (`sensor`, Zeitstempel) | — | nicht möglich | nicht möglich | nicht möglich | MQTT `state/last_switch` meldet den letzten Wechsel der berechneten Heizanforderung. Die Aktorbefehle stehen im PWA-Schaltprotokoll und unter REST `/api/v1/device-commands`. |
| Nächster Moduswechsel (`sensor`, Zeitstempel) | — | nicht möglich | nicht möglich | nicht möglich | Gleiches Zeitstempelformat. MQTT `state/next_switch` und PWA-Wochenplan. |
| Sollwert je konfiguriertem Modus (`number`) | — | nicht möglich | nicht möglich | nicht möglich | Das Thermostat-Rad hat einen wirksamen Sollwert und kann keine beliebige Anzahl benannter Modus-Sollwerte abbilden. PWA-Sollwerte, MQTT `state/mode/<id>` und `command/mode/<id>` oder REST `/api/v1/zones/{id}/setpoints`. |
| Außentemperatur (`sensor`, Anlage) | Temperature Sensor / Temperature Measurement | unterstützt · Temperatursensor | unterstützt · Temperatursensor | unterstützt · Temperatursensor | Ein Lesewert für die gesamte Anlage. |
| Regelung eingeschaltet (`binary_sensor`, Anlage) | Contact Sensor / Boolean State | eingeschränkt · Kontakt offen bei nur zur Probe | eingeschränkt · binärer Kontaktsensor | eingeschränkt · Kontakt offen bei nur zur Probe | „Regelung nur zur Probe“ ist eine reine Anzeige und kann die Anlage nicht schalten. Schaltfreigabe über die PWA oder REST `/api/v1/control/armed`. |
| Textattribute der Sensorstörung und des Fensteralarms (Bestandteile der `binary_sensor`) | — | nicht möglich | nicht möglich | nicht möglich | Der Kontaktsensor hat keinen passenden Nutzdatenkanal für Titel, Schwere oder Meldungstext. MQTT `state/sensor_fault/attributes` bzw. `state/window_alarm/attributes` und PWA-Betriebsübersicht. |
| Abwesenheit / Urlaub (keine eigene MQTT-Entität) | — | nicht möglich | nicht möglich | nicht möglich | Diese Funktion umfasst mehrere Räume, einen Absenkwert und ein Enddatum. Sie lässt sich in der PWA unter Abwesenheit verwalten. Der allgemeine MQTT-Übersteuerungsstatus enthält kein eigenes Abwesenheitsmerkmal. |

Es gibt in dieser Discovery keine eigenständigen `switch`-, `select`- oder `text`-Entitäten und keinen Feuchtesensor. Der MQTT-Textwert `state/sensor_state` ist ein zusätzliches State-Topic ohne eigene Discovery-Entität. Den Sensorstatus zeigt auch die PWA, und REST liefert ihn unter `/api/v1/zones/{id}/state`.

Der virtuelle Fensterkontakt zeigt den Verdacht ab dem erkannten
Temperatursturz. Er kann bei einem Fühlerausfall bis zur Erholung oder Höchstdauer
offen bleiben. Für die Regelung braucht der Kontakt eine verwertbare
Raumtemperatur und die abgelaufene Abschaltverzögerung.

### Regelparameter (`number`)

Für die folgenden Reglerparameter hat die Bridge in allen drei Plattformen **keinen** passenden Matter-Gerätetyp oder Cluster. Level Control ist z. B. für Gerätestufen wie Dimmen gedacht und bildet die fachlichen Einheiten, Wertebereiche und Konfigurationssemantik von thermoctl nicht ab. Auch die als `0` oder `1` veröffentlichten Vorgaben gehören zu dieser Reglerkonfiguration. Alle Zeilen bleiben über die Raum-/Reglereinstellungen der PWA, MQTT `state/parameter/<name>` und `command/parameter/<name>` sowie REST `/api/v1/zones/{id}/parameters` verfügbar.

| MQTT-`number` | Matter-Gerät / Cluster | Apple Home | Home Assistant | Google Home |
| --- | --- | --- | --- | --- |
| Hysterese (`hysteresis_k`) | — | nicht möglich | nicht möglich | nicht möglich |
| Mindest-Einschaltdauer (`min_on_seconds`) | — | nicht möglich | nicht möglich | nicht möglich |
| Mindest-Ausschaltdauer (`min_off_seconds`) | — | nicht möglich | nicht möglich | nicht möglich |
| Sensorausfall nach (`sensor_timeout_seconds`) | — | nicht möglich | nicht möglich | nicht möglich |
| Sensorabgleich (`temperature_offset_k`) | — | nicht möglich | nicht möglich | nicht möglich |
| Nachlauf nach Fensterschluss (`window_resume_delay_seconds`) | — | nicht möglich | nicht möglich | nicht möglich |
| Obergrenze Sonnenabsenkung (`solar_setback_max_k`) | — | nicht möglich | nicht möglich | nicht möglich |
| Ventilschutz eingeschaltet (`valve_protection_enabled`) | — | nicht möglich | nicht möglich | nicht möglich |
| Ventilschutz-Abstand (`valve_protection_interval_days`) | — | nicht möglich | nicht möglich | nicht möglich |
| Ventilschutz-Dauer (`valve_protection_duration_minutes`) | — | nicht möglich | nicht möglich | nicht möglich |
| PI-Regelung (Beta) eingeschaltet (`pi_enabled`) | — | nicht möglich | nicht möglich | nicht möglich |
| PI-Verstärkung Kp (Beta) (`pi_gain_per_k`) | — | nicht möglich | nicht möglich | nicht möglich |
| PI-Nachstellzeit Ti (Beta) (`pi_integral_time_minutes`) | — | nicht möglich | nicht möglich | nicht möglich |
| PI-Mindest-Einschaltdauer (Beta) (`pi_min_on_seconds`) | — | nicht möglich | nicht möglich | nicht möglich |
| PI-Mindest-Ausschaltdauer (Beta) (`pi_min_off_seconds`) | — | nicht möglich | nicht möglich | nicht möglich |
| PI-Abbau bei Überschuss (Beta) (`pi_surplus_decay_factor`) | — | nicht möglich | nicht möglich | nicht möglich |
| PI-Integraltrennung (Beta) (`pi_integral_separation_k`) | — | nicht möglich | nicht möglich | nicht möglich |
| PI-Vorsteuerung Außentemperatur (Beta) eingeschaltet (`pi_feedforward_enabled`) | — | nicht möglich | nicht möglich | nicht möglich |
| PI-Impulsschutz eingeschaltet (`pi_pulse_guard_enabled`) | — | nicht möglich | nicht möglich | nicht möglich |
| PI-Vorsteuerung Faktor (Beta) (`pi_feedforward_gain`) | — | nicht möglich | nicht möglich | nicht möglich |
| PI-Vorsteuerung Glättung (Beta) (`pi_feedforward_smoothing_hours`) | — | nicht möglich | nicht möglich | nicht möglich |

## Geräteprüfung in Apple Home

Die folgenden Schritte in einer **separaten Test-thermoctl-Installation** mit eigenem Test-Broker und Test-Home ausführen. Die Anlage bleibt dabei im bisherigen Betrieb. iOS- und Hub-Version, Verhalten der Kacheln und etwaige Abweichungen festhalten.

1. Zwei Testräume mit unterschiedlichen Istwerten und Zeitplänen anlegen. Matter und MQTT einschalten. Unter „Verbindungen“ die PWA-Vorgaben und die Liste der angebotenen Geräte prüfen.
2. Die Bridge über den QR-Code mit dem iPhone koppeln. Die Anzeige für die Test-Hersteller-ID dokumentieren. Die Geräte den beiden Räumen zuordnen und Namen, Kontakt- und Temperatursymbole prüfen.
3. Bei einem Raum erst auf Aus, dann auf Heizen wechseln. In thermoctl müssen `off` und danach `auto` erscheinen, ohne neue Übersteuerung. Das Rad verstellen und prüfen, dass genau eine befristete Übersteuerung entsteht und die dauerhaften Planwerte gleich bleiben. Den anderen Raum mitprüfen.
4. Boost und den separaten Temperatursensor für einen Raum per PWA freigeben. Prüfen, ob das iPhone sie bei bestehender Kopplung findet. Bei einem Raum mit Zeitplan und ohne laufende Übersteuerung Boost einmal und danach mehrfach schnell hintereinander einschalten. thermoctl soll genau eine Übersteuerung bis zur nächsten Schaltung anlegen. Ausschalten muss die laufende Übersteuerung beenden. Bei einem Raum ohne Zeitplan soll thermoctl Boost ablehnen und die Anzeige wieder auf Aus gehen.
5. Den virtuellen Fensterkontakt öffnen und schließen. In den Testdaten unabhängig davon Sensorstörung und Fensteralarm auslösen und aufheben. Die Kontakte sollen jeweils separat wechseln. Außentemperatur und „Regelung nur zur Probe“ mit den Testwerten abgleichen.
6. Jede Funktion einschließlich Thermostat in der PWA aus- und wieder einschalten. Geräteliste, Reaktionszeit und eine mögliche Wiederherstellung der bisherigen Raumzuordnung bzw. Automationen festhalten. Dieselbe Kennung muss wieder erscheinen. Die Bridge muss gekoppelt bleiben.
7. Den Test-Broker trennen und wieder verbinden. Prüfen, dass Sensoren ohne frische Werte unerreichbar werden, fehlende Temperaturen leer bleiben und Boost unerreichbar keinen Befehl auslöst. Nach einem frischen Regelzyklus müssen die Zustände wieder nutzbar sein. Einen Neustart mit demselben Matter-Speicher prüfen. Kopplung und Geräteauswahl müssen erhalten bleiben.
8. In Apple Home bei der Bridge und bei mindestens einem Thermostat und einem weiteren Gerät die Geräteangaben öffnen. Hersteller, Modell, Seriennummer und Firmware, soweit angezeigt, fotografieren und mit den [Herkunftsangaben](../matter-bridge/README.md#herkunftsangaben) vergleichen. Bei einer schon vor dem Update gekoppelten Bridge nicht neu koppeln und festhalten, ob die neuen Werte erscheinen.
9. Optional Home Assistant oder Google Home als zweiten Controller koppeln. Gerätetypen, Werte und Laufzeitänderungen separat protokollieren. Für Google Home gelten die Regeln für die Matter-Test-VID.
