# Fixtures der Zigbee-Netzkarte

Diese Dateien sind **nachgebildet** nach dem dokumentierten Format der Zigbee2MQTT-Antwort
`<basis>/bridge/response/networkmap` (Typ `raw`). Sie sind **keine Aufzeichnung** aus einer
echten Anlage; Adressen und Namen sind erfunden.

- `healthy.json` – Koordinator, 2 Router, 4 Endgeräte, beide Richtungen teils gemeldet
- `weak_and_orphaned.json` – ein Endgerät mit schwacher Verbindung, ein Knoten ohne Verbindung
- `error.json` – Fehlerantwort (`status: error`)
- `broken.json` – fehlende und kaputte Felder (tolerantes Parsen)
