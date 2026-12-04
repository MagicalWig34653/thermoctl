# Entscheidungen

Kurze ADRs: Datum, Entscheidung, Grund. Neue Einträge oben.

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
