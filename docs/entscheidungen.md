# Entscheidungen

Kurze ADRs: Datum, Entscheidung, Grund. Neue Einträge oben.

## 2026-12-04 · Erreichbarkeit der MariaDB prüft der Datenpunkt einmal vorab mit Lesefrist

Entscheidung: `mariadb_restore_pending` (erster Datenbankkontakt) liest mit 10 s Frist;
`database_lock` ruft es vor dem Sperren auf. Keine Lesefrist für Sperre, Dump und Einspielen.
Grund: `GET_LOCK` und große Ladevorgänge warten absichtlich länger. Ein Server, der erst
danach verstummt, bleibt damit unbegrenzt.

## 2026-12-04 · Reine Protokollfunktionen liegen in der Domäne, nicht in `integrations`

Entscheidung: MQTT-Topics (`domain/mqtt_topics.py`) und Gerätepayloads
(`domain/device_payloads.py`) liegen in der Domäne; `integrations` importiert sie von dort.
Ein Test verbietet der Domäne Importe aus `integrations`, `services` und den Adaptern.
Grund: Die Domäne zeigt den echten Draht (Homebridge-Seite, Datenfluss) ohne zweite Kopie und
zieht trotzdem nicht MQTT-Client und Meross-Sitzung mit (Entflechten L3, B8). Die
Anmeldemechanik (`auth.*`, B9) bleibt vorerst als benannte Ausnahme, weil ihr Zielort eine
eigene Entscheidung ist.

## 2026-12-04 · `GET /api/v1/health` deckt den ganzen thermoctl-Teil eines Heartbeats ab

Entscheidung: Batterie, Funk, stille Geräte und offene Störungen stehen mit in
`/api/v1/health`; der Agent braucht nur `health.read`, nicht `device.read` oder `zone.read`.
Grund: Fleet-Spezifikation Abschnitt 10 sah dafür die vorhandenen Endpunkte vor; die
brauchen aber `device.read` und geben Gerätenamen und Räume mit aus.

## 2026-12-04 · `health.read` ist anlagenweit und in keinem Token-Preset

Entscheidung: neues Recht, an Gruppen mit anlagenweitem `setting.manage` vergeben; die
Presets Read-only und Read-write bleiben unverändert.
Grund: Das Überwachungs-Token soll genau dieses eine Recht tragen und bewusst
zusammengestellt werden.
