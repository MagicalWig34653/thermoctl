# Fixtures der Zigbee-Netzkarte

Diese Dateien sind **nachgebildet** nach dem dokumentierten Format der Zigbee2MQTT-Antwort
`<basis>/bridge/response/networkmap` (Typ `raw`). Sie sind **keine Aufzeichnung** aus einer
echten Anlage; Adressen und Namen sind erfunden.

- `gesund.json` – Koordinator, 2 Router, 4 Endgeräte, beide Richtungen teils gemeldet
- `schwach_und_verwaist.json` – ein Endgerät mit schwacher Verbindung, ein Knoten ohne Verbindung
- `fehler.json` – Fehlerantwort (`status: error`)
- `defekt.json` – fehlende und kaputte Felder (tolerantes Parsen)
