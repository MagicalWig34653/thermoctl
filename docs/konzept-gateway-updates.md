# Konzept für rollback-fähige Gateway-Updates

Planungsstand 3.12.2026 (Karte 0B05D15A). **Lino hat am 2.12.2026 alle vier Entscheidungen der Vorlage wie empfohlen getroffen** (Abschnitt „Entscheidungen“) und drei Punkte ergänzt: MCP für die Wartung, die Wahl der Datenbank für Edge-Geräte und eMMC-Verschleißwerte als Telemetrie in Fleet. **Auch die Fragen 5 bis 8 (Frage 3E1EBC05) und 9 bis 11 (Review 53967C93, 3.12.2026) sind entschieden.** Für Lino ist nichts mehr offen, vor dem Pilot steht noch die Datenschutzprüfung. **Die Pilothardware ist bestellt (Karte 4366C90C): ein Raspberry Pi Compute Module 5 mit 64 GB eMMC.** Das Dokument ist auf dieses Modul umgestellt, die frühere Frage „CM4 oder CM5“ ist beantwortet. Es gibt in diesem Dokument kein Deploy und keine Änderung an einem Gerät. Es vergleicht drei Wege, Updates auf dem Wohnungs-Gateway zurückzurollen, und empfiehlt einen. Die Umsetzung beginnt mit dem Spike auf dem gelieferten Muster (Karte BAC55EB3). Hardware und Mobilfunk stehen im [Wohnungs-Gateway-Konzept in thermoctl-fleet](https://github.com/MagicalWig34653/thermoctl-fleet/blob/main/docs/konzept-wohnungs-gateway.md), Fleet im [Fleet-Konzept](konzept-fleet.md), der Watchdog in [Rust-Konzept](konzept-rust.md).

## Kurzfassung und Empfehlung

**Zweistufig, mit einer gemeinsamen Datenregel.**

1. **Anwendungsupdates (häufig, 100–300 MB)** bleiben, was sie nach dem Fleet-Konzept schon sind: ein Austausch verifizierter Container-Revisionen durch den Watchdog. Die vorige Revision bleibt auf dem Gerät. Hier ist kein A/B-System nötig.
2. **Systemupdates (selten, Kernel, Firmware, Container-Laufzeit, Watchdog, Agent)** laufen als **A/B-Update mit RAUC** auf einem **schreibgeschützten Root-Dateisystem** und einer **gemeinsamen, beschreibbaren Datenpartition** (`/data`). Der Raspberry-Pi-Bootloader fällt per `tryboot` auf den alten Slot zurück, wenn der neue Stand nicht bestätigt wird.
3. **Datenregel für beide Stufen:** Jede Version muss mit dem Datenstand ihrer Vorgängerversion laufen (**N−1-Kompatibilität**, Expand/Contract), vor jeder Migration entsteht ein **Datenpunkt** (konsistente Kopie von DB, Zigbee-Daten und Matter-Speicher), und Zigbee-/Matter-Daten werden bei einem Rückfall **nicht** auf einen älteren Stand zurückgesetzt.

btrfs/ZFS-Snapshots und ein reines „read-only plus Datenpartition“ ohne zweiten Slot erfüllen die Anforderungen nicht (Begründung unten). Das Schreibschutz-und-Datenpartition-Prinzip bleibt trotzdem Baustein der Empfehlung.

**Entschieden und bestellt (2.12.2026): Compute Module 5 mit 64 GB eMMC (Artikel CM5102064, 2 GB RAM, WLAN) auf dem Trägerboard CM5-IO-WIRELESS-BASE.** Dazu bestellt: Sonoff Dongle Max als Zigbee-Koordinator, CR1220 für die Echtzeituhr, 12-V-Hutschienen-Netzteil, aktive Kühlung, zwei Antennen (WS-18574, RPICM4-A) und ein ESP32-LoRa-Entwicklungsboard für den wM-Bus-Test. **Ein LTE-Modul ist bewusst nicht bestellt.** Der Pilot hängt zunächst an Ethernet oder WLAN. Alles, was dieses Dokument zu LTE sagt (Datenvolumen, Fernzugang über Mobilfunk), gilt erst, wenn ein Modem hinzukommt.

Für A/B reichen 16 GB nur knapp, 32 GB waren die Mindestempfehlung der Rechnung unten. Die 64 GB geben zusätzlich Reserve für den Flash-Controller (mehr freie Blöcke senken die Schreibverstärkung, das ist eine allgemeine Eigenschaft von Flash und beim gelieferten Modul nicht gemessen). Das Hardware-Konzept nennt 32 GB als Referenz bei A/B. Der Pilot weicht davon bewusst nach oben ab.

**Bootloader-Pfad: RAUC mit `tryboot` auf dem CM5.** Belegt ist dieser Weg in den gefundenen Quellen für Pi 5 und CM5 (Bootlin, Community-Projekt, siehe Quellen). Das CM5 gehört zur selben Familie wie der Pi 5, **am gelieferten Modul ist er trotzdem nicht erprobt.** Der Spike auf dem Muster (Risiko R1) bestätigt ihn oder führt auf den Ausweichweg U-Boot. Ein CM4-Zweig wird nicht weiterverfolgt.

**Offene Punkte für den Spike am Muster:** Stand des Bootloaders (EEPROM) auf dem gelieferten Modul, Verhalten von `tryboot` bei Kaltstart und Stromunterbrechung, die Lebensdauerwerte der eMMC und das Verhalten von `fsync` (R9). Bis dahin ist die Empfehlung eine begründete Annahme, keine Messung.

**Weiter entschieden (Abschnitte weiter unten):**

- **Zwei getrennte MCP-Server.** `thermoctl-mcp` auf dem Gateway für Mieter und andere Konten, mit den eigenen Daten. `thermoctl-fleet-mcp` für die Wartung, befristet freigegeben, ohne sensible Daten und mit allem, was ein Techniker zum Reparieren braucht.
- **SQLite bleibt die Datenbank des Gateways**, mit festgelegter Härtung.
- **eMMC-Verschleißwerte gehören in die Telemetrie** und in die Fleet-Anzeige.
- **Eingeschränkte Shell über MCP auf allen Gateways** (Frage 9): ohne Root, eigene Freigabe, höchstens 1 Stunde. Damit gilt „SSH nur über USB-C“ (763F0B77) nicht mehr ausschließlich.
- **Stellprobe aus der Ferne** (Frage 10): ein Ausgang, höchstens 5 Minuten, die einzige Ausnahme von „keine Eingriffe in die Regelung über Fleet“.
- **Reparaturwerkzeuge schon im Pilot** (Frage 11), nicht erst nach einer Heizperiode.

## Anforderungen

Aus der Karte, ergänzt um das, was der Bestand erzwingt:

| # | Anforderung | Maßstab |
| --- | --- | --- |
| A1 | Update aus Fleet **und** lokal (Konsole, USB-Stick ohne Uplink) | Derselbe signierte Artefakttyp, derselbe Installationsweg. |
| A2 | Automatischer Rückfall, wenn thermoctl nach dem Update nicht gesund wird | Rückfallzeit ≤ 15 min ab dem ersten Start des neuen Stands, ohne menschliches Eingreifen. |
| A3 | Manueller Rollback über Konsole (Karte 14C1F65B) und Fleet | Ein Befehl, ein Schritt zurück, Wirkung nachvollziehbar im Audit. |
| A4 | Daten überstehen den Rollback konsistent: DB, Zigbee-Netz, Matter-Fabric | Kein Verlust von Zuordnungen, Plänen und Pairings. Datenverlust nur begrenzt und gemeldet. |
| A5 | eMMC-Verschleiß und Platz | Schreibmenge durch Updates vernachlässigbar gegenüber dem Betrieb. Passt auf die gewählte eMMC (Pilot: 64 GB) mit Reserve. Verschleißwerte sind in Fleet sichtbar. |
| A6 | Stromausfall in jeder Phase des Updates | Gerät bootet danach in einen lauffähigen, konsistenten Stand. Kein Eingriff vor Ort. |
| A7 | Regelung bleibt sicher (Grundsatz 7) | Lokale Regelung läuft nach dem Rückfall weiter, kein Update ohne bekannte Rückfallzeit. |
| A8 | Kein Update-Weg ohne Signatur | Fleet-Signatur plus Prüfung auf dem Gerät. |

## Die drei Varianten

### Variante 1: A/B-Slots mit automatischem Rückfall (RAUC, Mender, SWUpdate)

Zwei Root-Dateisysteme (und zwei kleine Boot-Partitionen), eine gemeinsame Datenpartition. Ein Update wird in den **inaktiven** Slot geschrieben, geprüft und erst dann als Boot-Ziel für einen Probestart eingetragen. Wird der neue Stand nicht als gut bestätigt, bootet das Gerät vom alten Slot.

| Werkzeug | Einordnung für thermoctl |
| --- | --- |
| **RAUC** (LGPL-2.1) | Reiner Update-Client mit signierten Bundles, Slot-Verwaltung und Bootloader-Anbindung. **Kein eigener Server**, Fleet bleibt der Orchestrator. Bootloader über Rückfallweg `custom`, U-Boot oder GRUB. Für Raspberry Pi 5 und CM5 gibt es eine belegte Lösung ohne U-Boot über `tryboot` (Bootlin, Community-Projekt). Sie ist der gewählte Pfad für das CM5 des Piloten, am Muster zu bestätigen. |
| **Mender** (Client Apache-2.0) | Vollständiger Client-Server-Stack mit eigener Geräteverwaltung. Das **doppelt Fleet** (Registrierung, Inventory, Rollouts). Starke Yocto-Anbindung, weniger frei bei eigenem Partitionsschema. |
| **SWUpdate** (GPLv2, Bibliothek LGPLv2.1) | Sehr flexibel (Handler, Skripte, hawkBit-Anbindung), aber mehr Eigenbau. Sinnvoll, wenn Updatelogik stark von RAUCs Modell abweicht, was hier nicht der Fall ist. |

Lizenzangaben stammen aus Sekundärquellen und sind vor einer Festlegung an den Repositories zu prüfen.

**Stärken:** Der Rückfall braucht keine Hilfe des kaputten Systems (der Bootloader entscheidet). Ein Stromausfall beim Schreiben berührt den aktiven Slot nicht. Kernel, Module und Firmware wechseln zusammen. Signierte Bundles sind der Standard.
**Schwächen:** Doppelter Platz für das System. Die Datenpartition wird **nicht** mit zurückgerollt (das ist hier gewollt, verlangt aber die Datenregel). Der Bootloader-Pfad (`tryboot`) ist auf dem gelieferten CM5 zu bestätigen.

### Variante 2: Snapshot-Dateisystem (btrfs/ZFS) mit Boot in Snapshot

Vor jedem Update entsteht ein Snapshot des Root-Dateisystems. Bei Problemen wird in den Snapshot gebootet oder zurückgesetzt.

**Gründe dagegen:**
- **Der Boot-Pfad wird nicht mitgerollt.** Die Pi-Firmware liest Kernel und Startdateien von einer FAT-Partition, nicht von btrfs. Ein Snapshot des Roots mit neuem Kernel auf der Boot-Partition liefert nach dem Rollback alte Module zu neuem Kernel (oder umgekehrt). Das Problem lässt sich nur mit einer zweiten Boot-Partition lösen, womit man wieder bei A/B ist.
- **Kein automatischer Rückfall bei Bootfehler.** Snapshots sind ein Rollback-, kein Boot-Zähler-Mechanismus. Wer einen Bootversuchszähler und eine Rückschaltung braucht, baut ihn selbst.
- **Kein Update-Mechanismus.** Snapshots liefern weder Signaturprüfung noch Download noch Installation. Das fehlt weiter.
- **Ein Datenträger, ein Fehlerbild.** Beschädigt ein Dateisystemfehler die Metadaten, sind aktueller Stand und Snapshots gemeinsam betroffen. Bei btrfs kommt volles Dateisystem (ENOSPC) als bekanntes Betriebsrisiko dazu, das auf einem Gerät ohne Techniker teuer ist.
- **ZFS scheidet aus:** nicht im Standardkernel, speicherhungrig (Cache) auf einem 2-GB-Gerät, keine Pi-Betriebserfahrung im Projekt.
- Ob der Pi-Kernel btrfs ohne Eigenbau mitbringt, wurde nicht geprüft und müsste vor jeder weiteren Betrachtung geklärt werden.

**Brauchbar bleibt** die Idee für die **Datenpartition** (schnelle Datenpunkte). Dafür ist die SQLite-eigene Sicherung konsistenter als ein Dateisystem-Snapshot einer laufenden Datenbank. Kein Grund, dafür ein neues Dateisystem einzuführen.

### Variante 3: Schreibgeschütztes System plus Datenpartition (Overlay), ein Slot

Root-Dateisystem nur lesbar, veränderliche Daten auf einer eigenen Partition, flüchtige Dateien auf tmpfs oder Overlay.

**Stärken:** Weniger Schreibzugriffe, Stromausfälle beschädigen das System nicht, Zustand des Systems ist reproduzierbar. Das ist der beste Baustein gegen eMMC-Verschleiß und Dateisystemfehler.
**Schwächen als alleinige Lösung:** Ein Systemupdate überschreibt das einzige Root-Dateisystem. Bricht es ab (Strom, LTE-Abbruch, defektes Image), ist das Gerät ohne Recovery-Partition nicht mehr startfähig, und ein Rollback hieße, das alte Image erneut zu laden (bei LTE und ohne laufendes System keine Option). Es gibt keinen automatischen Rückfall.

### Vergleich gegen die Anforderungen

| Anforderung | 1: A/B (RAUC) | 2: btrfs/ZFS-Snapshots | 3: nur read-only + Daten |
| --- | --- | --- | --- |
| A1 Fleet und lokal | erfüllt (ein Bundle, Fleet-Download oder lokale Datei/USB) | nicht gelöst, Update-Mechanismus fehlt | nicht gelöst, Update-Mechanismus fehlt |
| A2 Automatischer Rückfall | erfüllt (Bootloader-Probestart, Bootzähler) | Eigenbau, deckt Bootfehler nicht ab | nicht erfüllt |
| A3 Manueller Rollback | erfüllt (anderen Slot aktivieren, Neustart) | erfüllt für Root, nicht für Boot-Partition | nicht erfüllt |
| A4 Datenkonsistenz | nicht automatisch, braucht die Datenregel | nicht automatisch | nicht automatisch |
| A5 Verschleiß und Platz | wenig Update-Schreiblast, doppelter Systemplatz | Copy-on-Write, mehr Schreiblast und Metadaten | wenig Schreiblast, kein Zusatzplatz |
| A6 Stromausfall | erfüllt (aktiver Slot unberührt) | Dateisystem robust, Boot-Partition ungeschützt | Updatevorgang kann das Gerät unbrauchbar machen |
| A7 Regelung sicher | erfüllt, Rückfallzeit planbar | unklar | Ausfall bis zum Vor-Ort-Einsatz |
| A8 Signatur | erfüllt (signierte Bundles) | nicht gelöst | nicht gelöst |

## Empfohlene Architektur im Detail

### Zwei Update-Klassen

| Klasse | Inhalt | Häufigkeit | Mechanismus | Rückfall |
| --- | --- | --- | --- | --- |
| **Anwendung** | thermoctl-Container, Matter-Bridge, z2m (als Container-Revision) | oft (Planwert 100–300 MB, [Fleet-Konzept](konzept-fleet.md#datenvolumen-und-tarif)) | Watchdog: Revision herunterladen, Hash und Signatur prüfen, austauschen | Vorige Revision bleibt lokal, Austausch zurück ohne Neustart des Geräts |
| **System** | Kernel, Pi-Firmware/Bootloader-Dateien, Container-Laufzeit, Watchdog, Agent, Treiber (Modem, WLAN) | selten (Planwert: quartalsweise, nicht gemessen) | RAUC-Bundle in den inaktiven Slot, Neustart per `tryboot` | Bootloader fällt auf den alten Slot zurück |

Der Nutzen der Trennung: Häufige Updates belasten weder den Slot-Mechanismus noch das LTE-Volumen mit einem Systemabbild, und der gesamte Rückfall der Anwendung hängt nicht am Neustart. Der Preis ist, dass es **zwei** Rückfallwege gibt, die dieselbe Gesundheitsprüfung benutzen müssen.

### Partitionsplan (Richtwerte für die 64-GB-eMMC des Pilots)

| Partition | Zweck | Richtwert |
| --- | --- | --- |
| `boot-a`, `boot-b` (FAT) | Kernel, Firmware-Dateien, `config.txt`, `cmdline.txt` je Slot | je 256 MiB |
| `root-a`, `root-b` (ext4, schreibgeschützt) | System | je 2 GiB |
| `data` (ext4) | DB, Zigbee-/Matter-Speicher, Container-Abbilder, Datenpunkte, Staging, begrenztes Log | Rest (> 50 GiB, davon bewusst ein Teil unbelegt) |

Die Zuteilung ist wie im Hardware-Konzept eine **Hypothese ohne Messung der Abbildgrößen**. Rechnung zum Vergleich für 16 GB (≈ 14,9 GiB nutzbar): 2 × 0,25 + 2 × 2 = 4,5 GiB für Slots bleiben ≈ 10,4 GiB für Daten. Davon zwei Anwendungsstände (≈ 4 GiB), Datenbank mit Retention und Zigbee/Matter (≈ 3 GiB), Staging (≈ 2 GiB) ergeben ≈ 9 GiB, **Reserve ≈ 1,4 GiB**. Das geht auf dem Papier, lässt aber keinen Raum für größere Systeme, Datenpunkte oder wachsende Historie. Daraus folgten 32 GB als Mindestempfehlung. Mit den **64 GB des bestellten CM5** bleiben rund 55 GiB für `data`. Der Plan sieht vor, davon nur einen kleineren Teil zu belegen und den Rest freizulassen: Das hält den Spielraum für größere Systeme und Datenpunkte offen und lässt dem Flash-Controller freie Blöcke. Ob eine nicht zugeteilte Zone auf dem gewählten Modul messbar länger hält, zeigt erst die Verschleißtelemetrie (siehe unten).

Containerlaufzeit-Daten liegen auf `data`. Ein Rollback der Laufzeit (anderer Slot, älterer Docker/containerd) trifft dann ein Speicherformat, das ein neueres System angelegt hat. **Das ist ein eigener Prüfpunkt** (siehe Risiken).

### Update-Ablauf

1. **Vorprüfungen (lokal, im Watchdog):** freier Platz auf `data` und Staging, Uhr plausibel (Zertifikatsprüfung braucht sie), Gateway aktuell gesund, Slot-Zustand bekannt.
2. **Herunterladen** nach `data/staging`, fortsetzbar, Hash und Signatur prüfen. Danach erst wird der Slot beschrieben. Dem Streaming (RAUC kann direkt von HTTPS installieren) wird bei LTE nicht der Vorzug gegeben, weil ein Abbruch mitten im Schreiben den Slot ungültig lässt und der Download nicht fortsetzbar ist.
3. **Datenpunkt** erstellen (Abschnitt „Datenkonsistenz“). Kopplung neuer Funkgeräte wird bis zur Bestätigung gesperrt.
4. **Installation** in den inaktiven Slot, dann Probestart: Bootloader bootet **einmal** den neuen Slot (`tryboot`). Ein Kaltstart oder Stromausfall im Probestart führt zum alten Slot zurück.
5. **Gesundheitsprüfung** (unten) im neuen Stand. Erst wenn sie besteht, markiert der Watchdog den Slot als gut und macht ihn zum Standard (`autoboot.txt`/RAUC „mark-good“). **Der Watchdog ist die einzige Stelle, die bestätigt.**
6. **Fehlschlag oder Zeitüberschreitung:** Rückfall auf den alten Slot, Meldung an Fleet beim nächsten Uplink, der Slot gilt als schlecht, ein automatischer Wiederholversuch erst nach neuem Fleet-Auftrag.

Beim lokalen Update (Konsole, USB-Stick) entfallen Schritt 2 und der Fleet-Teil der Prüfung. Bundle, Signatur und Ablauf bleiben dieselben. Das lokale Update ist damit auch der Weg für ein Gerät ohne funktionierende LTE-Strecke.

### Gesundheitsprüfung und Rückfall

Der heutige `/healthz` ([thermoctl/app.py](../thermoctl/app.py)) liefert nur `status: ok` und die Version. Das beweist, dass der Webserver antwortet, **nicht dass geregelt wird**. Für diesen Zweck ist er zu schwach.

Der zweite, lokale Gesundheitszustand (nur `127.0.0.1`) prüft folgende Kriterien:

| Kriterium | Gilt als gut, wenn | Warum |
| --- | --- | --- |
| Prozess und DB | Dienst läuft, DB auf erwartetem Alembic-Stand, Migration abgeschlossen | Migration kann fehlgeschlagen sein, während der Webserver schon antwortet. |
| Regelzyklus | Mindestens zwei vollständige Zyklen nach dem Start abgeschlossen, letzter Zyklus jünger als die Zyklusfrist | Beweist die Regelung, nicht nur das HTTP. |
| Zigbee/MQTT | Verbindung zu Broker und Koordinator steht, sofern konfiguriert | Ein Stand, der den Dongle nicht öffnet, regelt blind. |
| Matter-Bridge | Der Zustand der optionalen Bridge beeinflusst die Bestätigung nicht. | Ein Bridge-Absturz darf thermoctl nicht stoppen. |
| Dauer | Alles oben besteht durchgehend über ein Beobachtungsfenster (Richtwert 10 min) | Fängt Abstürze nach dem Start und Neustartschleifen. |

Zusätzlich ein **weiches Kriterium: Fernzugang**. Ein neuer Kernel kann Modem- oder WLAN-Treiber brechen, während die Regelung lokal tadellos läuft. Dann ist das Gerät nicht mehr wartbar. War vor dem Update ein Uplink vorhanden, **muss** der neue Stand innerhalb eines längeren Fensters (Richtwert 30 min) einen Heartbeat an Fleet schicken, sonst Rückfall. War das Gerät schon vorher offline, entfällt das Kriterium, und der Slot wird erst nach dem lokalen Fenster bestätigt (und bei der nächsten Verbindung gemeldet). Ein falscher Rückfall wegen eines Providerausfalls ist unschädlich, weil er auf den bewährten Stand zurückführt.

**Zeiten bis zum Rückfall:** Bootzähler im Bootloader (z. B. drei Startversuche) deckt den Startfehler und Kernelabstürze ab. Der Hardware-Watchdog des SoC (über systemd) startet bei einem Hänger neu, und der Probestart fällt danach zurück. Der Beobachtungsfenster-Rückfall (10 min) deckt den Rest ab. Damit liegt die Rückfallzeit im Bereich der Anforderung A2 (≤ 15 min), sofern der weiche Fernzugang-Rückfall (30 min) als **Ausnahme** gilt und so benannt wird. Das ist ein offener Entscheidungspunkt (Frage 3).

#### Lokaler Prüfanschluss (R6)

`THERMOCTL_GATEWAY_HEALTH_PORT` aktiviert einen eigenen TCP-Listener, fest gebunden an
`127.0.0.1`. Standardmäßig ist er deaktiviert. Der Watchdog öffnet für jede Abfrage
eine neue Verbindung im Netzwerk-Namensraum des Dienstes, z. B. aus dem Container, und
liest mit kurzem Zeitlimit eine UTF-8-JSON-Zeile. Der Dienst sendet die Zeile unmittelbar
nach Verbindungsaufbau und schließt die Verbindung. Das Beispiel zeigt den Zustand nach Ablauf des Fensters.

```json
{"status":"healthy","checks":{"database":true,"integrity":true,"cycles":true,"broker":true,"coordinator":true}}
```

Der Watchdog bestätigt ausschließlich bei `healthy`. `observing` bedeutet, dass die
Kriterien derzeit erfüllt sind und das Beobachtungsfenster noch läuft. `unhealthy`,
ein Verbindungsfehler, eine Zeitüberschreitung und ein unbekannter Status erlauben keine
Bestätigung. Der öffentliche HTTP-Check `/healthz` behält seinen bisherigen Vertrag.

- Das monotone Beobachtungsfenster startet nach Erfüllung aller Kriterien und beginnt
  nach einer erkannten Unterbrechung neu. `THERMOCTL_GATEWAY_HEALTH_WINDOW_SECONDS`
  legt die Dauer fest (Standard 600 s). Bei Neustart beginnt die Messung wieder bei null.
- Die Zyklusfrist beträgt das Doppelte des Intervalls des zuletzt abgeschlossenen
  Zyklus. Die Regelschleife wartet ein Intervall zwischen den Durchläufen. Nur vollständig
  abgeschlossene Durchläufe der aktiven Instanz zählen, einschließlich Datenbank-Commit.
  Der aktivierte Prüfanschluss lässt die Regelschleife auch ohne MQTT oder Meross laufen.
- Die Datenbankrevision wird einmal pro Sekunde geprüft. Ein Ergebnis verfällt drei
  Sekunden nach Beginn seiner Abfrage. Auch fehlende Migrationsdateien, ein fehlender
  Versionsstempel oder mehrere Stempel verhindern die Bestätigung.
- `integrity` ist `true`, sobald `PRAGMA quick_check` einmal je Start ohne Befund lief
  (MariaDB: immer `true`). Ein Befund bleibt bis zum nächsten Start `false`; eine gesperrte
  Datenbank wird jede Sekunde neu gefragt.
- Jede konfigurierte MQTT-Verbindung zählt. Auf der ausgewählten Zigbee2MQTT-Quelle
  braucht es eine Online-Meldung auf `bridge/state` und eine frische, zur Transaktions-ID
  passende Antwort auf `health_check`. Der Dienst fragt alle zehn Sekunden an, eine
  erfolgreiche Antwort gilt 25 Sekunden. Eine Offline-Meldung oder der Abbruch der
  Verbindung zur Quelle entwertet beide Signale. Das prüft die von Zigbee2MQTT gemeldete
  Koordinator-Verfügbarkeit. Die [MQTT-Rechtematrix](mqtt.md) nennt beide Health-Topics.
  Externe Zigbee2MQTT-Quellen zählen immer. Wenn der primäre Broker ausschließlich für
  Home Assistant oder Matter verwendet wird, lässt sich die lokale Zigbee-Prüfung mit
  `THERMOCTL_GATEWAY_HEALTH_REQUIRE_LOCAL_ZIGBEE=false` deaktivieren.

### Manueller Rollback (Konsole, Fleet)

Ein Befehl des Watchdogs mit zwei Stufen (`rollback anwendung`, `rollback system`). Beide sind **ein Schritt zurück**:

- **Anwendung:** vorige Revision aktivieren, Gesundheitsprüfung, Ergebnis ins Audit.
- **System:** inaktiven Slot (der vorige, noch gültige Stand) per Probestart aktivieren und nach bestandener Prüfung bestätigen.
- Nach dem nächsten Update ist der vorige Stand überschrieben. „Weiter zurück“ ist ausdrücklich nicht vorgesehen, sondern wäre ein neues Update mit einem älteren, **signierten** Bundle durch Fleet.
- **Anti-Rollback-Schutz:** Ein normales Update darf keine ältere Version einspielen. Der Rollback ist **kein Update**, sondern ein Slot-Wechsel zu einem bereits installierten Stand. Die Signaturkette lässt Downgrades über Bundles nur mit ausdrücklicher Fleet-Freigabe zu.

## Datenkonsistenz bei Rollback

Das ist der schwierigste Teil, weil Slot-Wechsel nur das System zurücksetzen, die Daten aber **nach vorne** gelaufen sein können. Der heutige Entrypoint führt bei jedem Start `alembic upgrade head` aus ([docker/entrypoint.sh](../docker/entrypoint.sh)). Ein Probestart migriert die DB daher **sofort**, noch bevor jemand beurteilt hat, ob der neue Stand gut ist.

### Datenbank (SQLite, später ggf. MariaDB bei Kunden)

Es gibt drei Wege, das Problem zu lösen:

| Weg | Wirkung | Bewertung |
| --- | --- | --- |
| **a) Migration rückwärts** (`alembic downgrade`) | Alle 73 Revisionen haben ein `downgrade`, vor-/rückwärts wird getestet (`tests/test_migrations.py`). | Reicht **nicht** als Rückfallweg: Einige Downgrades sind verlustbehaftet (z. B. beschneiden sie Werte, Pi-Parameter werden begrenzt), laufen auf echtem Datenbestand ungetestet und gehören nicht in einen automatischen Weg ohne Aufsicht. Bleibt als Entwickler- und Technikerwerkzeug. |
| **b) Datenpunkt zurückspielen** | Die Kopie vor der Migration ersetzt die DB. | Einfach, aber **Daten seit dem Update gehen verloren**. Vertretbar im kurzen Fenster eines Probestarts, nicht Tage später. |
| **c) N−1-Kompatibilität** (Expand/Contract) | Der Stand N läuft mit der Datenbank, die N+1 migriert hat. Nichts muss zurückgerollt werden. | **Empfohlen als Regel.** Dieselbe Linie nennt das [Rust-Konzept](konzept-rust.md#migrationspfad-und-abnahme) bereits („Expand-/Contract-Fenster“). |

**Regel:** Eine Migration darf nur ergänzen (neue Tabellen, neue Spalten mit Default, neue Indizes). Entfernen, Umbenennen und Verengen folgt **frühestens ein Release später**, nachdem der Vorgänger bestätigt ist und kein Rollback auf einen älteren Stand mehr vorgesehen ist (Contract-Release). Der Datenpunkt ist die zweite Verteidigungslinie für den Fall, dass eine Migration selbst scheitert, nicht der normale Rollbackweg.

**CI-Test für die Regel (neu):** Ein Job migriert eine DB mit dem Stand N und startet danach das Abbild des Vorgängers (N−1) mit Rauchtest. Bricht das, ist die Migration nicht rückfallfähig und muss in zwei Releases aufgeteilt oder als bewusste Ausnahme gekennzeichnet werden. Das ist ein E2E-Test im Sinne der Projektregeln, kein Einheitstest. Umgesetzt als CI-Job `vorgaenger` ([tools/vorgaenger_pruefung.py](../tools/vorgaenger_pruefung.py)); die Kennzeichnung einer bewussten Ausnahme ist `n_minus_1_ausnahme = "Begründung"` in der Migration.

**Datenpunkt der DB:** SQLite-eigene konsistente Kopie bei laufendem Betrieb (Online-Backup oder `VACUUM INTO`), nicht ein Datei-Kopieren der Datenbank samt `-wal`/`-shm`. Aufbewahrung: die beiden jüngsten Datenpunkte. Platzplan: bis zu dreimal die Größe der DB, weil beim Erstellen kurz drei Kopien liegen. Dazu kommt nach einer Wiederherstellung der ersetzte Stand, bis der nächste Datenpunkt gelingt oder die Kopplung freigegeben wird. Der Befehl prüft den freien Platz vorher. Der [Datenpunkt-Befehl](datenpunkt.md) verwendet das SQLite-Online-Backup und prüft die Kopie mit `integrity_check`. Für MariaDB zieht er einen konsistenten nativen Dump.

**Entscheidung, wann der Datenpunkt zurückgespielt wird:** nur bei fehlgeschlagener Migration (DB nicht auf `head`, Integritätsprüfung schlägt an) oder wenn der Probestart eine Migration mit dem Merkmal „nicht rückwärtskompatibel“ ausgeführt hat und noch innerhalb des Beobachtungsfensters scheitert. Danach meldet der Watchdog, wie viele Minuten Daten verloren gingen. Außerhalb dieser Fälle bleibt die DB, wie sie ist.

### Zigbee-Netz

Netzwerkschlüssel, PAN-ID und Kanal liegen im Koordinator (Dongle) **und** in der Sicherung der Zigbee2MQTT-Daten. Die Zuordnung der Geräte liegt in der z2m-Datenbank und in thermoctl. Folgen:

- **Der Funkstick wird von einem Slot-Wechsel nicht berührt.** Dessen Firmware wird **nie** im automatischen Update mitgeführt, sondern getrennt, manuell und im Labor erprobt (Brick-Risiko, kein Rückfall).
- Die z2m-Daten gehören auf `data` und in den Datenpunkt. **Beim Rückfall wird der Datenpunkt der z2m-Daten nicht zurückgespielt**, außer sie sind beschädigt. Grund: Hat ein Gerät nach dem Datenpunkt neu gekoppelt, kennt der Koordinator es, die z2m-Datei aber nicht, und es muss neu angelernt werden.
- Deshalb ist **Kopplung während des Update-Fensters gesperrt** (vom Start des Datenpunkts bis zur Bestätigung). Das ist eine Eigenschaft von thermoctl/z2m-Konfiguration, die der Watchdog setzt. Die Sperre ist kurz und entfällt im Normalbetrieb nicht.
- Versionssprünge von z2m können das Datenformat ändern. Auch hier gilt N−1: kein z2m-Update, das ältere Daten nicht mehr liest, ohne vorherigen Zwischenschritt.

### Matter-Fabric

Die Matter-Bridge speichert Fabric-Zugangsdaten und Betriebszustand unter `data`. Die Controller (Apple Home, Home Assistant usw.) halten ihre eigene Sicht auf dieselbe Fabric. **Wird der Speicher der Bridge auf einen älteren Stand zurückgesetzt, laufen Controller und Bridge auseinander** (Annahme, im Test mit echtem Controller zu belegen: Nachrichtenzähler und Sitzungsdaten; im ungünstigen Fall muss neu gekoppelt werden). Daher:

- Der Matter-Speicher wird beim Rückfall **nie** auf einen Datenpunkt zurückgesetzt. Er läuft nach vorn weiter und muss N−1-kompatibel bleiben (gepinnte Matter.js-Version nur mit Prüfung des Speicherformats anheben).
- Der Datenpunkt enthält den Matter-Speicher nur als **Notfallkopie für einen defekten Speicher**, nicht für den Rollback.
- Unklar ist, wie sich ein Rückfall der Bridge-Version zu bereits registrierten Controllern verhält. Das ist ein Prüfpunkt im Spike (Risiken).

### Zusammenfassung der Datenregeln

| Datenbestand | Beim Rückfall | Voraussetzung |
| --- | --- | --- |
| thermoctl-DB | bleibt (N−1-kompatibel), Datenpunkt nur bei fehlgeschlagener Migration | CI-Test N−1, Contract frühestens ein Release später |
| Zigbee2MQTT-Daten | bleiben, Datenpunkt nur bei Beschädigung | Kopplung im Update-Fenster gesperrt |
| Koordinator-Firmware | unberührt | kein automatisches Firmware-Update |
| Matter-Speicher | bleibt, nie zurückgespielt | N−1 beim Speicherformat |
| Fleet-Zugang, Schlüssel | liegen auf `data`, nicht im Slot | Rollback darf Schlüssel nicht verlieren oder erneuern |

## eMMC-Verschleiß

- **Updates sind nicht der Verschleißtreiber.** Ein Systemupdate schreibt den inaktiven Slot einmal (rund 2 GiB), bei vierteljährlichen Updates etwa 8 GiB im Jahr, dazu das Staging-Bundle. Das ist gegenüber den Dauerschreibern (DB, Protokolle, z2m, Container-Logs) klein. Die Zahl hängt von Planwerten ab und ist **nicht gemessen**.
- **Die eMMC-Haltbarkeit (Schreibzyklen, pSLC-Modus) steht nicht im Repo** und kommt aus dem Datenblatt des bestellten CM5 (CM5102064). Bis das vorliegt und am Muster ausgelesen ist, ist jede Lebensdauerrechnung eine Annahme.
- **Maßnahmen, die der Schreibschutz ohnehin bringt:** Root schreibgeschützt, `/var/log` und `/tmp` auf tmpfs, journald flüchtig mit **begrenztem** persistenten Ring auf `data` (kleine feste Obergrenze), Container-Logs begrenzt (Größe/Anzahl), SQLite im WAL-Modus (bereits Stand) mit begrenztem Checkpoint-Takt, Retention der Historie begrenzt (bestehende Retention, vgl. [Hardware-Konzept](konzept-hardware.md), überholt seit 4.12.2026).
- **Messen statt schätzen:** Beim Pilotmuster Schreibvolumen pro Tag (Kernel-Zähler der eMMC, `/proc/diskstats`) über mehrere Tage protokollieren und gegen das Datenblatt halten. Das ist Teil der Abnahme (unten).

### Verschleißwerte als Telemetrie in Fleet (neu, Wunsch von Lino)

**Empfehlung: ja.** Der Verschleiß ist die Größe, die ein Gerät ohne Techniker am ehesten still unbrauchbar macht. Fleet zeigt ihn je Gateway an und warnt rechtzeitig, bevor Wartung vor Ort nötig wird.

| Wert | Quelle auf dem Gerät | Was er sagt | Vorbehalt |
| --- | --- | --- | --- |
| **Lebensdauerschätzung** (Typ A und B, Stufen 10 %) | eMMC-Register `DEVICE_LIFE_TIME_EST_TYP_A/B` (JEDEC, ab eMMC 5.0), im Linux-Kernel unter `/sys/class/mmc_host/…/life_time`, alternativ `mmc-utils` | grober Verbrauch der Schreibzyklen, getrennt für den Bereich im SLC- und im MLC-Modus | Wird vom Hersteller befüllt. Manche Module melden dauerhaft „nicht definiert“ (0x00). **Beim gewählten Modul im Spike prüfen.** |
| **Reservewert vor Lebensende** | `PRE_EOL_INFO`, im Kernel `pre_eol_info` | Reserveblöcke „normal“, „Warnung“ (80 % verbraucht), „dringend“ (90 %) | Dieselbe Herstellerabhängigkeit. |
| **Schreibvolumen je Tag** | `/proc/diskstats` bzw. `/sys/block/mmcblk0/stat`, vom Agenten als Tageswert gebildet | tatsächliche Last, unabhängig vom Hersteller | Misst die Hostseite, nicht die Schreibverstärkung im Controller. |
| **Füllstand von `data` und Staging** | `statvfs` | Platzreserve, Frühwarnung gegen volles Dateisystem | |
| **Dateisystem- und I/O-Fehler** | Kernel-Meldungen (`mmc`, `ext4`), Zähler der Fehler seit Start | frühe Anzeichen für Defekte | Nur Zähler, kein Meldungstext (Datensparsamkeit). |

**Wo es hinläuft:** Der Agent liest die Werte lokal (kleine, feste Menge) und meldet sie im Heartbeat als kurze Struktur (`storage`: Lebensdauer A/B, Vorlaufwert, Tagesvolumen, Füllstand, Fehlerzähler). Das ist eine **Erweiterung des Heartbeat-Protokolls im Fleet-Repository** und bekommt dort Test und Versionierung. Die Datenmenge ist vernachlässigbar (einige hundert Byte je Heartbeat, im Fleet-Konzept zu den Volumina zu ergänzen).

**Anzeige in Fleet:** Spalte und Detailansicht je Gateway mit Ampel (grün, gelb ab Stufe 70 % bzw. Warnung, rot ab 90 % bzw. „dringend“), Verlauf des Tagesvolumens und Hochrechnung bis zur Stufe 80 % (nur als Schätzung gekennzeichnet). Gelb erzeugt einen Eintrag im Aufgaben-Posteingang, ausdrücklich ohne automatische Wirkung am Gerät. Die Schwellen sind Vorschläge und gehören nach der Pilotmessung festgezogen.

**Prüfung am gelieferten Modul:** Das bestellte CM5 muss die Lebensdauerwerte tatsächlich melden. Ob es das tut, war vor der Bestellung nicht geklärt und wird beim Auspacken ausgelesen (Risiko R9). Ohne diese Werte bleibt nur das Schreibvolumen, und die Lebensdauer wäre eine Rechnung aus dem Datenblatt. Dann ist für spätere Geräte ein Modul mit meldenden Werten zu wählen, das Pilotmuster bleibt Testgerät.

## Stromausfall

| Phase | Ergebnis | Warum |
| --- | --- | --- |
| Download nach `data/staging` | Staging unvollständig, System unberührt, Download wird fortgesetzt oder verworfen | Hashprüfung vor dem Schreiben. |
| Schreiben in den inaktiven Slot | Aktiver Slot unberührt, Gerät startet im alten Stand. Der halb beschriebene Slot gilt als ungültig | RAUC trägt den neuen Slot erst nach vollständiger Installation als Startziel ein. |
| Wechsel der Boot-Reihenfolge | Alter oder neuer Slot, aber nie ein halber Zustand | Muss im Spike nachgewiesen werden. `autoboot.txt` ist klein (Grenze 512 Byte). Schreibreihenfolge und Sync prüfen. |
| Probestart | **Rückfall auf den alten Slot.** Ein Kaltstart löscht das `tryboot`-Flag (Quelle: CM5-Projekt, am Muster zu bestätigen) | Sicher, aber das Update gilt als gescheitert und die DB kann schon migriert sein. Deshalb N−1. Der Watchdog zählt Fehlversuche und stoppt Wiederholungen. |
| Bestätigung | Nach der Bestätigung gilt der neue Stand | Das Umschreiben des Standardslots muss atomar genug sein, im Spike mit Unterbrechungen zu belegen. |
| Migration der DB | SQLite hält die Transaktion. Bei Abbruch greift die Wiederherstellung aus dem Datenpunkt | Ob die Alembic-Batch-Migrationen auf SQLite vollständig in einer Transaktion laufen, ist **zu prüfen**. |

Das Hardware-Konzept verlangt ohnehin einen Test von Stromausfall und Wiederanlauf mit echter USB-Last. Dieser Test wird um definierte Unterbrechungspunkte der Update-Phasen erweitert (Abnahme).

## Zwei MCP-Server: thermoctl-mcp und thermoctl-fleet-mcp

**Entschieden von Lino am 2.12.2026 (Frage 3E1EBC05):** Der Wartungszugang per MCP wird nicht künstlich beschränkt, er soll das können, was ein Techniker braucht, gegebenenfalls bis hin zu SSH über MCP. Sensible Daten gehören nicht in den Wartungs-MCP. Mieter nutzen ebenfalls MCP, deshalb sind es zwei klar getrennte Dinge.

| | **thermoctl-mcp** | **thermoctl-fleet-mcp** |
| --- | --- | --- |
| Zweck | Die eigene Wohnung bedienen und verstehen | Gateways warten und Fehler beheben |
| Wer | Mieter und andere Personen mit Konto auf diesem Gateway | Techniker mit Wartungsrecht in Fleet |
| Wo er läuft | Im thermoctl-Repository, auf dem Gateway (Bestand, [MCP-Server](mcp.md)) | Neu, im Fleet-Repository. Ein Endpunkt in Fleet, ausgeführt wird auf dem Gateway durch den Agenten |
| Anmeldung | Konto und Token des Gateways (OAuth oder API-Token) | Persönliches Fleet-Konto **und** eine befristete Freigabe je Gateway |
| Daten | Die eigenen: Räume, Temperaturen, Sollwerte, Zeitpläne, Urlaub | Nur technische Zustände, **keine sensiblen Daten** |
| Dauer | Solange das Token gilt, vom Nutzer widerrufbar | Nur im freigegebenen Zeitraum |
| Rechte | Rechte des Kontos, höchstens die des Tokens, je Zone | Werkzeugliste des Agenten und Freigabe |

**Trennregeln:** Eigener Servername, eigene Adresse, eigene Anmeldung. Ein Token des einen wird vom anderen abgewiesen. thermoctl-fleet-mcp ruft thermoctl-mcp nicht auf und reicht nichts an ihn durch. Wer als Vermieter oder Techniker wartet, hat dadurch **kein** Konto auf dem Gateway eines Mieters.

### thermoctl-mcp für Mieter

Der Server besteht bereits mit 31 Werkzeugen, Rechten je Zone, OAuth und Bearer-Token. Vorgabe ist **aus** (`THERMOCTL_MCP_MODE=off`). Für Mieter fehlt Folgendes:

1. **Eine Vorauswahl „Mieter“.** Die heutige Vorauswahl „Read-write“ ist dafür zu weit, sie enthält `zone.manage`, `setting.manage` und `control.disarm`. Vorschlag: `zone.read`, `device.read`, `override.create`, `override.cancel`, `vacation.manage`, `schedule.manage`. Die Grenze bleibt das Konto des Mieters, die Vorauswahl setzt nur die Haken. Für die OAuth-Zustimmung braucht das Konto zusätzlich `token.self`.
2. **Eine Prüfung aller 31 Werkzeuge mit einem Mieterkonto:** was sichtbar ist, was abgelehnt wird, und dass anlagenweite Angaben nichts verraten, was nicht in diese Wohnung gehört.
3. **Der Weg von außen.** Im eigenen Netz geht es heute. Von außen läuft MCP über den Mieter-Fernzugang des [Fleet-Konzepts](konzept-fleet.md) (eigene Origin, dieselben Bedingungen wie die Weboberfläche), nicht über den Wartungsweg. Wie ein MCP-Client den dort verlangten Identitätsnachweis erbringt, ist **offen** und wird im Auftrag entworfen. Der Proxy sieht beim TLS-Terminieren die Inhalte im Klartext, wie bei der Weboberfläche.
4. **Mieterwechsel:** Alle MCP-Token und OAuth-Zugänge des alten Mieters werden widerrufen.
5. **Hinweis bei der Zustimmung:** Der gewählte KI-Dienst bekommt die Daten, die er abfragt. Das entscheidet der Mieter für seine eigenen Daten.

### thermoctl-fleet-mcp: was ein Techniker wirklich braucht

Aus der Sicht eines Technikers, der ein Gerät in einer fremden Wohnung aus der Ferne reparieren soll. Typische Fälle: Gateway meldet sich nicht, Update ist zurückgerollt, Zigbee-Netz ist instabil, Speicher läuft voll, „ein Raum bleibt kalt“.

| Klasse | Werkzeuge | Bestätigung |
| --- | --- | --- |
| **Sehen** | Gesundheitszustand der Regelung; Versionen und Abbild-Prüfsummen; Slot und Rückfallverlauf; Zustand und Neustarts der Dienste; gefilterte Logs; Netz (Schnittstellen, Route, DNS, Alter des letzten WireGuard-Kontakts, Signalstärke ohne Netzname, später LTE); Speicher und eMMC-Verschleiß; Temperatur, Arbeitsspeicher, Unterspannung; Uhr und RTC; Zigbee (Koordinator, anonyme Netzkarte, Verbindungsgüte, Anzahl stummer Geräte und schwacher Batterien); Matter-Bridge; Datenbank (Größe, Schema-Stand, `quick_check`); Konfiguration ohne Geheimnisse; Kernel- und I/O-Fehlerzähler | keine über die Freigabe hinaus |
| **Prüfen** | Verbindungstest zu festen Zielen (Hub, DNS, TLS); Selbsttest; Heartbeat sofort; Sicherung anstoßen; Datenpunkt anlegen; Diagnosepaket erzeugen (verschlüsselt an den Vermieter, der MCP erfährt nur Erfolg und Größe); Debug-Protokoll befristet erhöhen; Zigbee-Netzkarte neu erheben | keine über die Freigabe hinaus |
| **Beheben** (umkehrbar) | Einzelne Dienste neu starten (thermoctl, Zigbee2MQTT, Mosquitto, Matter-Bridge, Agent); Gerät neu starten; Anwendungs- oder System-Rollback; Update auf eine benannte Version mit Prüfsumme; WireGuard neu aufbauen; letzte funktionierende Netzkonfiguration zurückholen; Platz freiräumen (nie die Vorgängerversion oder Datenpunkte); Zeit abgleichen; Zigbee-Anlernen befristet öffnen (Gerätetausch) | keine über die Freigabe hinaus, jeder Aufruf mit Grund im Audit |
| **Beheben** (nicht umkehrbar oder mit Datenverlust) | Datenpunkt zurückspielen; WireGuard-Schlüssel erneuern; Zigbee-Koordinator zurücksetzen | **einmal in Fleet bestätigen, außerhalb der MCP-Sitzung** |

Die letzte Zeile ist die einzige zusätzliche Hürde. Grund: Ein Modell, das fremden Gerätetext liest, soll nicht allein etwas auslösen können, das sich nicht zurücknehmen lässt.

#### Stellprobe (Entscheidung 10)

Für den Fall „ein Raum bleibt kalt“: Lässt sich ein einzelner Ausgang stellen, und kommt am Raum etwas an? Das Werkzeug gehört zur Klasse Beheben (umkehrbar) und ist die **einzige** Ausnahme von „keine Eingriffe in die Regelung über Fleet“.

- **Ein Ausgang, höchstens 5 Minuten**, danach von selbst zurück in den Regelbetrieb. Die Rückkehr setzt die Regellogik am Gerät durch, nicht Fleet; sie wirkt auch, wenn die Verbindung abreißt.
- **Durch die Domänenlogik** von thermoctl (Grundsatz 6), mit unverändertem Frostschutz, Notbetrieb und Mindestschaltdauer. Ein eigener Weg zu den Ausgängen entsteht nicht.
- **Nur im Regelbetrieb und nicht im Trockenlauf.** Ein Gerät, das noch nicht scharf ist, lehnt ab, statt die Probe nur vorzutäuschen.
- **Höchstens eine Probe zur Zeit je Gateway**, mit Pause zwischen zwei Proben, damit wiederholte Aufrufe keinen Dauerbetrieb ergeben.
- **Sichtbar:** im Protokoll des Gateways (für den Mieter lesbar) und im Audit von Fleet, mit Person, Freigabe und Ausgang (nur als Nummer).
- **Antwort ohne Messwerte:** Ob der Ausgang den Befehl angenommen hat, ja. Raumtemperaturen bleiben außen vor (Entscheidung 6). Den Raum beurteilt der Mieter oder der Techniker vor Ort.
- Weil sie physisch wirkt, ist sie **sicherheitsrelevant** (Grundsatz 7): eigener Auftrag in thermoctl, Gegenlesen in der Hauptsession.

**Nicht in thermoctl-fleet-mcp**, jeweils mit Grund:

| Fehlt | Grund | Weg stattdessen |
| --- | --- | --- |
| Raum- und Gerätenamen, Temperaturen, Verläufe, Sollwerte, Zeitpläne, Urlaub, Mieterdaten | Entscheidung 6, dazu Abschnitt 6 der Fleet-Spezifikation (Anwesenheitsprofil) | Mieter schildert das Problem oder zeigt es über sein eigenes Konto |
| Lesen oder Setzen von Geheimnissen (WLAN-Passwort, Schlüssel, Token) | würden im Verlauf der Sitzung und beim KI-Dienst landen | Neuen WLAN-Einrichtungslink aus Fleet verschicken, Schlüssel entstehen am Gerät |
| Konten, Rechte | Mieterhoheit | Oberfläche des Gateways |
| Sollwerte, Pläne, Frostschutz, Übersteuern, Scharfschalten | „Nie, in keiner Stufe“ (Fleet-Spezifikation, Abschnitt 7), Grundsatz 7 | Einzige Ausnahme: die Stellprobe (unten, Entscheidung 10) |
| Werksreset | zerstört den Fernweg selbst | Konsole vor Ort (Karte 14C1F65B) |

#### Freigabe und Ablauf

1. **Freigabe in Fleet** für genau ein Gateway, mit Grund und Dauer. Vorschlag wie bei der Technikerfreigabe: 8 Stunden, höchstens 24 Stunden, vorzeitig beendbar. Sie umfasst die Werkzeugklassen Sehen, Prüfen und Beheben.
2. **Ein Endpunkt in Fleet** statt eines Listeners je Gateway: Der Techniker richtet seinen Client einmal ein, jedes Werkzeug nennt das Gateway. Ohne gültige Freigabe antwortet es für dieses Gateway nicht.
3. **Der Agent entscheidet.** Jeder Auftrag trägt die signierte Freigabe (Gateway, Klassen, Ablauf, Person, Kennung). Der Agent prüft Signatur, Ziel und Ablauf lokal, kennt eine geschlossene Werkzeugliste und lehnt alles andere ab. Der Signaturschlüssel liegt nicht beim Fleet-Webdienst.
4. **Transport** über die ausgehende Verbindung des Agenten (Befehlskanal, für zügige Sitzungen über den WireGuard-Tunnel). Das Gateway öffnet dafür keinen eingehenden Port ins Wohnungsnetz.
5. **Ende** mit Fristablauf oder Widerruf. Der Ablauf wirkt am Gateway auch ohne Verbindung zu Fleet, dafür braucht es eine plausible Uhr (R4). Ein Gateway ohne Uplink ist so nicht erreichbar, dann bleibt die Konsole vor Ort.
6. **Wirkung** läuft durch dieselbe Domänenlogik und dieselben Prüfungen wie Oberfläche und Konsole (Grundsatz 6). Nach jedem Eingriff gilt die Gesundheitsprüfung des Updatekonzepts.

#### Sicherheit

| Gefahr | Gegenmaßnahme |
| --- | --- |
| Zugang bleibt länger offen als gewollt | Ablauf in der Freigabe, am Gerät durchgesetzt. Keine stillschweigende Verlängerung. |
| Gestohlener Zugang oder übernommenes Fleet | Persönliche Anmeldung mit 2FA, getrennter Signaturschlüssel, geschlossene Werkzeugliste am Agenten. Ein vollständig übernommenes Fleet samt Signaturschlüssel könnte alle Werkzeuge der Liste auslösen. Deshalb enthält sie keine Eingriffe in Sollwerte und Pläne. |
| Eingeschleuste Anweisungen über Gerätetexte (Prompt-Injection) | Strukturierte, begrenzte Felder, Logs durch den Erlaubnisfilter des Agenten, nicht Umkehrbares nur mit Bestätigung außerhalb der Sitzung. |
| Sensible Daten rutschen in eine Antwort | Filterung **auf dem Gerät**, nach Erlaubnisliste. Test je Werkzeug mit eingesäten Kennwörtern, Raum- und Gerätenamen und Messwerten: Nichts davon darf in irgendeiner Antwort stehen. Geräte erscheinen nur mit je Sitzung vergebenen Nummern, ohne MAC- oder IEEE-Adresse. |
| Audit lässt sich nicht nachvollziehen | Gateway **und** Fleet protokollieren je Aufruf Person, Freigabe, Werkzeug, Parameter ohne Geheimnisse, Ergebnisstatus und Zeit. Ohne lokales Protokoll lehnt das Gateway Prüfen und Beheben ab. |

**Offen vor dem Pilot (Datenschutzprüfung):** ob die Wartung ohne sensible Daten trotzdem eine Zustimmung oder vertragliche Grundlage der Mieter braucht.

#### Verhältnis zur Fleet-Regel „geschlossene Befehlsliste“

Das Fleet-Repository kennt heute fünf Befehle (`report_now`, `fetch_logs`, `backup_now`, `agent_restart`, `diagnostic_bundle`). Neue Befehle brauchen nach seiner Arbeitsanweisung die ausdrückliche Freigabe des Projektinhabers, weiterreichende (Stufe 2) erst nach einer Heizperiode Betriebserfahrung. **Diese Freigabe hat Lino mit den Entscheidungen 5, 10 und 11 erteilt:** die Werkzeugliste oben samt Stellprobe, ab dem Pilot. Die Liste bleibt geschlossen, sie wird nur länger: Der Agent kennt jedes Werkzeug einzeln und lehnt alles andere ab. Arbeitsanweisung und Spezifikation des Fleet-Repositories werden im Auftrag 727E6FCC nachgezogen (siehe „Widersprüche im Fleet-Bestand“).

### SSH über MCP: Bewertung

**Was es wäre:** ein weiteres Werkzeug in thermoctl-fleet-mcp, das einen Befehl auf dem Gateway ausführt und die Ausgabe zurückgibt.

**Nutzen:** Der unvorhergesehene Fehler. Kein Werkzeugkatalog deckt alles ab, und ein Techniker mit Shell kommt weiter, wo ein fester Katalog endet.

**Risiken:**

1. **Prompt-Injection wird zur Befehlsausführung.** Ein Text in einem Log oder Gerätenamen kann das Modell zu Befehlen verleiten.
2. **Entscheidung 6 ist nicht mehr durch die Bauart gesichert.** Eine Shell liest, was die Dateirechte erlauben. Mit Root sind das Datenbank, WLAN-Passwort und private Schlüssel, und die Ausgabe landet beim KI-Dienst.
3. **Ein übernommener Zugang reicht in die Wohnung**, nicht nur an eine Werkzeugliste.
4. **Mit Root lassen sich Regelung, Audit und Rückfall verändern.**
5. **Es widerspricht bisherigen Festlegungen.** Das heutige Image nimmt SSH nur über USB-C an (Entscheidung vom 1.12.2026, Karte 763F0B77, Fleet-Repository). Die Fleet-Spezifikation (21.4) erlaubt einen ausgehenden Fernkanal nur auf Pilotgeräten (`pilot_mode`), höchstens 60 Minuten. Das [Fleet-Konzept](konzept-fleet.md) beschreibt dagegen einen Technikerzugang per WireGuard mit sudo. Aufgelöst durch Entscheidung 9, siehe „Widersprüche im Fleet-Bestand“.

**Entschieden (Lino, 3.12.2026, Frage 9): eingeschränkte Shell ohne Root, für alle Gateways**, nicht nur für Pilotgeräte. Absicherung:

- Eigene Freigabe, getrennt von der Wartungsfreigabe, höchstens 1 Stunde.
- Auf allen Gateways verfügbar. Die bisherige Sperre über `pilot_mode` entfällt für diesen Zugang.
- Eigenes Benutzerkonto ohne Root, nicht in den Gruppen `docker`, `adm` oder `systemd-journal`, ohne Leserecht auf Mieterdaten und Geheimnisse. Erhöhte Rechte nur für feste Hilfsbefehle, dieselben wie die Werkzeuge.
- Ausgehender Kanal, der von selbst endet. Kein eingehender Port, kein Weg ins Mieter-LAN. Ausgabe begrenzt.
- Jeder Befehl und Rückgabewert im Protokoll von Gateway und Fleet, die Ausgabe selbst wird nicht gespeichert.
- Die Freigabe ist mit einem Schlüssel signiert, der nicht beim Fleet-Webdienst liegt. Der Agent prüft sie am Gerät.
- Test: Mit diesem Konto Datenbank, Schlüssel, WLAN-Profil und Journal lesen wollen, jeder Versuch muss scheitern.

**Was die Ausweitung auf alle Geräte kostet:** Die Fleet-Spezifikation (21.4) beschränkte den Fernkanal auf Pilotgeräte, damit ein übernommenes Fleet in bewohnten Wohnungen keine Sitzung öffnen kann. Diese Zusage gilt nicht mehr. Was bleibt: Ein Angreifer braucht zusätzlich den getrennten Signaturschlüssel, landet in einem Konto ohne Root und ohne Leserecht auf Mieterdaten, und jede Sitzung steht im Protokoll des Gateways. Im bewohnten Gerät ist jede Sitzung ein Zugriff auf ein Gerät in fremder Wohnung, das gehört in die Datenschutzhinweise (Datenschutzprüfung vor dem Pilot).

**Ehrliche Grenze:** Auch so gilt „keine sensiblen Daten“ nur so gut wie die Dateirechte. Eine übersehene, allgemein lesbare Datei fällt durch. Die Rückfrage im MCP-Client vor jedem Befehl hilft, das Gerät kann sie aber nicht erzwingen.

**SSH vor Ort bleibt:** USB-C und serielle Konsole bleiben der Weg für den Techniker am Gerät, so wie das Image sie festlegt. Ethernet nimmt weiterhin nichts eingehend an. Der Fernweg ist ausgehend und kommt **zusätzlich** hinzu.

### Widersprüche im Fleet-Bestand

Mit den Entscheidungen 9 bis 11 sind diese Stellen im Bestand überholt. Sie werden im jeweiligen Auftrag angepasst, nicht in diesem Dokument:

| Stelle | Steht dort | Gilt jetzt |
| --- | --- | --- |
| Fleet-Repository, `image/common/technician/README.md` (Entscheidung 763F0B77) | Techniker nur lokal über USB-C oder serielle Konsole | Lokal unverändert. Zusätzlich die eingeschränkte Shell über den ausgehenden Kanal des Agenten, auf allen Gateways. |
| Fleet-Spezifikation 21.4 | Fernkanal nur mit `pilot_mode`, 60 Minuten, SSH-Zertifikat für eine Stunde | Auf allen Gateways, höchstens 1 Stunde, Konto ohne Root |
| Fleet-Spezifikation 7 und Arbeitsanweisung (geschlossene Liste, Stufe 2 erst nach einer Heizperiode) | Fünf Befehle, weitere erst nach Betriebserfahrung | Werkzeugliste von thermoctl-fleet-mcp ab dem Pilot, weiterhin einzeln am Agenten geprüft |
| Fleet-Spezifikation 1 und 7 („Nie, in keiner Stufe“: Übersteuern) | Kein Eingriff in die Regelung über Fleet | Einzige Ausnahme: Stellprobe, ein Ausgang, höchstens 5 Minuten |
| [Fleet-Konzept](konzept-fleet.md), Abschnitt „Warten“ | WireGuard-Zugang zum SSH des Gateways, Shell mit vollem sudo | Fernzugang nur als eingeschränkte Shell ohne Root. Dort vermerkt. |

## Datenbank auf dem Gateway (Frage von Lino, entschieden)

**Frage:** Gibt es eine Datenbank, die für solche IoT-Geräte gebaut ist? MariaDB wäre Overkill, SQLite wirkt wie ein Dev-Test.

**Empfehlung: SQLite bleibt, mit festgelegter Härtung.** Der Eindruck „Dev-Test“ trifft SQLite nicht: Es ist die meistverbreitete eingebettete Datenbank überhaupt (Browser, Smartphones, Flugzeug- und Fahrzeugtechnik), gebaut für genau den Fall eines einzelnen Prozesses auf lokalem Speicher mit gelegentlichem Stromverlust. Die Entscheidung folgt aus dem Zuschnitt des Gateways: **ein Schreiber, wenige Verbraucher, lokale Datei, kleine Datenmenge, kein Netzzugriff auf die Datenbank.**

### Vergleich

| Kandidat | Passt für das Gateway? | Stärken | Schwächen im Edge-Betrieb |
| --- | --- | --- | --- |
| **SQLite (WAL)** | **ja** | Kein Server, kein Dauerprozess, kleiner Speicherbedarf, Transaktionen und Wiederherstellung nach Absturz oder Stromverlust sind die Kernfunktion, Online-Sicherung eingebaut, Bestand im Projekt (Schema, 73 Revisionen, Tests) | Ein Schreiber zur Zeit, Dateisperren taugen nicht für Netzlaufwerke, Sicherheit hängt an korrekten `fsync`-Zusagen des Speichers |
| **MariaDB/MySQL** | nein (für das Gateway) | Mehrere Schreiber, Netzzugriff, Replikation | Eigener Server mit Dauerbetrieb und typischerweise über hundert MB Speicherbedarf (nicht auf dem Zielgerät gemessen), Dauerschreiber (Redo-Log, Binlog), Konfiguration und Wartung, ein zweites System, das im Update-, Rollback- und Datenpunktkonzept mitgepflegt werden müsste. Bleibt als Wahl für große Installationen und die Cloud. |
| **PostgreSQL** | nein | Funktionsreich, robust | Wie MariaDB, noch mehr Betriebsaufwand für ein Gerät ohne Techniker |
| **Schlüssel-Wert-Speicher** (LMDB, RocksDB) | nein | LMDB: kleine, sehr schnelle Leser, ohne Log. RocksDB: hohe Schreibraten | Kein relationales Modell: Zeitpläne, Räume, Zuordnungen und Berichte müssten neu gebaut werden. RocksDB erzeugt **mehr** Schreiblast (Zusammenführung), das ist für eMMC ungünstig. |
| **Zeitreihendatenbanken** (InfluxDB, TimescaleDB, QuestDB, VictoriaMetrics) | nein | Für große Messreihen gebaut | Eigener, schwerer Dienst. Die Messreihen eines Gateways (einige Räume, Minutentakt, begrenzte Aufbewahrung) sind klein und mit SQLite und Retention ausreichend. |
| **DuckDB** | nein | Sehr gut für Auswertungen | Für Analyse gebaut, nicht für viele kleine Schreibvorgänge. Als Auswerte-Werkzeug in der Cloud denkbar, nicht auf dem Gerät. |

Es gibt **keine** „IoT-Datenbank“, die besser passt: Die Speziallösungen sind entweder Zeitreihendienste (zu schwer) oder Schlüssel-Wert-Speicher (falsches Modell). Für ein Gerät dieser Größe ist die eingebettete relationale Datenbank der übliche und nüchterne Weg.

### Fehlerfestigkeit von SQLite, fair bewertet

- **Stromverlust:** Mit WAL und `synchronous=FULL` überstehen abgeschlossene Transaktionen einen Stromverlust, unvollständige verschwinden. `NORMAL` im WAL-Modus ist schneller, kann aber die jüngsten abgeschlossenen Transaktionen verlieren (die Datei bleibt konsistent). Im Projekt ist das Profil festgeschrieben (`SQLITE_PROFILE` in [engine.py](../thermoctl/db/engine.py), siehe [Profil](#festgeschriebenes-profil)), darunter `synchronous=FULL` ausdrücklich je Verbindung.
- **Verlässlichkeit der Garantie:** Sie gilt nur, wenn die eMMC `fsync` ehrlich beantwortet und der Schreibcache bei Stromverlust nicht verloren geht. Ein Modul mit Schreibcache ohne Pufferung kann gegen die Zusage verstoßen. Das ist **kein SQLite-Problem**, sondern eines der Speicherwahl, und es betrifft jede Datenbank. **Test: mindestens 50 Stromunterbrechungen unter Schreiblast mit anschließender `integrity_check`** (Teil der Abnahme).
- **WAL und Datenpunkte:** Die Datei darf nur mit der eingebauten Sicherung (Online-Backup, `VACUUM INTO`) kopiert werden, nicht als Dateikopie samt `-wal`. Das steht schon im Abschnitt Datenkonsistenz.
- **Checkpoints und Wachstum:** Ein begrenzter Checkpoint-Takt (`wal_autocheckpoint=1000`, rund 4 MiB) und `journal_size_limit` (WAL nach dem Checkpoint wieder auf 4 MiB) halten die WAL-Datei klein und die Schreiblast vorhersehbar. Ein periodisches `TRUNCATE` ist damit nicht nötig.
- **Ein Schreiber:** Das passt zum Gateway. Die bestehende Regelschleife schreibt, die Weboberfläche liest überwiegend. Das `busy_timeout` fängt kurze Überschneidungen ab.
- **Selbstprüfung:** `PRAGMA quick_check` beim Start des Probestarts (Prüfanschluss, `checks.integrity`) und `integrity_check` im Datenpunkt. Ein beschädigter Stand wird nicht bestätigt und löst die Wiederherstellung aus dem Datenpunkt aus (siehe Datenkonsistenz; Auslöser ist der Watchdog).
- **Schreiblast:** Größte Hebel sind Aufbewahrungsfristen der Messreihen, gebündelte Schreibvorgänge und eine Seitengröße passend zur eMMC-Blockgröße. Das wird mit der Schreibvolumenmessung verbunden.

### Festgeschriebenes Profil

Umgesetzt am 2026-12-04 (Karte 4CAA4342). Gilt für jede Verbindung zu einer SQLite-Datei, in dieser Reihenfolge:

| PRAGMA | Wert | Zweck |
| --- | --- | --- |
| `page_size` | 4096 | Schreibeinheit der eMMC. Wirkt nur vor der ersten Seite einer neuen Datei, deshalb vor WAL; 4096 ist auch die SQLite-Vorgabe. |
| `journal_mode` | WAL | Leser blockieren den Schreiber nicht; Wiederherstellung nach Abbruch. |
| `synchronous` | FULL | Abgeschlossene Transaktionen überstehen einen Stromverlust. |
| `wal_autocheckpoint` | 1000 Seiten | Checkpoint-Takt, rund 4 MiB. |
| `journal_size_limit` | 4 MiB | WAL schrumpft nach einem großen Schreibvorgang wieder. |

Tests: `tests/test_engine.py` (Werte und Reihenfolge, WAL-Grenze), `tests/test_gateway_health.py` (`quick_check`: intakt, gesperrt, CHECK-Verletzung, keine Datenbank), `tests/test_sqlite_stromausfall.py` (20 Schreibprozesse unter Last per SIGKILL beendet, danach `integrity_check` ohne Befund, jede bestätigte Transaktion vollständig, keine teilweise). SIGKILL prüft die Wiederherstellung von SQLite, nicht die `fsync`-Treue der eMMC; dafür bleibt der Stromunterbrechungstest am Muster.

### Folgen für das Projekt

- **Nichts ändert sich am Datenbankmodell.** Das Projekt bleibt wie beschlossen datenbankagnostisch: SQLite ist die Vorgabe für das Gateway, MariaDB bleibt Wahlmöglichkeit für große Anlagen. Die N−1-Prüfung und die Datenpunkte laufen für beide.
- **Umgesetzt:** das [festgeschriebene Profil](#festgeschriebenes-profil) in Code und Test, `quick_check` im Prüfanschluss, eine Stromausfall-Prüfung per Prozessabbruch in der Testsuite. Werkzeug und Plan für die Stromunterbrechungen am Muster stehen bereit ([Abnahmeplan](stromunterbrechung-abnahme.md), `tools/stromunterbrechung_pruefung.py`). **Noch offen:** die ≥ 50 Läufe am Muster mit `integrity_check` in der Abnahme.
- **Entscheidung bleibt offen, falls** der Spike zeigt, dass das gewählte eMMC-Modul `fsync`-Zusagen nicht hält. Dann hilft ein anderes Modul, keine andere Datenbank.

## Risiken und Spikes (vor der Umsetzung)

| # | Risiko | Spike / Maßnahme | Nachweis |
| --- | --- | --- | --- |
| R1 | **RAUC mit `tryboot` ist für das CM5 belegt, aber am gelieferten Modul nicht erprobt.** Belege gibt es für Pi 5 und CM5 (Bootlin, Community-Projekt). Der Bootloader (EEPROM) muss neu genug sein (Bootlin nennt die Ausgabe 2025-03-10 für `[boot_partition=N]` in `config.txt`). Die Anbindung an RAUC läuft über einen eigenen Bootloader-Pfad (`custom`), den es für das CM5 nur als Community-Arbeit gibt. | Laborspike auf dem CM5102064: EEPROM-Stand prüfen und bei Bedarf aktualisieren, A/B-Image bauen, 3 Rückfallpfade (Bootfehler, Hänger, Kaltstart im Probestart), mindestens 50 Stromunterbrechungen. Ausweichen auf U-Boot (RAUC-Standardpfad), wenn `tryboot` nicht trägt. | Messprotokoll, Rückfallzeiten |
| R2 | Systemabbild und Baupfad (Yocto, Buildroot oder Debian-/Raspberry-Pi-OS-Basis) sind nicht festgelegt. Schreibschutz und A/B sind mit Yocto/Buildroot einfacher als mit Debian. | Entscheidung im Gateway-Image-Plan, außerhalb dieses Dokuments. | |
| R3 | Container-Laufzeitdaten auf `data` und Rollback der Laufzeit (älteres Docker/containerd liest neueres Speicherformat?). | Test: System-Rollback nach Containerstart und Abbildzug, dann Start aller Container. Alternative: Abbild-Speicher je Slot oder Laufzeit-Version nur mit Kompatibilitätsmatrix ändern. | Testprotokoll |
| R4 | Signaturgültigkeit hängt an der Uhr (RTC, Hardware-Konzept). Abgelaufenes Zertifikat oder falsche Uhr verhindert die Installation oder erlaubt Replay alter Bundles. | Zertifikatslaufzeit, Uhr-Plausibilität als Vorbedingung, Schlüsselrotation im Fleet-Konzept ergänzen. | |
| R5 | Rückfallverhalten der Matter-Bridge gegenüber echten Controllern (Abschnitt Matter). | Test mit Apple Home und Home Assistant: Bridge-Slot-Wechsel, Speicher bleibt, Controller verbindet sich wieder? | Testprotokoll |
| R6 | `/healthz` zeigt heute keine Regelung. Ohne besseren Zustand bestätigt der Watchdog einen Stand, der nicht regelt. | Lokalen Gesundheitszustand in thermoctl ergänzen (sicherheitsrelevant, Hauptsession gegenlesen). | Test: Zyklus bleibt stehen → ungesund |
| R7 | LTE-Volumen eines Systembundles. Das Fleet-Konzept rechnet nur mit Anwendungsupdates. **Für den Pilot ohne Gewicht, weil kein LTE-Modul bestellt ist** (Ethernet oder WLAN). Gilt, sobald ein Modem hinzukommt. | Bundlegröße messen, Delta-Updates (RAUC „adaptive“) als Option prüfen, Quartalsvolumen in die Tarifrechnung aufnehmen, sobald LTE dazukommt. | Messung |
| R8 | Datenpunkt und N−1 sind neue Pflichten für jede Migration. Ohne Durchsetzung verfällt die Regel. | CI-Job „Vorgänger gegen migrierte DB“ als Pflichtprüfung. | roter Test zuerst (Regel der Projektinhaber), dann CI |
| R9 | **Die eMMC des bestellten CM5 meldet keine Lebensdauerwerte** oder hält `fsync`-Zusagen nicht. Das Kriterium konnte der Bestellung nicht mehr vorangestellt werden, es ist jetzt eine Prüfung am gelieferten Modul. | Beim Pilotmuster Register und Kernel-Werte auslesen, Stromunterbrechungstest mit `integrity_check`. Fehlt eines von beiden, bleibt das Muster Testgerät, und für spätere Geräte wird ein anderes Modul gewählt (nicht eine andere Datenbank). | Auslesen, Messprotokoll |
| R10 | Wartungs-MCP: sensible Daten in Antworten, Prompt-Injection über Gerätetexte, übernommenes Fleet (mit Shell auf allen Gateways und Stellprobe größer als zuvor). Mieter-MCP: zu weite Rechte (Abschnitt „Zwei MCP-Server“). | Filterung am Gerät nach Erlaubnisliste, geschlossene Werkzeugliste am Agenten, Bestätigung für nicht Umkehrbares, Mieter-Vorauswahl, Datenschutzprüfung vor dem Pilot. | Test: eingesäte Namen und Werte tauchen nirgends auf, Ablauf ohne Fleet-Verbindung, Widerruf, fremdes Gateway, Mieterkonto an allen Werkzeugen |
| R11 | Heartbeat-Erweiterung für Verschleißwerte (`storage`) ändert das Fleet-Protokoll. | Versionierung im Fleet-Repository, ältere Agenten ohne das Feld bleiben gültig. | Test im Fleet-Repository |

## Umsetzung nach der Hardware-Entscheidung (Vorschlag, keine Zusage)

Die Hardware-Entscheidung ist gefallen (CM5 mit 64 GB, bestellt am 2.12.2026). Die Schritte unten sind als Karten im Gateway-Image-Plan angelegt (Kartenkennung am Ende jedes Schritts). Reihenfolge nach Nutzen und Risiko. Jeder Schritt ist ein eigener Auftrag mit eigenem Review.

1. **Spike R1** (Labor, auf dem gelieferten CM5102064: `tryboot` bestätigen oder auf U-Boot ausweichen, Lebensdauerwerte und `fsync` prüfen) und Festlegung des Bootloader-Pfads. Karte BAC55EB3.
2. **Lokaler Gesundheitszustand** in thermoctl (R6) implementiert und Ende zu Ende getestet. Sicherheitsreview in der Hauptsession. Karte 076F2F26.
3. **N−1-CI-Job** (R8) gegen den aktuellen Bestand der 73 Revisionen als Ausgangsbasis. Bestehende Ausnahmen offenlegen. Karte 59CE18DD. **Umgesetzt:** CI-Job `vorgaenger`, Ausnahmen und die Lücke beim Start auf unbekannter Revision stehen in [STATUS.md](STATUS.md).
4. **Datenpunkt** (DB, z2m, Matter) als [Befehl](datenpunkt.md) samt Wiederherstellung und Test mit beiden Datenbanken umgesetzt. Karte 0C0A328C.
5. **Watchdog-Erweiterung** (Fleet-Repository): Slot-Bestätigung, Rückfallregeln, Rollback-Befehl, Audit. Karte 3593BA93.
6. **RAUC-Bundle-Erzeugung und Fleet-Auslieferung**, lokal per Konsole/USB zuerst. Karte 862A5E97.
7. **Verschleiß-Telemetrie:** Agent liest die Werte, Fleet zeigt sie an (Protokollerweiterung, Anzeige, Posteingangseintrag), mit Test und Anzeigebild hell und dunkel. Karte 027AE586.
8. **MCP, zwei getrennte Aufträge:**
   - **thermoctl-fleet-mcp:** Freigabe, Endpunkt, Werkzeuge am Agenten, Audit, nach der Datenschutzprüfung. Reihenfolge Sehen, Prüfen, Beheben. Karte 727E6FCC.
   - **thermoctl-mcp für Mieter:** Vorauswahl, Prüfung aller Werkzeuge mit Mieterkonto, Weg von außen. Karte C6CECDCD.
   - **Eingeschränkte Shell über MCP** auf allen Gateways (Entscheidung 9). Karte 068303EB.
   - **Stellprobe** als Domänenfunktion in thermoctl, sicherheitsrelevant. Karte E5305D78.
9. **Gateway-Profil für SQLite** festschreiben und mit der Stromausfall-Prüfung abnehmen. Karte 4CAA4342.
10. **Abnahme am echten Muster** (nächster Abschnitt) und erst danach eine Pilotwohnung. Karte F89D4434.

## Abnahme (muss jemand ansehen, Tests allein reichen nicht)

- Probestart mit absichtlich defektem Kernel, defektem Dienst, hängendem Regelzyklus und fehlendem Funkstick: jeweils automatischer Rückfall innerhalb der Frist, Zeit gemessen.
- Strom ziehen in jeder Phase aus „Stromausfall“, mindestens 50 Läufe, danach lauffähiger Stand und konsistente DB.
- Rollback von Hand über Konsole und Fleet, danach Pläne, Zonen, Zigbee-Geräte und Matter-Anbindung unverändert nutzbar.
- N−1-Lauf mit echten Datenbeständen (anonymisiert), beide Datenbanken.
- Fernzugang nach einem Systemupdate mit absichtlich defektem Modemtreiber: Rückfall nach dem Fenster.
- Schreibvolumen der eMMC über mehrere Tage und Hochrechnung gegen das Datenblatt.
- Verschleißwerte des Pilotmoduls (Lebensdauer A/B, Vorlaufwert) liegen in Fleet an und ändern sich plausibel mit dem Schreibvolumen.
- Stromunterbrechungen unter Schreiblast: danach `integrity_check` ohne Befund, `synchronous`-Einstellung als `FULL` ausgelesen.
- thermoctl-fleet-mcp: ohne Freigabe keine Auskunft, mit Freigabe nur das eine Gateway, nach Fristablauf (auch bei getrennter Fleet-Verbindung) und nach Widerruf kein Zugriff, Audit auf Gateway und Fleet stimmt überein.
- thermoctl-fleet-mcp: Eine Person liest die Antworten aller Werkzeuge an einem Gerät mit echten Raum- und Gerätenamen und findet keine davon, auch nicht in Logs.
- Trennung: Ein Token von thermoctl-mcp wird von thermoctl-fleet-mcp abgewiesen und umgekehrt.
- thermoctl-mcp: Ein Mieterkonto kann bedienen und lesen, aber weder Regelparameter ändern noch die Anlage umbauen.
- Eingeschränkte Shell: endet nach spätestens 1 Stunde von selbst; Datenbank, Schlüssel, WLAN-Profil und Journal sind mit dem Konto nicht lesbar; Befehle stehen im Protokoll von Gateway und Fleet.
- Stellprobe am Muster: ein Ausgang, Rückkehr spätestens nach 5 Minuten, auch wenn die Verbindung während der Probe abreißt; im Trockenlauf abgelehnt; Eintrag im Protokoll des Gateways.

## Entscheidungen

**Entschieden von Lino am 2.12.2026 (Review 089BE52E): alle vier Entscheidungen der Vorlage wie empfohlen.** Mit der Bestellung der Pilothardware am 2.12.2026 (Karte 4366C90C) ist auch die Frage „welches Modul“ beantwortet: **CM5 mit 64 GB eMMC**, kein CM4.

| # | Frage | Entscheidung |
| --- | --- | --- |
| 1 | A/B mit RAUC (zweistufig) oder nur Anwendungsrollback mit Vor-Ort-Systemupdates? | **A/B mit RAUC, zweistufig** (Empfehlung) |
| 2 | eMMC-Größe für den Pilot | **64 GB**, bestellt als CM5102064 (die Vorlage empfahl mindestens 32 GB) |
| 3 | Rückfallzeit bei fehlendem Fernzugang länger als 15 min? | **Ja, 30 min als benannte Ausnahme** (Empfehlung) |
| 4 | Verlust von höchstens dem Beobachtungsfenster an Historie bei fehlgeschlagener Migration? | **Ja, bis 10 min, mit Meldung** (Empfehlung) |
| 5 | Wartungs-MCP: wie weit? | **Nicht künstlich beschränken**, vom Bedarf des Technikers her, gegebenenfalls auch SSH über MCP (Lino, abweichend von der engeren Empfehlung) |
| 6 | Datenschutz der Wartung | **Keine sensiblen Daten im Wartungs-MCP.** Mieter nutzen MCP auch, deshalb `thermoctl-fleet-mcp` und `thermoctl-mcp` klar getrennt. Die Prüfung der Rechtsgrundlage vor dem Pilot bleibt offen. |
| 7 | Datenbank des Gateways | **SQLite**, mit festgeschriebenem Profil (Empfehlung) |
| 8 | Verschleißwerte in Fleet | **Ja**, Ampel und Hochrechnung (Empfehlung) |
| 9 | SSH über MCP? | **Eingeschränkte Shell ohne Root, eigene Freigabe (1 h), für alle Gateways** (Lino 3.12.2026, Review 53967C93; die Empfehlung sah nur Pilotgeräte vor). „SSH nur über USB-C“ (763F0B77) gilt damit nur noch für den Zugang vor Ort. |
| 10 | Stellprobe aus der Ferne? | **Ja**, ein Ausgang, höchstens 5 Minuten, einzige Ausnahme (Empfehlung) |
| 11 | Neue Wartungsbefehle schon im Pilot? | **Ja**, ab dem Pilot statt nach einer Heizperiode; die Fleet-Spezifikation wird nachgezogen (Empfehlung) |

Für Lino ist in diesem Dokument nichts mehr offen. **Vor dem Pilot bleibt die Datenschutzprüfung:** ob Wartung, Shell und Stellprobe in bewohnten Wohnungen eine Zustimmung oder vertragliche Grundlage der Mieter brauchen, und was in die Datenschutzhinweise gehört.

## Quellen

- Bootlin, [Safe updates using RAUC on Raspberry Pi 5](https://bootlin.com/?p=19769) (RAUC mit Raspberry-Pi-Firmware und `tryboot`, ohne U-Boot).
- Raspberry Pi, [config.txt und autoboot.txt](https://www.raspberrypi.com/documentation/computers/config_txt.html) (A/B-Muster `tryboot_a_b`, `[tryboot]`-Abschnitt, Grenze 512 Byte).
- Ubuntu, [A/B boot on Ubuntu for Raspberry Pi](https://ubuntu.com/hardware/docs/boards/explanations/piboot-ab/) (Rückfallverhalten, Probestart ist flüchtig).
- Community-Projekt, [RAUC A/B OTA für CM5 via tryboot](https://codeberg.org/buildacubesat-project/bac-software/pulls/84) (`bootloader=custom`, Kaltstart löscht das Flag).
- RAUC, [Integration](https://rauc.readthedocs.io/en/v1.12/integration.html) und [U-Boot-Bootmeth](https://docs.u-boot.org/en/latest/develop/bootstd/rauc.html).
- Leon Anavi, [Exploring Open Source Dual A/B Update Solutions](https://fosdem.org/2025/events/attachments/fosdem-2025-6299-exploring-open-source-dual-a-b-update-solutions-for-embedded-linux/slides/236750/leon-anav_nHAgFc8.pdf) (Vergleich RAUC, Mender, SWUpdate).
- [Mender Hub: autoboot.txt auf Raspberry Pi](https://hub.mender.io/t/using-autoboot-txt-on-raspberry-pi/6012).

- SQLite, [Write-Ahead Logging](https://www.sqlite.org/wal.html), [Atomic Commit](https://www.sqlite.org/atomiccommit.html) und [PRAGMA synchronous](https://www.sqlite.org/pragma.html#pragma_synchronous) (Garantien bei Stromverlust, Abhängigkeit von `fsync`).
- JEDEC eMMC 5.1 (JESD84-B51), Register `DEVICE_LIFE_TIME_EST_TYP_A/B` und `PRE_EOL_INFO`; Linux-Kernel, [`drivers/mmc/core/mmc.c`](https://github.com/torvalds/linux/blob/master/drivers/mmc/core/mmc.c) (sysfs-Attribute `life_time`, zwei Werte, und `pre_eol_info`; im Quelltext am 2.12.2026 gesehen, die ABI-Dokumentation nennt sie nicht).
- [Model Context Protocol, Spezifikation zu Autorisierung und Sicherheit](https://modelcontextprotocol.io/specification) (Rechtemodell, Eingaben aus Fremdtext).
- Fleet-Repository (nicht öffentlich), Stand 2.12.2026 gelesen: Spezifikation Abschnitte 6, 7, 21.4 und 21.5, `protocol/commands.py`, `image/common/technician/README.md`.

Die Quellen wurden am 2.12.2026 gesucht, nicht im Einzelnen geprüft. Die Quellen belegen `tryboot` mit RAUC für Pi 5 und CM5, nicht für das konkret gelieferte Modul. Das bestätigt erst der Spike (R1). Für das CM4 gibt es keine Quelle, es wird nicht weiterverfolgt.
