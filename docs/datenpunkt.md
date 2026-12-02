# Datenpunkt für Gateway-Updates

Der Watchdog ruft `thermoctl datenpunkt --ablage /data/datenpunkte` mit einem der
folgenden Unterbefehle auf. Der Prozess braucht Zugriff auf dieselbe
`THERMOCTL_DATABASE_URL` und auf die angegebenen Speicherpfade. Die Ablage
liegt auf dem persistenten Datenvolume und gehört dem Dienstkonto (Modus
0700). Sie enthält Datenbankinhalte und gegebenenfalls Netzwerkschlüssel.
Für Dateiwiederherstellungen das Konto verwenden, dem der jeweilige
Dienstspeicher gehören soll. Im Container für den Einmalaufruf direkt
`thermoctl` als Entrypoint verwenden, damit die reguläre Startmigration
erst nach der Wiederherstellung läuft.

## Vor dem Update sichern

1. `kopplung sperren` setzt den persistenten Schalter. Bei konfiguriertem
   `THERMOCTL_MQTT_HOST` schließt der Befehl ein offenes Zigbee2MQTT-Kopplungsfenster
   und wartet auf die Bestätigung. Bei fehlender Bestätigung bleibt die Sperre
   gesetzt. Der Watchdog wiederholt in diesem Fall das Schließen oder bricht
   das Update ab. Bei bewusst offline verwalteten Koordinatoren muss die
   verantwortliche Instanz das Funkfenster vorher schließen.
2. Für die Funkspeicher die betreffenden Dienste sauber anhalten, um
   zusammengehörige Dateien im selben Zustand zu erfassen. Beispiel:

   ```sh
   thermoctl datenpunkt --ablage /data/datenpunkte erstellen \
     --z2m /data/zigbee2mqtt --matter /data/matter-bridge --funkspeicher-gestoppt
   ```

   Optionale Pfade weglassen, wenn die betreffende Integration fehlt. Bei
   einer reinen DB-Sicherung kann thermoctl während des Befehls weiterschreiben.
   SQLite nutzt seine Online-Backup-API und prüft die eigenständige Kopie mit
   `PRAGMA integrity_check`. MariaDB nutzt `mariadb-dump --single-transaction`
   für das InnoDB-Anwendungsschema. Beide sichern unter der Migrationssperre.
   Der Datenpunkt ist erst nach vollständiger Prüfung und Ablage sichtbar. Die
   zwei neuesten Datenpunkte bleiben erhalten.
3. Der Watchdog merkt sich die zurückgegebene `datenpunkt`-Kennung.
   `kopplung freigeben` hebt beim bestätigten Update oder nach beendetem
   Rückfall die Sperre auf. Der Befehl öffnet selbst kein Funkfenster.

Auf einem verwalteten Gateway nutzen alle Anlernaufrufe
`kopplung oeffnen --sekunden 60` mit derselben Ablage. Das Gateway muss
die Zigbee2MQTT-Weboberfläche deaktivieren und den MQTT-Schreibzugriff auf
`<basis>/bridge/request/permit_join` auf das Dienstkonto dieses Befehls
begrenzen. Beide direkten Zugänge umgehen sonst die Kopplungssperre.
`kopplung status` meldet den lokalen Zustand als JSON.

## Nur im Fehlerfall wiederherstellen

Wenn eine N−1-kompatible Version beim Probestart scheitert, bleiben die
aktuellen Daten bestehen. `wiederherstellen KENNUNG --grund rollback` meldet
in diesem Fall eine leere Liste. Nach einer fehlgeschlagenen Migration
die betroffenen Dienste anhalten und Folgendes aufrufen:

```sh
thermoctl datenpunkt --ablage /data/datenpunkte wiederherstellen KENNUNG \
  --grund migration-fehlgeschlagen --dienste-gestoppt
```

Bei einer nachgewiesenen DB-Beschädigung `--grund db-beschaedigt` verwenden.
SQLite prüft die vorhandene Datei dabei erneut. Bei einem beschädigten
Funkspeicher den betroffenen Dienst anhalten und gezielt beispielsweise
`--grund rollback --beschaedigt z2m --z2m /data/zigbee2mqtt --dienste-gestoppt`
angeben. Für Matter lautet der Wert `matter` mit `--matter PFAD`. Die
Beschädigungsdiagnose bei MariaDB und den Funkdiensten kommt von der Instanz,
die den Wiederherstellungsbefehl auslöst. Die Ausgabe nennt die ersetzten
Komponenten und in `verlustminuten` das Zeitfenster seit Beginn der Sicherung.
Wie viele Änderungen in dieser Zeit geschrieben wurden, hängt vom Betrieb ab.

MariaDB benötigt die Clients `mariadb-dump` und `mariadb` (im thermoctl-Abbild
enthalten). Die Wiederherstellung ersetzt das eigene Anwendungsschema
vollständig, einschließlich Tabellen aus einem abgebrochenen Update. Dafür
braucht das Konto Berechtigungen zum Löschen und Anlegen dieses Schemas.
MariaDB-DDL führt implizite Commits aus. Schlägt das Einspielen fehl, Dienste
auch über einen Neustart hinweg gestoppt lassen und nach Behebung des Fehlers mit derselben Kennung wiederholen.
Der SQL-Dump bleibt erhalten.
