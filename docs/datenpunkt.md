# Datenpunkt für Gateway-Updates

Der Watchdog ruft `thermoctl datenpunkt --ablage /data/datenpunkte` mit einem der
folgenden Unterbefehle auf. Der Prozess braucht Zugriff auf dieselbe
`THERMOCTL_DATABASE_URL` und auf die angegebenen Speicherpfade. Die Ablage
liegt auf dem persistenten Datenvolume und gehört dem Dienstkonto (Modus
0700). Sie enthält Datenbankinhalte und gegebenenfalls Netzwerkschlüssel.
Eine Wiederherstellung übernimmt Eigentümer, Gruppe und Modus der ersetzten
Datei bzw. des ersetzten Verzeichnisses. Darf das aufrufende Konto den
Eigentümer nicht setzen, bricht sie vor dem Ersetzen ab. Im Container für
den Einmalaufruf direkt `thermoctl` als Entrypoint verwenden, im
Arbeitsverzeichnis `/app`, damit die reguläre Startmigration erst nach der
Wiederherstellung läuft. Dort liegen auch `alembic.ini` und die Migrationen,
die die beiden Gründe `migration-…` brauchen.

## Vor dem Update sichern

**`erstellen` läuft aus dem neuen Abbild**, bevor dessen Migration startet. Aus
dem alten Abbild entsteht zwar ein gültiger Datenpunkt, aber kein Update-Fenster:
`--grund migration-nicht-rueckfallfaehig` lehnt ihn später ab.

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
   Der Datenpunkt ist erst nach vollständiger Prüfung und Ablage sichtbar. Zwei
   Datenpunkte bleiben erhalten: der neue und der von vor dem laufenden Update
   (siehe unten), sonst der zuletzt davor erstellte. Die Reihenfolge
   kommt aus einem Zähler im Manifest, nicht aus der Uhrzeit im Namen: Ein
   Gateway ohne RTC kann vor dem NTP-Abgleich eine zu frühe Zeit haben, der
   gerade erstellte Datenpunkt wird trotzdem nie wegrotiert. Vorab prüft der
   Befehl den freien Platz in der Ablage (Größe von DB und Funkspeichern plus
   64 MiB Reserve für den laufenden Dienst). Nach einem Stromausfall übrig
   gebliebene Staging-Verzeichnisse (`.datenpunkt-*` mit der Herkunftsmarke
   `.thermoctl-staging`) räumt jeder Lauf weg; andere Verzeichnisse bleiben. MariaDB-Dumps gelten erst mit ihrer Endzeile
   `-- Dump completed` als vollständig.
3. Der Watchdog merkt sich die zurückgegebene `datenpunkt`-Kennung, für die
   Gründe `migration-…` die in `vor_dem_update` (unten).
   `kopplung freigeben` hebt beim bestätigten Update oder nach beendetem
   Rückfall die Sperre auf und schließt das Update-Fenster (unten). Der Befehl
   öffnet selbst kein Funkfenster. Er liest dafür die Datenbankkonfiguration und
   endet bei MariaDB mit Code 1, solange der Server nicht erreichbar ist (die
   Sperre ist dann schon aufgehoben; Aufruf wiederholen). Nicht erreichbar ist
   auch ein Server, der die Verbindung annimmt und nicht antwortet: Die
   Vorprüfung gibt nach 10 s auf, ebenso bei `erstellen` und
   `wiederherstellen`.

Auf einem verwalteten Gateway nutzen alle Anlernaufrufe
`kopplung oeffnen --sekunden 60` mit derselben Ablage. Das Gateway muss die
Zigbee2MQTT-Weboberfläche deaktivieren und im Broker **Anfrage und Antwort**
begrenzen: Nur das Konto dieses Befehls schreibt
`<basis>/bridge/request/permit_join`, nur Zigbee2MQTT schreibt
`<basis>/bridge/response/permit_join`. Sonst umgehen andere Konten die Sperre
oder bestätigen ein Schließen, das nie stattfand. Eine geprüfte Vorlage für
Mosquitto liegt in [gateway-mosquitto.acl](gateway-mosquitto.acl); der Befehl
bekommt sein eigenes Konto über `THERMOCTL_MQTT_USERNAME`/`_PASSWORD`.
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

`--dienste-gestoppt` ist eine Zusage des Aufrufers: Webdienst, MCP-Server und
die betroffenen Funkdienste sind gestoppt. Bei SQLite prüft der Befehl sie
zusätzlich und bricht ab, bevor etwas ersetzt wird:

- Jeder Prozess dieser Version hält `<datei>.use-lock`, solange er die Datenbank
  öffnen kann. Läuft noch einer, verweigert die Wiederherstellung. Startet einer
  währenddessen (Dienst, MCP oder `alembic`), wartet er und öffnet danach die
  wiederhergestellte Datei; nach 60 s
  (`THERMOCTL_MIGRATION_LOCK_TIMEOUT_SECONDS`) bricht er ab.
- Ältere Versionen ohne diese Sperre erkennt der Befehl, wenn sie die Datei
  bereits offen haben (WAL-Modus, derselbe Kernel, kein Netzdateisystem). Ihr
  Containerstart wartet an der Migrationssperre. Einen direkt gestarteten alten
  Prozess **während** des Befehls erkennt er nicht: Das muss der Aufrufer
  verhindern.

Für die Funkdienste und MariaDB gilt allein die Zusage.

Bricht eine SQLite-Wiederherstellung mitten im Dateitausch ab, bleibt neben der
Datenbank `<datei>.restore-pending` liegen und die bisherige Datei an ihrem
Platz. Migration und jeder Start dieser Version verweigern dann; denselben
Aufruf wiederholen. Ältere Versionen kennen die Markierung nicht.

### Nach einem Rückfall auf die vorherige Version

Freigaben vor der Einführung dieses Befehls haben ihn nicht (und starten bei
unbekannten Argumenten den Dienst). Der Watchdog ruft die Wiederherstellung
deshalb **immer aus dem Abbild auf, das den Datenpunkt erstellt hat** (der neue
Slot), als Einmal-Container ohne Entrypoint, während alle Dienste stehen, und
startet erst danach die alte Version:

```sh
docker run --rm --volumes-from thermoctl --entrypoint thermoctl \
  ${NETZ_DES_DIENSTES:+--network "$NETZ_DES_DIENSTES"} \
  -e THERMOCTL_DATABASE_URL -e THERMOCTL_SECRET_KEY "$NEUES_ABBILD" \
  datenpunkt --ablage /data/datenpunkte wiederherstellen KENNUNG \
  --grund migration-fehlgeschlagen --dienste-gestoppt
```

`--network` braucht nur MariaDB (derselbe Server wie beim Dienst). Die alte
Version startet der Watchdog **nur nach Exitcode 0**. Läuft der Einmal-Container
als root, gehören die von ihm angelegten Dateien danach wieder dem Eigentümer
der Ablage bzw. des Speichers.

Bricht der Tausch eines Funkspeicherverzeichnisses ab, kann es fehlen und neben
ihm bleibt `<verzeichnis>.restore-pending` liegen (der Tausch ist nicht atomar).
Solange die Marke da ist, startet der Container die Matter-Bridge nicht, und
`erstellen` sichert diesen Speicher nicht; der ersetzte Stand daneben wird auch
bei `kopplung freigeben` nicht verworfen. Denselben Aufruf wiederholen. War das
Verzeichnis dabei schon weg, gehört das neue danach dem Eigentümer des
übergeordneten Verzeichnisses: bei eigenem Dienstkonto Eigentümer prüfen. Ein
**eigenständiges Zigbee2MQTT kennt die Marke nicht**: Der Watchdog startet es nur
nach Exitcode 0, sonst legt es ein neues, leeres Netz an.

Ab dieser Version startet der Dienst nur mit `thermoctl` oder `thermoctl serve`.
Unbekannte Befehle, Optionen und zusätzliche Argumente (auch an `matter-zones`)
enden mit Code 2.

Bei einer nachgewiesenen DB-Beschädigung `--grund db-beschaedigt` verwenden.
SQLite prüft die vorhandene Datei dabei erneut. Bei einem beschädigten
Funkspeicher den betroffenen Dienst anhalten und gezielt beispielsweise
`--grund rollback --beschaedigt z2m --z2m /data/zigbee2mqtt --dienste-gestoppt`
angeben. Für Matter lautet der Wert `matter` mit `--matter PFAD`. Die
Beschädigungsdiagnose bei MariaDB und den Funkdiensten kommt von der Instanz,
die den Wiederherstellungsbefehl auslöst. Die Ausgabe nennt die ersetzten
Komponenten und in `verlustminuten` das Zeitfenster seit Beginn der Sicherung.
Wie viele Änderungen in dieser Zeit geschrieben wurden, hängt vom Betrieb ab.
`zeitbasis` sagt, woher die Zahl kommt: `laufzeit` (seit dem Start gemessen,
gleicher Boot), `uhr` (Wanduhr, nach einem Neustart; kann zu hoch sein, wenn
NTP die Uhr nach dem Sichern vorgestellt hat) oder `unbekannt`. Bei
`unbekannt` liegt der Datenpunkt laut Uhr in der Zukunft, und
`verlustminuten` ist `null` statt einer erfundenen Null.

`--grund migration-fehlgeschlagen` wird nur ausgeführt, wenn die DB nicht auf
dem Migrationsstand (`head`) des aufrufenden Codes steht, SQLite eine
Beschädigung meldet oder ein MariaDB-Einspielen unvollständig geblieben ist
(dessen Wiederholung lehnt der Befehl also nie ab, auch wenn die
Versionstabelle schon wieder auf `head` steht).

### Gelungene, aber nicht rückfallfähige Migration

Hat die neue Version eine mit `n_minus_1_ausnahme` gekennzeichnete Migration
**erfolgreich** ausgeführt und scheitert der Probestart danach noch **im
Beobachtungsfenster**, ruft der Watchdog denselben Einmal-Container mit
`--grund migration-nicht-rueckfallfaehig` auf. Der Befehl nimmt dafür **nur den
Datenpunkt von vor dem Update** und spielt ihn nur zurück, wenn zwischen dessen
Migrationsstand (Feld `revision` im Manifest) und dem der DB eine so
gekennzeichnete Migration liegt oder ein früherer Versuch dieser
Wiederherstellung unvollständig blieb. Steht die DB schon wieder auf diesem
Stand (Wiederholung, verlorener Exitcode), endet er mit 0, ohne sie anzufassen.
**Das Beobachtungsfenster prüft er nicht**: Wer den Grund angibt, sagt zu, dass
es noch läuft; alle Daten seit dem Datenpunkt gehen verloren (`verlustminuten`).

Welcher Punkt der „von vor dem Update“ ist, hält `erstellen` in der Ablage fest
(`update-fenster.json`) und nennt ihn in der Ausgabe als `vor_dem_update` (sonst
`null`): den ersten Punkt, den ein Code (`head`) aufnimmt, solange die DB noch
nicht auf diesem `head` steht. **Diese Kennung merkt sich der Watchdog für beide
Gründe `migration-…`.** Spätere Punkte lösen sie nicht ab, auch nicht bei
unverändertem Migrationsstand (auf MariaDB kann dahinter schon ein halb
geändertes Schema liegen), und die Rotation löscht den Punkt nicht. Beide Gründe
lehnen jeden anderen Punkt mit Code 1 ab und nennen den richtigen. Ohne Wirkung
auf die DB endet `migration-nicht-rueckfallfaehig` nur dann mit 0, wenn genau
dieser Punkt schon zurückgespielt wurde; der unveränderte Migrationsstand allein
genügt nicht. Neu festgehalten wird erst nach `kopplung freigeben`, bei anderem
`head` oder nachdem eine der beiden Migrations-Wiederherstellungen genau den
festgehaltenen Punkt zurückgespielt hat.
Die Marke dafür wird geschrieben, solange die Wiederherstellung noch als offen
gilt: Ein Abbruch dazwischen lässt denselben Aufruf wiederholbar. Während eines
offenen Datenbanktauschs (SQLite wie MariaDB) lehnt `erstellen` ab.

Deshalb ruft der Watchdog `kopplung freigeben` **nach jeder Bestätigung und nach
jedem abgeschlossenen Rückfall** auf, auch ohne Funkspeicher. Das schließt das
Fenster; danach lehnt der Grund ab. Solange eine Wiederherstellung unvollständig
ist, gibt der Befehl nur die Kopplung frei: Das Fenster bleibt offen, und der
ersetzte Stand (bei MariaDB der Dump) bleibt erhalten. Unterbleibt der Aufruf
nach einem Rückfall ohne Wiederherstellung, gilt bei gleichem `head` weiter der
ältere Punkt; ein neuerer wird abgelehnt, nie still zurückgespielt. Ist
`update-fenster.json` beschädigt, enden `erstellen` und beide
Migrations-Gründe mit Code 1; `kopplung freigeben` verwirft die Datei. Welcher
Punkt vor dem Update lag, ist dann von Hand zu entscheiden.

Bekannte Grenze: Wird `db-beschaedigt` nach vollem Erfolg wiederholt, endet der
Befehl mit Code 1 („keine Beschädigung“), die Datenbank bleibt unversehrt.

Liegt ein ersetzter Stand in einem Verzeichnis, in dem das Dienstkonto nicht
löschen darf (etwa ein Funkspeicher eines root-Dienstes), bleibt er in
`vorheriger_stand` stehen, bis ein Lauf mit den Rechten ihn entfernt.

Der ersetzte Stand geht nicht verloren. SQLite-Datei und Funkspeicher wandern
in ein Verzeichnis `.vor-wiederherstellung-*` neben dem Ziel, bei MariaDB
entsteht vorher ein Dump in der Ablage. Die Ausgabe nennt diese Orte in
`vorheriger_stand`. Sie werden beim nächsten erfolgreichen `erstellen` oder
bei `kopplung freigeben` verworfen (nicht bei unvollständiger
Wiederherstellung). Bis dahin lässt sich eine fälschlich
ausgelöste Wiederherstellung von Hand zurücknehmen.

MariaDB benötigt die Clients `mariadb-dump` und `mariadb` (im thermoctl-Abbild
enthalten). Ohne `ssl_*`-Optionen in der URL verbinden sie sich wie die
Anwendung ohne TLS. Die Wiederherstellung ersetzt den Inhalt des eigenen
Anwendungsschemas vollständig, einschließlich Tabellen aus einem abgebrochenen
Update. Dafür braucht das Konto Rechte zum Anlegen und Löschen von Tabellen und
Views in diesem Schema. MariaDB-DDL führt implizite Commits aus, das Einspielen
ist deshalb nicht eine Transaktion. Bevor etwas gelöscht wird, legt der Befehl
die Tabelle `datenpunkt_wiederherstellung_offen` an und entfernt sie erst nach
vollständigem Einspielen. Solange sie existiert, verweigern Alembic (also auch
der Containerstart) und der Dienststart die Arbeit, und `erstellen` lehnt ab.
Ein abgebrochenes Einspielen führt so nie zu einer Neumigration auf ein leeres
Schema. Nach Behebung des Fehlers mit derselben Kennung wiederholen.
