# Entscheidungen

Kurze ADRs: Datum, Entscheidung, Grund. Neue Einträge oben.

## 2026-12-04 · Ein SQLite-Profil für alle Dateidatenbanken, WAL-Grenze statt TRUNCATE-Takt

Entscheidung: Das Gateway-Profil (`SQLITE_PROFILE` in `db/engine.py`: Seitengröße 4096, WAL,
`synchronous=FULL`, `wal_autocheckpoint=1000`, `journal_size_limit` 4 MiB) gilt für jede
SQLite-Datei, nicht nur auf dem Gateway; kein Schalter. Statt eines periodischen
`wal_checkpoint(TRUNCATE)` begrenzt `journal_size_limit` die WAL-Datei nach jedem Checkpoint.
`quick_check` läuft nur mit aktivem Prüfanschluss (dort gibt es einen Probestart), einmal je
Start im Hintergrund; ein gesperrtes Ergebnis wird wiederholt, ein Befund nie bestätigt.
Grund: Die Werte entsprechen der Bibliotheksvorgabe bis auf die WAL-Grenze, ein zweites Profil
wäre ein toter Pfad. Die Grenze braucht keine eigene Aufgabe in der Schleife. 4096 ist die
Schreibeinheit der eMMC und schon SQLite-Vorgabe, bestehende Dateien bleiben unverändert.

## 2026-12-04 · „Temperaturen je Modus“: ein Speichern für den Block, „Entfernen“ als Link

Entscheidung: Die Karte auf der Raumseite hat einen Speichern-Knopf für alle Modi. Er prüft
zuerst alle geänderten Felder und sendet nichts, solange eines ungültig ist; danach gehen die
geänderten Werte nacheinander über den bestehenden Endpunkt je Modus. „Entfernen“ wirkt
weiter sofort je Modus, als Link-Knopf ohne Fläche.
Grund: Vier gleichrangige Speichern-Knöpfe (deaktiviert grau) wirkten unruhig (Karte 9FE0676D,
Linos Vorschlag). Kein Sammel-Endpunkt, damit Rechte und Prüfung je Modus an einer Stelle bleiben.

## 2026-12-04 · Anlagenstatus im Standardlayout ganze Breite

Entscheidung: Im Standardlayout der Übersicht hat die Kachel „Anlagenstatus“ die Breite 12;
ab etwa 670 px Kachelbreite stehen ihre drei Zustände nebeneinander. In der Galerie bleibt
die Vorgabe halbe Breite.
Grund: Die vier Kennzahlen füllen schon eine Zeile; halb breit stand die Kachel allein mit
leerer Hälfte daneben (Karte E412DA46).

## 2026-12-04 · Anzeigewerte (SNZB-02UL) laufen über den Schreibkanal des Bediengeräts

Entscheidung: Eine Linie zu einer Anzeige-Eigenschaft (`remote_temperature`) speichert einen
`ControllerChannel` (write) und gibt dem Gerät bei Bedarf die Rolle `controller`; kein neuer
Datentyp, keine Migration. `remote_sensors_state: enable` geht mit jedem Wert mit, sofern kein
eigener Kanal den Schalter setzt. Als Quittung gilt das Echo im Gerätezustand; fehlt es beim
nächsten Melden, wird erneut geschickt (höchstens alle 60 s, nur der Leader).
Grund: Der Bediengeräte-Weg schreibt schon Werte auf Geräte und ist gegen Aktoren gesichert
(`may_be_written`); eine zweite Schreiblogik wäre doppelt. Ein Schlafgerät verpasst den
einmaligen Versand; Wiederholen beim Melden erreicht es, ohne Befehle aufzustauen.
Nicht umgesetzt: `remote_humidity` (bräuchte eine Kanalart und Migration) und externes
Zigbee2MQTT (nimmt von thermoctl bewusst nur Schaltbefehle an).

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
