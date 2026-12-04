# Entscheidungen

Kurze ADRs: Datum, Entscheidung, Grund. Neue Einträge oben.

## 2026-12-04 · Erreichbarkeit der MariaDB prüft der Datenpunkt einmal vorab mit Lesefrist

Entscheidung: `mariadb_restore_pending` (erster Datenbankkontakt) liest mit 10 s Frist;
`database_lock` ruft es vor dem Sperren auf. Keine Lesefrist für Sperre, Dump und Einspielen.
Grund: `GET_LOCK` und große Ladevorgänge warten absichtlich länger. Ein Server, der erst
danach verstummt, bleibt damit unbegrenzt.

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
