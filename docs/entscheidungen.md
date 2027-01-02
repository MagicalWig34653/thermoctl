# Entscheidungen

Kurze ADRs: Datum, Entscheidung, Grund. Neue Einträge oben.

## 2027-01-02 · Wasserzähler: Seite „Zähler“ (Karte D9336213)

- **Eigene Adresse `/ui-api/meters`** über denselben Domänenfunktionen wie REST und MCP, Navigation nur mit
  `meter.manage`. Grund: Das Konzept nennt die Seite den einzigen Ort zum Verwalten.
- **Schalter heißt „Auf Wasser ohne Pause achten“**, nicht „Melden, wenn …“ wie im Entwurf. Grund: Es wird noch keine
  Meldung gesendet; der Hinweis steht beim Zähler (nur mit `meter.read`).
- **Vor dem ersten neuen Wert** steht „Noch kein neuer Wert“ statt „Kein Empfang“. Grund: Direkt nach dem Übernehmen
  oder einem Neustart ist nichts gestört.
- **Tauschdatum ist ein Tag:** heute zählt als jetzt, ein früherer Tag als dessen Ende am Ort der Anlage.
  Grund: Der alte Zähler kann an dem Tag noch nachmittags gemeldet haben.
- **Dialoge nennen den Zähler, auf dem sie geöffnet wurden** (Gegenlesen Codex). Hat ihn inzwischen jemand
  getauscht oder entfernt, ändert sich nichts. Raum und Name werden einzeln gespeichert.
- **Stichtag als Tag und Monat** wählbar. Grund: REST erlaubt jeden Tag, die Oberfläche soll nicht weniger können.

## 2027-01-01 · Wortwahl aus der UX-Prüfung (Karte 6172FE77)

- **Lesen und Schreiben melden Netzfehler verschieden** (`accessFailure`, `scheduleFailure` mit `'read'`). Grund:
  Beim bloßen Laden kann keine Änderung offen sein; derselbe Satz wie bei den Räumen.
- **„Regelentscheidungen“ statt „Schattenentscheidungen“** in der Oberfläche. Grund: Aufbewahrt werden alle
  Entscheidungen, und „Schatten“ ist ein Wort aus der Entwicklung.
- **„gültig unbegrenzt“** für Zugänge ohne Ablauf statt „gültig bis unbegrenzt“.

## 2026-12-31 · Gleichzeitig gelöschte Zeile ist eine gleichzeitige Änderung (Karte 0E1BC613)

`serialized_change` behandelt `StaleDataError` wie die übrigen Kollisionen (409 statt 500). Grund: Der
MariaDB-Lauf der CI traf beim Profilwechsel gegen das Löschen derselben Gruppe auf eine 500; der Fehler stammt
nicht aus den Wasserzählern. Behoben am zentralen Schutz statt je Endpunkt.

## 2026-12-28 · Wasserzähler: Rechte, REST und MCP (Karte 0E1BC613)

- **`meter.read` in keiner Gruppe, auch nicht in „Verwaltung“ bei der Ersteinrichtung.** Grund: Die Karte sagt „in
  keiner Gruppe vorbelegt“; der Verbrauch sagt, wer zu Hause ist. Wer Gruppen verwaltet, gibt es sich selbst.
- **`meter.manage` ist anlagenweit** und geht beim Upgrade an Gruppen mit anlagenweitem `device.manage`. Grund: Funde
  haben keinen Raum; ohne die Zuteilung könnte nach dem Upgrade niemand einen Zähler übernehmen.
- **Liste und Einzelabruf auch mit `meter.manage` allein**, dann ohne Werte. Grund: Konzept Abschnitt 5 („zeigt Nummer,
  Raum und Empfang“); zum Verwalten braucht es die Messstellen.
- **Verschieben schützt den Verlauf:** In einen Raum, dessen Verbrauch man sieht, kommt eine Messstelle nur mit
  `meter.read` für den bisherigen Raum. Entfernen und neu Übernehmen bleibt möglich: Stand und neuer Verbrauch sind
  dann sichtbar, der Verlauf nicht. Das verlangt `meter.manage` und steht im Audit-Protokoll.
- **Tausch ohne `meter.read`:** Ein Endstand unter dem letzten Stand wird auf diesen angehoben statt abgelehnt. Grund:
  Sonst lässt sich der Zählerstand durch Probieren ermitteln.
- **Anfangsstand ohne Angabe = gemeldeter Stand**, ohne ihn auszugeben. Der Endstand beim Tausch ist immer anzugeben.
- **Stichtag nur in den Vorgaben**, auf alle Messstellen geschrieben. Grund: Das Konzept führt ihn unter „Hinweise und
  Aufbewahrung“, nicht bei der Messstelle.
- **Grenzen:** Empfang `weak` unter −90 dBm (Annahme, nicht am Gerät gemessen); Dauerlauf 1 bis 48 Stunden;
  Stundenwerte 3 bis 365 Tage (der Dauerlauf braucht bis zu 49 Stunden), Tageswerte 31 bis 3650 Tage.
- **Kein Schalter für die Dauerlauf-Meldung**, solange keine Meldung gesendet wird.

## 2026-12-28 · Die neuen Wörter gelten auch nach außen (Karte 404D31D2, Abnahme)

Entscheidung: „eingeschaltet“, „nur zur Probe“ und „fester Rhythmus“ ersetzen die alten Wörter auch in den Namen für
Home Assistant und Apple Home, in MCP-Beschreibungen und in gespeicherten Bezeichnungen (Migration `a41d9c02e7b5`,
nur Daten). Kennungen (`unique_id`, Topics, Rechtecodes) bleiben. Grund: Die Abnahme beanstandet zwei Namen für
dasselbe; ein Rest in Home Assistant wäre genau das. Ein Home-Assistant-Nutzer sieht den neuen Anzeigenamen.

## 2026-12-27 · Protokollwerte werden erst in der Oberfläche übersetzt (Karte AC558432)

Entscheidung: Änderungsart, Quelle, Feldnamen, Zeitpunkte und das Dezimalkomma setzt die Ereignisseite
(`lib/history/reports.ts`). Gespeicherte Texte, REST und MCP bleiben unverändert. Grund: So stimmen auch alte
Einträge, ohne Migration, und der Rust-Port muss nicht mitziehen.

## 2026-12-27 · Ein Weg je Aufgabe: Gerätekarte nur zum Ansehen (Karte 404D31D2)

Entscheidung (Lino: „Alle vier wie vorgeschlagen bauen“): Gerätekarte, ihre Liste und das Anlagenbild zeigen nur.
Zugeordnet wird unter „Geräte & Zuordnung“, die Quelle eines Displays unter „Bediengeräte“. Damit keine Funktion
verloren geht, stehen dort auch Displays ohne Bediengeräte-Rolle und ohne Raum sowie freie Fühler als Quelle
(Rechte wie bisher: ohne Raum nur anlagenweit). Ersetzt für die Oberfläche die „eine Linie ziehen“-Wege aus den
Hotfixes 2 und 3; deren Regeln gelten unverändert. „Trockenlauf“ heißt in der Oberfläche „Nur zur Probe“, das
Kürzel eines Modus vergibt der Server.

## 2026-12-27 · HIG-Vorschläge: Wörter, Einheiten, ein Weg (Karte 404D31D2)

Entscheidung (Lino: „Alle vier wie vorgeschlagen bauen“): (1) „Verbindungen“ und „Verbund“ zeigen Alltagswörter; die
Variablennamen fallen weg, Homebridge und die Instanzkennung sind eingeklappt. Beim Anlegen eines Raums leitet der
Server den technischen Namen aus dem Anzeigenamen ab (`technical_name_for`); Bearbeiten und REST bleiben. (2) Dauern
haben eine wählbare Einheit (gespeichert wird weiter in Sekunden), der 1/0-Wert ist ein Schalter, die Zeitzone eine
Liste, der Standort lässt sich vom Gerät übernehmen. (3) „<Tag>: zwei Zeiten“ und die zweite Matter-Karte sind
entfernt.

## 2026-12-26 · Voller Lauf: parallel statt aufgeteilt, keine Emulation, kein doppelter Abbildbau (Karte DCDF05FC)

(1) pytest läuft in einem Job je Datenbank mit `-n auto`, nicht in mehreren Jobs. Grund: Aufteilen auf Jobs verkürzt
nur die Wartezeit, nicht die Rechenzeit. Jeder Prozess hat eine eigene Datenbank; die Dateien mit echten Migrationen
teilen sich einen Prozess, weil die MariaDB-Migrationssperre serverweit ist (`tests/conftest.py`).
(2) Die Endpunktabdeckung braucht alle Aufrufe des Laufs: Die Prozesse schreiben sie nach
`THERMOCTL_ENDPOINT_RECORD`, der Test läuft danach einmal. Kein Test entfällt.
Im selben zweiten Schritt laufen die Gateway-Gesundheitstests (`tests/test_gateway_health.py`) und die
Anmelde-Pool-Tests (`tests/test_login_pool.py`) einzeln, weil ihre Zeitmessungen unter Parallel-Last kippen; die 100-%-Schwelle gilt für beide Schritte zusammen.
(3) arm64 baut auf `ubuntu-24.04-arm` statt unter QEMU. Beim Push auf `main` und bei Tags entfällt `docker-build`:
`docker.yml` baut, prüft und veröffentlicht je Architektur nach Digest und setzt die Tags erst, wenn beide grün sind.
(4) MariaDB in `pruefen` liegt auf tmpfs; die Testdaten braucht nach dem Lauf niemand.
(5) Rust: `rust/target`, die Cargo-Registry und `cargo-audit` liegen im Actions-Cache.

## 2026-12-26 · Drei Teststufen und Nachtlauf (Karte DCDF05FC)

(1) `tools/test_level.py` wählt aus den geänderten Dateien `docs`, `small` oder `full`; der Job
`test-scope (<Stufe>)` ist das eine Ergebnis. Grund: Vorgabe Lino (25.12.), Vorlage db-manager PR #23.
(2) `small` ist eine Positivliste: Aussehen, Hilfetexte, Verlaufsanzeige und Leerzustände der Oberfläche,
Glossar, Verlaufsbericht, Anlagen- und Datenflussbild, Projektseite, einzelne Browsertests. Alles andere ist
`full`, auch jede neue Datei. Grund: Heizungssteuerung ist immer voll; im Zweifel zu viel statt zu wenig prüfen.
(3) `docker.yml` und `rust.yml` werden von `ci.yml` aufgerufen. Ein Abbild entsteht erst nach grünen Tests,
`latest` nur aus einem `v*`-Tag und der ist immer `full`. „Add-on mitziehen“ hängt deshalb am Lauf `CI`.
(4) `nightly.yml` ist der einzige Zeitplan (ersetzt „keine Zeitpläne“ aus Karte 94D12E76): 01:23 UTC, startet
`full` nur, wenn der Stand von `main` noch keinen grünen vollen Lauf hat.

## 2026-12-25 · Plus/Minus bei gespeicherter 0 °C geht vom angezeigten Wert aus (Karte D97A8012)

Entscheidung: Ist beim Frostschutz 0 gespeichert, rechnet `step_setpoint` vom angezeigten Wert, den der Aufrufer
mitgibt, ohne Angabe von 16 °C. Ersetzt wird die 0 nur, solange sie noch dasteht (eine Anweisung mit Bedingung), damit
von zwei gleichzeitigen Schritten keiner verloren geht. Zeigt die Oberfläche selbst 0,0 (Zeitplanpunkt oder
Übersteuerung auf Frostschutz), ist das der angezeigte Wert, der Schritt ergibt ±0,5 °C.
Grund: Ein Druck auf Plus bei angezeigten 16,0° speicherte 0,5 °C. Was eine gespeicherte 0 allgemein bedeutet, bleibt
offen (Karte A1); Anzeige und Regelung sind unverändert. Die 16 ohne Angabe deckt eine veraltete Seite ab, deren
Modus inzwischen gewechselt hat.
Dazu: `POST /ui-api/rooms/{id}/setpoint-step` wiederholt bei zwei sich überlappenden Klicks einmal, wie das Speichern.
Vorher bekam der zweite unter SQLite „database is locked“ und sein Schritt fehlte (auch ohne gespeicherte 0).
Nachtrag 2026-12-29: `browser_tests/test_room_mode_setpoints.py` läuft in der CI bei jedem vollen Lauf und bei
kleinen Oberflächenänderungen (`BROWSER` in `tools/test_level.py`). Grund: Der Ablauf ändert den gespeicherten Frostsollwert.

## 2026-12-25 · Neuer Raum kommt auch auf gespeicherte Übersichten (Karte 28CE5F73)

Entscheidung: `domain.zones.create_zone` trägt in jede gespeicherte Anordnung eine Raumkachel ein
(`domain/dashboard_rooms.py`), also bei jedem Anlegeweg (Oberfläche, REST). Ohne Migration.

- **Raum-Abschnitt** ist ein Abschnitt mit mindestens einer Kachel der Art „Raum“ oder ein leerer Abschnitt mit dem
  Titel „Deine Räume“ (gespeichert, bevor es Räume gab). Gewählt wird der mit den meisten Raumkacheln, bei Gleichstand
  der obere; volle Abschnitte werden übersprungen. Je Anordnung genau eine Kachel, am Ende des Abschnitts.
- **Entfernte Räume bleiben weg,** weil nur der neue Raum dazukommt.
- **Rechte:** Die Kachel wird für jedes Konto gespeichert und erst beim Lesen gefiltert. Grund: Rechte auf einen Raum
  lassen sich erst nach dem Anlegen vergeben. Speichert ein Konto vorher selbst, fällt die unsichtbare Kachel weg.
- **Version** zählt mit, damit ein offener Editor den neuen Raum nicht unbemerkt überschreibt (409 wie bisher).
- **Gleichzeitiges Schreiben** (MariaDB): Anlegen bzw. Speichern antwortet mit 409 „bitte erneut versuchen“, nichts
  wird halb angelegt. Kein automatischer zweiter Versuch, weil er die Transaktion des Aufrufers verwerfen würde.
- **Vorlagen** bleiben unverändert: Sie sind vom Admin zusammengestellt, keine Übersicht eines Kontos.

Ersetzt den „Offen“-Satz im Eintrag vom 18.12. (Karte BED736B4).

## 2026-12-25 · HIG-Bilder heißen `review-pictures-hig`; Pflege-Bericht nicht im Repo (f-103e3f54)

(1) Das CI-Artefakt `hig-shots` heißt jetzt `review-pictures-hig`, bleibt 3 Tage und lässt den Lauf nicht rot werden,
wenn das Hochladen scheitert. Grund: Actions-Speicher ist knapp (`regelwerk_pruefen.py --artefakte`); Abnahme-Bilder
dürfen auch bei grünem Lauf entstehen. (2) Berichte der Pflege-Runden gehen an die Karte, nicht mehr nach `docs/`.
Grund: Vorgabe Lino (20.12.).

## 2026-12-25 · HIG-Nachbesserung: Rückfrage in allen Formularen, Browsertests zuerst (Karte 404D31D2)

Entscheidung: (1) Auch Formulare ohne „Speichern“-Zeile (Bediengeräte, Modi, Urlaub, Abwesenheit, neue Zeit, zwei
Zeiten, Passwort, Meross, Meldungs-Adresse, Übersicht anpassen) fragen beim Verlassen. (2) In der CI laufen die
Browsertests vor der langen Suite und legen Bilder als Artefakt `hig-shots` ab. Grund: Abnahme f-df680c94, Befund 4
und 5; ein roter Browsertest kommt so nach Minuten statt nach einer halben Stunde.

## 2026-12-24 · Konto sperren, Gerätezuordnung, Ende einer Übersteuerung (Karte AC558432)

- **Sperren beendet auch Sitzungen und entfernt Passkeys**, dauerhaft wie die Token (Eintrag vom 5.12.). Grund: Nach
  dem Entsperren soll nur das Passwort gelten. Beim Entsperren wird beides noch einmal geräumt, weil vor dieser
  Fassung gesperrte Konten es noch haben; Token rührt das Entsperren weiter nicht an.
- **Sperren und Entsperren** gehen nur innerhalb der eigenen Rechte, wie Passwort und Gruppe.
- **Ein nicht sichtbares Gerät gilt überall als unbekannt** (`hidden_device_ids` in `domain/authz.py`, eine Regel für
  Oberfläche und REST). Geräte ohne Raum bleiben zuordenbar; `require_readable_device` wäre dafür zu streng.
- **REST:** Fühler einer Zone zu ändern, auch beim Anlegen, verlangt zusätzlich `device.manage`. Dieselbe Liste
  zurückzuschicken nicht, damit Name oder Reihenfolge mit `zone.manage` allein änderbar bleiben. Ein nicht sichtbarer
  Fühler wird dort wie ein unbekannter mit 422 abgelehnt (nicht 404: das meldet hier die fehlende Zone).
- **Übersteuerung beenden** geht auf jedem Weg über `change_log.cancel_override`. Am Wandtablett steht im Protokoll das
  Token, keine Person; über MQTT nur die Quelle `system`.
- **Zusammengeführt mit der Pflege (Karte E94D908D):** Dort beendet das Sperren nur die Sitzungen; diese Fassung
  umfasst das und gilt (Vorgabe der Karte AC558432).

## 2026-12-24 · HIG-Behebung: 200 % Schrift, ungespeicherte Eingaben, Dialoge deckend (Karte 404D31D2)

Entscheidung: (1) Schriftgrößen in `rem`; bei 200 % Wurzelschrift darf nichts überlappen oder seitlich
überstehen (`browser_tests/test_hig_high.py`, läuft in CI). (2) Formulare mit „Speichern“-Zeile, Gruppenrechte und
Raum-Modi fragen beim Verlassen mit `window.confirm` (`lib/unsaved.ts`). (3) Dialoge sind deckend: Der alte
Hintergrund verwies auf eine nicht definierte Variable und war dadurch durchsichtig; „Glow“ Stufe 6 lässt
Dialoge jetzt ebenfalls deckend. Sichtbare Änderungen aus B2, B4, B5, B6 werden erst nach Linos Ja gebaut.
Grund: HIG-Prüfung 17020DE0; bei normaler Schriftgröße sieht alles aus wie vorher (Ausnahme: Reiter unter
„Personen & Rechte“ ragen nicht mehr aus der Leiste).

## 2026-12-25 · Freigabe 0.39.0 ohne Markierungsmigration

0.39.0 kommt vom heutigen `main`, nachdem 0.38.1 zurückgeführt ist. Grund: Mit der Wasserzähler-Migration
`b7e2c4a91f63` hat die Freigabe schon einen eigenen Alembic-head; eine leere Markierung wäre überflüssig. Die offenen
PRs #179 und #180 sind nicht Teil der Freigabe.

## 2026-12-25 · Gateway-Abbild: keine sicheren Cookies, weil thermoctl nur an Loopback hängt (Karte 2E6BF633)

Im Gateway-Abbild (thermoctl-fleet, `image/common/agent-compose.yml`) veröffentlicht Docker den Port nur an
`127.0.0.1`; der Zugang läuft durch einen SSH-Tunnel über USB-C. `THERMOCTL_SECURE_COOKIES` bleibt aus. Grund: Über
`http://127.0.0.1` nimmt WebKit ein `Secure`-Cookie nicht an, TLS auf Loopback brächte keinen Schutzgewinn. Die
Startwarnung bleibt unverändert, weil der Dienst die Freigabe nicht sehen kann und der Fleet-Agent ihren Wortlaut kennt.
Erklärt in [self-hosting.md](self-hosting.md) und in der Aufbau-Anleitung von thermoctl-fleet.

## 2026-12-25 · Pflege-Runde: Karten in der Doku, Verhalten bei gespeicherter 0 °C noch offen

Befunde und Karten stehen in [pflege-2026-12-25.md](pflege-2026-12-25.md), nichts umgesetzt. Grund: Die Umsetzung folgt
Karte für Karte. Ob eine gespeicherte 0 °C als Frostsollwert überall als „nicht gesetzt“ oder als 0 °C gilt (Karte A1),
ist nicht entschieden, weil es das Heizverhalten ändert.

## 2026-12-24 · Dateinamen in Migrationen, Werkzeugen und Tests sind Englisch (Karte 03185885)

- Umbenannt, ohne Alias oder Weiterleitung. Alembic-Kennungen und Historie bleiben, nur der Namensteil danach ändert
  sich. Grund: Regel „Code nur Englisch“ (18.12.).
- Unverändert bleiben die Ausgaben der Projektseite (`site/glossar.html`, `glossar.js`, `stil.css`), weil es
  veröffentlichte Adressen sind.
- `tests/test_english_file_names.py` hält das fest (Wortliste; bei neuen deutschen Wörtern ergänzen).

## 2026-12-24 · Pflege: erst Python, dann Rust (Karte E94D908D)

- **Reihenfolge (Lino):** Python ist im Betrieb und wird zuerst geändert, Rust zieht nach.
- **Messwerte haben einen möglichen Bereich** (`plausible_number`), Temperatur −60 bis 125 °C. Grund: So weit reichen
  übliche Fühler; alles andere zählt als „kein Wert“.
- **Schaltbefehle über MQTT mit QoS 1 und 5 s Frist.** Grund: „gesendet“ soll „beim Broker angekommen“ heißen.

## 2026-12-24 · Wasserzähler: Was beim Empfang über MQTT gilt (Karte A47DD70E)

- **Zählerart und Einheit** kommen aus der Home-Assistant-Anmeldung des Boards (`…/total/config`). Grund: Die
  Wert-Nachricht der Firmware (Stand `6bc398c`) nennt beides nicht. Ohne Anmeldung wird ein Wert ignoriert.
- **Nur Wasser:** Wärmezähler und Heizkostenverteiler werden noch nicht angeboten (Konzept Abschnitt 2).
- **Retained:** nie gespeichert; ein nicht übernommener Zähler erscheint trotzdem sofort, ohne Empfangszeit.
- **Wiederholung des Boards:** Der erste live empfangene Wert nach einer Anmeldung zählt nicht, auch wenn die
  Anmeldung retained kam. Grund: Nach einer neuen Verbindung schickt das Board alte Stände ohne Retained-Kennzeichen;
  sonst landete der Verbrauch einer Funklücke an einem Tag statt geschätzt über alle Tage. Nach einem Broker-Neustart
  kann die Anmeldung vor dem Abo von thermoctl liegen. Preis: nach jedem neuen Abo ein ausgelassener Wert je Zähler;
  der Zählerstand ist fortlaufend. Das Konzept hielt die Wiederholung ohne Änderung am Board für nicht erkennbar.
- **„Nicht übernehmen“** wird mit den REST- und MCP-Funktionen gebaut (Karte 0E1BC613), nicht vorab ohne Aufrufer.
- **Fehler beim Speichern:** Die Nachricht wird verworfen und nur die Fehlerart protokolliert. Grund: Meldungstext
  und Topic könnten Nummer oder Stand enthalten, und der Zählerstand ist fortlaufend.

## 2026-12-24 · 0 °C als Frostsollwert wird abgelehnt (Karte F4821F93)

Entscheidung (Lino zu Frage 9C3BB414: „Mach das“): `check_setpoint()` in `domain/modes.py` lehnt 0 °C für den
Frostschutzmodus ab, damit gilt es für Oberfläche, REST, Wandtablett, Home Assistant, Tasten und Panel; auch ein
Schritt mit Plus/Minus landet nicht auf 0. Andere Modi und Werte neben 0 bleiben erlaubt. Gespeicherte Nullen ändert
niemand von selbst: Raumseite, REST (`notice`) und MCP (`read_setpoints`, `notice`) nennen sie. Wer 0 unverändert noch
einmal sendet, bekommt ebenfalls die Ablehnung.
Grund: Beim Ermitteln des Sollwerts zählt 0 als „nicht gesetzt“ (dann 16 °C), bei der Entscheidung als 0 °C.
MCP bekommt kein Schreibwerkzeug dafür: Laut [mcp.md](mcp.md) gibt es für Sollwerte bewusst keines, eine 0 kann dort
also nicht eingegeben werden.

## 2026-12-24 · Ersatzfühler fällt während der Rückkehrprüfung aus: Notbetriebs-Takt (Karte F4821F93)

Entscheidung (Lino zu Frage 21B2763B: „Dann läuft doch aber die automatic mit An und Aus in definierten
Zeitabständen“): Die Zone wechselt von `ersatzquelle` direkt nach `rueckkehrpruefung` gegen den Wandfühler, nicht über
`notbetrieb`. Beginn und Zählung der Prüfung bleiben, die Episode auch (keine zweite Meldung), die Übergabe an
Thermostate wird einmal fällig. Ist die Prüfung im selben Zyklus fertig, geht es direkt in den Normalbetrieb.
Grund: In der Stufe `ersatzquelle` ohne Ersatzwert griff kein Takt, die Heizung stand still. Über `notbetrieb` finge
die Prüfung von vorn an, obwohl der Wandfühler durchgehend misst. Der Takt beginnt weiter mit der Aus-Phase.
Folge für den Versand: Solange die Zone auf der Ersatzquelle regelt, schickt thermoctl selbstregelnden Ventilen keine
Raumtemperatur (`valve_commands()`, Rust `publish/mod.rs`), nur den Sollwert. Sonst machte der eigene Schreibbefehl die
Messung des Ventils zum Echo, und die Rückkehr des Wandfühlers löste selbst einen Notbetrieb aus.
Ventile im Modus `reading_only` bekommen danach (auch nach dem Notbetrieb) denselben Wert genau einmal erneut.
Hängt ein Ventil durch Altdaten in zwei Räumen (neu nicht mehr zuweisbar), schickt der gesunde Raum seine Messung
weiter; das bleibt bewusst so und ist nur durch Auflösen der Doppelzuordnung zu ändern.
Die Übergabe gilt je zusammenhängendem Notbetrieb: Wechselt die Zone zwischendurch auf die Ersatzquelle, werden die
Thermostate zurückgestellt, und ein späterer Rückfall in derselben Episode übergibt erneut (war schon so).

## 2026-12-24 · Taste mit unzulässigem Sollwert: Druck verwerfen, Messwerte behalten (Karte F4821F93)

Entscheidung: Führt ein Tastendruck auf einen unzulässigen Wert (0 °C beim Frostschutz, außerhalb −20 bis 35 °C), wird
nur der Druck verworfen und protokolliert. Grund: Der Fehler riss bisher die Messwerte derselben Nachricht mit.

## 2026-12-24 · Freigabe 0.38.1 vom Stand des ersten Tags nachgeholt (Karte 8E9EB365)

Entscheidung: `v0.38.1` zeigt auf `release/0.38.1` (erster Tag `90365dfc` plus Version, leere Markierung
`6a1e4c9d7b35` und die CI-Korrektur `f6d0a8ff`), nicht auf den heutigen `main`. Die Wasserzähler-Migration hängt auf
`main` hinter der Markierung.
Grund: Nachzuholen war das fehlende Abbild der angekündigten 0.38.1; die seither rund 100 Commits (neue Tabellen)
gehören nicht in eine Patch-Freigabe. Die umgehängte Migration war in keiner Freigabe.

## 2026-12-24 · Wasserzähler: Rechenregeln, die das Konzept offen ließ (Karte F60B82DD)

- **Sprung nach oben:** zurückgehalten ab mehr als 1 m³ plus 1 m³ je Stunde seit dem letzten Stand; ein späterer Wert
  (frühestens nach 5 Minuten), der dazu passt, bestätigt ihn. Grund: Das Konzept nennt keine Grenze; ein
  Wohnungszähler kommt im Alltag nicht darüber, und nach langer Funkstille wächst die Grenze mit.
- **Geschätzt:** Ein Tag gilt als geschätzt, wenn mehr als 2 Stunden Funkstille über Mitternacht reichen. Grund: Ein
  normaler Abstand zweier Meldungen um Mitternacht ist keine Lücke.
- **Stichtag und Monatsgrenze:** Der Stichtag steht je Messstelle (Vorgabe 31.12.), sein Stand zusätzlich in
  `meter_month`; über eine Lücke wird er anteilig berechnet.
- **Aufbewahrung:** vorerst fest (30 und 1.095 Tage). Einstellbar wird sie mit der Seite „Zähler“.

## 2026-12-23 · Heizstatus am Sonoff-Display: Konzept, noch keine Bauentscheidung (Karte F0EFFFC4)

Entscheidung: Vorschlag ist die Flamme über feste Komfortgrenzen (1 oder 50 °C), siehe
[Konzept](konzept-heizanzeige-display.md); gebaut wird erst nach einem Versuch am Gerät und Linos Ja.
Grund: Ob der schlafende Sensor den Wert ohne Tastendruck annimmt, ist ungemessen.

## 2026-12-23 · Rust: eine Typenbibliothek je Repository, eigener Dezimaltyp (Karte D17F92A0)

Entscheidung: `rust/` ist ein Workspace mit einem Ordner je Teil unter `rust/crates/`; gemeinsam ist nur
`crates/types`. Fleet-Server, Agent und Watchdog bekommen denselben Aufbau in thermoctl-fleet; zwischen den Repositories
werden Testdaten geteilt, kein Code. Zahlen rechnet ein eigener `Decimal` wie Pythons `decimal` (28 gültige Stellen),
Zeitpunkte `jiff`. Die Rust-Prüfungen laufen in einem eigenen Workflow auf amd64 und arm64.
Grund: Getrennte Ordner lassen mehrere Sitzungen gleichzeitig arbeiten, und Gerät und Cloud bleiben getrennt
auslieferbar. `rust_decimal` begrenzt die Nachkommastellen und kann PI-Zwischenwerte wie
`0.0006944444444444444444444444448` nicht halten; jede Abweichung im Regelkern wäre dann Rundung statt Befund.
Exponenten über ±1000 gibt es nicht: Zu kleine Werte runden wie in Python gegen null, zu große brechen laut ab.

## 2026-12-23 · Rust Stufe 1: Testdaten aus dem laufenden Code, Rust nur als Prüfbank (Karte E03698EF)

Entscheidung: Das heutige Verhalten liegt als erzeugte JSON-Testdaten in `contracts/`; Tests in Python und Node sowie
`tools/contracts/fleet.sh --check` schlagen bei Abweichung an. Die Go- und Fleet-Teile werden aus thermoctl-fleet an einem
fest eingetragenen Commit erzeugt, das Fleet-Repo bleibt unverändert. `rust/` enthält nur Lader und Vergleich, noch keine
portierte Regel; der Vergleichstest ist bis Stufe 2 mit `ignore` markiert.
Grund: Ein Port lässt sich nur gegen aufgezeichnetes Verhalten beurteilen; von Hand geschriebene Sollwerte wären eine
zweite Auslegung der Regeln, und ein roter Test im Lauf würde die CI blockieren.

## 2026-12-22 · Mieter-MCP von außen erst mit dem Mieter-Fernzugang (Karte C6CECDCD)

Entscheidung: In thermoctl wird dafür nichts gebaut. Der Mieterzugang gilt im eigenen Netz; für außen steht in
[MCP-Server](mcp.md), „Mieterzugang“, ein Entwurf, über den noch zu entscheiden ist (eigene MCP-Origin je Belegung,
Anmeldung nur am Gateway).
Grund: Den Mieter-Fernzugang gibt es in Fleet noch nicht, und eine Ausnahme vom Identitätsnachweis am Proxy
([Fleet-Konzept](konzept-fleet.md)) ist eine Zugriffsentscheidung des Projektinhabers.

## 2026-12-22 · Stromschnitt-Simulation vor dem Hardwarelauf (Karte 4CAA4342)

Entscheidung: `tools/power_cut_simulation.sh` prüft das SQLite-Profil mit dm-flakey-Schnitten (60 Runden, 0 Befunde) und
benutzt dafür das vorhandene Werkzeug `power_cut_check.py`; kein zweiter Prüfer. Der Lauf am CM5 bleibt offen.
Grund: SIGKILL verliert keinen Seitencache; der Blockschnitt belegt, dass `synchronous=FULL` wirkt (Gegenprobe NORMAL/OFF rot).

## 2026-12-20 · Ein Knopf zum Meross-Konto (Karte 53DB05D4)

Entscheidung: Auf „Verbindungen“ führt nur der Knopf oben zum Formular; die Meross-Kachel hat keinen eigenen.
Grund: Zwei gleiche Knöpfe auf einer Seite sind ein zweiter Weg zum selben Ziel; der obere ist am Telefon sofort sichtbar.

## 2026-12-19 · Meross-Status gilt nur für das aktuelle Konto (Karte 53DB05D4)

Entscheidung: Formular und Kachel lesen denselben letzten Versuch aus dem gemeinsamen
Anmeldespeicher. Nur Zeitpunkt und fest formulierte Ergebnisse gelangen zur Oberfläche.
Nach einem Kontowechsel oder Neustart steht die Prüfung bis zum ersten Versuch aus.
Grund: Alte Steckdosen bleiben für ihre Raumzuordnung erhalten. Sie belegen keine erfolgreiche
Anmeldung mit den aktuellen Daten. Eine zusätzliche Anmeldung würde das Anmeldelimit belasten.

## 2026-12-19 · Meross übernimmt bei der ersten Änderung das ganze Konto (Karte 53DB05D4)

Entscheidung: Wer nur ein Feld ändert, übernimmt die übrigen Werte mit in die Datenbank. Löschen leert
E-Mail und Passwort und setzt die Adresse auf die Standardregion Europa zurück.
Grund: Sonst könnte eine geänderte Add-on-Option nach dem Neustart eine andere E-Mail mit dem gespeicherten
Passwort verbinden oder nach dem Löschen wieder eine alte Adresse einsetzen.

## 2026-12-18 · Wandtablett im Notbetrieb ohne alten Messwert (Karte 0995CCA7)

Entscheidung (Lino: „Ja, „—“ und „Kein aktueller Wert““): Kacheln, Raumdialog und Tafel folgen derselben Regel wie
Raumliste und Übersicht (`istOf()`, `frontend/src/lib/rooms/logic.ts`): In der Stufe `notbetrieb` steht „—“ ohne
Einheit und „Kein aktueller Wert“, ohne Alter der Messung. `/kiosk-api` nennt dafür die Stufe (`emergency.stage`);
`temperature` bleibt in der Antwort. Ersatzquelle und Rückkehrprüfung zeigen weiter ihren Wert.
Ersetzt den Satz im Eintrag vom 6.12., der Kiosk blende den Wert schon selbst aus (tat er nicht).
Grund: Die alte Zahl stand groß da, als wäre sie aktuell.

## 2026-12-18 · Übersicht am Telefon: Reihenfolge als Liste im Anpassen-Modus (Karte BED736B4)

Entscheidung: Unter 768 px zeigt die Anpassen-Leiste die Abschnitte als Liste mit Auf/Ab; die Pfeile an den
Überschriften entfallen dort (Ziehen am Griff bleibt). Darüber unverändert. Gleicher Entwurf, gleiches Speichern,
kein neuer Endpunkt. Die Standard-Reihenfolge bleibt, wie sie ist: Lino hat „anpassbar“ gewählt, nicht „Räume zuerst“.
Grund: Das Umsortieren gab es schon, „Deine Räume“ lag am Telefon aber rund 3 000 px tief und „Speichern“ oben.
Nach der Abnahme: Die Anordnung gilt weiter je Benutzer, nicht je Gerät; die Liste sagt das. Rückfragen und
Meldungen der Leiste stehen direkt unter den Knöpfen und werden ins Bild gescrollt.

## 2026-12-18 · Meross-Konto wie die Adresse der Meldungen (Karte 53DB05D4)

Entscheidung: `setting.meross_api_base/_email/_password`, Umgebung nur Startwert (NULL = nie gesetzt, leer = gelöscht),
einzige Lesestelle `domain/meross_account.with_account`, Passwort nur schreibbar, im Klartext in der Datenbank wie der
Token. Eingabe auf „Verbindungen“. Eine neue Adresse verlangt das Passwort neu; sie muss `https` sein (Klartext nur
zum eigenen Rechner). Sitzung und Wartezeit werden verworfen, sobald ein anderes Konto gilt
(`meross_session.adopt_account`); die Schleife gleicht dann sofort ab, ohne laufende Schleife stößt das Speichern es an.
Ersetzt den Stand „Meross-Zugang nur Umgebung“.
Grund: Ein Weg wie bei den Meldungen; das alte Passwort darf nie an eine neue Gegenstelle gehen.

## 2026-12-18 · Regel- und Notfallweg: vier Kopien auf je eine Domänenstelle (Karte 06F23FFE)

Entscheidung: `domain.schedule.running_override` (statt `shadow_run._effective_override`),
`domain.statistics.switch_state` (statt `emergency_prior.commanded_state`),
`domain.device_assignment.source_device_ids` (statt `ingest.zone_sensor_device_ids`) und
`domain.schedule.moment_taken` (statt `ui_api_schedule._slot_taken`). `tests/test_one_copy_helpers.py` hält fest,
dass jede nur einmal definiert ist.
Grund: Zeilengleiche Kopien; im Regelweg läuft sonst eine Korrektur an einer Stelle an der anderen vorbei.
Verhalten unverändert.

## 2026-12-18 · Aufbewahrung und Web-Helfer: je eine Stelle (Karten 51DD9C34, 6E1CCA8A)

Entscheidung: Die sechs Löschungen nach Alter laufen durch `services/retention._delete_in_blocks`; die Kürzung des
Schaltprotokolls nach Größe bleibt eigen (andere Abbruchbedingung). `forbidden`, `need`, `audit_scope` und
`decimal_text` stehen in `web/ui_api_rooms` neben `RoomApiError` (`tests/test_one_copy_helpers.py`). Eigen bleiben die
Fehler von Wandtablett, REST und MCP, die auffüllende Zahlenausgabe `ui_api_operations._num` und die
Fließkommaausgabe `ui_api_reports._num`: Sie verhalten sich anders.
Grund: Kopien ohne Unterschied; Antworten und Reihenfolge des Löschens sind unverändert.

## 2026-12-17 · Relaisverschleiß unter 1024 px: Karte je Gerät (Karte 1046F5F6)

Entscheidung: Wie im Schaltprotokoll steht unter 1024 px je Gerät eine Karte mit allen Werten; darüber bleibt die
Tabelle. Tageswerte und Stufe sind je ein Baustein für beide Ansichten.
Grund: Die Tabelle braucht 44rem; seitwärts wischen ohne Hinweis versteckte Lebensdauer und Stufe. Gleiche Schwelle
wie im Schaltprotokoll, kein zweites Muster.

## 2026-12-17 · Datenfluss am Handy: Liste zuerst, Diagramm unverändert (Karte 20BA19AC)

Entscheidung: Unter 640 px Breite beginnt der Datenfluss mit „Liste“; „Diagramm“ bleibt wählbar und rollt seitlich
wie bisher (Eintrag vom 5.12.). Die Verlaufserklärung ist dort eingeklappt.
Grund: Ein abgeschnittenes Diagramm als erstes Bild verbirgt die rechte Hälfte; ein zweites Layout wäre Redesign.

## 2026-12-17 · Versandfehler: feste deutsche Sätze an einer Stelle (Karte C7EDD632)

Entscheidung: `notification._reason` übersetzt die Ausnahme in feste Sätze für Testknopf, echten Versand und
`notify_last_error`; der technische Text geht nur ins Protokoll.
Grund: Zwei Wege hatten eigene Fehlertexte; feste Sätze können weder Adresse noch Token noch Fremdtext zeigen.

## 2026-12-16 · Dongle Max: Technikerfenster statt eigenem WireGuard am Dongle (Empfehlung, Karte 888FABCF)

Entscheidung: Das Konzept empfiehlt, den Dongle nur über das Technikerfenster des Gateways zu erreichen; der
WireGuard-Client der Werksfirmware bleibt leer (`konzept-dongle-max.md`). Linos Bestätigung steht aus.
Grund: Der Dongle kommt nur über das Gateway ins Internet, ein eigener Tunnel hilft also nicht beim Ausfall des
Gateways. Er stünde dauerhaft, ohne Frist am Gerät, mit zweitem Schlüssel je Wohnung.

## 2026-12-16 · Freigabe-Tag muss der Version der Anwendung entsprechen (Karte BD95CBA5)

Entscheidung: `tools/release_check.py` (läuft in `docker.yml` vor Bau und Push) hält zusätzlich an, wenn ein Tag
`v*` auf `HEAD` nicht `v` + `__version__` heißt. `tests/test_package.py` sichert weiter, dass `pyproject.toml` und
`CHANGELOG.md` zu `__version__` passen. Der Tag `v0.35.0` bleibt, wie er ist: kein Umsetzen, keine Neuveröffentlichung.
Grund: v0.35.0 wurde getaggt, während die Anwendung noch 0.34.0 meldete; kein Schritt verglich Tag und Version.

## 2026-12-15 · Drei weitere nur von Tests benutzte Funktionen gelöscht (Karte D2460053)

Entscheidung: `schedule.time_of_day_in_minutes`, `schema_state.database_state` und `glossary.load_glossary` sind
gelöscht, nicht nach `tests/` verschoben: Ihre Tests prüften nur sie selbst. Der Test auf die leere Datenbankdatei
prüft jetzt `database_heads`.
Grund: Keine Aufrufer in Paket, `migrations/`, `tools/`, `docker/`, `mutation/` und Frontend; die Eingaben kommen
als Minutenzahl, das Glossar lädt `default_glossary`.

## 2026-12-15 · Raumsuche: eine Regel in der Domäne, die Fehler bleiben je Adapter (Karte C9DB756B)

Entscheidung: `domain/authz.visible_zone(session, principal, zone_id, code)` liefert den Raum oder `None`; REST
(404 „Zone nicht gefunden“), Weboberfläche und Wandtablett (404 „Raum nicht gefunden.“) und MCP (`LookupError`)
behalten ihre Antworten. `ui_api_rooms.visible_zone_or_404` ist öffentlich, weil drei Module sie importieren.
Ersetzt den Satz im Eintrag vom 14.12., MCP habe eine eigene Suche: Nur die Fehlerübersetzung ist dort eigen.
Grund: Dieselbe Regel stand in sechs Modulen (auch Wandtablett, Geräte und Problemmeldungen, nicht nur REST/UI/MCP).

## 2026-12-15 · Einstellungszeile: ein Zugriff, das Fehlerverhalten bleibt beim Aufrufer (Karte 22EC600B)

Entscheidung: `domain/setting_row.read_setting` liefert die Zeile oder `None`, `lock_setting` sperrt sie; niemand
sonst fragt `Setting` selbst ab (`tests/test_one_setting_access.py`). Was bei fehlender Zeile gilt (503,
`PolicyError`, `ControlError`, Vorgabewert, `assert`), bleibt je Aufrufer. Die beiden gleichen 503-Helfer der
Weboberfläche sind `ui_api_rooms.require_setting`. Angelegt wird die Zeile weiter nur von `setup.py`.
Grund: 54 eigene Zugriffe; eine gemeinsame Fehlerklasse hätte sichtbare Antworten geändert.

## 2026-12-15 · Pflege-Runde: nur Befunde, keine Umsetzung

Entscheidung: `docs/pflege-2026-12-15.md` hält drei Aufräumkarten fest (Einstellungszeile, Raum-Sichtbarkeit, drei
Nur-Test-Namen); der Branch `k7/sqlite-profil-4caa4342` bringt nur die STATUS-Zeile, sie ist übernommen.
Grund: Pflege-Takt, nur lesen und planen; Umsetzung je Karte als eigener Auftrag.

## 2026-12-14 · Altsystem-Leser und nur von Tests benutzte Namen entfernt (Karte A54CB744)

Entscheidung: `domain/legacy_data.py` (Leser für den alten Nachtstunden-Blob) und `domain/legacy_system.py` (Leser
für die alten MQTT-Topics) sind gelöscht, ebenso `control_probe.REJECTIONS`, `web.forms.password_form_error`,
`mqtt_topics.alle_topics`, `token_presets.preset_permissions`, `sensor_failure_policy.read_zone_policy` (mit
`ZonePolicy`) und `read_backup_offset`. Was Tests davon als Hilfe brauchten (`alle_topics`, `preset_permissions`,
Ausgleich lesen), steht jetzt in `tests/helpers.py`. Die Sichtbarkeitsprüfung für Räume gibt es in der Weboberfläche
nur noch als `ui_api_rooms._visible_zone`; die Zeitplan-Schnittstelle benutzt sie (vorher eine zweite Kopie
`_visible`). `mcp/server.py` hat eine eigene `_visible_zone` mit MCP-Fehlern und bleibt.
Grund: Das Altsystem ist abgelöst; außerhalb von `tests/` importiert nichts diese Namen (geprüft: Paket,
`matter-bridge/`, `tools/`, `docker/`, `mutation/`, Add-on-Repository). Vor dem Löschen ein Test, der ihr Fehlen und
die einzige Sichtbarkeitsprüfung festhält (`tests/test_no_dead_paths.py`). Die Wiederherstellung steht in Git.

## 2026-12-14 · Zigbee-Geräte: Identität ist die IEEE-Adresse, `external_id` bleibt der Name (Karte AFB93230)

Entscheidung: Neue Spalte `device.ieee_address`; `external_id` bleibt der aktuelle Z2M-Name (das Topic) und folgt
dem Umbenennen. Gehört der Name inzwischen anderer bekannter Hardware, wird die alte Zeile auf `~<id>~<name>`
beiseitegestellt statt zusammengeführt. Neue Hardware unter demselben Namen (alte nicht mehr in der Liste) behält
wie bisher die Zuordnung. Zusammengelegt wird nur, wenn die zweite Zeile nirgends zugeordnet ist: die Zeile, die
eine Zustandsmeldung vor der neuen Liste angelegt hat, oder das Zurückbenennen auf den alten Namen.
Grund: Ein Ersetzen von `external_id` durch die Adresse bräche die N−1-Regel (die Vorversion sucht nach dem Namen),
und Befehle dürfen nie an andere Hardware gehen.

## 2026-12-14 · Stromunterbrechungstest: ein Werkzeug mit Bestätigungsdatei, nichts am Profil (Karte 4CAA4342)

Entscheidung: Profil, `quick_check` und `integrity_check` bleiben, wie am 4.12. entschieden (kein zweites Profil,
kein Schalter). Für die ≥ 50 echten Stromunterbrechungen am Muster gibt es `tools/power_cut_check.py`
und `docs/stromunterbrechung-abnahme.md`, nicht ausgeführt. Der Schreiber trägt jede bestätigte Stapelnummer
nach dem Commit mit `fsync` in eine eigene Datei ein, die Prüfung verlangt jeden eingetragenen Stapel vollständig
in der Datenbank; die Prüfung liest `synchronous` und `journal_mode` von der echten Verbindung zurück.
Grund: Die Ausgabe des Schreibers (wie im SIGKILL-Test) geht mit dem Strom verloren, der Nachweis „bestätigt, also
vorhanden“ braucht eine Quelle, die selbst den Stromzug übersteht. Das Werkzeug liegt unter `tools/`, nicht im
Paket: Es wird einmal am Muster gebraucht und soll nicht ins Abbild. Der SIGKILL-Test bleibt für die Suite, das
Werkzeug ersetzt ihn nicht.
Nachtrag nach Gegenlesen: Eine Runde zählt nur, wenn seit der vorigen neue Stapel bestätigt wurden (sonst
ergäben 50 Aufrufe ohne Stromzug „bestanden“); die Datei liegt auf demselben Modul wie die Datenbank, deshalb gibt es
zusätzlich die Stapelnummer am Host (`--extern-hoechster-stapel`) als Zeugen außerhalb des Geräts.

## 2026-12-14 · Empfänger der Meldungen: Datenbank, Umgebung nur als Startwert (Karte 2EDD88FC)

Entscheidung: `setting.notify_webhook(_token)`; NULL = nie gesetzt (Umgebung gilt), leer = gelöscht. Einzige Stelle
ist `domain/fault_notice.with_recipient`, durch die Versand und Anzeige gehen. Eine neue Adresse verwirft den Token.
Anzeige nur gekürzt (`_masked`, wie „Schnittstellen“) und nur mit `setting.manage`.
Hat der Server eine Vorgabe, sagt die Seite, ob sie gilt oder hier übergangen wurde (`recipient_source`). Verworfen: Kopie der Umgebung in
die Datenbank beim Start (braucht einen Merker, damit Gelöschtes gelöscht bleibt); Verschlüsselung in der Datenbank
(neue Abhängigkeit, der Schlüssel läge daneben).
Grund: Meldungen ohne Serverzugriff einrichten; ein Weg statt zwei; der alte Token soll nie an eine neue Adresse gehen.

## 2026-12-14 · Raumsuche und Raumfilter bleiben weg (Karte A8AB08B8)

Entscheidung: `FILTERS`/`filterRooms` und die übrigen Exporte ohne Aufrufer im Frontend sind gelöscht. Reine
Testhilfen stehen in den Testdateien, nicht in `frontend/src`.
Grund: Rewrite-Parität verlangt keine Suche: Die alten Jinja-Seiten (`start.html`, `tenant_start.html`,
`zones.html`) hatten keine. Die SPA hatte sie nur kurz (`d4423932` bis `31f92ea2`, seit dem Dashboard ohne
Oberfläche). Soll sie zurück, ist das eine neue Funktion mit eigener Karte.

## 2026-12-14 · „Datenbank belegt“ wird an genau einer Stelle erkannt (Karte 1D0465F8)

Entscheidung: `domain/administration.is_collision` ist die einzige Regel; kein anderes Modul nennt MariaDB-Nummern
oder SQLite-Sperr-Codes (`tests/test_one_collision_rule.py`). Sie umfasst SQLite BUSY/LOCKED samt erweiterter Codes
und eine gerade vergebene Kennung (PRIMARYKEY/UNIQUE, Gegenstück zu 1062) -- auch für die Verwaltung, die darauf
unter SQLite jetzt 409 statt 500 antwortet. Zeitplan (`_lock_zone`) wertet damit jede Kollision als
Versionskonflikt, nicht nur 1020. Ein MQTT-Befehl wird bei jeder Kollision einmal wiederholt, auf SQLite mit
Schreibsperre vorab (wie beim Sollwert, 6.12.), und vor der Zustandsmeldung festgeschrieben.
Grund: Fünf eigene Listen liefen auseinander; ein MQTT-Befehl ging bei „database is locked“ oder 1213 verloren.

## 2026-12-14 · Gelöschte Räume bei Home Assistant: Gedächtnis ist das Audit-Protokoll (Karte 7B171141)

Entscheidung: Der Regelzyklus meldet jede Zone ab, die laut Audit-Protokoll (`zone`/`delete`) oder
Prozessgedächtnis gelöscht ist, und gilt sie erst als erledigt, wenn alle Nachrichten hinausgingen. Verworfen:
eigene Tabelle (Migration für dasselbe Wissen), Senden direkt beim Löschen (zweiter Sendeweg, dasselbe
Nachhol-Problem), Aufräumen per Abo auf `homeassistant/#`.
Grund: Das Protokoll wird nie gekürzt, Zonen-Kennungen werden nie neu vergeben.

## 2026-12-14 · CI-Artefakt `frontend-app`: 1 Tag Aufbewahrung (Pflege f-9614e764)

Entscheidung: `retention-days: 1`, ohne `continue-on-error`, weil spätere Jobs desselben Laufs das Artefakt laden.
Grund: Der Actions-Speicher war voll; ohne Angabe bleibt ein Artefakt 90 Tage liegen.

## 2026-12-14 · `.env.example`: nur Pflichtzeilen aktiv (Karte 57DC2EC8)

Entscheidung: In `.env.example` sind nur `THERMOCTL_DATABASE_URL` und `THERMOCTL_SECRET_KEY` aktiv (leer, zum
Ausfüllen). Jede andere Einstellung steht auskommentiert, Erklärungen in eigener Zeile. Kein Code, der leere oder
kommentarartige Werte in `Settings()` wegfiltert.
Grund: Docker Compose macht aus `NAME=   # Kommentar` den Wert „# Kommentar“; die Vorgaben stehen im Code und
brauchen keine aktive Zeile. Ein Filter würde echte Werte mit `#` (Passwörter) gefährden.

## 2026-12-14 · Kiosk-Browsertests: 30 s Obergrenze für `expect`

Entscheidung (Karte B1DFEEDE): `browser_tests/test_kiosk.py` hebt `expect` je Modul von 5 s auf 30 s und setzt
danach zurück. Verworfen: Einzelwerte an jedem Warten (der nächste Test vergisst sie), Retries, Skips.
Grund: Nach dem Kappen-Fix vom 13.12. blieb das Warten auf die erste Antwort bei 5 s; bei 7 s Verzögerung rot.

## 2026-12-13 · Gerätekarte am Handy: Ausnahme von 24 px nur für Anschlüsse im verkleinerten Zustand (Karte 361BEAD1)

Entscheidung (Brain, Nachforderung der Abnahme f-cbddf5c3): Verkleinert (unter 45 %, nach „Einpassen“ oder
„Verkleinern“) dürfen Anschlusspunkte am Touch unter 24 px liegen (gemessen 19,2 px bei 36 %, 10,7 px bei
20 %), weil ein Antippen dort erst vergrößert und nichts verbindet; „Liste“ ist die Alternative. „Einklappen“,
Griff und Linien sind in jedem Maßstab mindestens 24 px groß. Ihre Flächen überdecken sich verkleinert;
Anschlüsse liegen oben, und ein Wisch auf einem Griff verschiebt dort die Karte statt der Kachel.
Grund: Mitwachsende Anschlüsse würden sich vollständig überlappen; das Antippen zum Vergrößern ist sicher.

## 2026-12-13 · Verweise auf das überholte Hardware-Konzept nur markiert (Karte 5EEFBAB1)

Entscheidung: Verweise führen auf das Wohnungs-Gateway-Konzept in thermoctl-fleet. Wo `konzept-hardware.md`
als Quelle stehen bleibt (Speicher, Mobilfunk, Historie), steht „überholt seit 4.12.2026“ dabei. Die ESP32-PDF
wird aus dem Markdown neu erzeugt, relative Links zeigen auf `main` statt auf lokale Pfade.
Grund: Die PDF vom 5.12. nannte Beilagen als „nicht auf main“ und verlinkte einen gelöschten Branch.

## 2026-12-13 · Gerätekarte am Handy: Zeichenfläche im ersten Bildschirm, nicht der ganze Inhalt (Karte 361BEAD1)

Entscheidung: Unter 640 px reicht die Zeichenfläche bis zum unteren Bildschirmrand (Oberkante wird
gemessen, mindestens 320 px hoch); Suche und Legende stehen zusätzlich hinter „Mehr“. „Passt in den ersten
Bildschirm“ meint die Fläche: Der Inhalt bleibt ab 45 % lesbar und wird gewischt, „Einpassen“ zeigt alles.
Am Touch wählt ein Antippen auf einer Linie, ein Wischen verschiebt (Größen: Eintrag oben). 44 px sind nicht erreichbar, ohne Nachbarzeilen zu überdecken.
Grund: Alles auf einmal einzupassen wurde schon verworfen (Maßstab ca. 0,3, Karte 174EAAEE).

## 2026-12-13 · Dongle-Max-Konzept auf `main`: Panel-Netz `/28`, Routing für ICMP belegt (Karten 71B7A377, 5EEFBAB1)

Entscheidung: Das Konzept (`konzept-dongle-max.md`, vorher nur auf dem Branch `docs/dongle-max-konzept`, PR #17
geschlossen) liegt auf `main`. Strecke Gateway–Dongle `172.16.0.0/16`, Panel-Netz Ziel `172.20.0.0/28` (Linos
Vorgabe vom 5.12. abends), Technikerfenster `T.2` für den Dongle und `T.16/28` für die Panels. Routing vom AP ist für
ICMP gesehen; Messung M4 prüft nur noch TCP (MQTT, HTTP) und die Firewall des Gateways.
Grund: Wand-Panel-Konzept und Fleet-Spezifikation 19.3 verwiesen auf einen Messplan, den es nur auf einem Branch gab,
und führten das Panel-Netz noch als `/16`. Das alte Hardware-Konzept bleibt als überholt stehen und wird nicht mehr
ergänzt. Offen: WireGuard am Dongle direkt an Fleet (Option) gegen das Technikerfenster abwägen.

## 2026-12-13 · Anschlusspunkte am Touch: erst vergrößern, dann verbinden (Karte 361BEAD1)

Entscheidung: Am Touch haben Anschlüsse auf dem Bildschirm mindestens 24 px (`portHitSize`); mit der Maus
bleiben die Flächen zeilenhoch (sonst träfe ein Klick verkleinert den Nachbarn, bei 70 % also 22 px). Liegen die Zeilen enger
(Maßstab unter 75 %), vergrößert ein Antippen mit Finger oder Stift nur und verbindet nicht; die
Vergrößerung wird nicht gespeichert. Seltene Werkzeuge stehen am Handy hinter „Mehr“. Verworfen: höhere
Zeilen auf schmalen Bildschirmen (gemerkte Positionen gelten für Handy und PC und würden sich
überdecken) und eine Startansicht mit 75 % (die Raumspalte wäre abgeschnitten, Karte 174EAAEE).
Grund: Bei 45 % sind die Zeilen 14 px hoch; größere Flächen allein würden einander überlappen.

## 2026-12-12 · Ohne ADDON_TOKEN wird „Add-on mitziehen“ rot

Entscheidung (Karte DCF8D59D): Ein scharfer Lauf ohne das Secret endet mit Fehler und nennt den Handweg;
ersetzt „warnt, grüner Lauf“ aus dem Eintrag vom 6.12. Trockenläufe bleiben grün.
Grund: Eine Freigabe ist erst fertig, wenn das Add-on dieselbe Version hat; die grüne Warnung wurde übersehen.

## 2026-12-13 · Versionsstand 0.34.0

Entscheidung: Minor-Sprung auf 0.34.0, leere Markierungsmigration `c4e7a19f3b62`, sonst kein neuer Mechanismus.
`ROLLBACK_BASE_REVISION` bleibt bis zur Veröffentlichung `a7d3f1c9b5e2` (Head von v0.33.0).
Grund: Muster wie 0.33.0; `docker.yml` hielte den Tag ohne eigenen Alembic-Head an.

## 2026-12-13 · Kiosk-Offline-Browsertests

Entscheidung (Karte B1DFEEDE): Verbindung erst kappen, wenn die erste Ansicht steht (`_go_offline`); keine Retries
oder Skips, keine Änderung am Kiosk.
Grund: Ohne erste Antwort zeigt der Kiosk zu Recht „Keine Daten“; der Fehler lag im Test.

## 2026-12-12 · Add-on-CHANGELOG nennt jede übersprungene Version

Entscheidung (Karte BFDDFB23): `tools/update_addon.py` legt neben dem Abschnitt der Zielversion je einen
für jede Version an, die zwischen der Add-on-Version und dem Ziel liegt.
Grund: Das Add-on stand bei Freigabe 0.33.0 noch auf 0.30.0; die Hinweise aus 0.31.0 und 0.32.0 (geändertes
Verhalten am Panel) wären verloren gegangen.

## 2026-12-12 · Versionsstand 0.33.0

Entscheidung: Minor-Sprung auf 0.33.0, leere Markierungsmigration `a7d3f1c9b5e2`, sonst kein neuer Mechanismus.
`ROLLBACK_BASE_REVISION` bleibt `f2a6c9d4e8b1` (Head von v0.32.0).
Grund: Wie bei 0.32.0 hielte `docker.yml` den Tag ohne eigenen Alembic-Head an. Minor statt Patch, weil jede
Freigabe seit 0.30.0 ein Minor-Sprung war.

## 2026-12-11 · Browsertests: ein Server je Testdatei

Entscheidung (Karte CCEB9853): Die Vorrichtung `live_server` gilt je Modul, nicht je Sitzung. Verworfen:
jeden Test, der bleibenden Zustand schreibt (gespeicherte Übersicht), hinter sich aufräumen zu lassen -- der
nächste, der es vergisst, macht wieder fremde Dateien rot -- und Wiederholen roter Tests.
Grund: Im Sammellauf waren 9 Tests rot, die einzeln grün waren. Kosten: je Datei ein Serverstart von
wenigen Sekunden.

## 2026-12-11 · Kiosk offline nennt immer den Tag; Bits-Kontrollkästchen entfernt (Nachreview #44)

Entscheidung: (1) Ohne Verbindung steht am Streifen „Übersteuert bis …“ immer der Tag, auch wenn er laut
letzter Serverzeit heute wäre. (2) Das Bauteil `ui/checkbox` ist gelöscht; Kontrollkästchen sind native
`input` in einem `label` (44 px über `touch.css`).
Grund: (1) Die Serverzeit steht offline still, die Uhr des Wandtabletts soll nicht entscheiden. (2) Es wurde
nirgends benutzt und war am Touchgerät verzerrt (gemessen 44 × 16 px sichtbar, Trefferfläche 66 × 42 px).
Test: `browser_tests/test_kiosk.py` (nur lokal), `frontend/tests/gap-kiosk.test.ts`.

## 2026-12-10 · Fußzeile erst nach dem Laden sichtbar, Platzhalter reserviert Platz; Schalter „Aus“ mit eigener Farbe (U34, U24)

Entscheidung: (1) Jede Ladeanzeige in der Oberfläche trägt `data-loading`; die Fußzeile der Hülle ist unsichtbar
(`invisible`, nimmt ihren Platz), solange irgendwo eines steht (`group-has-[[data-loading]]`). Neue Ladehinweise
bekommen das Attribut. (2) Der Platzhalter des Verlaufs (nicht der kompakte der Raumseite) reserviert die Höhe des
fertigen Diagramms (53,5 rem am Handy, 34,8 rem ab 640 px, Maß der Demo-Anlage). (3) Die Spur eines
ausgeschalteten Schalters ist hell `muted-foreground` (4,8 : 1 zum Grund), dunkel `oklch(0.58 0.015 286)` (4,6 : 1 zum Grund,
Knopf zur Spur 4,1 : 1; mit `muted-foreground` waren es nur 2,5 : 1, Abnahme f-3190a1ed), im Kiosk-Dialog steht „Aus“/„Ein“
daneben; andere Schalter bekommen nur die Farbe, kein Wort.
Grund: Die Fußzeile verursachte auf fast jeder Seite 0,08 (sichtbar unter kurzem Platzhalter, beim Füllen aus
dem Bild). Platz je Seite zu reservieren hätte alle 28 Seiten angefasst. Grenze: Eine Anlage mit weniger
Verlaufswerten springt beim Füllen des Verlaufs immer noch ein Stück (Reserve ist eine Schätzung).
Messwerkzeug `tools/load_ux_evidence.py` kennt `UX_NUR_UEBERGANG` und `UX_VARIANTEN`. Test:
`browser_tests/test_mobile_loading_shifts.py`, `test_switch_off_visible.py` (nur lokal).

## 2026-12-08 · Versionsstand 0.32.0 samt nachgeholter Abschnitte 0.30.0 und 0.31.0

Entscheidung: Minor-Sprung auf 0.32.0 (Panel/Kiosk-Sperre ändert Verhalten). `pyproject.toml`, `__version__`
und das API-Beispiel springen von 0.29.0 auf 0.32.0; der Block „Unveröffentlicht“ ist nach den Tags in
0.30.0, 0.31.0 und 0.32.0 aufgeteilt. Leere Markierungsmigration `f2a6c9d4e8b1`.
Grund: Bei 0.30.0 und 0.31.0 waren Version und CHANGELOG nicht nachgezogen; ohne eigenen Alembic-Head
hält `docker.yml` den Tag an.

## 2026-12-08 · Raumseite markiert im Menü nichts; Fokus nach Fehlversuch ins Passwortfeld (U28, U31)

Entscheidung: (1) Auf `/raeume/<id>` ist im Seitenmenü kein Punkt hervorgehoben (weder „Übersicht“ noch
„Räume“); Gruppe bleibt aufgeklappt, Brotkrumen und Zurück-Link bleiben. Beim Laden steht „Raum“ als `h1`.
(2) Nach einem abgelehnten Passwort geht der Fokus ins geleerte Passwortfeld.
Grund: Beide Menüpunkte meinen eine andere Seite (Soll U28 der UX-Prüfung Teil 3). Der gesperrte Knopf
verliert sonst den Fokus an `body` (U31); weil der rote Fehlerrahmen den Fokusrahmen überdeckt,
hat das Passwortfeld denselben deckenden 2-px-Umriss wie die Räume-Liste. Test: `browser_tests/test_login_focus_room_loading.py` (nur lokal).

## 2026-12-08 · Verbindungen: Platzhalter in Kartenhöhe, gemerkt je Fensterbreite (U30, Nachforderung)

Entscheidung: `LoadingState cards` bekommt eine Höhe je Platzhalter (`lib/operations/card-heights.ts`). Nach
dem Laden merkt sich der Browser nur die gemessenen Kartenhöhen je Fensterbreite (`localStorage`, nur Zahlen);
beim ersten Besuch gelten die Höhen einer frischen Anlage bei 390 bzw. 1280 px.
Grund: Die Kartenhöhe folgt aus Einrichtung und Textumbruch (170 bis 640 px) und steht erst mit der Antwort
fest; feste 224 px ließen die Kästen auf das Doppelte wachsen (Abnahme f-0c0ce807). Texte der Karten im
Frontend zu doppeln wurde verworfen. Grenze: Beim ersten Besuch einer anders eingerichteten Anlage oder in
anderer Breite weichen die Höhen ab.

## 2026-12-08 · Gegen Layout-Sprünge: Wissen vor dem ersten Bild, Platzhalter im Raster der Seite (U29, U30)

Entscheidung: (1) `/ui-api/bootstrap` nennt `control_armed`; der Verlauf zeigt das Probebetrieb-Band damit
sofort und nur, wenn es Räume gibt. Jede Verlaufsantwort nennt den Wert erneut und hat Vorrang. (2)
`LoadingState cards` ist die Ladeansicht für Seiten mit Karten im zweispaltigen Raster (bisher nur
Verbindungen); der Matter-Kasten lädt sofort, erscheint aber erst unter den fertigen Karten.
Grund: Ein Band oder Kasten, der nach dem ersten Bild dazukommt, verschiebt Bedienelemente. Platz
reservieren hätte im scharfen Betrieb eine Lücke gelassen, das Band unter die Auswahl zu setzen die Diagramme
trotzdem verschoben. Weil der Wert vom App-Start veralten kann, holt der Verlauf beim Öffnen nur die Freigabe still
neu (`session.refreshArmed`), auch wenn kein Diagramm lädt (Befund des Gegenlesens). `control_armed` bekommt
jedes angemeldete Konto: ein Ja/Nein ohne Schreibwirkung. Test: `browser_tests/test_layout_jumps.py` (nur lokal).

## 2026-12-07 · Zustände, Restlücken U20/U22 (Karten 8DD3C1C3, 012DCF74)

Entscheidung: Die Bausteine vom 2026-12-06 bleiben, vier Stellen daneben sind nachgezogen. (1) Eine Antwort ohne
lesbare Daten heißt `UNREADABLE_ANSWER_TEXT` (App und Kiosk), nicht „kein gültiges JSON“. (2) Die Startfehlerseite
sagt „Keine Verbindung“ und rät zur Netzprüfung nur bei einem echten Netzfehler, sonst „Laden nicht möglich“; die
vorangestellte Statuszahl entfällt. (3) Gerätekarte, Zigbee-Netz, Bediengeräte und Raumzuordnung zeigen den
Ladefehler mit `ErrorState`, ebenso der einzelne Raum im Datenfluss; reine Ladefehler nennen keinen „unklaren
Ausgang“ einer Änderung (`toFailure(…, 'read')`).
Nachforderung Abnahme f-6d8102f2: Nach einem Schreibaufruf gilt eine unlesbare Antwort als unklarer Ausgang
(`UNREADABLE_WRITE_TEXT`, Kiosk ohne „Serverfehler 200“). „Neu laden“ der Gerätekarte steht nur, wo es etwas
auffrischt: nicht im Ladefehler (dort „Erneut versuchen“) und nicht im Datenfluss.
Gegenlesen: Ein unklarer Ausgang (keine oder keine lesbare Antwort) steht als `unclear` am Fehler aus `toFailure`; Raum-, Geräte- und Zugangsseiten lesen dann neu, und das Teil-Speichern meldet „unklar“ statt „nicht“. Raum anlegen/bearbeiten mit unklarem Ausgang: Der Dialog fordert keine Prüfung, die er selbst verdeckt. Er liest neu, schließt und die Seite zeigt den Hinweis über dem Stand; nur wenn das Lesen scheitert, bleibt er mit der Eingabe offen. Kein automatisches Urteil „angelegt/nicht angelegt“ (Anzeigenamen sind nicht eindeutig, der Server kann noch arbeiten). Ein offline gar nicht gesendeter Aufruf ist nicht unklar. Nach unklarem Ausgang schickt derselbe Dialog beim nächsten Speichern die damals gesendeten Felder erneut mit (auch bei Rücknahme), aber keine anderen; „neu geladen“ gilt erst, wenn die jüngste Lesung angekommen ist. Offen: Der 5xx-Text rät auch nach Schreibaufrufen zum neuen Versuch (Wortlaut vom 2026-12-06).
Grund: U20 und U22 waren laut Abgleich erledigt, eine Probe an der laufenden App fand diese Reste.

## 2026-12-07 · Sitzungs-Zeitstempel darf keinen Seitenaufruf scheitern lassen (Karte 9F3B53F3)

Entscheidung: Kollidiert das Schreiben von `last_seen_at` bei jedem Versuch, wird die Sitzung noch
einmal gelesen (widerrufen oder abgelaufen heißt weiter 401), der Zeitstempel verworfen und eine
Warnung geloggt, statt 409 zu antworten. Grund: Er ist Beiwerk für die Sitzungsliste, kein Ablauf
hängt daran. Der 500 aus U18 war derselbe Weg, bevor „database is locked“ als Kollision zählte
(Karte 9C24BDA9); danach blieb eine 409, solange die Regelschleife die Sperre hielt. Verworfen:
`BEGIN IMMEDIATE` oder Warten bei jeder Anfrage (siehe Eintrag SQLite-Sperre).

## 2026-12-04 · Anmeldemechanik liegt in `domain/credentials/`, `auth` ist nur noch der FastAPI-Teil

Entscheidung: Passwort-Hashes, Geheimnisse, Sitzungen und API-Tokens (vorher
`thermoctl/auth/{passwords,secrets,sessions,tokens}.py`) liegen unverändert in
`thermoctl/domain/credentials/`. `thermoctl.auth` behält `dependencies`, `csrf` und das
Kiosk-Cookie und importiert die Domäne. Die Domäne darf `thermoctl.auth` nicht mehr
importieren; der Layering-Test kennt keine Ausnahme mehr. Keine Weiterleitungsmodule unter
dem alten Pfad.
Grund: `tokens` braucht die Rechtelogik `domain.authz`, Verwaltung, Kiosk und OAuth brauchen
`tokens`; so war `domain` ↔ `auth` ein Kreis (Entflechten L3, B9). `authz` nach unten zu ziehen
hätte die von allen Adaptern genutzte Rechtelogik aus der Domäne genommen; Weiterreichen per
Parameter hätte drei Domänenfunktionen nur für die Schichtung umgebaut. Löst den Vorbehalt
„Zielort eigene Entscheidung“ im Eintrag zu B8 unten auf.

## 2026-12-05 · Anlagenbild: schmal gestapelt statt verkleinert

Entscheidung: Passt die dreispaltige Zeichnung nicht in ihre Fläche, rücken erst die Spalten
zusammen (bei 1280 px nötig); reicht das nicht, stehen die Stufen
untereinander (`fitDiagram`, ein beschrifteter Pfeil je Stufe); gemessen wird die Breite der
Fläche, nicht des Fensters. Nicht verkleinert und nicht als zweite HTML-Darstellung. Der
Datenfluss behält das seitliche Rollen, weil dort die einzelne Verbindung zählt. Zustände stehen
als `Notice`, nie als umrandete Pille; die gewählte Darstellung trägt Haken und
`aria-pressed:border-foreground` (wie im Wochenplan).
Grund: Verkleinert auf 390 px wäre die Schrift etwa 4 px groß gewesen (Karten 074D1B41, 01A55B92).

## 2026-12-05 · Wochenplan: Beschriftung gemessen statt gekürzt

Entscheidung: Ein Zeitbereich wählt die längste Stufe, die ganz passt (Name + Temperatur, Temperatur, „17°“
bzw. Anfangsbuchstabe ohne Temperatur, nur Farbe), über `fitLabel` mit `ResizeObserver`. Keine Auslassungspunkte,
keine Minutenschwellen. Wird es eng, weicht zuerst der Name: Die Farbe nennt den Modus schon, Details stehen im
Tooltip und beim Antippen.
Grund: Modusnamen sind frei wählbar, feste Schwellen schneiden ab (Karte 24BC4191, U9).
Nachtrag (Abnahme R1): Der Browsertest dazu läuft in `ci.yml` (nur diese Datei, nur im SQLite-Lauf), damit die
grüne CI die Beschriftung wirklich belegt, ohne die ganze Browser-Suite ins Actions-Budget zu ziehen.

## 2026-12-06 · Bediengeräte ohne technischen Typ; Zahlen, wie man sie eintippt

Entscheidung (Karte 7E3874A8): „Was ankommt“ zeigt nur den Alltagsnamen (die Einheit steht beim
letzten Wert), die Schrittweite der Tasten steht mit Komma ohne überzählige Nullen. Bereiche
liefert weiter allein `range_text` (PR #57); häufige Gerätefelder bekommen Namen in `FIELD_LABELS`.
Grund: Ein Ding, eine Stelle; #57 wurde während der Arbeit gemergt, der Rest war noch roh.
Ergänzt nach der Abnahme (f-31039509): Der technische Feldname steht nur unter „Technische
Details“; unbekannte Felder heißen „Weiteres Gerätefeld“ (bei mehreren durchgezählt); Zahlen
formatiert allein `domain/number_text.py` (`step_text`).
Beim Zusammenführen am 7.12. (PR #70): Ersetzt den Teil von Karte 4214B981 (B4), der die Wertart
(„· Zahl (°C)“) am Titel und den Rohnamen offen zeigte; `typeDetail`/`valueTypeLabel` sind entfernt.
Die dort ergänzten Feldnamen (E-Ink-Fühler) bleiben. Grund: U7 ist die neuere, abgenommene
Entscheidung über dieselbe Stelle.

## 2026-12-06 · Farbfeld zeigt die Fläche, Hellmodus von Purpur/Himmelblau/Koralle nicht schlechter als vor U15

Entscheidung (Abnahme f-f42c7263 Runde 2, B1 Rest und B7): Das Farbfeld im Dialog „Darstellung“ zeigt die
tatsächliche Akzentfläche des gerade gültigen Farbschemas (`presetTokens()`), nicht den Rohwert; im Dunkeln
hebt sich damit jedes der 20 Felder mit mindestens 3 : 1 vom Dialoggrund ab (Indigo 4,16 statt 2,0; vorher
vor U15 3,2). Im Hellmodus tragen drei Vorgabefarben einen Mindestkontrast gegen Weiß (`lightMin` in
`ACCENTS`), die Fläche wird dazu zum Schwarz hin abgedunkelt: Purpur 3,96 (jetzt 4,13; U15 hatte 2,64),
Himmelblau 3,2 (vorher 2,77, U15 1,67), Koralle 2,80 (U15 2,31). Haken und Schrift folgen der gezeigten Fläche.
Grund: Der Eintrag vom selben Tag („schon vorher so“) stimmte für Purpur nicht; der Zielkonflikt
„unterscheidbare Rohfarben“ gegen „Fläche hebt sich ab“ ist mit einer Fläche, die vom Rohwert abweicht,
lösbar, ohne die in U15 gewählten Rohwerte zu ändern. Himmelblau liegt mit 3,2 statt 2,77, weil sonst die
Fläche im Hellmodus zu nah an Cyan rückt (OKLab 0,066; Test).
Offen, bewusst nicht angefasst: Im Hellmodus liegen Gelb (1,92), Limette (1,98), Cyan (2,43), Smaragd (2,54)
und Bernstein (2,94) als Fläche unter 3 : 1; das war schon vor U15 so und ist keine Verschlechterung.
Eine allgemeine 3-:-1-Regel im Hellmodus würde diese Farben sichtbar ändern (Gelb wird olivbraun) und ist
eine Gestaltungsentscheidung für Lino (Frage am Board, Empfehlung: nicht ändern).

## 2026-12-06 · Akzentflächen im Dunkeln mindestens 3 : 1, Haken nach Kontrast, kein Platzhalter-Beispiel

Entscheidung (Abnahme f-f42c7263): `accentTokens()` hellt die Akzentfläche (`--primary`) im Dunkelmodus
auf, bis sie sich mit mindestens 3 : 1 vom Hintergrund abhebt (WCAG 1.4.11); der Hellmodus und die
Vorgabewerte in `ACCENTS` bleiben unverändert, die Schriftfarbe folgt der aufgehellten Fläche. Das trifft
Indigo (1,70), dazu Braun, Schiefer und Violett (alle unter 3 : 1) und eigene Farben. Der Auswahlhaken im
Darstellungsdialog nimmt Weiß oder Schwarz je nach Kontrast (`checkInk()`). Der technische Name in „Raum
anlegen“ hat keinen Platzhalter mehr (er sah wie ein Wert aus); das Beispiel steht nur im Hinweis.
Grund: Eine Regel statt eines Sonderwerts je Farbe. Verworfen: Indigo näher an Blau/Violett schieben
(unter 0,075 OKLab, bricht den Unterscheidungstest). Der Satz „Hellmodus bleibt
unverändert“ galt nur für diesen Eintrag und ist für Purpur, Himmelblau und Koralle überholt (siehe Eintrag
oben: dort steht der Hellmodus-Kontrast).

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

## 2026-12-06 · Panel und Kiosk gesperrt in „Aus“ und Notbetrieb: eine Regel in der Domäne

Entscheidung: `adjustment_lock(session, zone)` in `domain/remote_control.py` ist die einzige Stelle. „Aus“
und die Stufe `notbetrieb` sperren `set_setpoint`, `set_temporary_setpoint` und `boost` (damit alle Wege
von außen); Ersatzquelle und Rückkehrprüfung nicht. Der Kiosk meldet die Sperre als `lock` mit Text in
Alltagssprache. Auch `command/mode/<id>` ist gesperrt (Gegenlesen: sonst würde von außen genau die Modus-Temperatur umgeschrieben, die später wieder gilt). Tasten am Wandgerät in gesperrter Zone werden verworfen statt die Nachricht samt Messwerten abzubrechen.
Nachbesserung nach Abnahme: „Übersteuerung aufheben“ bleibt im Notbetrieb erlaubt (der Notbetrieb ignoriert eine Übersteuerung, beendet sie aber nicht, sie gälte danach wieder); der Kasten sagt „Eine laufende Übersteuerung lässt sich beenden.“. Im Notbetrieb ein Kasten statt zwei, das Wort für den Fühler ist „Raumfühler“, „Schaltzeiten“ entfällt (meint im Projekt den Zeitplan). Der Kasten nennt den Weg „Ändern nur in thermoctl › Raum.“ (Konzept Frage 7c).
Grund: In „Aus“ gilt immer der Frostschutz, im Notbetrieb laufen feste Schaltzeiten; ein angenommener
Sollwert hat nichts bewirkt (oder – `set_setpoint` – still eine Modus-Temperatur umgeschrieben, die später
wieder gilt). Zwei Wege mit je eigener Prüfung wären auseinandergelaufen (vorher prüfte nur
`set_temporary_setpoint` „Aus“).

## 2026-12-06 · Raumkarte im Notbetrieb ohne Einheit, leere Anlage ohne falsche Aussage (Karten 488418A4, 4306AC92)

Entscheidung:
- **B11:** Hinter „—“ steht keine Einheit. `hasTemperature()` (`rooms/decimal.ts`) entscheidet; sie gilt für
  Raumkarte, Kachel „Raum bedienen“ und die offene Raumseite. Zum Wandtablett siehe Eintrag vom 18.12.
- **B14:** `NoRooms` (Wochenpläne, Verlauf) sagt vor der Antwort der Raumliste nichts über Rechte: Laden =
  „Wird geladen …“, gescheiterter Abruf = Fehlermeldung mit „Erneut versuchen“ (`noRoomsPhase()`). Die Karte für
  Konten ohne Recht erscheint erst, wenn die Liste geantwortet hat.
- **B16:** Ein Titel („Noch kein Raum eingerichtet“) und ein Ziel (`EMPTY_ROOMS.path` = Raumliste mit
  `?neu=1`, öffnet den Dialog) für Startseite, Wochenpläne, Verlauf, Raumliste und Anlagenseite.
- **B17:** Beim Öffnen von „Raum anlegen“ liegt der Fokus im Feld „Anzeigename“.
- **B18:** In der Raumliste bleibt der Platz des Knopfs „Raum anlegen“ reserviert; ob das Konto anlegen darf,
  weiß erst die Antwort der Liste, die Kopfzeile springt dabei nicht mehr. Ein Platzhalterknopf wurde
  verworfen: Er würde Konten ohne Recht kurz etwas versprechen.
- **Nachforderung f-62cf6d54:** Fehlermeldung in `NoRooms` beginnt immer mit „Die Räume konnten nicht geladen werden.“,
  der Servertext folgt (die Seite „Wochenpläne“ sagte sonst nicht, was fehlschlug). Die Raumliste zeigt die
  Notbetrieb-Marke aus `roomStatus()` (dieselbe Quelle wie die Raumkarte, keine zweite Wortwahl). Hat das Konto kein
  Anlegerecht, entfällt der reservierte Knopfplatz, sobald die Liste geantwortet hat (sonst leere Zeile auf dem Handy).
  Bilder tragen den Kopf „Hier prüfen“ im Bild selbst (`_clip` in `browser_tests/test_room_card_norooms.py`).
Grund: Abnahmen f-155c9fca (B9, B11) und f-ee034ed9 (B14 bis B18). Eine Aussage, die erst nach der Antwort
stimmt, darf vorher nicht stehen.

## 2026-12-06 · Barrierefreiheit U25/U26: Hilfe als Nachbar der Überschrift, Ziel per aria-label

Entscheidung: Hilfe-Knöpfe stehen neben `<h1>`–`<h3>` (Umschlag `div.flex`), nicht darin. Aktionen mit
gleichem Text bekommen `aria-label="<sichtbarer Text>[ für|:] <Ziel>"`; der Name beginnt mit dem sichtbaren
Text (WCAG 2.5.3), der sichtbare Text bleibt kurz. Hilfe in `<summary>` bleibt vorerst.
Grund: Der Name einer Überschrift ist sonst „Titel Hilfe zu Titel“ (Doppelung in der Überschriftenliste);
`aria-label` ist kleiner als `aria-labelledby` mit versteckten Spans und ändert kein Layout.
Gilt auch für Felder und Auswahlen je Eintrag (Gruppe je Person; Name/Kürzel/Reihenfolge je Modus). Überschriften im
Umschlag bekommen `m-0`: `base.css` gibt h1/h2 einen Abstand nach unten, der sonst den Knopf aus der Mitte schiebt.

## 2026-12-07 · Server-SVG-Verlauf entfernt, Rohwerte stehen in `zone_history_series`

Entscheidung (Karte F8EA2F1B): `domain/zone_history_chart.py` samt `as_duration` ist gelöscht;
`GAP`, `Sample` und `read_samples` stehen in `domain/zone_history_series.py`. Die Tests, die nur
Zeichnung und Texte der abgeschafften Oberfläche prüften, entfallen mit.
Grund: Seit dem Ende der Jinja-Oberfläche rief nur noch `tests/` den Zeichencode auf. Lücken und
Unbekanntes sind über `/ui-api/history` und die Zahlenreihe getestet.

## 2026-12-06 · Verbinden ohne Raum: Display und Fühler brauchen keinen Raum (SNZB-02UL Hotfix 3)

Entscheidung: Mit anlagenweitem `device.manage` wird eine Anzeigelinie auch gespeichert, wenn weder
Display noch Fühler einem Raum zugeordnet sind; es wird kein Raum erfunden, die Linie hängt an keinem
(`zone_id` None) und ist nur mit anlagenweitem Recht sichtbar und lösbar. `may_be_written` verlangt die
Bediengeräte-Rolle nur noch von Geräten, die etwas bewegen können (`MOVING_CAPABILITIES`); „nirgends
Aktor“ gilt unverändert für alle. Die Ablehnung „hängen beide in keinem Raum“ bleibt nur für
Raumverwalter. Ersetzt die Admin-Ablehnung aus Hotfix 2.
Grund: Linos Ziel (Review AFCB2449): Geräte verbinden, egal ob sie einem Raum zugeordnet sind. Die
Rolle war nur ein Umweg, um „schreibt nie auf einen Aktor“ zu sichern; ein Gerät ohne bewegende
Fähigkeit bewegt mit einem Anzeigewert nichts, mit oder ohne Raum.

## 2026-12-06 · Anlagenweites Leserecht liest auch Geräte ohne Raum (SNZB-02UL Hotfix 2)

Entscheidung: `require_readable_device` lässt bei anlagenweitem `device.read` jedes vorhandene
Gerät als Quelle zu, auch eines, das in keinem Raum hängt; mit Raumrecht bleibt es bei Geräten in
den eigenen Räumen. Die Ablehnungen der Anzeigelinie nennen Display und Fühler beim Namen und den
nächsten Schritt (Display mit der Messquelle verbinden oder „Raumtemperatur“ als Quelle), in der
Sie-Form der Gerätekarte (Abnahme B1: das Modul war durchgehend Sie, die Du-Form im Auftrag beruhte
auf einer falschen Annahme). Einem Admin nennt die Meldung die Ursache ohne Rechte-Hinweis, einem
Raumverwalter mit (B2); sie sagt „verbinden“ statt „Linie ziehen“, weil die Liste keine Linien hat.
Grund: Die Raumprüfung soll Raumverwalter aus fremden Räumen halten, nicht einem Admin freie
Fühler verbergen, die seine Geräteliste ohnehin zeigt (Linos Meldung „Quellgerät nicht gefunden.“).
PR #78 prüfte nur Fühler, die selbst Messquelle eines Raums waren. Keine zweite Prüfung: dieselbe
Funktion gilt für Gerätekarte und „Bediengeräte“.

## 2026-12-06 · SQLite-Sperre bei Schreibzugriffen: Wiederholung mit Schreibsperre, sonst 409

Entscheidung (Karte 9C24BDA9): Eine Datenbankmeldung „database is locked“ (SQLite) zählt als
Kollision (`administration.is_collision`), nicht als Serverfehler. Der Endpunkt
`PUT /ui-api/rooms/{id}/modes/{mode}/setpoint` wiederholt einmal in einer neuen Transaktion, die
die Schreibsperre vor dem ersten Lesen nimmt (`db.engine.restart_for_writing`, `BEGIN IMMEDIATE`),
und antwortet sonst 409 `database_busy` mit einem Satz am Feld („… Die Datenbank war gerade belegt. Bitte in einem Moment noch einmal speichern.“ -- nicht „gleichzeitig geändert“: niemand hat die Temperatur geändert, ein hängender Schreiber hält die Sperre). Grund: SQLite verweigert einer
Anfrage, die erst liest und dann schreibt, sofort den Schreibzugriff, wenn eine andere Verbindung
dazwischen festgeschrieben hat; Warten (`busy_timeout`) ändert den veralteten Lesestand nicht. Verworfen:
`BEGIN IMMEDIATE` für jede Schreibanfrage (hält die Sperre auch bei Anfragen, die nebenbei auf
andere Verbindungen warten; Auswirkung auf alle Endpunkte nicht abgesehen) und ein dritter Versuch
(unterscheidet sich vom zweiten nicht). Wortwahl: die Meldungen der Temperaturprüfung sagen
„Temperatur“, wie die Karte „Temperaturen je Modus“.

## 2026-12-06 · Add-on nachziehen: Pull-Request aus dem Hauptrepo, feingranularer Token

Entscheidung (Karte BFDDFB23): `addon.yml` im Hauptrepo öffnet nach erfolgreichem `Docker`-Lauf
(`workflow_run`) einen **Pull-Request** im Add-on-Repository, keinen Direkt-Commit. Zugang: Secret
`ADDON_TOKEN`, ein feingranularer Token, **nur** für `MagicalWig34653/thermoctl-addon`, nur
Contents + Pull requests (Lesen/Schreiben). Fehlt es: siehe Eintrag vom 12.12. (roter Lauf).
Grund: `GITHUB_TOKEN` gilt nur im eigenen Repo. Ein Deploy-Key wäre noch enger, kann aber keine
Pull-Requests öffnen und zwänge zum Direkt-Push auf `main`; die Hinweise für Betreiber (Pflicht laut
CLAUDE.md) kann kein Skript schreiben, also braucht es die Durchsicht. Verworfen: Zieh-Modell
(Add-on-Repo fragt zeitgesteuert nach neuen Releases) — kommt ohne Secret aus, startet aber mit
Verzögerung und lag außerhalb des Auftrags. Das Abbild wird zusätzlich selbst auf amd64/arm64 geprüft,
weil die Add-on-Version sonst auf ein nicht vorhandenes Abbild zeigen könnte.

## 2026-12-06 · UX-Bündel U19/U21/U23/U15/U17: eine Fühleraussage, „Raum“, Anzeigename zuerst

Entscheidung:
- **U19:** Die Technik-Seite sagt im Notbetrieb eine Sache zum Fühler. Sensor-Karte: „Meldet keinen Wert
  (Notbetrieb)“, „Messwert hängt“ entfällt; die Regelentscheidung nennt statt „Sollwert erreicht“ die
  festen Schaltzeiten (`sensorPanel()`/`decisionPanel()` in `rooms/logic.ts`). Der Gerätestatus „In Ordnung“
  allein gilt dort nicht mehr; ohne Notbetrieb bleibt alles wie vorher. Die Ursache (Status bleibt „ok“,
  solange die Notbetriebs-Stufe läuft) wird nicht im Server verdeckt, nur die Anzeige ist ehrlich.
- **U21:** Auf dem Einstiegsweg heißt es „Raum“ (Menü „Räume“, „Raum anlegen“, Räume-Liste); „Zone“ bleibt
  ein Wort der Technik (Code, Dokumentation). Startseite: „Noch kein Raum eingerichtet“, Knopf „Ersten Raum
  anlegen“ (`EMPTY_ROOMS`). Die Testkennung `create-first-zone` bleibt.
- **U23:** In „Raum anlegen“ steht der Anzeigename vor dem technischen Namen; dieser trägt Beispiel
  („wohnzimmer“) und Format („höchstens 64 Zeichen“). Eine Formatprüfung gibt es serverseitig nicht und wird
  nicht erfunden.
- **U15:** „Glow“ heißt „Leuchten“. Akzentfarben dürfen sich in OKLab nicht näher als 0,075 liegen
  (Test in `frontend/tests/ux-bundle2.test.ts`); dafür wurden fünf Werte verschoben (siehe Bericht), keine
  Farbe hinzugefügt oder entfernt.
- **U17:** Bezeichnung und Wert in „Sensor“ und „Regelentscheidung“ stehen auf der Grundlinie
  (`items-baseline`), auch wenn die Bezeichnung einen Hilfeknopf trägt.
- **Nachbesserung nach Abnahme (f-155c9fca):** (B1) Im Notbetrieb zeigt die große Ist-Anzeige „—“ statt
  der alten Messung (`istOf()`), auch auf der Kachel der Übersicht; die Zeile darunter sagt „Kein aktueller
  Wert (Notbetrieb)“. (B2) Die Vorstufen haben eigene Sensor-Aussagen: Ersatzquelle „Meldet keinen Wert,
  Ersatz misst“, Rückkehrprüfung „Meldet wieder, wird geprüft“; „Messwert hängt“ entfällt dort ebenfalls.
  Die berechnete Regelentscheidung bleibt in den Vorstufen unverändert, weil dort noch gegen eine echte
  Messung geregelt wird; nur der Notbetrieb überschreibt sie. Der Ist-Wert bleibt in den Vorstufen stehen
  (es gibt einen Wert, die Zeile darunter nennt sein Alter). (B4) Beide Felder leer: die Meldung steht am
  ersten Feld (Anzeigename).
- **Nachbesserung Runde 2 (f-155c9fca):** (B8) Dieselbe Regel gilt auf der Raumkarte der Übersicht
  („Deine Räume“, `RoomCard`) und in der Raumliste (`RoomsPage`): Im Notbetrieb steht „—“ statt des alten
  Werts (`istOf()`). Bewusst nicht angefasst: `RoomDecisions` (Betrieb, Entscheidungen) mit eigenem
  Raumtyp ohne Stufe, und der Kiosk, der den Wert schon selbst ausblendet. (B7) „Gemessen“ auf der
  Technikseite zeigt den zuletzt gespeicherten Raumwert des Raums; in den Testdaten steht er auf „vor 2 Std.“.
  Was die Messkette in den Vorstufen dort einträgt, ist nicht belegt.
Grund: Ein Ding, ein Wort, eine Aussage (Prüfung 2026-12-05, `docs/ux/2026-12-05-ux-pruefung.md`).

## 2026-12-05 · UX-Prüfung Rest: nur eindeutige Textfehler im selben PR, Wortwahl bleibt Karte

Entscheidung: Behoben wurden nur Fehler, bei denen es nur eine richtige Fassung gibt (Einzahl bei genau
einem Posten, fehlendes Leerzeichen, Überschrift auf eigener Zeile: U11 bis U13). „Glow“ (U15), Ladeansicht
(U16) und die leere Anlage (U14) bleiben Karten, weil dort Wörter oder Aufbau zu entscheiden sind.
Grund: Eine Wortwahl wie „Glow“ ist ein Produktbegriff und hängt an Tests und Hilfe; sie gehört nicht
nebenbei in einen Prüf-PR (Karte 6D3759C5).

## 2026-12-05 · `get_session` committet vor der Antwort (`scope="function"`)

Entscheidung (Karte BBC553A5): Jede Abhängigkeit `get_session` wird mit
`Depends(get_session, scope="function")` eingebunden. Der Commit hinter `yield` läuft damit nach
dem Endpunkt, aber **vor** dem Senden der Antwort; scheitert er, antwortet der Dienst 500 statt 200.
Ein Test (`test_every_route_takes_its_session_in_function_scope`) prüft alle Endpunkte, damit eine
neue Route ohne `scope` rot wird. Messung und Reichweite: `docs/session-commit-reichweite.md`.
Grund: FastAPI 0.162 führt Exit-Code von `yield`-Abhängigkeiten sonst erst nach der Antwort aus; ein
Schreibvorgang meldete Erfolg vor dem Speichern (Grundsatz 7). Verworfen: expliziter
Commit je Route (123 Stellen, leicht zu vergessen) und eine Middleware (gleiche Reihenfolge-Frage,
verdeckt Fehler). Ein Commit, der an einer Kollision scheitert (MariaDB 1213/1020/…), antwortet 409 mit dem Hinweis
„nichts gespeichert“, jeder andere Fehler 500. Offen gelassen (Gegenlesen): Kiosk-Fehler beim Commit
sind Klartext-500 ohne `{detail, code}`; `_KioskRoute` verschluckt Fehler und lässt so den Commit
vorangegangener Änderungen zu (schon vorher so). Folge: Der Pool wird früher zurückgegeben.

## 2026-12-05 · Zustandswörter der Schnittstellen und reine Datumsangaben

Entscheidung: `connectionState()` in `status-words.ts` ist die eine Wortliste für die Abzeichen auf
„Verbindungen“ und den Matter-Abschnitt, samt Farbton: Läuft, Eingerichtet, Ausgeschaltet, Nicht
bereit (`missing`), Startet, Gestoppt, Fehler. Der Server liefert weiter die Codes. Reine Daten
(`2026-12-12`) formatiert `formatIsoDay` (`rooms/logic.ts`).
Grund: Ein Ding, ein Wort (Karten 4FD7E1C2, 997F798B). „Nicht bereit“ trifft alle Fälle von
`missing` (Adresse oder halbe Zugangsdaten fehlen, Broker oder Brücke antworten nicht); „Nicht
verbunden“ widersprach dem Befund „Verbunden, aber die Brücke meldet sich nicht“ (Abnahme).

## 2026-12-05 · PI-Impulsschutz: ein Zonenschalter, ab Werk aus, B als Duty-Kredit

Entscheidung: Die Regeln C (kein Impuls ab Ist ≥ Soll + 0,1 K), A (Tastgrad je Zyklus statt
am Fensteranfang eingefroren) und B (Impulsstart erst, wenn die geschuldete Heizzeit die
PI-Mindest-Einschaltdauer deckt) hängen an einem Schalter `zone.pi_pulse_guard_enabled`,
Vorgabe aus, auch für bestehende Zonen, schaltbar in der Raumtechnik (PI-Regler), per REST und MCP; einzeln schaltbar nur im Domänenaufruf (`PiCycleInput`). B ist als Kredit auf dem
Fensterrest gebaut, nicht als feste Schwelle am Tastgrad. Die Migration fügt die Spalte ohne
`batch_alter_table` an.
Grund: Karte 87E5B330 (Antwort auf B2A6861C: zuerst C + A + B). Ein Schalter hält die
Bedienfläche klein; alle drei beheben denselben Befund. Ab Werk aus, weil die Karte
„bestehende Defaults erhalten“ verlangt; ob und für welche Räume er gelten soll, entscheidet der
Betreiber nach dem Review (Brain-Klärung 05.12.). Eine feste Tastgrad-Schwelle ließe
kleinen Heizbedarf ganz liegen, bis das Integral ihn hochtreibt; der Kredit verschiebt den
Impuls nur und hält den Mittelwert. Der Batch-Modus baut `zone` unter SQLite neu auf und
verlöre den AUTOINCREMENT-Zähler.

## 2026-12-05 · Kiosk bei „Betriebsart Aus“: Frostschutz nennen, Wirkungsloses ausblenden

Entscheidung: Kachel und Tafel nennen den Wert „Frostschutz“ statt „Soll“; die Tafel sagt
„Frostschutz hält den Raum auf mindestens … °C“ (ohne verlässlichen Messwert nur „Frostschutz ab … eingestellt“). Plus/Minus, Vorziehen, Übersteuerung und ihr Aufheben
fehlen dort, weil `domain/schedule.py` bei Betriebsart Aus immer den Frostschutz nimmt. Die
Kachel hat ohne Heizanforderung keinen Punkt (`tileDot()`). Die Notbetriebs-Überschriften sagen
„Fußboden 10 Min. an, 30 Min. aus“ und „(1 von 2 Messwerten)“; Betriebsseite und Meldungen
behalten die Fachwörter. Der Status-Chip der Tafel steht immer unter dem Raumnamen.
Grund: Dreimal „Aus“ neben bedienbaren Knöpfen ließ offen, was gilt (Karte E755E4A2).

## 2026-12-05 · Konzeptbilder tragen „Hier prüfen“ im SVG selbst

Entscheidung (Karte C9797F38): Prüfzeile und Legende stehen in den SVGs unter
`docs/bilder/esp32-panel/`, nicht in einem Wegwerf-Skript beim PNG-Rendern.
`tests/test_esp32_concept_images.py` prüft das.
Grund: Beim Neubau der PNGs ging beides verloren (Abnahme R3, Befund 1).

## 2026-12-05 · Räume-Liste: deckender Fokusrahmen an den Zeilenknöpfen

Entscheidung: Hauptaktion und „…“ der Raumzeile zeigen den Tastaturfokus als deckenden 2-px-Umriss
in `brand-ink` (Akzentfarbe, auf Textkontrast nachgeführt). Der gemeinsame Knopfstil
(`ui/button/button.svelte`, halbdurchsichtiger Ring) bleibt unverändert.
Grund: Abnahme f-e1e82816 (1,7 : 1 im Dunkeln, nötig 3 : 1, WCAG 1.4.11). Eine Änderung am
gemeinsamen Stil träfe alle Ansichten und ist nicht Teil dieser Karte.

## 2026-12-05 · Rohe 5xx-Statuszeilen werden im API-Client ersetzt

Entscheidung: Antwortet der Server mit 5xx ohne JSON-Meldung, setzt `fallbackDetail` in
`frontend/src/lib/api.ts` „Der Server meldet einen Fehler (500).“; Meldungen des Servers bleiben.
Beim Teilfehler im Block „Temperaturen je Modus“ gilt ein Wert ohne Antwort (Netz) als „unklar“,
nicht als „nicht gespeichert“.
Grund: Eine Stelle statt je Ansicht; „nicht“ wäre bei fehlender Antwort eine unbelegte Aussage
(Karte D783E1E4).

## 2026-12-05 · Räume-Liste: eine Hauptaktion je Zeile, Rest im Menü

Entscheidung: Sichtbar ist je Zeile „Bearbeiten“ (ohne `zone.manage` „Öffnen“); Zeitplan, Geräte,
Datenfluss und Löschen liegen im Menü „Weitere Aktionen“ (`DropdownMenu` aus Bits UI, Tastatur und
Fokusrückgabe inklusive). Der Raumname bleibt als Überschrift der Zeile verlinkt. Der Sortierwert
steht nur noch im Raumformular, der dafür allein genutzte Endpunkt `/ui-api/room-orders` ist entfernt.
Grund: UX U8 (Karte C2585D11); die Seite dient der Verwaltung, fünf gleichrangige Aktionen
verdeckten die wichtige, und ein Endpunkt ohne Aufrufer wäre ein toter Pfad.

## 2026-12-05 · Mieterwechsel heißt Konto sperren; Sperren widerruft Token dauerhaft

Entscheidung (Auftrag, Karte C6CECDCD): Kein eigener „Mieterwechsel“-Vorgang. Das Sperren
eines Kontos (`set_user_active(False)` → `oauth.revoke_account_access`) widerruft alle seine
API-/MCP-Token, OAuth-Refresh-Familien und offenen Codes, für jedes Konto. Kiosk-Token bleiben
(kein MCP-Zugang, eigene Verwaltung).
Grund: Es ist die vorhandene Handlung beim Auszug; vorher waren Token nur für die Dauer der
Sperre wirkungslos und lebten beim Aktivieren wieder auf. Folge: Auch ein vorübergehend
gesperrtes Konto muss seine Token neu ausstellen.

## 2026-12-05 · Vorauswahl „Mieter“ hakt auch raumbezogene Rechte an

Entscheidung: „Mieter“ (`token_presets.TENANT`) nimmt raumbezogene Grants mit; Read-only und
Read-write bleiben bei anlagenweiten. Der MCP-Server beantwortet `revert_change` für Räume, an
denen das Token weder Lese- noch Schreibrecht hat, wie eine unbekannte Nummer.
Grund: Ein raumbeschränktes Konto bekäme sonst ein leeres Token; die Rechtemeldung verriet
Raumnummer und Art fremder Änderungen. Offen: Der Zugang von außen (Identitätsnachweis am
Proxy) ist nicht entschieden ([MCP-Server](mcp.md), „Mieterzugang“).

## 2026-12-05 · Fenster-Alarm heißt „vergessen“; eine Notbetriebs-Aussage je Raumkarte

Entscheidung: Der Fenster-Alarm heißt überall „vergessen“, auch in der Fensterzeile der Raumseite und
neben dem virtuellen Fenster (`windowValue()` in `status-words.ts`). Die zweite Notbetriebs-Zeile der
Raumkarte entfällt, wo sie das Kennzeichen wiederholt (Ersatzfühler, Rückkehrprüfung, „Notbetrieb aktiv“);
Notsollwert und Fußbodentakt bleiben sichtbar (`cardEmergencyLine()`). Sagt das Kennzeichen „Betriebsart
Aus“, steht auf Raumkarte und Kiosk-Tafel darunter „Frostschutz“ statt noch einmal „Aus“.
Grund: Ein Ding, ein Wort, einmal (Abnahme f-88225706, Befunde B3, B4, N1).

## 2026-12-05 · Fühler- und Raumwerte nur an Geräte, die nichts bewegen; Altbestand wird gemeldet

Entscheidung (Projektinhaber, Frage 54F1B44A: „An jedes Gerät ohne bewegende Fähigkeit (Ventil,
Stellantrieb)“; Karte 1EBA8B21): `sensor_temperature`, `sensor_humidity`, `zone_temperature` und
`zone_setpoint` gehen als Schreibkanal nie an ein Gerät mit `MOVING_CAPABILITIES` und nur in ein
Feld mit der Einheit der Quelle; ein Feld ohne Einheit nimmt keine. Eine Prüfung
(`source_problem`/`write_block`) für Anlegen, beide Sendewege, den Anzeigestand und die Seite.
Früher angelegte Kanäle bleiben gespeichert, werden aber nicht gesendet und stehen mit Grund auf
„Bediengeräte“; Kanäle ohne Gerät oder Feld auf der Seite stehen dort gesammelt. Entfernt wird nur
von Hand. `fixed` und Lesekanäle sind unverändert (ein Drehrad zu lesen bewegt nichts).
Grund: Grundsatz 7. Nicht senden ist die sichere Richtung und entspricht „Nicht gesendet“ vom
2026-12-04; stilles Löschen nähme dem Betreiber die Information, was eingestellt war.
Folge: Ein Wandregler, der selbst `setpoint` oder `switch` meldet, bekommt den Raumsollwert nicht
mehr angezeigt.

## 2026-12-05 · Eine Wortquelle für Raumkarte und Kiosk

Entscheidung: `statusOf()` in `frontend/src/lib/status-words.ts` ist die einzige Quelle der
Statuswörter; Raumkarte, Raumseite, Startseiten-Kacheln und Kiosk rufen sie auf. Die Raumkarte
zeigt die Notfallstufe mit den Mitbewohner-Wörtern (`resident_stage_label`) in beiden Profilen,
die Fachwörter bleiben auf der Betriebsseite. Fühlerstörung heißt überall „Fühler: …“.
Grund: Ein Ding, ein Wort (Karte 7F06CDBB). Erledigt den offenen Punkt „angleichen“ im
Kiosk-Eintrag unten.

## 2026-12-05 · CI nur über Pull Requests, Entwürfe ohne CI, überholte Läufe abbrechen

Entscheidung: `ci.yml` bei Push nur auf `main`, Zweige laufen über `pull_request`; Entwurfs-PRs
überspringen alle Jobs („Ready for review“ stößt sie an). `ci.yml` gruppiert wie
thermoctl-fleet je PR (außerhalb eines PR je Lauf), `docker.yml` je Ref, beide mit
`cancel-in-progress: true`; `pages.yml` bleibt ohne Abbruch. Statt der im Auftrag genannten
Gruppe je Ref behält so jeder main-Commit sein eigenes CI-Ergebnis.
Grund: Actions-Budget bei 90 %, jeder Push auf einen PR-Zweig lief doppelt (Karte 94D12E76).
Ein abgebrochenes Pages-Veröffentlichen kann die Seite halb ausgerollt lassen. Folge: Zweige
ohne Pull Request bekommen keine CI.

## 2026-12-05 · Kiosk: Status in Klartext, Hinweise auf der Kachel, Umschalter eingeklappt

Entscheidung: Chip (Tafel) und Kachel (Panel) zeigen einen Status aus `kioskStatus()`
(`frontend/src/lib/kiosk/logic.ts`): Notbetrieb-Stufe vor Fühler vor Fenster (wie der Hinweis
der Startseite, `home_notice`), danach in der Reihenfolge der Raumkarte der Hauptoberfläche
„Betriebsart Aus“, „Noch nicht entschieden“, „Heizanforderung“, „Im Ziel“ (nur ab Sollwert, darunter
„Keine Heizanforderung“). Hinweise tragen ein
Warnsymbol. Der Punkt der Kachel bleibt die Heizanforderung (gefüllt/leer, gestrichelt = offen) und ist in
einer Legende erklärt. `/kiosk-api` liefert dafür zusätzlich `mode_code`, `window_open`
(wirksamer Zustand, unbekannt = zu) und `emergency.stage_label`. Am Panel und unter 600 px
liegen Ansicht und Darstellung hinter „Anzeige“; die Kacheln stehen ab 2 × 13rem zu zweit.
Grund: „Aus“ war mehrdeutig (Heizung, Betriebsart, Trockenlauf), Notbetrieb und Fenster sah
man erst im geöffneten Raum, und Titel plus vier Umschalter belegten am 480-px-Panel rund ein
Drittel der Höhe (Karte A9957BC1). Die Raumkarte der Hauptoberfläche sagt an zwei Stellen noch
anders („Aus“, „Keine Entscheidung“) und kennt zusätzlich das virtuelle Fenster; angleichen ist offen.
Nachtrag (Abnahme): Auf der Kachel stehen die Notfallstufen in Worten für Mitbewohner
(`RESIDENT_STAGE_LABELS`), weil „Ersatzquelle“ allein so rätselhaft war wie „Aus“; die
Legende benutzt dieselben Wörter wie der Status. Die Überschrift des Notbetriebs-Hinweises
(`zone_banner`) folgt denselben Wörtern statt „Ersatzquelle aktiv“ / „Rückkehrprüfung läuft“;
die Betriebsseite und die Gründe im Schattenbetrieb behalten die Fachwörter, weil dort
Betreiber lesen.

## 2026-12-04 · Erreichbarkeit der MariaDB prüft der Datenpunkt einmal vorab mit Lesefrist

Entscheidung: `mariadb_restore_pending` (erster Datenbankkontakt) liest mit 10 s Frist;
`database_lock` ruft es vor dem Sperren auf. Keine Lesefrist für Sperre, Dump und Einspielen.
Grund: `GET_LOCK` und große Ladevorgänge warten absichtlich länger. Ein Server, der erst
danach verstummt, bleibt damit unbegrenzt.

## 2026-12-04 · Stellprobe: Ausgang im Sendeweg, Frist am Gerät, Recht `control.probe`

Entscheidung: Die Stellprobe (Karte E5305D78, Entscheidung 10 im Konzept der Gateway-Updates)
ist kein Wunsch an `decide()`, sondern ein Zusatz-EIN für genau einen gewöhnlichen
Ein/Aus-Ausgang im Sendeweg (`publishing._send_actuator_switches`), höchstens 5 Minuten. Frist,
Rückkehr und Schaltergebnis stehen in der Tabelle `control_probe` am Gerät. Zugelassen nur
scharf (beide Riegel), außerhalb des Notbetriebs, nach Mindest-Ausschaltdauer, bei Mindest-
Einschaltdauer ≤ 5 Minuten, eine Probe je Gateway, 10 Minuten Pause. Neues anlagenweites
Recht `control.probe` (in keinem Preset), das das Token des Fleet-Agenten zusätzlich zu
`health.read` trägt.
Grund: Ein Wunsch an die Regelentscheidung hätte die ganze Zone getroffen, nicht „einen
Ausgang“. Weil die Probe nur ein EIN hinzufügt, bleiben Frostschutz und alle anderen
Wärmeanforderungen unverändert; gegen ein AUS der Regelung (auch wegen eines offenen
Fensters) setzt sie sich für ihre 5 Minuten durch, das ist die Probe. Die Rückkehr hängt an der Uhr der Regelschleife,
nicht an einem zweiten Aufruf: Verbindungsabbruch und Neustart lassen den Ausgang nicht an.
Bekannt: Hält die Mindest-Ausschaltdauer nach der Rückkehr, kann ein Frost-EIN bis zu dieser
Dauer später kommen — wie nach jedem anderen Ausschalten (Regel 5 gilt auch beim Frostschutz).
Nachtrag (Kreuzreview): Die Zulassung zählt auch das AUS einer früheren Probe auf demselben
Ausgang gegen die Mindest-Ausschaltdauer (der Regelverlauf kennt es nicht; die Pause von
10 Minuten allein reichte bei längerer Dauer nicht). Starts laufen nacheinander: Sperre der
Einstellungszeile (`FOR UPDATE`, mehrere Prozesse auf MariaDB) und eine Prozesssperre um
Prüfen, Eintragen und Festschreiben (SQLite kennt keine Zeilensperre).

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
Nicht umgesetzt: externes Zigbee2MQTT (nimmt von thermoctl bewusst nur Schaltbefehle an).
Nachtrag Runde 2: `remote_humidity` ist angebunden (Kanalart `sensor_humidity`, ergänzende
Migration); die übrigen Felder eines Anzeigegeräts sind technisch gesperrt statt verbindbar.
Der Stand je Anzeigelinie hat einen vierten Fall „Nicht gesendet“: für ein Gerät, das irgendwo
Aktor oder kein Bediengerät mehr ist (der Versand verwirft dort jeden Wert, `may_be_written`,
geprüft vor allem anderen), und für Geräte an einem externen Zigbee2MQTT (dorthin schickt
thermoctl nur Schaltbefehle). „Gesendet“ wäre in allen drei Fällen unwahr. Der
Stand wird beim Laden der Karte berechnet, nicht nachgeladen (keine Abfrage im Hintergrund).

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

## 2026-12-06 · Leer-, Lade- und Fehlerzustand: ein Baustein-Satz, 5xx in Alltagssprache

Entscheidung: `frontend/src/lib/components/states/` (`EmptyState`, `NoRooms`, `LoadingState`, `ErrorState`) und
`frontend/src/lib/states.ts` sind die eine Stelle für diese drei Zustände. Neue Ansichten benutzen sie, statt
eigene „Lade …“-Zeilen und Fehlerkästen zu bauen. Fehler des Servers (5xx) und dessen Standardsätze
(„Internal Server Error“, „Interner Fehler“, „Bad Gateway“ …) werden in `errorDetail()` durch
`serverErrorText()` ersetzt („Auf dem Server ist etwas schiefgegangen (Fehler 500). Versuche es gleich noch
einmal. …Person, die die Anlage betreut…“); eine eigene Meldung des Servers bleibt. Das ersetzt den Text
„Der Server meldet einen Fehler (500).“ aus dem Eintrag vom 2026-12-05 (gleiche Stelle, nur der Wortlaut);
`api.ts`, `kiosk/client.ts`, `rooms/logic.ts` und `access/errors.ts` nutzen dieselbe Funktion.
Leere Anlage: Der Knopf „Ersten Raum anlegen“ erscheint nur, wenn die Navigation des Kontos die Raumliste
führt (`canOpenRoomList`), sonst steht, wen man fragt. Das Wort ist „Raum“, nicht „Zone“ (U21).
Grund: Karten U14/U16/U20/U22; vier Einzellösungen hätten die vorhandenen Abweichungen (je Seite eigener
Ladetext, Fehler ohne Knopf) verdoppelt. Offen: weitere Seiten mit eigener „Lade …“-Zeile
(`LoadGate`, Betrieb, Matter) und „Keine Räume sichtbar“ (Zuordnung, Datenfluss) sind noch nicht umgestellt.

## 2026-12-06 · Zustände, Nachforderung der Abnahme (Karten U14/U16/U20/U22)

Entscheidung: (1) `errorDetail()` ersetzt auch bei 4xx ohne eigene Meldung die englische Statuszeile
(„Not Found“, „HTTP 404“ …) durch `clientErrorText()`; eine eigene Meldung des Servers bleibt.
(2) Ladetext ist überall `LOADING_TEXT` („Wird geladen …“), der Wiederholknopf überall „Erneut versuchen“
(`ErrorState`); `frontend/tests/states.test.ts` prüft den Quelltext auf „Lade …“ und „Erneut laden“.
Betriebsseiten (`LoadGate`), Verbund, Betrieb, Raumtechnik, Matter und Schaltprotokoll nutzen die Bausteine.
(3) Jeder Fehlertext, der zum erneuten Versuch auffordert, hat den Knopf dazu. (4) „Ersten Raum anlegen“
führt mit `?neu=1` direkt in den Anlegedialog der Raumliste. (5) Ohne Raumliste im Konto sagt der Leerzustand
„Noch kein Raum für dein Konto sichtbar“, weil dort nicht zu erkennen ist, ob keiner existiert oder keiner
freigegeben ist.
Grund: Abnahme f-ee034ed9 (B1–B5). Nicht umgestellt: die rund 20 eigenen „… wird geladen …“-Sätze mit
Gegenstand (z. B. „Räume werden geladen …“) und der „Neu laden“ der Seitenhülle (`Lazy`), weil sie etwas
anderes meinen.

## 2026-12-06 · Zustände, zweite Nachforderung (Abnahme Runde 2, B8–B13)

Entscheidung: (1) „Ersten Raum anlegen“, der Satz „Mit „Raum anlegen“ legst du den ersten an“, der Knopf
„Raum anlegen“ und das Selbstöffnen des Dialogs über `?neu=1` richten sich nach `plant.may_create_zone` aus
`/ui-api/rooms`, nicht nach dem bloßen Zugang zur Raumliste; ohne Anlegerecht steht der Satz „Noch kein Raum für
dein Konto sichtbar …“. Bis die Antwort da ist, wird kein Knopf versprochen. (2) Beim Schließen des Dialogs, und
wenn das Konto nicht anlegen darf, wird `?neu=1` per `replace` aus der Adresse entfernt (Neuladen öffnet nichts
erneut). (3) 404-Text hat nur noch eine Handlungsanweisung („Bleibt es so, sag … Bescheid“); den Neuversuch
bietet der Knopf. (4) Jede englische Standard-Statuszeile (Liste aller üblichen Reason Phrases) gilt als „ohne
eigene Meldung“; eigene deutsche Meldungen des Servers bleiben. (5) Raumliste nutzt `LoadingState`/`ErrorState`.
Grund: Abnahme f-ee034ed9 Runde 2. Bilder: die Reihe `nf-b3-anlegedialog-*` entfällt, weil sie vor und nach
praktisch gleich aussah; B13 zeigt den sichtbaren Unterschied (Adresse vor/nach dem Schließen). Weitere der
rund 12 Dateien mit eigenen Lade-/Fehlerblöcken sind nicht umgestellt.

## 2026-12-07 · Regelweg: Kopien zusammengeführt (Pflegekarte 7D71550E)

Entscheidung: Die Menge der schaltbaren Integrationen, die Notbetriebsstufen und die Aktorprofil-Abfrage
für die PI-Prüfung stehen je einmal in der Domäne (`WIRED_INTEGRATIONS`, `EMERGENCY_STAGES`,
`zone_actuator_profiles`); `shadow_run._previous_state` heißt `previous_state`. Ein Quelltext-Test
(`tests/test_control_path_defined_once.py`) hält es so.
Grund: Die Kopien waren nur wegen der Importrichtung entstanden; ändert sich eine, entscheiden Oberfläche
und Regelzyklus verschieden (neue Integration oder Notbetriebsstufe fehlt in der Stellprobe).

## 2026-12-11 · Kiosk: Offline-Streifen auch im Raumdialog (Karte 8FEF88D9)

Entscheidung: Ein Snippet `offlineStrip` in `KioskApp.svelte` zeigt den Streifen in der Übersicht und im
Raumdialog (nie beide zugleich); die Uhrzeit läuft über `formatInstant`, das den Tag nennt, wenn der Ausfall
vor heute begann. Keine zweite Textquelle.
Grund: Der Dialog deckt die Übersicht zu; ausgegraute Knöpfe ohne Begründung ließen Bediener raten.

## 2026-12-12 · Gerätekarte auf dem Handy: Spalten nicht umbrechen, Mindestmaßstab 45 % (Karte 174EAAEE)

Entscheidung: Bei Containern unter 600 px ordnet `autoLayout` ohne Nebenspalten an (`columnHeightFor`), und
`readableView` nimmt 0,45 statt 0,55 als Untergrenze. Verworfen: alles auf einmal einpassen (Maßstab ca. 0,3,
unlesbar) und nur den Maßstab senken (die Räume brechen dann in eine dritte Spalte um, die weiter abgeschnitten ist).
Grund: Lesbarkeit und vollständige Spalten zugleich.
Weil die automatische Anordnung damit von der Breite abhängt, gemerkte Positionen aber für alle Geräte gelten,
weichen nicht gemerkte Karten den gemerkten nach unten aus (beim Ziehen erst nach dem Loslassen). Verworfen:
getrennte Positionen je Gerätebreite (zweiter Speicher, Schemaänderung) und beim ersten Verschieben alle
Positionen festschreiben (das Handy-Layout stünde dann am PC).

## 2026-12-12 · Bediengeräte: „Verwendung“ ist ohne gespeicherten Kanal „Nicht belegt“ (Karte 34308446)

Entscheidung: Der Entwurf eines nicht gespeicherten Lesekanals hat `kind = NOT_ASSIGNED` (leer), die Auswahl
bietet den Eintrag „Nicht belegt“; Speichern erst mit echter Verwendung. Grund: Die Vorwahl „Sollwert der Zone“
sah wie eine Belegung aus, die es nicht gibt (wie beim Schreibfeld „Quelle“). An einem gespeicherten Kanal
heißt „Nicht belegt“ speichern: Belegung entfernen, über denselben Dialog wie „Kanal entfernen“.

## 2026-12-12: Mutationsmessung nur mit Zeitgrenze über der Testlaufzeit

Entscheidung: Die Zeitgrenze einer cosmic-ray-Konfiguration liegt deutlich über der Laufzeit des unveränderten
Testbefehls; nach jedem Lauf wird geprüft, ob an Tests oder an der Zeit getötet wurde. Grund: 10 s bei 27 s
Laufzeit ergaben „null Überlebende“ für `schedule`.

## 2026-12-17: Meldungen gehen an eine „Adresse“

Entscheidung: In der Oberfläche, in Versandfehlern, im Änderungsprotokoll und in der Anleitung heißt das Ziel der
Meldungen überall „Adresse“, nicht „Empfänger“ oder „Webhook“. Variablennamen (`THERMOCTL_NOTIFY_WEBHOOK`) bleiben.
Grund: ein Wort für eine Sache (Abnahme f-9b6e85e7, F6).

## 2026-12-17: Welche internen Stellschrauben feste Werte sind (Karte 040B6304)

Entscheidung: Die vier Pool-Werte der Datenbank sind Konstanten (`db/engine.py::POOL_OPTIONS`). Umgebungsvariablen
bleiben `LOOP_MONITOR_ENABLED`, `GATEWAY_HEALTH_WINDOW_SECONDS` und `GATEWAY_HEALTH_REQUIRE_LOCAL_ZIGBEE` (Tests
setzen sie; das Zigbee-Kriterium braucht ein Betreiber ohne lokalen Koordinator) sowie `MEROSS_API_BASE` (US-/AP-Konten
müssen die Region setzen, der Client folgt keiner Umleitung).
Grund: Server-Vorgabe „interne Stellschrauben fest im Code“; fest wird nur, was kein Betreiber vor dem Start festlegt.

## 2026-12-19 · Ein Weg für 422 und für UTC-Zeiten aus der Datenbank (Karten 6002BC17, 657157CF)

Entscheidung: Web-Adapter bauen Feldfehler mit `validation_error(exc)` bzw. `invalid_input(field=…, detail=…)`
(`web/ui_api_rooms.py`); gespeicherte naive UTC-Zeiten laufen über `as_utc`/`utc_iso` (`domain/time.py`).
Bewusst eigen bleiben `api/routes.py::_domain_error` (REST, `HTTPException`), `services/shadow_run.py::_aware`
(lässt eine vorhandene Zone stehen, Regelweg) und `web/ui_api_devices.py::_utc` (anderes Format).
Grund: je eine Fassung statt Kopien mit teils vertauschter Parameterreihenfolge.

## 2026-12-23 · Wasserzähler: feste Grenzen vor dem Konzept (Karte F5A3ABA8)

Entscheidung (Projektinhaber): thermoctl empfängt nur; die Schlüssel der Zähler bleiben auf dem Zähler-Board; fremde
Zähler werden nie gespeichert; eine Abrechnung gehört nicht dazu. Gebaut wird erst nach seinem Ja zum Konzept
([konzept-wasserzaehler.md](konzept-wasserzaehler.md)); Ort, Rechte, Aufbewahrung und Zeitpunkt sind dort nur Vorschläge.
Grund: Der Verbrauch verrät Anwesenheit, und Zähler der Nachbarn gehen thermoctl nichts an.

## 2026-12-24 · Wasserzähler: jetzt über MQTT, später Board per USB am Gateway (Karte F5A3ABA8)

Antwort des Projektinhabers zum Konzept (Review 3ABD745C, 24.12. 01:41), wörtlich: „Passt, mein Gateway wird das Board direkt per USB dran gesteckt damit es auch ohne MQTT auskommt. Für jetzt reicht der Weg über MQTT“

Entscheidung: Gebaut wird über MQTT. Ein direkter USB-Anschluss des Boards am Gateway ist der spätere Weg; er ersetzt den
im Konzept zuvor beschriebenen eigenen Funkempfang im Gateway. Lesart des Koordinators (nicht Wortlaut): Das
[Konzept](konzept-wasserzaehler.md) gilt samt Empfehlungen, ohne weitere Konzeptrunde; die Vorschläge zu Ort, Rechten,
Aufbewahrung und Zeitpunkt aus dem Eintrag vom 23.12. sind damit angenommen.
Grund: Das Gateway soll ohne MQTT auskommen können, für jetzt reicht der vorhandene Weg.

## 2026-12-26 · Ausgehende Aufrufe ohne Weiterleitung nur über `integrations.http.open_url` (Karte 0FDDBFA8)

Entscheidung: Auch der Meldungsversand geht über `http.open_url`; kein Modul baut dafür einen eigenen Opener.
Grund: Eine Stelle für die Regel „keine Weiterleitung, `Authorization` bleibt beim Ziel“.

## 2026-12-25 · Dezimalkomma an einer Stelle, Ausgleichswert gerundet (Karte 30AFA9B2)

Entscheidung: Die Oberfläche schreibt das Dezimalkomma nur über `decimalComma` (`frontend/src/lib/rooms/decimal.ts`);
`toInput` entfällt (`frontend/tests/decimal-comma-one-copy.test.ts`). Der vorgeschlagene Ausgleichswert läuft über
`number_text.difference_text` und hat damit immer zwei Nachkommastellen.
Grund: Eine Fassung statt elf Aufrufe; der Mittelwert ist eine Division und stand sonst mit beliebig vielen Stellen da.
Nachtrag 2026-12-30: `temperatureCommas` (`history/reports.ts`, früher dort `decimalComma`) schreibt nur Temperaturen
in gespeicherten Sätzen um und heißt anders, damit es `decimalComma` nur einmal gibt.
