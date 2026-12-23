# Rust Stufe 1: Verträge eingefroren

Stufe 1 aus [konzept-rust.md](konzept-rust.md). Python regelt weiter unverändert; nichts davon läuft auf der Anlage oder
liegt im Abbild.

## Was da ist

| Ordner | Inhalt |
| --- | --- |
| `contracts/control/` | Regelentscheidung, PI, Notbetriebs-Stellpläne, Fenster-Temperatursturz |
| `contracts/scenarios/` | Ereignisabläufe mit Uhrzeit und erwarteter Entscheidung samt DB-Zeilen: Zeitumstellung, Uhrsprung, Sensorausfall, Notbetrieb, Frost bei offenem Fenster, Mindestzeiten, Start ohne Verlauf, Übersteuerung, Neustart |
| `contracts/mqtt/`, `contracts/api/`, `contracts/documents/` | MQTT-Topics, Befehle und Discovery; REST-Anfragen mit Antwort und DB-Änderung; OpenAPI, MCP-Werkzeuge, DB-Schema |
| `contracts/matter/` | Verhalten der Node-Matter-Bridge |
| `contracts/watchdog/`, `contracts/fleet/` | Go-Watchdog, LEDs, Restore-Manifest; Protokoll zwischen Agent und Fleet |

Fixierte Stände: thermoctl ab Commit `b538ef95` (0.38.0, Alembic-Head `d3a9f1c7b5e2`), thermoctl-fleet `d627d8bd`
(`tools/contracts/fleet.sh`).

## Bauen und prüfen

Erzeugen und Prüfen der Testdaten: [contracts/README.md](../contracts/README.md). Rust (Werkzeuge über
[rustup](https://rustup.rs)):

```
cd rust
cargo test                  # Testdaten laden, Vergleich prüfen
cargo test -- --ignored     # rot, bis Stufe 2 den Regelkern portiert
```

Wer das Verhalten absichtlich ändert, erzeugt die Testdaten neu und committet sie mit der Änderung.

## Noch nicht erfasst

- Abläufe über die Dienste für PI, Urlaub, `valve_protection`, Außen-/Solarwerte und Temperatursturz (die reinen
  Funktionen sind teilweise erfasst), MQTT-Veröffentlichung und -Befehlsausführung im Ablauf.
- REST nur in Auswahl, MCP nur als Werkzeugliste ohne Aufrufe, Weboberfläche über die bestehenden Browsertests.
- MariaDB-Schema: Die Abläufe laufen gegen beide Datenbanken, das Schema-Dokument nur gegen SQLite.
- Watchdog-Hauptschleife, LED-Hauptschleife, Restore-Mover jenseits der Manifestprüfung; HTTP-Endpunkte von Fleet nur als
  Schemas.

## Aufgefallen, unverändert übernommen (vor Stufe 2 zu entscheiden)

- Start ohne Messwert: Die erste Entscheidung ist `aus`; danach gilt die Mindestdauer dieses Zustands auch dann, wenn
  gleich darauf ein kalter Wert kommt.
- Uhr springt zurück: Messwerte „aus der Zukunft“ gelten nicht, die Zone meldet `keine_quelle` mit Entscheidung `aus`;
  der Begründungstext nennt danach eine negative Dauer („seit -3540s“).
- REST liefert Zeitpunkte ohne Zeitzone.
- Watchdog und LED-Dienst bewerten Zeitstempel aus der Zukunft und eine Zustandsdatei ohne `since` unterschiedlich.
- `Reconcile` meldet `rolled_back` auch, wenn der Rückfall gescheitert ist.
