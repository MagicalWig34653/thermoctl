# Stand

Letzte Aktualisierung: 2027-01-02. Diese Datei sagt, was **jetzt** gilt. Verlauf steht in `CHANGELOG.md` und in Git.

- **UX-Prüfung (Karte 6172FE77):** Bericht mit Bildern in [`ux/2027-01-01-ux-pruefung.md`](ux/2027-01-01-ux-pruefung.md).
  Behoben: „gültig unbegrenzt“, „Regelentscheidungen aufbewahren“, Ladefehler behaupten keine unklare Änderung mehr.
  Offen (K1–K4 im Bericht): „Reserve“ ohne Geräteverbindung, Wortlaut („Zone“, Sie/du), Verlauf am Handy, Laden und Ladefehler.
- **Aufgeräumt (Karte 774DA837):** Die ungenutzten Bausteine `accordion`, `alert`, `card`, `separator`, `table` und
  `textarea` unter `frontend/src/lib/components/ui/` und die `card`-Regeln in `glow.css` sind gelöscht; vorhanden sind
  `badge`, `button`, `dialog`, `input`, `label`, `switch`, `tabs`.
- **Konten, Gerätezuordnung, Protokoll (Karte AC558432):** Sperren beendet Sitzungen und entfernt Passkeys und Token
  dauerhaft; Sperren und Entsperren gehen nur innerhalb der eigenen Rechte. Geräte aus nicht sichtbaren Räumen gelten
  beim Zuordnen als unbekannt; REST verlangt für geänderte Fühler `device.manage`. „Übersteuerung beenden“ steht auf
  jedem Weg im Änderungsprotokoll. Der Rust-Port folgt beim Sperren und beim MQTT-Befehl. Die Ereignisseite zeigt Änderungen in Klartext; offen:
  Aktions- und Objektkürzel im Reiter „Audit-Protokoll“ und übrige Feldnamen unter „Felder“. Offen außerdem:
  Wer `device.manage` nur für einzelne Räume hat, erreicht seit Karte 404D31D2 keine Seite zum Zuordnen mehr
  („Geräte & Zuordnung“ verlangt anlagenweites `device.read`).
- **HIG-Vorschläge (Karte 404D31D2), alle vier gebaut:** Alltagswörter statt Systemnamen, Zustandscodes und
  Dateipfade; Werte mit wählbarer Einheit und Schalter; die Gerätekarte ist nur zum Ansehen und zeigt am Handy
  zuerst die Liste; je Aufgabe ein Weg (zuordnen unter „Geräte & Zuordnung“, Anzeigen versorgen unter
  „Bediengeräte“, neue Zeit als Dialog, „Problem melden“ auf der Raumseite, Abmelden im Menü). Die Endpunkte
  `/ui-api/devices/map/check|connect|disconnect` haben keinen Aufrufer in der Oberfläche mehr. Nach der Abnahme
  heißt es auch in Servertexten, Home Assistant, Apple Home, Glossar und Rust-Port „eingeschaltet“, „nur zur Probe“
  und „fester Rhythmus“; Dauern in Begründungen stehen mit Einheit. Offen: Raumtechnik zeigt PI-Mindestzeiten in
  „s“; schon gespeicherte Begründungen und Protokolleinträge behalten den alten Wortlaut.
  Browsertest `browser_tests/test_hig_proposals.py` (läuft in CI).
- **CI in drei Stufen (Karte DCDF05FC):** `ci.yml` läuft je nach Änderung als `docs`, `small` oder `full`
  (`tools/test_level.py`); Ergebnis ist `test-scope (…)`, Label `full-tests` erzwingt voll. Abbild erst nach grünen
  Tests (`docker.yml` und `rust.yml` werden von `ci.yml` aufgerufen), Nachtlauf `nightly.yml`.
  Voller PR-Lauf vor der Beschleunigung (Lauf 51986739217): 48 Minuten Wartezeit, 104,6 Job-Minuten; davon pytest
  MariaDB 29, pytest SQLite 18, arm64-Abbild unter QEMU 14, Rust 27.
- **Voller Lauf beschleunigt, in GitHub noch nicht gemessen (DCDF05FC):** pytest läuft in der CI auf allen Kernen
  (`-n auto --dist loadgroup`, eine Datenbank je Prozess), die Endpunktabdeckung danach einmal über die Aufzeichnung
  aller Prozesse (dabei auch die zeitmessenden Gateway- und Anmelde-Pool-Tests einzeln); arm64 wird auf `ubuntu-24.04-arm` gebaut; beim Push baut und prüft nur noch `docker.yml` die
  Abbilder; Rust und `cargo-audit` sind zwischengespeichert. `docker.yml` (Push je Architektur, Tags erst danach)
  läuft erst nach dem Merge auf `main` zum ersten Mal.
- **Version 0.39.0 ist veröffentlicht (2026-12-25), Abbild für amd64 und arm64.** Keine Markierungsmigration, weil
  `b7e2c4a91f63` seit 0.38.1 dazugekommen ist. „Add-on mitziehen“ bleibt ohne das Secret `ADDON_TOKEN` rot; das
  Add-on wird von Hand nachgezogen.
- **CI (f-103e3f54):** Die Bilder der Browsertests liegen 3 Tage im Artefakt `review-pictures-hig` (vorher
  `hig-shots`).
- **Pflege (Karte E94D908D):** in Python umgesetzt; die Rust-Crates `auth`, `control`, `devices` und `app` sind
  nachgezogen, offen ist dort nur die Bestätigung der Schaltbefehle (QoS 1). CI: `cargo audit` und Lizenzliste.
- **Version 0.38.1 ist veröffentlicht (2026-12-24, Karte 8E9EB365):** vom Stand des ersten Tags (`90365dfc`) plus
  Versionsnummer, leere Markierungsmigration `6a1e4c9d7b35` und die CI-Korrektur für Freigaben ohne Abbild; neuere
  Arbeit auf `main` ist nicht darin. Die Wasserzähler-Migration `b7e2c4a91f63` hängt jetzt hinter der Markierung.
- **Neuer Raum auf gespeicherten Übersichten (Karte 28CE5F73, F3 der Pflege-Runde):** Beim Anlegen (Oberfläche, REST)
  bekommt jede gespeicherte Anordnung mit Raum-Abschnitt eine Kachel; entfernte Räume bleiben weg
  ([Entscheidung](entscheidungen.md)). Keine Migration. Vorlagen bleiben unverändert. Schon vorher angelegte Räume
  werden nicht nachgetragen. Die Rust-Anwendung legt keine Räume an; bekommt sie diesen Weg, gehört das dazu.
- **Pflege-Runde 2026-12-25:** fünf Karten in [pflege-2026-12-25.md](pflege-2026-12-25.md), F3, F1 (Plus/Minus) und A2/F2
  (Karte 30AFA9B2: Dezimalkomma an einer Stelle, Ausgleichswert mit Komma) umgesetzt, die übrigen noch nicht.
  Am dringendsten offen: Der Frostsollwert wird in der Regelung an zwei Stellen verschieden ermittelt (A1).
- **Dateinamen in Migrationen, Werkzeugen und Tests sind Englisch (Karte 03185885):** nur umbenannt, Alembic-Kennungen
  unverändert; `tests/test_english_file_names.py` hält es fest. Offen: deutsche Bezeichner im Code und deutsche
  Dateinamen außerhalb dieser Ordner (u. a. `docker/`, `thermoctl/data/glossar.json`, `datenpunkt*.py`).
- **0 °C als Frostsollwert (Karte F4821F93):** wird überall mit Hinweis abgelehnt (`check_setpoint()` in
  `domain/modes.py`, Rust `crates/app/src/commands.rs`). Gespeicherte Nullen bleiben unverändert und stehen mit Hinweis
  auf der Raumseite, in REST und im MCP-Werkzeug `read_setpoints`.
- **Plus/Minus bei gespeicherter 0 °C (Karte D97A8012):** Der Schritt geht vom angezeigten Wert aus (16,0 → 16,5 oder
  15,5), auch bei zwei gleichzeitigen Schritten; Python (`step_setpoint`) und `rust/crates/db` gleich. Zeigt die Seite
  selbst 0,0 (Zeitplanpunkt oder Übersteuerung auf Frostschutz), geht der Schritt von 0 aus (offen, Karte A1).
  Browsertest `browser_tests/test_room_mode_setpoints.py` (läuft in CI).
- **Heizstatus am Sonoff-Display (Karte F0EFFFC4):** Nur [Konzept](konzept-heizanzeige-display.md), nichts gebaut.
  Offen: Versuch am Gerät und Entscheidung des Projektinhabers.
- **Wasserzähler (Karten F60B82DD, A47DD70E, 0E1BC613): Speicherung, Empfang über MQTT, Rechte, REST, MCP und die Seite
  „Geräte → Zähler“ stehen, noch ohne Seite „Wasser“ und Meldung.** Die Seite (`ui_api_meters.py`, `MetersPage.svelte`,
  Browsertest `browser_tests/test_meters_page.py` gegen Mosquitto, läuft in CI) braucht `meter.manage`; Werte zeigt sie
  nur mit `meter.read`. Kern ohne Datenbank und Netz in `domain/metering.py` (Fälle unter
  `contracts/metering/`), Ablage in `services/metering.py`, Rechte und Verwaltung für REST und MCP in
  `services/meter_management.py`. Tabellen per Migration `b7e2c4a91f63`, Rechte, Vorgaben und Dauerlauf-Antwort per
  `c5a8e2f7d914`. `meter.read` (je Raum) hat nach Einrichtung und Upgrade niemand; `meter.manage` zeigt keinen
  Verbrauch ([REST](api.md#wasserzähler), [MCP](mcp.md)). Aufbewahrung einstellbar (Vorgabe 30 und 1.095 Tage),
  Monate bleiben. Nur die führende Instanz schreibt Zählerstände. Der Adapter `integrations/mqtt/meter_radio.py`
  liest die Nachrichten des Boards vom primären Broker ([MQTT](mqtt.md)); retained Nachrichten werden nie
  gespeichert. Nicht übernommene Zähler, Ausblendungen und Empfangsstärke stehen nur im Arbeitsspeicher
  (`app.state.meter_inbox`); ein MCP-Prozess ohne den Dienst (stdio, eigener Port) kann deshalb nicht übernehmen.
  Nicht mit dem echten Board geprüft. **Offen (Folgekarten):** Seite „Wasser“, Meldung bei Dauerlauf
  samt Schalter, Vergleich mit dem Vorzeitraum, Zeile im Fleet-Bericht. Die Rust-Anwendung (`crates/app`) empfängt
  keine Zählerwerte, bietet die Zähler-Endpunkte nicht an, und ihr Aufräumen kennt sie nicht; `crates/db` und
  `crates/auth` kennen Schema und Rechte.
- **Rust-Port Stufe 1 (Karte E03698EF):** Das heutige Verhalten liegt als Testdaten in `contracts/`, die Prüfbank in
  `rust/`; Python bleibt im Betrieb. Umfang, Lücken, Befehle: [rust-stufe1.md](rust-stufe1.md).
- **Rust-Port Stufen 2 bis 4 (Karte D17F92A0):** beauftragt, in Arbeit. Gemeinsame Typen und Ordneraufteilung stehen
  ([rust/README.md](../rust/README.md)). Der Regelkern (Stufe 2) rechnet in `rust/crates/control` und stimmt mit
  Python in allen Testdaten und im Zufallsvergleich überein; er schaltet nichts, Python regelt weiter. Offen sind
  REST/MCP und Oberfläche (Stufe 3) sowie Fleet-Server, Agent und Watchdog in thermoctl-fleet.
  Stufen 5 und 6 sind gesperrt. Aus Stufe 3 sind die Geräteadapter portiert (`rust/crates/devices`: MQTT, Senden, Meross, Sonnenprognose, Webhook),
  nur gegen Aufzeichnungen und Attrappen auf localhost geprüft. Der Prozess (`rust/crates/app`) hat Laden, Ablegen,
  Nachrichteneingang und Aufräumen, gegen Python auf beiden Datenbanken verglichen. Das Hauptprogramm ist
  neu und gegen einen nachgestellten Broker mit SQLite und MariaDB geprüft, auch im Wechsel Rust, Python, Rust
  auf einer Datenbank; Python bleibt im Betrieb. Wie Python beendet es sich mit Fehler, wenn es beim
  Start die Einstellungen nicht lesen kann, und beansprucht die aktive Rolle nur, wenn es etwas zu regeln gibt. Einen Befehl, der mit einer
  gleichzeitigen Änderung kollidiert, wiederholt es wie Python einmal. Ein geändertes Meross-Konto gleicht
  es wie Python sofort ab. Seine Protokollmeldungen und Feldnamen sind
  englisch; wer nach den deutschen Meldungen des Python-Dienstes sucht, findet sie dort nicht. Deutsch
  bleiben die Aufräum-Meldungen mit dem Feld `anzahl` (`upkeep.py` vergleicht sie mit Python) und Texte für
  Nutzer, auch wo sie im Protokoll stehen.
  Die CI vergleicht zwei feste Zufallsläufe, auch bei Änderungen am gespiegelten Python-Code.
  Sie prüft auch den Prozess gegen einen nachgestellten Broker, nur mit SQLite.
- **Rust-Port Datenbankschicht (Stufe 3, Teil 1):** `rust/crates/db` liest und schreibt das unveränderte Schema auf
  SQLite und MariaDB, im Wechsel mit den echten Python-Modellen geprüft; Migrationen bleiben bei Alembic.
  Gefunden, nicht behoben: `zone_state.window_open_since` und
  `window_temp_drop_silence_until` sind unter MariaDB `DATETIME` ohne Mikrosekunden, das Modell sagt `DATETIME(6)`.
- **Rust-Port Rechte und Anmeldung (Stufe 3, Teil 2):** `rust/crates/auth` entscheidet über Rechte, Anmeldung,
  Sitzungen, API- und Kiosk-Token, OAuth, Passkeys und Ersteinrichtung wie Python und schreibt dieselben
  Protokolleinträge; im Wechsel mit der echten Anwendung auf SQLite und MariaDB geprüft. Ohne HTTP-Server, noch
  nirgends im Betrieb; Python bleibt zuständig.
- **thermoctl-mcp für Mieter (Karte C6CECDCD):** Vorauswahl „Mieter“, Rechteprüfung aller 31 Werkzeuge, Widerruf
  beim Sperren des Kontos und Hinweis bei der Zustimmung sind fertig. Nur im eigenen Netz; der Zugang von außen
  wartet auf den Mieter-Fernzugang in Fleet und eine Entscheidung zum Entwurf in [mcp.md](mcp.md).
- **Aufräumen ohne sichtbare Wirkung (Karten 6002BC17, 657157CF, 0DA41CCD):** Fachfehler werden in den
  Web-Adaptern nur durch `validation_error`/`invalid_input` (`web/ui_api_rooms.py`) zu 422; gespeicherte
  UTC-Zeiten bekommen ihre Zone nur durch `as_utc`/`utc_iso` (`domain/time.py`); die zwei bewussten Ausnahmen
  (`shadow_run._aware`, `ui_api_devices._utc`) sind im Code begründet.
- **UX-Befund F1 behoben (Karte 0995CCA7):** Im Notbetrieb zeigt das Wandtablett (Kacheln, Raumdialog, Tafel) „—“
  und „Kein aktueller Wert“ statt der alten Temperatur. Browsertest `browser_tests/test_kiosk_emergency_value.py` (nur
  lokal).
- **Übersicht am Telefon umsortierbar (Karte BED736B4):** Im Anpassen-Modus Liste „Reihenfolge der Abschnitte“
  mit Auf/Ab neben „Speichern“ (unter 768 px; darüber wie bisher an den Überschriften). Standard-Reihenfolge
  unverändert. Browsertest
  `browser_tests/test_dashboard_order.py` (nur lokal). Rückfragen und Fehler der Anpassen-Leiste stehen
  unter den Knöpfen und werden ins Bild geholt.
- **Meross-Konto in der Oberfläche (Karte 53DB05D4):** unter „Verbindungen“, Passwort nur schreibbar, Umgebung nur
  Startwert. Auch bei einer einzelnen Änderung werden alle drei Kontowerte übernommen. Löschen setzt die
  Adresse auf die europäische Vorgabe zurück. Der einzige Knopf „Zum Meross-Konto“ steht
  vor den Verbindungskacheln und führt auch auf dem Handy direkt zum Formular.
  Formular und Kachel zeigen den letzten Anmelde- oder Geräteversuch des aktuellen Kontos seit
  Dienststart. Nach einer Ablehnung steht dort, wie man die Angaben korrigiert. Änderungen
  gelten ohne Neustart. Migration `d3a9f1c7b5e2` (in 0.38.0). Nur gegen eine Attrappe der Meross-Wolke geprüft, nicht am echten Konto.
- **Rückfallbasis:** `ROLLBACK_BASE_REVISION` = `b7e2c4a91f63` (Head von `v0.39.0`).
- **Aufgeräumt (Karten 51DD9C34, 6E1CCA8A):** eine Löschschleife in der Aufbewahrung, die kopierten Helfer der
  Web-Adapter (Rechte-Absage, `audit.read`-Bereich, Dezimaltext) je einmal in `web/ui_api_rooms.py`. Verhalten
  unverändert.
- **Verbindungspool ist fest (Karte 040B6304):** Die vier `THERMOCTL_DB_POOL_*`/`_MAX_OVERFLOW`
  sind entfernt, die Werte stehen in `db/engine.py::POOL_OPTIONS`. Die übrigen geprüften Namen bleiben Variablen
  (Begründung in `docs/entscheidungen.md`).
- **Zwei Darstellungsfehler behoben (Karten 1FDA35D0, 1046F5F6):** Pfeile in „Heute relevant“
  bleiben in der Kachel, lange Zeilen werden gekürzt; Relaisverschleiß zeigt unter 1024 px je Gerät eine Karte mit
  allen Werten statt der abgeschnittenen Tabelle. Nachgezogen aus der Abnahme: Der Verschleiß zeigt beim Laden
  Platzhalter in Form der Karten bzw. der Tabelle (`LoadingState`, neue Variante `table`),
  gekürzte Einträge in „Heute relevant“ tragen den vollen Text als Titel, die Spalte „% der
  Lebensdauer je Jahr“ bricht nur noch zweizeilig um. Browsertest `browser_tests/test_ux_tile_wear.py` (nur lokal).
- **UX-Befunde F2 bis F8 behoben (Karten C7EDD632, 20BA19AC):** Versandfehler deutsch mit nächstem
  Schritt (`integrations/notification.py::_reason`, Technik nur im Protokoll; ein vorher gespeicherter englischer Text
  bleibt bis zum nächsten Versuch), Rückfrage bei „Token entfernen“, überall „Adresse“ (nicht „Empfänger“/„Webhook“); am Handy
  Datenfluss zuerst als Liste, Verlaufserklärung eingeklappt, Urlaubs-Hinweis klein, Leerzeichen vor „·“
  (`frontend/tests/middot-spacing.test.ts`). Browsertest `browser_tests/test_ux_notices_phone.py` (nur
  lokal).
- **Drei nur von Tests benutzte Funktionen entfernt (Karte D2460053):** `time_of_day_in_minutes`,
  `database_state`, `load_glossary` (`tests/test_no_dead_paths.py`). Keine sichtbare Änderung.
- **Eine Raumsuche für Sichtbarkeit (Karte C9DB756B):** `domain.authz.visible_zone` ist die einzige Suche
  „unbekannt = nicht sichtbar“; REST, Oberfläche, Wandtablett und MCP übersetzen nur das `None` in ihren Fehler
  (`tests/test_one_room_lookup.py`). Keine sichtbare Änderung.
- **Ein Zugriff auf die Einstellungszeile (Karte 22EC600B):** `domain/setting_row.py` ist die einzige Stelle,
  die die Zeile holt oder sperrt (`tests/test_one_setting_access.py`). Keine sichtbare Änderung.
- **Altsystem-Leser und Nur-Test-Namen entfernt (Karte A54CB744):** `legacy_data`, `legacy_system` und ein paar
  Funktionen, die nur ihre eigenen Tests aufriefen, sind gelöscht; die Zeitplan-Schnittstelle benutzt die
  Sichtbarkeitsprüfung der Räume statt einer Kopie. Keine sichtbare Änderung; Begründung in `docs/entscheidungen.md`.
- **Zigbee-Geräte werden an der IEEE-Adresse erkannt (Karte AFB93230):** Umbenennen in Zigbee2MQTT behält Gerät,
  Raumrolle, Kanäle und Verlauf; Befehle gehen an den neuen Namen. Bestehende Doppeleinträge aus der Zeit davor
  werden unter „Geräte“ angezeigt, nicht zusammengeführt; einmal auf den alten Namen zurückbenennen und dann neu
  übernimmt den alten Eintrag (der neue darf noch nirgends zugeordnet sein). Beim externen Zigbee2MQTT muss der neue
  Name zusätzlich in `THERMOCTL_Z2M_EXTERNAL_DEVICES` stehen. Der Schalter `remote_sensors_state: enable` ging schon
  in derselben Nachricht mit und steht jetzt vor dem Fernwert; `disable` sendet thermoctl nur aus einem eigenen Kanal.
  Am echten Sonoff-Display noch nicht geprüft. Migration `e1b7c93a5d20` (eine Spalte).
- **Empfänger der Meldungen in der Oberfläche (Karte 2EDD88FC):** Adresse und Token unter „Meldungen“, nur
  schreibbar; die Umgebungsvariablen sind Startwert, und die Seite sagt, ob er noch gilt. Das Add-on-Repository
  beschreibt das bereits (PR #4, „ab der Version nach 0.34.0“).
- **Toter Frontend-Code entfernt (Karte A8AB08B8):** Raumsuche und -filter hatten seit dem Dashboard keine
  Oberfläche und sind gelöscht, ebenso Exporte ohne Aufrufer. Keine sichtbare Änderung; Begründung in
  `docs/entscheidungen.md`.
- **Eine Kollisionsregel (Karte 1D0465F8):** „Datenbank belegt“ erkennt nur noch `administration.is_collision`.
  Ein MQTT-Befehl, der darauf trifft (SQLite „database is locked“, MariaDB 1213 u. a.), wird einmal wiederholt
  statt verworfen und erst nach dem Festschreiben beantwortet. Geprüft mit echtem mosquitto und echten Sperren
  (`tests/test_mqtt_command_collision.py`, braucht Docker); nicht an der echten Anlage.
- **Gelöschte Räume verschwinden auch nach Ausfällen aus Home Assistant (Karte 7B171141):** Der Regelzyklus sendet
  die leeren Config-Nachrichten nach, wenn der Broker beim Löschen fehlte oder der Dienst neu gestartet ist (Quelle:
  Audit-Protokoll). Grenzen: `docs/mqtt.md`, Abschnitt 6.
- **CI-Artefakt `frontend-app` wird nur einen Tag aufgehoben** (Pflege 14.12.). Ein Lauf, der später als nach einem
  Tag nur in seinen fehlgeschlagenen Jobs neu gestartet wird, braucht „Re-run all jobs“.
- **`.env.example` startet wieder (Karte 57DC2EC8):** Nach Anleitung kopiert und ausgefüllt brach der Start mit
  12 Fehlern ab (Docker Compose liest einen Kommentar hinter einem leeren Wert als Wert). Aktiv sind nur noch die
  beiden Pflichtzeilen, alles andere ist auskommentiert, Kommentare stehen in eigener Zeile. Die
  auskommentierten Zeilen tragen die Vorgabe aus dem Code; nur das `#` zu entfernen verhindert den Start nicht.
  `tests/test_env_example.py` und Schritt 5 in `docker/abbild-smoke.sh` prüfen das. Wer eine alte `.env` hat: Zeilen
  der Form `NAME=   # Kommentar` entfernen oder auskommentieren.
- **Kiosk-Offline-Browsertests stabil (Karte B1DFEEDE):** Die roten Tests in `browser_tests/test_kiosk.py` kappten die
  Verbindung, bevor die erste Antwort da war (unter Last); ohne Stand zeigt die Ansicht „Keine Daten“ ohne Streifen.
  `_go_offline` wartet jetzt auf die erste Ansicht und spult bis zur Meldung weiter; `expect` wartet in dieser Datei
  bis 30 s statt 5 s, weil die erste Antwort auf voller Maschine länger braucht. Nur Testcode.
- **Gerätekarte am Handy (Karte 361BEAD1):** Die Zeichenfläche liegt ganz im ersten Bildschirm (390×844 und
  375×667), Suche und Legende stehen hinter „Mehr“, der Hinweis unter der Karte. „Einklappen“, Griff und Linien
  sind am Touch in jedem Maßstab mindestens 24 px; Anschlüsse nur ab 45 % (verkleinert darunter, Antippen
  vergrößert dann erst). „Liste“ bleibt als Alternative. Browsertests (nur lokal) `browser_tests/test_device_map_touch.py`; Bilder
  `docs/ux/bilder/karte361-*.png`.
- **Dongle-Max-Konzept auf `main` (Karten 71B7A377, 5EEFBAB1):** [konzept-dongle-max.md](konzept-dongle-max.md) mit Messplan
  M1 bis M10 und den Bildern (vorher nur auf dem Branch `docs/dongle-max-konzept`). Panel-Netz `172.20.0.0/28` statt
  `/16`, Technikerfenster `T.2` und `T.16/28`; Routing vom AP für ICMP gesehen, M4 misst nur noch TCP und die
  Firewall. Die Firewall der Netzwerkbuchse für den Dongle steht im Image von thermoctl-fleet. Nur Doku, kein
  Code.
  **WireGuard am Dongle abgewogen (16.12.2026, Karte 888FABCF):** Empfehlung Technikerfenster, der
  WireGuard-Client des Dongles bleibt leer; Linos Bestätigung steht aus. Offen: die Fleet-Spezifikation 19.3
  nennt „WireGuard nicht eingerichtet“ noch nicht in der Werkseinrichtung.
  Nachgezogen nach der Abnahme (13.12.2026): Verweise im Wand-Panel- und ESP32-Panel-Konzept zeigen auf das Dokument,
  das Schaubild trägt Datum, „NEU“-Markierung und Prüfhinweis; die PDF „NEUESTE-FASSUNG-…-r7“ an Karte 71B7A377
  (mit `/16`) ist überholt.
  Runde 2: Verweise auf Messplan und Technikerzugang im Wand-Panel- und ESP32-Panel-Konzept zeigen auf `konzept-dongle-max.md`.
  Runde 3: Netzplan im Wand-Panel-Konzept zeigt `172.20.0.0/28` mit Stand 13.12.2026; Routing-Tabelle und USB-Rückfall
  verweisen auf `konzept-dongle-max.md`, der Hardware-Link auf das Gateway-Konzept in thermoctl-fleet.
- **UX-Restpunkte Handy (Karten D7CFA93F, 9FE0676D, 361BEAD1):** „Neue Zeit anlegen“ steht als Knopf
  unmittelbar unter dem Wochenraster (springt wie bisher zum Formular). Deaktivierte Primärknöpfe haben
  mindestens 4,5:1. Gerätekarte: Anschlüsse am Touch ab 45 % mindestens 24 px (Maus unverändert), unter 75 % vergrößert ein Antippen erst
  (nicht gespeichert).
  Browsertests (nur lokal) `test_device_map_touch.py`, `test_schedule_form_jump.py`,
  `test_disabled_button_contrast.py`; Bilder `docs/ux/bilder/ux-rest-*.png`.
- **Gerätekarte bei 390 px, Bediengeräte „Nicht belegt“ (Karten 174EAAEE, 34308446):** Auf schmalen Containern
  (< 600 px) bricht die automatische Anordnung Spalten nicht mehr um (`columnHeightFor`), und die Startansicht
  (`readableView`) bleibt ab 45 % lesbar statt 55 %: Fühler- und Raumspalte stehen ganz im Bild, die dritte Spalte
  erreicht man per Wischen. Gemerkte Positionen (auch die Vorgabe für alle) stehen auf Handy und PC an derselben Stelle; nicht
  gemerkte Karten rücken nach unten, bis sie nichts verdecken (`resolvePlacement`). Die
  „Verwendung“ unter „Was ankommt“ steht ohne gespeicherten Kanal auf „Nicht belegt“ (`NOT_ASSIGNED`); Speichern
  bleibt gesperrt, bis eine Verwendung gewählt ist, und darunter steht, was fehlt. An einem gespeicherten
  Kanal entfernt „Nicht belegt“ plus „Speichern“ die Belegung (mit Rückfrage). Browsertest (nur lokal)
  `browser_tests/test_device_map_remembered.py`. Tests `frontend/tests/devices-geometry.test.ts`,
  `controller-drafts.test.ts`; Bilder und Inventar `docs/ux/bilder/k6-geraetekarte-390/`.
- **Kiosk, Raumdialog ohne Verbindung (Karte 8FEF88D9):** Der Dialog zeigt denselben roten Streifen wie die
  Übersicht („Keine Verbindung“, Bedienen gesperrt); es steht immer nur einer im Dokument. Der Streifen nennt
  den Tag, wenn der Ausfall vor heute begann (`formatInstant`, Zeitzone der Anlage); die Geräteuhr tickt alle 30 s,
  damit auch ein über Mitternacht stehender Streifen den Tag nachträgt. Browsertests in
  `browser_tests/test_kiosk.py` (nur lokal).
- **Browsertests im Sammellauf (Karte CCEB9853):** Jede Testdatei startet ihren eigenen Server mit frischer
  Datenbank (`browser_tests/conftest.py`, `live_server` je Modul). Vorher teilten sich alle einen; eine im Test
  gespeicherte Übersicht des Admin-Kontos versteckte dort die Räume späterer Dateien. Voller Lauf:
  `pytest -c browser_tests/pytest.ini browser_tests`, rund 25 Minuten, nur lokal.
- **Einstellungsseiten nach „Erneut versuchen“ (Karte CCEB9853):** Regelvorgaben, Sonnenabsenkung,
  Außenfühler und Meldungen zeigen das Formular erst, wenn es gefüllt ist. Kaputt war nur die erste Seite.
  Browsertests (nur lokal): `browser_tests/test_ux_states.py` (Regelvorgaben),
  `browser_tests/test_operations_retry.py` (die drei anderen).
- **Kiosk, Streifen „Übersteuert bis …“ (Karte 15834BF3, Nachreview #44):** Endet die Übersteuerung nicht
  heute, steht der Tag dabei; ohne Verbindung immer. Das ungenutzte, am Touchgerät verzerrte Bauteil
  `ui/checkbox` ist entfernt. Browsertests in `browser_tests/test_kiosk.py` (nur lokal).
- **Verlauf, „Geplant“ (Karte 6E6E7473):** Datenreihe und Hilfe an „Geplanter Sollwert“ (Verlauf und
  Raumseite) sagen denselben Satz: „Sollwert vor der Sonnenabsenkung, etwa aus Wochenplan, Übersteuerung,
  Urlaub oder Betriebsart Aus.“ Die Wohnungssicht nimmt für Titel und Text der Hilfe dieselben Wörter wie
  ihre Kennzahlen („Zielwert“). Ist das Popover „Datenreihen“ höher als der Platz, steht darunter der Knopf
  „Weitere Datenreihen“. Browsertests `browser_tests/test_history_default_room.py` (nur lokal).
- **Fokus nach falschem Passwort, Raumseite beim Laden (Karten E84EC093 U31, 8D309B85 U28):** Nach einem
  Fehlversuch steht der Cursor im Passwortfeld. Die Raumseite zeigt beim Laden die Überschrift „Raum“, und das
  Menü markiert auf ihr nichts. Bilder `docs/ux/bilder/u31-u28/`, Test
  `browser_tests/test_login_focus_room_loading.py` (nur lokal).
- **Keine Layout-Sprünge in Verlauf und Verbindungen (Karten AC4DE911 U29, 4C3D1EE1 U30):** Das
  Probebetrieb-Band steht im Verlauf schon beim Laden; die Verbindungen laden mit Platzhaltern im Raster
  der fertigen Seite und in Kartenhöhe (beim ersten Besuch die einer frischen Anlage, danach die gemerkten
  dieser Anlage). Bilder `docs/ux/bilder/u29-u30/`, Test `browser_tests/test_layout_jumps.py` (nur lokal).
- **Fehlermeldungen und „Erneut versuchen“ (Karten 8DD3C1C3 U20, 012DCF74 U22):** Serverfehler, unlesbare
  Antworten und Netzausfall erscheinen deutsch; die Startseite beschuldigt das Netz nur bei einem Netzfehler.
  Jede Geräte-Seite bietet beim Ladefehler „Erneut versuchen“ (die Gerätekarte nur diesen einen Knopf;
  „Neu laden“ steht dort erst, wenn Daten geladen sind, nicht im Datenfluss). Ist nach einem Speichern die
  Antwort unlesbar, sagt die Meldung, dass der Ausgang unklar ist, statt zum neuen Versuch zu raten; Raum-,
  Geräte- und Zugangsseiten lesen neu. Beim Raum anlegen oder bearbeiten schließt danach der Dialog, und über
  dem neu gelesenen Stand steht, was zu prüfen ist (scheitert das Lesen, bleibt der Dialog mit der Eingabe
  offen und liest beim Schließen erneut). Der
  Text für Serverfehler (5xx) rät auch dann noch dazu. Bilder `docs/ux/bilder/f6d8-*`.
  Offen: Am Handy ist das Suchfeld der Geräteliste neben „nur Auffälliges“ sehr schmal.

- **Seiten laden trotz belegter SQLite-Datei (Karte 9F3B53F3, U18):** Kann die Anmeldung den
  Zeitstempel „zuletzt gesehen“ nicht schreiben, weil gerade jemand anderes schreibt, lädt die
  Seite trotzdem; der Zeitstempel kommt beim nächsten Aufruf, das Log sagt „Zeitstempel der
  Sitzung nicht gespeichert“. Wird das Recht entzogen, während die App offen ist, nennt die
  Verbund-Seite, wen man fragen kann. Bearer-Token der REST-API sind davon nicht berührt und nicht geprüft.

- **Anlagenbild am Handy (Karten 074D1B41 U4, 01A55B92 U10):** Ist die Fläche schmaler als die
  Zeichnung, stehen Fühler, Raum und Aktor untereinander (volle Schriftgröße, kein seitliches
  Rollen); wo nur wenig fehlt (1280 px, vorher Aktor angeschnitten), rücken die Spalten zusammen. Der Brückenstatus ist ein Hinweis statt einer Pille; Diagramm/Liste zeigt die Wahl mit
  Haken und Rand. Tests: `browser_tests/test_ux_mobile.py`. Andere Umschalter (Verlauf, Ereignisse,
  Geräte) unterscheiden weiter nur durch die Füllung.

- **Hintergrund-Datenbankarbeit:** Regelzyklus, MQTT-Empfang und tägliche Aufbewahrung
  nutzen einen gemeinsamen Datenbank-Thread. Synchrone Abschnitte laufen nacheinander,
  und jede Sitzung bleibt bis zum Commit oder Rollback in diesem Thread. MQTT- und
  Meross-Aufrufe bleiben auf der Dienst-Ereignisschleife. Beim Herunterfahren wartet
  thermoctl den Abschluss laufender Datenbankarbeit ab, bevor es den Verbundanspruch
  freigibt. Die Schaltfreigaben, Regelentscheidungen und Aufbewahrungsfristen gelten
  unverändert. Tests halten echte SQL-Aufrufe an und prüfen, dass die
  Dienst-Ereignisschleife währenddessen weiterläuft.

- **SQLite-Profil für das Gateway (Karte 4CAA4342):** Jede Verbindung zu einer SQLite-Datei
  bekommt `SQLITE_PROFILE` aus `thermoctl/db/engine.py`: `page_size=4096` (vor WAL, wirkt nur auf
  neue Dateien), `journal_mode=WAL`, `synchronous=FULL`, `wal_autocheckpoint=1000`,
  `journal_size_limit=4194304` (WAL nach einem Checkpoint wieder auf 4 MiB). Der Prüfanschluss (R6)
  führt einmal je Start `PRAGMA quick_check` aus; ein Befund hält `checks.integrity` auf `false`,
  der Watchdog bestätigt dann nicht (MariaDB: immer `true`). `integrity_check` des Datenpunkts gab es
  schon (`sqlite_backup`). Tests: `test_engine.py` (Profil, WAL-Grenze),
  `test_gateway_health.py` (quick_check), `test_sqlite_power_failure.py` (20 harte Abbrüche per
  SIGKILL unter Schreiblast, danach `integrity_check` und alle bestätigten Transaktionen vollständig).
  **Simuliert (22.12.):** `tools/power_cut_simulation.sh` schneidet 60-mal per dm-flakey unter Schreiblast, 0 Befunde, Gegenprobe NORMAL/OFF rot. **Offen, Hardware:** echte Stromunterbrechungen (≥ 50) am CM5 nach Spike BAC55EB3, vorbereitet mit
  `tools/power_cut_check.py` und `docs/stromunterbrechung-abnahme.md` (nicht ausgeführt; am 15.12. gegengeprüft: Profil, `quick_check` und `integrity_check` sind umgesetzt und die
  zugehörigen Tests grün, Karte 4CAA4342 bleibt nur wegen dieses Hardware-Laufs offen); SIGKILL prüft
  nicht, ob die eMMC `fsync` ehrlich beantwortet. Die Wiederherstellung bei Befund
  (`datenpunkt wiederherstellen --grund db-beschaedigt`) löst der Watchdog im Fleet-Repository aus.

- **Barrierefreiheit: Hilfe neben der Überschrift, Aktionsnamen mit Ziel (Karten 014484C5 U25, B9B9877B U26):**
  Kein Hilfe-Knopf (`OpsHelp`/`HelpTip`) steht mehr in einer `<h1>`–`<h3>`; er sitzt als Nachbar in einem
  Flex-Umschlag (Überschrift `m-0`, Abstand am Umschlag, sonst rutscht der Knopf tiefer; Test misst die Mitte), die Überschriftenliste trägt kein „Hilfe zu …“ mehr. Bewusst offen: Hilfe in `<summary>`
  (Raumseite: Sensor, Regelentscheidung, Temperaturen je Modus; PI-Karte) und in `<dt>`/Labels bleibt, weil
  ein Knopf neben `summary` das Auf-/Zuklappen anders verteilen würde. Gleichnamige Aktionen tragen ihr Ziel
  im Namen per `aria-label` (beginnt mit dem sichtbaren Text): Benutzerliste (Vorschau/Passwort setzen/Sperren/
  Aktivieren und die Gruppen-Auswahl je Person), Token-Rechte „Speichern“, Temperaturmodi (Speichern/Löschen sowie Name/Kürzel/Reihenfolge je Modus, Eintrag als `role="group"` „Modus X“), Anlagenbild
  „Zuordnung ändern: Raum“. Tests: `frontend/tests/ux-accessibility.test.ts`,
  `browser_tests/test_ux_accessibility.py` (Bilder/Snapshots mit `THERMOCTL_SHOTS_DIR`/`THERMOCTL_A11Y_DIR`).


- **Regelweg ohne Kopien (Pflegekarte 7D71550E, P3/P4):** `WIRED_INTEGRATIONS` (`domain/switch_commands.py`),
  `EMERGENCY_STAGES` (`domain/emergency_operation.py`) und `zone_actuator_profiles` (`domain/zone_settings.py`)
  stehen je einmal; `shadow_run`, `publishing` und `control_probe` benutzen sie. `shadow_run.previous_state`
  ist öffentlich (`control_probe` importierte es privat). Kein sichtbarer Effekt. Test:
  `tests/test_control_path_defined_once.py` (liest den Quelltext, fängt neue Kopien).

- **SNZB-02UL Hotfix 3 (Karte 4214B981):** Ein Display lässt sich mit einem Fühler verbinden, egal ob
  einer von beiden einem Raum zugeordnet ist. Ein Admin (anlagenweit `device.manage`) verbindet auch
  Display und Fühler, die beide in keinem Raum hängen; die Linie hängt dann an keinem Raum
  (`Connection.zone_id` None), steht in Karte und Liste und ist nur mit anlagenweitem Recht sichtbar und
  lösbar. Das Display wird dafür nicht in einen Raum gelegt: `may_be_written` lässt ein Gerät ohne
  Bediengeräte-Rolle zu, wenn es nichts bewegt (keine `MOVING_CAPABILITIES`); ein Gerät, das etwas
  bewegen kann, braucht die Rolle weiter, ein Aktor bekommt nie einen Schreibkanal. Ein Raumverwalter
  verbindet weiter nur in seinen Räumen. Hotfix 2 davor: freier Fühler an ein Display mit Raum
  (`require_readable_device` mit anlagenweitem Leserecht). Tests: `tests/test_display_channel_snzb02ul.py`
  (Abschnitte Hotfix 2/3), `browser_tests/test_display_hotfix2.py`.

- **Raumkarte im Notbetrieb, NoRooms (Karten 488418A4, 4306AC92):** „—“ ohne „°C“ (Raumkarte, Kachel, Raumseite);
  `NoRooms` zeigt vor der Antwort der Raumliste „Wird geladen …“, bei Fehler „Erneut versuchen“; ein Titel und ein
  Ziel (`?neu=1`) für „Ersten Raum anlegen“; Fokus im Feld „Anzeigename“; Kopfzeile der Raumliste springt nicht; Fehlermeldung nennt zuerst „Die Räume konnten nicht geladen werden.“;
  Raumliste trägt am Notbetrieb-Raum die Marke „Notbetrieb“; Platz des Knopfs „Raum anlegen“ entfällt für Konten ohne Anlegerecht, sobald die Liste antwortete.
  Tests: `frontend/tests/norooms-room-card.test.ts`, `browser_tests/test_room_card_norooms.py`. Bilder mit Kopf „Hier prüfen“ und Inventar: `docs/ux/bilder/k8-nachforderung/`.

- **Add-on zieht bei jeder Freigabe automatisch nach (Karte BFDDFB23):** `.github/workflows/addon.yml`
  startet nach erfolgreichem `Docker`-Lauf eines Tags `v*`, prüft, dass `ghcr.io/…/thermoctl:<version>`
  für amd64 und arm64 existiert, und öffnet im Add-on-Repository einen Pull-Request (`config.yaml`
  `version`, je ein CHANGELOG-Abschnitt für die neue und jede übersprungene Version,
  `pruefe-konfiguration.py`). **Stand 2026-12-16:** `ADDON_TOKEN` ist nicht angelegt, der Lauf wird deshalb rot
  und das Add-on wird von Hand nachgezogen. Gemergt wird von Hand, nachdem
  jeder Punkt „PRÜFEN“ (Hinweise für Betreiber, einer je Version) ersetzt ist. Braucht das Secret `ADDON_TOKEN` (nur dieses
  Repository); fehlt es, ist ein scharfer Lauf rot und nennt den Handweg. Probelauf:
  `workflow_dispatch` mit `trocken` (Vorgabe an). Logik: `tools/update_addon.py`, Test
  `tests/test_update_addon.py`. Entscheidung: `docs/entscheidungen.md`.

- **Sperre von Panel und Kiosk in „Aus“ und Notbetrieb (Karte CC9B8866):** Eine Regel,
  `domain/remote_control.adjustment_lock`, gilt für jeden Weg von außen (Kiosk, MQTT `setpoint`/
  `temporary_setpoint`/`boost`, Matter-Rad, Bediengeräte-Kanäle und -Tasten, REST-Boost): `set_setpoint`,
  `set_temporary_setpoint` und `boost` verweigern mit `RemoteControlError`, bevor etwas geschrieben wird.
  `/kiosk-api/state` liefert je Raum `lock` (`code`, `text`) und setzt `actions.setpoint`/`boost` auf
  `false`; die Tafel zeigt den Kasten „Sollwert gesperrt.“ mit Grund und dem Weg „Ändern nur in thermoctl › Raum.“ (im Notbetrieb im selben Kasten wie der Notbetrieb-Hinweis, `lockView()` in `kiosk/logic.ts`). „Übersteuerung aufheben“ (Kiosk, MQTT `cancel_override`) bleibt im Notbetrieb bewusst möglich: `emergency_cycle` ignoriert eine Übersteuerung nur, beendet sie nicht; sie gilt danach wieder. Der Kasten sagt das. Auch das Rad je Modus
  (`command/mode/<id>`) ist gesperrt. Ein Tastendruck am Wandgerät in gesperrter Zone wird verworfen und
  geloggt (`execute_action`), REST/MCP-Boost antwortet dort 409/Fehler. Ungesperrt bleibt die
  Raumseite der Oberfläche und der Aufruf von REST/MCP für Modus-Temperaturen. Ersatzquelle und Rückkehrprüfung sperren nicht (regeln noch gegen
  einen echten Messwert). Tests: `tests/test_panel_kiosk_lock.py`, `frontend/tests/kiosk-lock.test.ts`, `browser_tests/test_kiosk.py::test_a_locked_room_says_why_and_where_to_change_it`, REST/MCP-Boost in `test_api.py`/`test_mcp.py`.

- **Zustände leer/laden/Fehler (Karten 512B7532, 38198D2D, 8DD3C1C3, 012DCF74; UX U14, U16, U20, U22):**
  Bausteine `components/states/` + `lib/states.ts` (siehe `docs/entscheidungen.md`). Leere Anlage in
  Wochenplänen und Verlauf nennt „Ersten Raum anlegen“; der Ladezustand der Anmeldung hat eine Kopfzeile
  (`loading-frame`); 5xx-Texte sind deutsch mit Handlungshinweis; Geräte, Anlagenbild und Datenfluss haben bei
  Fehlern „Erneut versuchen“; auch 4xx ohne Meldung sind deutsch, alle Betriebsseiten nutzen dieselben Bausteine
  (Ladetext „Wird geladen …“, Knopf „Erneut versuchen“), „Ersten Raum anlegen“ öffnet den Anlegedialog (`?neu=1`).
  Anlegen-Angebote richten sich nach `plant.may_create_zone`; `?neu=1` verschwindet beim Schließen; Raumliste nutzt die
  gemeinsamen Bausteine.
  Tests: `frontend/tests/states.test.ts`, `browser_tests/test_ux_states.py`.

- **Bediengeräte in Alltagssprache (UX U7, Karte 7E3874A8):** „Was ankommt“ ohne Typangabe
  („numeric“), Schrittweite „0,5“, mehr häufige Gerätefelder mit Alltagsnamen; Bereiche als
  `range_text`. Unbekannte Felder heißen „Weiteres Gerätefeld“ (mehrere durchgezählt); der technische Name
  steht nur unter „Technische Details“ (zugeklappt). Bei K steht „1 K = 1 °C Unterschied“, die
  Schrittweite formatiert der Server (`step_text`). Tests:
  `browser_tests/test_controller_everyday_names.py`, `tests/test_controller_channel_targets.py`.

- **Kurze Abschnitte im Wochenplan (U9, Karte 24BC4191):** Jeder Zeitbereich zeigt die längste Beschriftung, die
  ganz hineinpasst (Name + Temperatur, dann Temperatur, dann „17°“, sonst nur Farbe), nie abgeschnitten
  (`frontend/src/lib/schedule/fit.ts`). Zeit, Modus und Temperatur stehen im Tooltip; Antippen öffnet die Details.
  Test `browser_tests/test_week_plan_short_labels.py` (auch in der CI, Job `pruefen (sqlite)`;
  die übrigen `browser_tests` laufen nur lokal).
- **Schreibvorgänge committen vor der Antwort (Karte BBC553A5):** `get_session` wird überall mit
  `scope="function"` eingebunden; vorher meldeten Schreibendpunkte 200, bevor gespeichert war
  (FastAPI 0.162 führt den Commit sonst nach dem Senden aus). Scheitert der Commit, kommt 500.
  Reichweite: `docs/session-commit-reichweite.md`, Entscheidung: `docs/entscheidungen.md`. Test:
  `tests/test_session_commit_before_response.py` (prüft auch, dass neue Routen den Scope setzen).

- **Modus-Sollwert ohne sporadisches 500 (Karte 9C24BDA9):** Zwei Ursachen, beide behoben.
  (1) Zwei gleichzeitige `PUT /ui-api/rooms/{id}/modes/{id}/setpoint` auf dieselbe Zeile gaben 500
  (Primärschlüssel beim Anlegen, `StaleDataError` beim Ändern einer gelöschten Zeile):
  `domain.modes.update_setpoints` schreibt per UPDATE/DELETE-Anweisung, legt bei Fehlen im Savepoint
  an und wiederholt das UPDATE. (2) **Die nächtliche 500 ohne parallelen Request:** SQLite (WAL)
  meldet einer Anfrage, die zuerst liest und dann schreibt, beim ersten Schreiben *sofort*
  „database is locked“ (SQLITE_BUSY_SNAPSHOT), wenn eine andere Verbindung (Regelschleife)
  dazwischen festgeschrieben hat; `busy_timeout` greift dafür nicht. `administration.is_collision`
  kennt diese Meldung jetzt (auch beim Commit in `get_session`: 409 statt 500); der Endpunkt
  wiederholt einmal mit `db.engine.restart_for_writing` (nimmt die Schreibsperre per
  `BEGIN IMMEDIATE` vor dem Lesen) und antwortet sonst 409 `database_busy` am Feld
  „Die Temperatur wurde nicht gespeichert: Die Datenbank war gerade belegt. Bitte in einem
  Moment noch einmal speichern.“ Prüfung: `tests/test_sqlite_snapshot_http.py` (echte Dateidatenbank, zweite
  Verbindung), `browser_tests/test_room_mode_setpoints_under_load.py` (20 Runden unter
  Schreiblast). Die Servermeldungen der Temperaturprüfung sagen „Temperatur“ wie die Karte.
  Offen: dieselbe Wiederholung für die übrigen Schreib-Endpunkte der Oberfläche; 409 statt 500
  bekommen sie nur, wenn die Kollision erst im Commit in `get_session` auftritt (nicht bei einer
  früheren Anweisung in der Anfrage); wiederholt wird dort nicht.
- **Modus-Sollwert verschluckt keine Fremdschlüsselverletzung mehr (Karte A1713B0A):** Wird der
  Modus oder Raum zwischen Prüfung und INSERT gelöscht, traf das wiederholte UPDATE nichts und der
  Endpunkt antwortete 200 ohne Speicherung. `_write_setpoint` prüft jetzt den Rowcount des zweiten
  UPDATE und meldet sonst `DomainError("mode_id")`, der Endpunkt daraus 404 `mode_not_found`. Beim
  zweiten Versuch wird `setpoint.write` auf der neu geladenen Zone erneut geprüft.
- **Deutsche Statusabzeichen und Daten (Karten 4FD7E1C2, 997F798B):** „Verbindungen“ zeigt Läuft,
  Eingerichtet, Ausgeschaltet, Nicht bereit, Startet, Gestoppt, Fehler (`connectionState()`),
  der Anlagenurlaub Daten als `12.12.2026` (`formatIsoDay`). U5 und U6 der UX-Prüfung sind behoben.
- **PI-Impulsschutz (Karte 87E5B330):** Zonenschalter `pi_pulse_guard_enabled` (Vorgabe **aus**,
  auch für bestehende Zonen, Migration `c4d8e2f6a1b3`; Raumtechnik → „PI-Regler (Beta)“ → „Impulsschutz“,
  REST/MCP wie die übrigen PI-Parameter) gilt im Schattenlauf für C, A und B gemeinsam. Ob und
  für welche Räume er gelten soll, entscheidet der Betreiber nach dem Review. `domain/pi_control.py` kennt Regel C (`surplus_block_k`): ab Ist ≥ Soll + k startet kein
  Impuls, ein laufender endet nach seiner Mindestdauer, ein positiver Fensterrest verfällt,
  Grund `pi_ueber_soll`. Regel A (`live_duty`): der Modulator rechnet mit dem Tastgrad des
  Zyklus statt mit dem am Fensteranfang eingefrorenen (`pi_frozen_duty` zeigt dann den
  aktuellen). Regel B (`pulse_credit`): ein neuer Impuls startet erst, wenn der Fensterrest die
  Mindest-Impulslänge deckt (Mittelwert bleibt). Im Domänenaufruf Standard aus. Tests:
  `tests/test_pi_pulse_guard.py`, `tests/test_shadow_run_pi_pulse_guard.py`, Simulation
  `tests/test_pi_simulation.py` (keine Impulse über Soll + 0,1 K, Band nicht schlechter).
  D (Vorsteuerung über Soll ausblenden) und E (nur Schattenbetrieb) offen.
- **SNZB-02UL Runde 3 und 4 (Karte 4214B981, Entscheidung 2CAA18F4):** Welche Kanalart ein Schreibkanal
  haben darf, entscheidet eine Stelle: `allowed_write_kinds`/`display_inputs` in
  `domain/wall_controller_channels.py`. Anzeigegerät: Temperatur-Anzeige nimmt
  `sensor_temperature`/`zone_temperature`/`zone_setpoint`, Feuchte-Anzeige `sensor_humidity`,
  jedes andere Feld nur `fixed` (Grund `CONFIG_FIELD_REASON`, ortsneutral; die Gerätekarte hängt
  „Einstellen lässt er sich auf der Seite „Bediengeräte“.“ an, `CONFIG_FIELD_IN_MAP`; am Schalter
  `remote_sensors_state` sagt `config_field_hint` dazu, dass `enable` von selbst mitgeht, wo
  `display_companions` es tut). Gerät ohne Anzeige-Eingang: wie ausgeliefert, ohne
  `sensor_humidity`. `configure_channel` lehnt alles andere ab; gespeicherte Kanäle bleiben.
  „Bediengeräte“ liest dafür aus `/ui-api/controllers` `label` (Feldtitel aus `FIELD_LABELS` in
  `web/shared/controllers.py`, dort auch Temperatur, Luftfeuchtigkeit, Komfortgrenzen, Korrekturen und
  „Fernwert anzeigen (ein/aus)“; ein unbekanntes Feld heißt „Weiteres Gerätefeld“; der Rohname steht unter
  „Technische Details“, eine Wertart wird nicht angezeigt, siehe U7 oben), `write_kinds` (einzige Quelle der Auswahl; eine gespeicherte, nicht mehr erlaubte
  Art bleibt mit Hinweis sichtbar, außer es ist gar nichts erlaubt -- dann nur `write_hint`),
  `range_text` („5 bis 95 %“, geschütztes Leerzeichen vor der Einheit) und je Kanal
  `display_state` (Standzeile; null, wenn der Kanal eine Zone liest, die der Betrachter nicht lesen
  darf). Gezeigt werden nur die Felder der gewählten Quelle; ein fester Wert fragt beim Zahlenfeld
  nur „Feste Zahl“, bei Auswahlwerten eine Auswahl, sonst nur „Fester Text“
  (`frontend/src/lib/devices/channel-draft.ts`); solange er leer ist, bleibt „Speichern“ gesperrt und
  ein grauer Hinweis sagt, was fehlt (`fixedValueMissing`, Regel wie `configure_channel`, das weiter ablehnt; `canSaveChannel` verlangt
  beim Schreiben die Eingabeart des Felds, ein Aufruf ohne sie kompiliert nicht).
  Gerätekarte (Liste): Optionen „Gerät – Anschluss
  (Eingang)“ mit „passt nicht · “ vorn (im zweiten Anschluss auch beim im ersten gewählten Anschluss
  selbst, `unfitForSecond` in `map-logic.ts`), „Trennen“ je Zeile an derselben Stelle; die Linie zwischen
  zwei Knoten derselben Spalte ist gestrichelt über den Kacheln nachgezeichnet. „Nicht gesendet“
  (Aktor) nennt sichtbare Zonen und die zu trennende Linie „<Zone>: Heizbefehl → <Gerät>“.
  Zusammen mit Karte 1EBA8B21 gilt beim Anlegen erst diese Regel, dann `source_problem` (nichts
  an Geräte, die etwas bewegen; nur passende Einheit). Angeboten wird dieselbe Schnittmenge:
  `offered_kinds` (Domäne) und `write_options` (`web/shared/controllers.py`) liefern `write_kinds`
  und `write_hint`; der Grund der Anzeige-Regel geht im Hinweis vor. Der Grund „Nicht gesendet“
  kommt für Gerätekarte, „Bediengeräte“ und Versand aus `write_block`; nur sichtbare Zonen stehen
  darin beim Namen. Ist das Gerät einer Zone als Ausgang zugeordnet, nennt er Stelle und Ausweg (Linie
  in der Gerätekarte trennen) und
  bekommt keinen zweiten Ausweg angehängt; bei anderen Sperren folgt der nächste Schritt aus
  `_next_step`. Auf „Bediengeräte“ steht der Grund einmal: in der Standzeile, der Hinweis am Kanal
  nur mit dem, was darüber hinausgeht (`noteBeyondStatus`), samt „Kanal entfernen“.
  Browser-Test `browser_tests/test_display_channel.py`.
  Bekannt: `get_session` (`auth/dependencies.py`) committet erst, nachdem die Antwort gesendet ist
  (FastAPI-Abhängigkeit mit `yield`, Standard-Scope „request“). Ein Client, der gleich danach neu
  lädt, kann den alten Stand lesen; der Browser-Test scheitert deshalb gelegentlich nach
  „Verbinden“ (eigene Aufgabe). Offen (Runde 4, B3, nicht gebaut): Bei 390 px
  ist die Raumspalte der Karte in der Startansicht rechts abgeschnitten. Nicht Knoten oder Text,
  sondern der Kartenrand: `readableView` (`frontend/src/lib/devices/geometry.ts`) beginnt bei
  schmalem Container links oben im Mindestmaßstab 0,55, Fühler- und Raumspalte sind zusammen
  2 · `NODE_W` + `gapX` = 646 Einheiten breit (`autoLayout`), also 16 + 646 · 0,55 ≈ 371 px bei
  rund 356 px Platz; der Rest ist per Wischen erreichbar. Lösung braucht eine Entscheidung zum
  Mindestmaßstab oder zum Spaltenabstand (Folgekarte).

- **Kiosk-Restbefunde (Karte E755E4A2):** Bei „Betriebsart Aus“ steht „Frostschutz“ statt „Soll“,
  ohne Plus/Minus, Vorziehen und Übersteuerung, die Kachel ohne leeren Punkt. Notbetriebs-
  Überschriften in Worten, Chips der Tafel unter dem Raumnamen.
- **Temperaturen je Modus, Fehlerfälle (Karte D783E1E4):** Das ungültige Feld ist 2 px rot
  umrandet. Kommt beim Speichern nur ein Teil an, steht unten statt der Erfolgsmeldung z. B.
  „Tag gespeichert, Nacht nicht.“ (ohne Antwort des Servers: „… unklar“). Ein 5xx ohne eigene
  Meldung heißt in der ganzen Oberfläche „Der Server meldet einen Fehler (500).“
- **Räume-Liste (UX U8, Karte C2585D11):** ohne „Sortierwert“; je Zeile eine Hauptaktion
  („Bearbeiten“, ohne Verwaltungsrecht „Öffnen“), Zeitplan, Geräte, Datenfluss und Löschen im Menü
  „…“; ihr Tastaturfokus ist ein deckender Rahmen (≥ 3 : 1, hell und dunkel). Der Sortierwert bleibt im Raumformular; `/ui-api/room-orders` ist entfernt.
- **thermoctl-mcp für Mieter (Karte C6CECDCD):** Vorauswahl „Mieter“, alle 31 Werkzeuge mit
  Mieterkonto geprüft (`tests/test_mcp_tenant.py`), Sperren eines Kontos widerruft Token und
  OAuth, Hinweis bei der Zustimmung ([MCP-Server](mcp.md), „Mieterzugang“). **Offen:** Zugang
  von außen (Identitätsnachweis am Proxy).

- **Konzept Wand-Panel mit eigenem Display im WLAN des Dongle Max (überholt in Teilen, siehe 13.12.: Panel-Netz jetzt `172.20.0.0/28` statt `/16`, Messplan liegt in `konzept-dongle-max.md` auf `main`; Karte 5E4E7658, Fassung 4b vom 5.12.2026, nur Konzept, Variante vom Projektinhaber in Frage 76556C5D gewählt: Dongle-AP, Zigbee über Ethernet, USB für Strom und Rückfall):** [konzept-wandtablet.md](konzept-wandtablet.md). Hauptweg Sonoff NSPanel EU mit offener Firmware (ESPHome) über die vorhandene MQTT-Schnittstelle, zum Vergleich NSPanel Pro und Shelly Wall Display X2i (Android, Kiosk-Ansicht im Browser) und ein ESP32-S3-Panel 480 × 480 als Bankmuster; die Tablett-Linie bleibt Rückfall. **Netz (neu, Entscheidung des Projektinhabers im Review 26FC3E4D):** Die Panels kommen ins WLAN des Sonoff Dongle Max (Dauer-AP der Werksfirmware, ein Passwort je Wohnung, „Internet Connection“), der Dongle hängt per Ethernet (Zigbee über TCP, Panel-Netz) und USB-C (Strom, Zigbee-Rückfall) am CM5 (Fassung 4b nach der Notiz des Projektinhabers zu Review 4574EB2B), beide Netze Klasse B (Strecke `172.16.0.0/16`, Panel-Netz Ziel `172.20.0.0/16`, überholt: seit 13.12. `172.20.0.0/28`), ob der Dongle-AP zum Gateway routet, ist offen (M4), der Techniker erreicht über WireGuard und ein `/24`-Fenster je Gateway die Konsole des Dongles und nur bei Routing die Panels (M10), ein Neustart des Dongle-ESP32 unterbricht mit dem Panel-WLAN auch Zigbee (M6), das CM5-WLAN ist nur Client im Mieter-WLAN, Thread entfällt. Der zweite USB-WLAN-Stick entfällt und bleibt Rückfall: Vor dem ersten Panel müssen die Labormessungen M4, M5 und M6 (Weiterleitung NAT oder Routing, Erreichbarkeit samt Web-Konsole des Dongles, Zigbee über Ethernet neben dem AP) bestanden sein; fällt M4 oder M5 durch, gilt der Stick, fällt M6 über Ethernet durch, läuft Zigbee über USB. M7 und M8 laufen im Pilot. Weil sich die Panels einer Wohnung ein WLAN-Passwort teilen, empfiehlt das Konzept TLS für MQTT-Listener und Kiosk-Port. Neu zu bauen wären Panel-Konten am Broker, Konfigurationsnachricht, Seite „Wand-Panels“, Panel-Netz am Gateway (Firewall, DNS, TLS). Nichts davon ist umgesetzt, bestellt oder im Labor geprüft. Offen sind vier Fragen des Projektinhabers (Netzwerkkabel am Einbauort, Pilotgerät, offene Firmware, Neutralleiter); die Frage nach dem zweiten Stick ist beantwortet. Bewertung und Messplan in [konzept-dongle-max.md](konzept-dongle-max.md) (Karte 71B7A377).
- **Fühler- und Raumwerte nur an passende Felder (Karte 1EBA8B21):** Schreibkanäle aus Fühlern und
  Räumen gehen nie an Geräte mit Ventil, Stellantrieb oder Relais und nur in Felder passender
  Einheit (ohne Einheit: keine). Ältere Fehlgriffe bleiben gespeichert, werden nicht gesendet und
  stehen mit Grund auf „Bediengeräte“, Kanäle ohne Gerät oder Feld dort gesammelt; Entfernen von
  Hand (`POST /ui-api/controllers/channel/remove`). Fester Wert und Lesekanäle unverändert.
  „Quelle“ bietet nur an, was das Feld annimmt; „Kanal entfernen“ fragt nach; Ungespeichertes
  bleibt am Feld kenntlich; Hinweise nennen den nächsten Schritt.
  Test: `tests/test_controller_channel_targets.py`, Browser
  `browser_tests/test_controller_channel_targets.py`.

- **Raumkarte spricht wie der Kiosk (Karte 7F06CDBB):** Beide nehmen ihre Statuswörter aus
  `frontend/src/lib/status-words.ts` (Notfallstufe, Fühler, Fenster offen/vergessen/vermutlich
  offen, Betriebsart Aus, Noch nicht entschieden, Heizanforderung, Im Ziel, Keine
  Heizanforderung). `/ui-api/rooms` liefert dazu `emergency.stage_label`, `/kiosk-api`
  `window_open_by_temperature` und `window_alarm` (nur ergänzt). Der Fenster-Alarm heißt auch in der
  Fensterzeile der Raumseite „vergessen“; die Raumkarte wiederholt das Kennzeichen im Notbetrieb nicht (Notsollwert und Fußbodentakt bleiben).
- **Konzept ESP32-Wandpanel direkt an thermoctl (Fassung 3b, 5.12.2026, Karte C9797F38):** [Konzept](konzept-esp32-panel.md),
  PDF `docs/konzept-esp32-panel.pdf`, 29 Mockups 480 × 480 und 720 × 720, dazu die Entwurfsbilder der Seite „Wand-Panels“ (Rechner und 390 px)
  (hell und dunkel) und 2 Skizzen unter `docs/bilder/esp32-panel/`. Nur Konzept, nichts gebaut oder bestellt, **nichts entschieden**:
  sieben offene Fragen an den Projektinhaber (u. a. Befehle je Panel, Pilotgerät gegen das Preisziel unter 30 €, fühlbare Tasten,
  Panelsperre in Aus und Notbetrieb abweichend vom Kiosk). Unter 30 € je Panel kommt nur ein Guition aufputz mit Steckernetzteil; das
  vorgeschlagene Wandgerät P4-86 an 24 V liegt bei ≈ 74–86 €. Weg 1 der WLAN-Einrichtung (Improv per Bluetooth) geht nicht mit dem iPhone
  (Quelle improv-wifi.com). Die freien GPIOs der ETH-2RO sind nicht dokumentiert. `tests/test_esp32_concept_images.py` prüft Kontrast
  und Widersprüche. Baut auf den noch offenen Konzepten 5E4E7658 und 71B7A377 auf.
- **UX-Prüfung 2026-12-05 (Karte 6172FE77):** Bericht `docs/ux/2026-12-05-ux-pruefung.md`. Behoben: Schalterform
  auf Touch-Geräten, überlappende Reiter bei 390 px, fehlender Tag am Kiosk bei langer Übersteuerung.
  Offen: U5 bis U9 im Bericht.

  Offen: U4 und U7 im Bericht.

  Offen: U4 und U7 bis U9 im Bericht.
- **UX-Prüfung Rest (Karte 6D3759C5):** Teil 2 im selben Bericht: Wohnungssicht, Einrichtung, Raum „Technik“,
  Dialoge, Zustände, Tastatur, je hell/dunkel und drei Größen. Tastatur ohne Befund; Fehlerzustände mit Befunden U20 und U22.
  Behoben: U11 (Notbetrieb-Überschrift auf der Raumseite), U12 (Leerzeichen bei Token-Rechten), U13
  (Einzahl im Raum-löschen-Dialog). Offen: U24 im Bericht. U15, U17, U19, U21, U23 behoben (Bündel k5/ux-buendel2; Nachbesserung: Ist-Anzeige im Notbetrieb, Stufentexte am Sensor; Akzentkontrast hell und dunkel, Farbfeld, Haken, Beispiel ohne Platzhalter: k8/ux-darstellung-technik-wortwahl).
- **Pflege-Runde 2026-12-05:** Nur Analyse, Befunde und drei vorgeschlagene Aufräumkarten in
  `docs/pflege/2026-12-05.md`; die drei Karten der Runde vom 04.12. sind im Code noch offen.
- **Adapter-Kopien in der Domäne (Pflege P5/P6):** Das Vorgabeprofil bestimmt allein
  `sensor_failure_policy.default_profile_id`, REST und MCP rufen es nur auf; die Zeitplanpunkte liefert
  `schedule.zone_points`, die Rechteprüfung „Raum verwalten“ gibt es nur noch als `_need_zone_manage`
  (`ui_api_operations`). Test: `tests/test_default_profile_parity.py`. Gegengelesen (Auth), keine Befunde.
- **Kiosk verständlicher (Karte A9957BC1):** Statt „Aus“ zeigt der Kiosk den Zustand in Worten
  (Heizanforderung, Im Ziel ab Sollwert, sonst Keine Heizanforderung, Betriebsart Aus, Noch nicht
  entschieden). Notfallstufen, Fühler, fehlender Messwert und offenes Fenster stehen mit
  Warnsymbol schon auf der Kachel; die Stufen in Worten für Mitbewohner („Fühler ohne Wert,
  Ersatz misst“, „Fühler wieder da, wird geprüft“, `RESIDENT_STAGE_LABELS`), nicht als Fachwort.
  Auch die Überschrift im geöffneten Raum (`zone_banner`, gilt ebenso für Start- und
  Raumseite) sagt „Fühler ohne Wert, … misst“ / „Fühler wieder da, wird geprüft (n/m)“;
  nur die Betriebsseite behält die Fachwörter. Die Demodaten der Bilder zeigen im
  Notbetrieb den letzten Messwert von vor dem Ausfall (`tests/test_screenshot_seed.py`).
  Die Legende erklärt den Punkt mit denselben Wörtern wie der Status. Am Panel und unter 600 px
  liegen Ansicht und Darstellung hinter „Anzeige“, die Kacheln stehen am 480-px-Panel zu zweit;
  die Zeile „Soll …“ auf der Kachel hat 7,4:1 Kontrast. `/kiosk-api` liefert dazu `mode_code`,
  `window_open` und `emergency.stage_label` (nur ergänzt). Test: `tests/test_kiosk_api.py`,
  `window_open` und `emergency.stage_label` (nur ergänzt). Die Raumkarte der Hauptoberfläche
  sagt noch „Aus“ / „Keine Entscheidung“ (Folgekarte 7F06CDBB). Test: `tests/test_kiosk_api.py`,
  `frontend/tests/kiosk-logic.test.ts`, Browser `browser_tests/test_kiosk.py`.
- **CI-Lärm (Karte 94D12E76):** `ci.yml` läuft bei Push nur auf `main` und Freigabe-Tags, sonst über den Pull Request;
  Entwurfs-PRs bekommen keine CI (alle Jobs `draft != true`, „Ready for review“ stößt sie an).
  `ci.yml` bricht einen überholten Lauf desselben PR ab (main-Läufe nie), auch der Abbildbau wird nicht
  abgebrochen (sonst wird der Lauf davor rot); `pages.yml` behält seine Warteschlange ohne Abbruch. Einziger Zeitplan ist der Nachtlauf, keine macOS-Runner; `tests/test_workflows.py` hält das fest.
- **Datenpunkt bei stummer MariaDB (Karte FE3E8505):** Nimmt der Server die Verbindung an und
  antwortet nicht, enden `kopplung freigeben`, `erstellen` und `wiederherstellen` nach 10 s mit
  Code 1 (vorher hingen sie unbegrenzt). Verstummt er erst nach der Vorprüfung, greift das nicht.
- **Stellprobe aus der Ferne (Karte E5305D78):** `POST`/`GET /api/v1/control-probe`
  (Recht `control.probe`, anlagenweit, in keinem Preset; das Token des Fleet-Agenten braucht es
  zusätzlich zu `health.read`). Ein gewöhnlicher Ein/Aus-Ausgang (Zigbee2MQTT/Meross, kein
  Thermostat, kein selbstregelndes Ventil, kein Gerät in zwei Zonen) bekommt im Sendezyklus
  höchstens 5 Minuten EIN; die Frist steht in `control_probe`, die Rückkehr braucht keinen
  Aufruf. Abgelehnt im Trockenlauf (auch „scharf, Neustart fehlt“), im Notbetrieb, während
  einer Probe, 10 Minuten danach, ohne Entscheidung, wenn die Zone schon heizt, vor Ablauf der
  Mindest-Ausschaltdauer und bei Mindest-Einschaltdauer > 5 Minuten. Nach einem Ausschalten bei
  der Rückkehr hält die Mindest-Ausschaltdauer. Audit je Zone. Test: `tests/test_control_probe.py`.
  Offen: zwei gleichzeitige Starts sind nicht per Sperre getrennt (nur der Agent hält das Recht).
- **Kleine UX-Befunde (Karten E412DA46, D7CFA93F, 9FE0676D):** Im Standardlayout der Übersicht
  nimmt „Anlagenstatus“ die ganze Zeile unter den vier Kennzahlen, die drei Zustände stehen am
  Schreibtisch nebeneinander (Browser-Test `test_dashboard_summary.py`, prüft auch die Symbole der
  Kennzahlen). „Temperaturen je Modus“ auf der Raumseite hat einen Speichern-Knopf für den Block
  (prüft alle Felder vorab, sendet nur Geänderte; offene Felder sind kräftig umrandet, ein ungültiges
  Feld behält dabei den roten Fehlerrahmen; daneben steht „n Änderungen noch nicht gespeichert“), „Entfernen“ ist ein Link-Knopf
  (`test_room_mode_setpoints.py`). Der Link „Zeit per Formular anlegen“ unter dem Wochenplan war
  schon vorhanden; er trägt jetzt die Akzent-Tinte und ist auch dunkel lesbar (≥ 4,5:1,
  `test_schedule_form_jump.py`).
- **`opentelemetry-api` auf <1.46 gepinnt (2026-12-04):** 1.46.0 bricht die eingebaute
  Telemetrie von FastAPI 0.165 (`get_logger`-Signatur); jede Anfrage endete in 500, der
  Docker-Smoke und die N−1-Prüfung wurden rot. Aufheben, sobald FastAPI angepasst ist
  (Kommentar in `pyproject.toml`).
- **Entflechten L3 abgeschlossen (B8 Karte AE3F9417, B9 Karte 1475ECA9):** Die Domäne importiert
  nichts mehr aus `integrations`, `services`, `auth` oder den Adaptern;
  `tests/test_domain_layering.py` hält das ohne Ausnahme fest (auch für `from thermoctl import …`
  und relative Importe). Die Anmeldemechanik
  (Passwort-Hashes, Geheimnisse, Sitzungen, API-Tokens) liegt in `domain/credentials/`;
  `thermoctl.auth` enthält nur noch den FastAPI-Teil (`dependencies`, `csrf`, Kiosk-Cookie) und
  baut darauf auf.

- **Hotfix SONOFF SNZB-02UL (E-Ink) als Anzeige (Karte 4214B981, Runde 2):** In der Gerätekarte
  lässt sich ein Fühler oder die Raumtemperatur/der Sollwert eines Raums an die Temperatur-Anzeige
  (`remote_temperature`, °C) und die Luftfeuchtigkeit eines Fühlers an die Feuchte-Anzeige
  (`remote_humidity`, %, Kanalart `sensor_humidity`, Migration `b7e2d4a1c9f3`) andocken
  (`DISPLAY_KIND_BY_PROPERTY`). Anzeigegerät heißt: mindestens ein solcher Eingang, und
  keine Schalt-, Thermostat-, Sollwert- oder Ventilstellungsfähigkeit.
  Alle übrigen beschreibbaren Felder eines Anzeigegeräts (Kalibrierung, Komfortgrenzen, …) sind
  technisch und mit „Einstellung des Geräts, kein Anzeigewert …“ gesperrt, vor und nach dem
  Andocken gleich (Regel siehe Runde 3 oben). Die
  Sperre für Schreibkanäle erscheint dort nur, wenn das Gerät wirklich irgendwo
  Aktor ist. Kein Weg zu einem Anzeigegerät endet in „nicht gespeichert“; Luftfeuchtigkeit an der
  Temperatur-Anzeige wird mit „Passt nicht: … zeigt Temperatur, … liefert Luftfeuchtigkeit“ abgelehnt.
  Beschriftung: „Anzeige: Temperatur“/„Anzeige: Luftfeuchtigkeit“, der Rohname steht im Tooltip und
  hinter „technische Werte zeigen“ (Karte und Liste, ein gemeinsamer Schalter im Browser).
  Erfolgsmeldung und Verbindungszeile nennen die Quelle gleich, mit dem Wort ihres Ausgangs
  („Fühler: Temperaturmessung → E-Ink (Anzeige: Temperatur)“).
  Auch die Seite Bediengeräte nimmt einen Fühlerkanal nur an einem Feld passender Einheit an
  (`SENSOR_UNITS` in `configure_channel`: Temperatur nur an °C, Luftfeuchtigkeit nur an %,
  sofern das Feld eine Einheit meldet), mit dem Grund im Klartext. Luftfeuchtigkeit geht dort
  zusätzlich nur an einen Anzeige-Eingang (`display_input_kind`, dieselbe Regel wie die Karte:
  `remote_humidity` in % an einem Gerät, das nichts bewegt) -- sonst öffnete sie etwa das Ventil
  eines nur als Bediengerät eingetragenen Thermostats. Schon
  gespeicherte Kanäle bleiben, die Prüfung greift beim Anlegen und Ändern. Ein unbelegtes Schreibfeld steht dort auf
  „Nicht belegt“; ohne gewählte Quelle bleibt Speichern gesperrt (`frontend/src/lib/devices/channel-draft.ts`).
  Ein vorhandener Kanal (auch einer fremden Zone) wird nie still überschrieben. Gespeichert wird
  ein Schreibkanal des Bediengeräts (Rolle `controller` kommt automatisch dazu, nie `actuator`);
  je Anzeige genau eine Quelle. Mit dem Wert geht `remote_sensors_state: enable` mit, außer ein
  eigener Kanal setzt den Schalter. Schlafende Batteriegeräte: Meldet sich das Gerät und sein
  Zustand zeigt den geschickten Wert noch nicht, schickt thermoctl ihn erneut (nur Anzeigewerte),
  höchstens einmal je 60 s, ohne Befehlsprotokoll und ohne Warteschlange. Echo-Toleranz 0,05 °C,
  Feuchte 0,5 % (`ECHO_TOLERANCE`); Wert und Echo kommen aus `domain/wall_controller_channels.py`
  (`channel_value`, `echoed`).
  Jede Anzeigelinie der Karte zeigt ihren Stand (`display_state`, dieselben zwei Prüfungen, Feld
  `display_status` in `/ui-api/devices/map`, eigene Zeile in der Liste, Tooltip der Linie):
  „Angezeigt: 21,4 °C (Rückmeldung 08:05)“, „Gesendet: …, vom Gerät noch nicht bestätigt …“,
  „Noch kein Wert der Quelle.“ oder „Nicht gesendet: …“ mit dem Grund – das Gerät ist in einer
  Zone Aktor (mit Ausweg, Runde 3), kein Bediengerät mehr (beides zuerst geprüft, wie im Versand: `may_be_written`)
  oder hängt an einem externen Zigbee2MQTT.
  Kein Abfragen im Hintergrund: der Stand gilt beim Laden der Karte.
  Grenzen: nur am eigenen Zigbee2MQTT (ein externes nimmt nur Schaltbefehle an); `remote_pressure`
  ist nicht angebunden (thermoctl misst keinen Luftdruck). Test:
  `tests/test_display_channel_snzb02ul.py`, Browser `browser_tests/test_display_channel.py`.
- **Entflechten L3, Ablageorte aus B8 (Karte AE3F9417):** Der MQTT-Topic-Vertrag liegt in
  `domain/mqtt_topics.py` (die Home-Assistant-Discovery bleibt in
  `integrations/mqtt/publication.py`), die Gerätepayloads (Thermostat, Meross-Toggle) in
  `domain/device_payloads.py`, `meross_credentials_configured` in `config.py`.
  Offen: L4 (wartet auf Freigabe).
- **Beschreibung des Rechtebereichs „Betrieb der Anlage“ (Karte 0DC50CB8):** nennt
  `health.read` als reines Leserecht (`domain/authz.py`).
- **`GET /api/v1/health` mit Recht `health.read` (Karte 0DC50CB8):** Betriebszustand für den
  Fleet-Agenten (Betriebsart, letzte Regelentscheidung, Zonen ohne Messwert, Bridge, Batterie,
  Funk, stille Geräte, offene Störungen `sensor_fault`, `bridge_fault`, `command_failure`), keine
  Temperaturen. Migration `f0a4c81d2b95` legt das Recht an und gibt es Gruppen mit
  `setting.manage`. Nicht gemeldet: hängender Messwert, Fensteralarm, Mietermeldung.
  Vertrag: `docs/api.md`.
- **Zigbee-Netzkarte, Abnahme Runde 6, Codex-Kreuzreview und -Nachprüfung Runde 7 nachgezogen (Karte 1E9E3185,
  Zweig `fix/zigbee-runde7`):** Der Hinweis bei ausbleibender verwertbarer Antwort („Abruf ohne Ergebnis“) sagt
  kürzer, was passiert ist, mögliche Gründe und was zu tun ist, mit Weg zu Broker und Basis-Topic; bei 30 Geräten auf
  390 px stehen beide schwachen Geräte im ersten Ausschnitt, mit derselben Anordnung wie bei 1280 px; nach
  390 → 1280 → 390 px kommt der erste Ausschnitt wieder, auch bei schnellem Wechsel, denn eigenes Verschieben zählt
  nur nach echter Eingabe am Bereich; Beschriftungen liegen auf deckender Fläche; „Karte neu abrufen“ steht bei 1280 px in jedem
  Zustand an derselben Stelle; die Seite sagt „Gerät“ statt „Knoten“, der Vorlesetext beugt Einzahl und Mehrzahl.
  Einzelheiten im Abschnitt „Zigbee-Netzkarte“.

- **Zigbee-Netzkarte, Abnahme Runde 8 und Review von PR #24 nachgezogen (Karte 1E9E3185, Zweig
  `fix/zigbee-runde8`):** „Abruf ohne Ergebnis“ ist ein Fehlerzustand: Abzeichen und Hinweis rot wie bei „Fehler“,
  auch mit älterer Karte ohne Zusatz „Veraltet“. Die Angaben zur Wartezeit eines Abrufs („Keine Karte“, „Abruf
  läuft“) sagen „thermoctl wartet bis zu drei Minuten“, passend zu `REQUEST_WINDOW_S` (180 s; ein Test liest den Wert
  aus dem Server). Der Hinweis zur Zeitüberschreitung ist kurz (263 bis 343 Zeichen statt 509 bis 592) und nennt
  die Handlung zuerst. Eine Karte, die nach Ablauf doch noch kommt, nimmt der Server an, und die Seite zeigt sie
  von selbst: Nach der Zeitüberschreitung lädt sie alle 15 s weiter nach (während des Abrufs alle 5 s). In der
  schmalen Geräteliste steht „Räume:“ nur bei mehreren Räumen, sonst „Raum:“ (auch „Raum: —“); nach jeder
  Beschriftung steht ein echtes Leerzeichen. Einzelheiten im Abschnitt „Zigbee-Netzkarte“.
- **Gateway-Datenpunkt:** `thermoctl datenpunkt` erstellt eine geprüfte Online-Kopie der SQLite-DB
  oder einen transaktionalen MariaDB-Dump und hält zwei Datenpunkte vor (den neuen und den von vor dem
  laufenden Update, sonst den zweitjüngsten). Optionale
  Zigbee2MQTT- und Matter-Speicher dienen der Notfallwiederherstellung. Der Watchdog kann die
  Zigbee-Kopplung sperren und den Ausfallgrund für eine gezielte Wiederherstellung übergeben.
  SQLite-Alembic-Migrationen führen auch Batch-DDL in einer Transaktion aus. Nach der
  Gegenlese (Karte 0C0A328C): Rotation über einen Zähler statt der Uhrzeit, Verlustminuten über
  die Boot-Laufzeit oder `null`, der ersetzte Stand bleibt bis zum nächsten Datenpunkt erhalten,
  ein abgebrochenes MariaDB-Einspielen sperrt Migration und Start per Markertabelle, und
  `migration-fehlgeschlagen` prüft den Alembic-Stand. Eine SQLite-Wiederherstellung bricht ab,
  solange ein anderer Prozess die Datenbank nutzt; jeder thermoctl-Prozess hält dafür
  `<db>.use-lock`, ein während des Tauschs startender wartet. Wiederherstellung nach einem
  Rückfall immer aus dem neuen Abbild (ältere Freigaben haben den Befehl nicht); unbekannte
  Befehle, Optionen und zusätzliche Argumente enden mit Code 2, der Dienst startet nur mit
  `thermoctl` oder `thermoctl serve`. Eine gelungene, mit `n_minus_1_ausnahme` gekennzeichnete
  Migration nimmt `--grund migration-nicht-rueckfallfaehig` im Beobachtungsfenster zurück. Dafür gilt nur der
  Datenpunkt von vor dem Update (`erstellen` hält ihn in `update-fenster.json` fest, bis `kopplung freigeben`; beide
  `migration-…`-Gründe lehnen spätere Punkte ab, `erstellen` nennt die Kennung als `vor_dem_update`); die Wiederholung nach Erfolg oder nach abgebrochenem Funkteil endet mit 0. Ein
  abgebrochener Funkspeicher-Tausch hinterlässt `<verzeichnis>.restore-pending`: Matter-Bridge
  und `erstellen` verweigern dann, ein eigenständiges Zigbee2MQTT nicht. Broker-Vorlage `docs/gateway-mosquitto.acl`. Bedienung und Voraussetzungen stehen im
  [Datenpunkt-Handbuch](datenpunkt.md).
- **Zigbee-Netzkarte, Kreuzreview Runde 6 (Karte 1E9E3185, Zweig `fix/zigbee-runde6`):** Fehlertexte nennen eine
  Ursache nur bei eindeutigem Rohtext, eigene Fehler von thermoctl kommen über `error_source`/`error_code` und
  heißen so; der Fokus bleibt am Diagrammbereich, wenn das Fenster wächst; Kontrast 4,5:1 für die Vorschau beim
  Ziehen und beim Speichern im Wochenplan und für Knöpfe „destructive“ beim Überfahren (dunkel). Einzelheiten in den Abschnitten
  „Zigbee-Netzkarte“ und „Fehlertext auf getöntem Fehlergrund“.
- **N−1-Prüfung in der CI (R8, Karte 59CE18DD):** Job `vorgaenger` in `.github/workflows/ci.yml`
  startet das Abbild der letzten Freigabe vor dem geprüften Commit, für die es ein Abbild gibt
  (Tags vor `HEAD^`, ghcr.io) mit seinem echten Entrypoint auf einer Datenbank, die der aktuelle Stand migriert
  und mit den Screenshot-Demodaten befüllt hat, gegen SQLite und MariaDB. Geprüft: `/healthz`,
  Anmeldung samt `/ui-api/bootstrap`, jedes Modell des Vorgängers vollständig über sein ORM.
  Der Job baut zusätzlich ein Abbild aus dem geprüften Stand. Darauf prüft er den Rückfall
  nach einer additiven Migration ohne Rückstempeln und als Gegenprobe die Umbenennung von
  `zone.display_name` mit erwartetem Fehlschlag, gegen SQLite und MariaDB.
  Werkzeug: `tools/predecessor_check.py`, Test: `tests/test_predecessor_image.py`
  (Abbilder über `THERMOCTL_N1_ABBILD` und `THERMOCTL_N1_TESTABBILD`; im Job gilt ein Skip als Fehler). Eine bewusst
  nicht rückfallfähige Migration trägt `n_minus_1_ausnahme = "Begründung"`; der Job meldet sie
  dann statt rot zu werden, Rückfall für diese Freigabe nur per Datenpunkt. Die Regel steht
  in `CLAUDE.md` (Grundsatz 3).
  **Ausnahme-Fenster:** Liegt zwischen der letzten Freigabe und dem geprüften Stand eine
  gekennzeichnete Migration, entschuldigt sie jeden Fehlschlag des Vorgängers. Bis zur
  nächsten Freigabe ist der Job damit blind für weitere nicht rückfallfähige Migrationen:
  Der Vorgänger scheitert schon an der gekennzeichneten, welche Revision sonst noch schuld
  wäre, lässt sich so nicht trennen. Belegt durch
  `test_eine_ausnahme_entschuldigt_auch_eine_weitere_ungekennzeichnete_migration`; der Job
  nennt alle dem Vorgänger unbekannten Revisionen, sie sind in diesem Fenster von Hand zu prüfen.
  **Grenzen:** Befüllt wird nach der Migration mit dem Modell dieses Stands; ob eine Migration
  bestehende Daten verliert, prüft der Job nicht (das ist Sache der Migrationstests). Wird ein
  Freigabe-Tag gepusht, fehlt dessen Abbild, bis `docker.yml` fertig ist (7 bis 13 Minuten);
  ein Lauf auf `main` in diesem Fenster scheitert am Abruf und ist zu wiederholen.
  **Rückfall auf unbekannte Revision (Karte 30A309BF):** Das Online-Upgrade zum Alembic-Head
  vermerkt zusammen mit dem neuen Stand die zuvor installierte Revision, sofern der Lauf
  keine N−1-Ausnahme enthält. Der Container und die App gestatten den Rückfall nur, wenn beide
  Revisionen exakt passen. Die Revisionskennung und das Schema bleiben dabei erhalten.
  Manuelle Alembic-Aufrufe bleiben strikt. Ein Stamp mit Revisionswechsel oder ein Downgrade
  verwirft die Rückfallfreigabe. Jeder Lauf, der die Revision wechseln kann (auch relative oder
  abgekürzte Ziele, auch erzeugtes Offline-SQL), widerruft sie dauerhaft vor seiner ersten
  Schemaänderung; erst ein vollständig abgeschlossenes Upgrade vermerkt sie neu. Ein
  abgebrochenes Upgrade hinterlässt deshalb keine Freigabe, obwohl MariaDB das bereits
  ausgeführte DDL behält (SQLite rollt den Lauf seit dem Gateway-Datenpunkt als Ganzes
  zurück; widerrufen wird dort trotzdem). Vor allem anderen bricht die Migration ab, solange
  eine Datenpunkt-Wiederherstellung unvollständig ist. Ein Lauf ohne Revisionswechsel (Neustart der neueren
  Version) lässt sie stehen. Verweigert der Container den Rückfall, nennt er Grund und Ausweg
  (neuere Version starten oder Datensicherung zurückspielen), ebenso `check_schema`.
  Die Gateway-Updateprüfung verlangt für die Bestätigung eines
  neuen Stands weiterhin dessen eigenen Head.
  **Grenze: Rückfall nur auf die direkt vorige Freigabe.** Vermerkt wird nur, wenn die vor dem
  Upgrade installierte Revision `ROLLBACK_BASE_REVISION` (`thermoctl/db/schema_state.py`, der
  Alembic-Head der letzten Freigabe, derzeit `b7e2c4a91f63` = v0.39.0) oder ein Nachfahre davon
  ist, also die letzte Freigabe oder ein Zwischenstand auf `main` danach. Springt ein Betreiber
  über eine Freigabe hinweg (etwa von 0.28.x direkt auf den neuen Stand), entsteht kein Vermerk:
  Expand/Contract erlaubt der übernächsten Freigabe, ungekennzeichnet zu verengen, das ältere
  Abbild fände seine Spalte womöglich nicht mehr. Container-Start und `check_schema` verweigern
  dann den Rückfall; Ausweg ist die Datensicherung von vor dem Upgrade. Das gilt nur, solange
  jede Freigabe einen eigenen Alembic-Head trägt, denn die Basis erkennt Freigaben allein an
  ihrer Revision (v0.26.0 bis v0.28.0 teilen sich `a4d9c7e2b815`; ein Sprung über eine solche
  Freigabe begänne an der Basis und vermerkte einen Rückfall). Deshalb hält `docker.yml` bei
  einem Tag `v*` vor Bau und Push an (`tools/release_check.py`, auch wenn der Tag nicht `v` + `__version__`
  heißt): Der Wächter liest den
  Head des vorigen Freigabe-Tags selbst aus git und hält an, wenn der Head dieses Stands
  derselbe ist (Abhilfe: leere Markierungsmigration vor dem Tag, `CLAUDE.md`,
  Release-Schritt 1), wenn `ROLLBACK_BASE_REVISION` nicht dieser Head ist (Basis veraltet),
  wenn ein Stand mehrere Heads hat oder kein voriger Tag zu finden ist. Eine unbekannte
  Revision oder eine Basis, die der Verlauf nicht kennt, ergibt ebenfalls keinen Vermerk.
  Belegt in `tests/test_schema_rollback.py` (Basis, Zwischenstand, Sprung über die Basis).
  **Release-Schritt:** Nach dem Tag `vX` `ROLLBACK_BASE_REVISION` auf den Head von `vX` setzen.
  Der Job `vorgaenger` vergleicht die Basis vor allem anderen mit dem Head des
  Vorgänger-Abbilds und wird bei Abweichung rot („Nach der Freigabe … auf … setzen“); nur die
  Gegenproben mit dem lokal gebauten Abbild (`THERMOCTL_N1_TESTABBILD`) überspringen den
  Vergleich (`--ohne-basisabgleich`), denn dessen Head ist der geprüfte Stand selbst. Das
  Ausnahme-Fenster berührt die Basis nicht: Eine gekennzeichnete Migration verhindert den
  Vermerk ohnehin, die Basis wandert trotzdem mit jeder Freigabe.
  Freigaben bis 0.29.0 können die Rückfallfreigabe noch nicht lesen. Für diese Abbilder
  behält der CI-Job übergangsweise seinen bisherigen Schematest mit Rückstempeln, während
  der neue Test den vollständigen Rückfall im lokal gebauten Abbild belegt. Sobald ein
  unterstützendes Abbild der Vorgänger ist, prüft der Job auch dieses ohne Rückstempeln.
  Dieselbe Prüfung für die Alembic-Migrationen von thermoctl-fleet: Karte 8A8DB16F.
  **Bisherige Ausnahmen**, ungekennzeichnet, weil vor dieser Regel entstanden (Migrationen,
  die im `upgrade` Spalten entfernen oder umbenennen, Rückfall auf die jeweils vorige Freigabe also nicht möglich):
  `f2c6d90a41b8` (0.3.0, benennt `user_passkey.bezeichnung` in `label` und
  `passkey_challenge.zeremonie` in `ceremony` um), `d8e3a51c7f24` (0.16.0, `self_regulating`),
  `c7e2a4f91d38` (0.22.0, `temperature_source_device_id`), `5b71f2d0c9e4` (0.29.0, vier Spalten
  des virtuellen Fensterkontakts). Ermittelt per Durchsicht aller 73 `upgrade()` auf
  `drop_column`/`drop_table`/Umbenennen/Verengen; Änderungen an Constraints und Daten fallen nur
  auf, soweit Start, Anmeldung und ORM-Lesen des Vorgängers sie berühren.
  **Vorschlag Pflichtprüfung:** Check `vorgaenger` (Workflow CI) im Branch-Schutz von `main`
  als erforderlich eintragen; das stellt der Projektinhaber ein.
- **Gateway-Updateprüfung (R6).** Mit `THERMOCTL_GATEWAY_HEALTH_PORT` bietet der Dienst
  den lokalen TCP-Prüfzustand auf `127.0.0.1` an. Er beobachtet DB-Revision,
  vollständige Regelzyklen und konfigurierte MQTT-/Zigbee-Verbindungen. Bei Zigbee muss
  eine aktuelle Health-Antwort zur Anfrage passen. Der Watchdog kann
  nach dem durchgängigen Beobachtungsfenster (Standard 600 s) den Probestart bestätigen.
  [Konfiguration und Protokoll](konzept-gateway-updates.md#lokaler-prüfanschluss-r6).
  Lässt sich der Prüfport nicht öffnen (belegt), startet der Dienst samt Regelung trotzdem, protokolliert den
  Fehler und bietet keinen Prüfzustand an; der Watchdog kann dann nicht bestätigen (Gegenlesen 2026-12-02).
- **Entflechten L5 (Karte AC64B0A3, Zweig `refactor/entflechten-l5`):** `app.py` ist nur noch Zusammenbau (Lebenszyklus, Middleware, MQTT-Befehle). Die Schattenschleife liegt in `services/shadow_loop.py`, Meldungsbildner und Notbetrieb-Dispatch in `services/fault_dispatch.py`, der Meross-Abgleich in `services/meross_refresh.py`. Reine Verschiebung ohne Verhaltensänderung, Regelkette unberührt. Jedes `except Exception` dieser Schleifen ist einzeln begründet (Kommentar an der Stelle). Tests patchen jetzt die neuen Modulpfade.
- **Zigbee-Netzkarte (Karte 1E9E3185):** „Geräte › Zigbee-Netz“ unter
  `/app/geraete/zigbee` zeigt die Zigbee2MQTT-Topologie und die Geräteliste. Das Diagramm ist ein
  radialer Baum: Jedes Gerät liegt genau auf dem Ring seines Abstands, Kinder beim Elterngerät,
  Geräte ohne Pfad auf dem äußersten Ring. Die Seite sagt durchgehend „Gerät“, nicht „Knoten“ (Kennzahlen, Hinweis
  unter dem Diagramm, Vorlesetext von Diagramm und Tabelle; Browsertest prüft den ganzen Inhaltsbereich). Der
  Vorlesetext des Diagramms (`diagramLabel`) nennt Geräte, Verbindungen und schwache davon in Einzahl oder Mehrzahl
  („1 Verbindung, 1 schwache Verbindung, 1 schwaches Gerät“). Alle Knoten tragen ihren ganzen Namen (Leerzeichenfolgen bleiben erhalten und sichtbar,
  „Router  Flur“ ist nicht „Router Flur“), lange Namen umbrochen
  an Wortgrenzen (Zeilen bis 150 px, ein überlanges Wort bleibt ganz, eine kurze Nummer am Ende nie
  allein). Die Breite misst der Browser (Canvas, Schrift der Seite); ohne Messung gilt eine vorsichtige
  Schätzung (Vollbreite/CJK samt Ebene 2/3 eine Schriftgröße je Zeichen). Die Seite der Beschriftung (oben, unten,
  links, rechts) wird geometrisch gewählt: die Seite, deren Fläche keine eigene gezeichnete Verbindung
  (Gerade oder Bogen) schneidet; erst bei Gleichstand zählen die Linienrichtungen, dann außen. Nach jedem
  Seitenwechsel wird neu platziert und an der neuen Lage erneut geprüft (höchstens 8 Runden; pendeln
  die Seiten, bleibt die Lage und jeder Knoten nimmt die Seite mit den wenigsten eigenen Linien, sofern
  dort nichts überlappt). Das gilt
  auch für den Koordinator; mittig steht sein Symbol, sein Name kann daneben stehen. Nur wo auf jeder
  Seite eigene Linien laufen (Router mit Linien in alle Richtungen), läuft eine unter dem Namen durch. Jede
  Beschriftung liegt auf einer deckenden Fläche in der Farbe des Seitengrunds (`.zg-label-bg`, unter allen Symbolen,
  nicht klickbar), dazu ein Halo; der Browsertest findet hell und dunkel kein farbiges Pixel einer Linie im Namen
  „Flur Router“. Beschriftungen überlappen nicht; Warnring und Warnzeichen schwacher Knoten
  berühren sie nicht. Verbindungen sind gerade, außer sie liefen durch ein fremdes Knotensymbol (samt
  Warnring und Warndreieck); dann laufen sie als Bogen darum (auch Router↔Router). Jeder Ring liegt so eng, wie die
  Beschriftungen es zulassen (erster überlappungsfreier Radius in groben Schritten, per Bisektion auf etwa
  einen Punkt verfeinert; nicht zwingend der kleinste überhaupt, weil Überlappung nicht monoton ist). Alle Schriften im Diagramm haben 13 Einheiten; es
  wird bis 11/13 verkleinert, Schrift also nie unter 11 px (30 Geräte passen so bei 1280 px Fensterbreite
  ohne Verschieben in den Rahmen; der Diagrammbereich reicht bis an den Kartenrand). Passt es auch dann
  nicht, steht es in einem seitlich verschiebbaren Bereich, mit Hinweis „Diagramm seitlich verschiebbar“
  (nur dann). Der Ausschnitt ist waagerecht symmetrisch um den Koordinator. Der erste Ausschnitt steht auf
  dem Koordinator, so wenig wie nötig verschoben, dass die schwachen Knoten (schwächste zuerst, solange
  sie zusammen hineinpassen) samt Namen und „Repeater nötig?“ ganz zu sehen sind. Wären Koordinator und schwache
  Geräte zusammen breiter als 420 Einheiten (356 px Telefonbereich bei Maßstab 11/13), legt das Layout schwache
  Kinder auf die Plätze nächst der Senkrechten durch den Koordinator und nimmt das nur, wenn es schmaler wird; so
  stehen im 30-Geräte-Testnetz bei 390 px beide schwachen Testgeräte ganz im ersten Ausschnitt, kleinste
  Schrift 11 px. Die 420 Einheiten sind ein fester Maßstab, nicht das Fenster: Ob die kompakte Anordnung greift,
  hängt nur vom Netz ab, Telefon und Desktop zeigen dasselbe Bild (im 30-Geräte-Testnetz rückt das weit links liegende schwache Testgerät also auch
  bei 1280 px an die Senkrechte; Browsertest vergleicht die Lage jedes Geräts bei 390 und 1280 px). Das
  Koordinatorsymbol bleibt dabei immer ganz sichtbar, gerundet wird zur sicheren Seite. Gesetzt wird der Ausschnitt,
  sobald der Bereich verschiebbar wird (auch erst nach einer Größenänderung des Fensters); solange er verschiebbar
  bleibt, springt er nicht mehr, auch nicht nach eigenem Verschieben oder beim Nachladen der Karte. Passt das
  Diagramm zwischendurch ganz hinein (der Browser setzt den Ausschnitt dann auf 0), kommt der erste Ausschnitt beim
  nächsten Schmalerwerden erneut (390 → 1280 → 390 px, Browsertest). Schon 1 px Überstand zählt als verschiebbar.
  Als eigenes Verschieben zählt ein Scrollen nur nach echter Eingabe am Bereich: solange ein Zeiger gedrückt ist oder
  ein Finger den Bereich berührt (touchstart bis touchend), sonst bis 1 s nach Mausrad, Pfeil links/rechts, Bild
  auf/ab, Pos1/Ende oder dem Loslassen; jedes gezählte Scrollen hält das Fenster 300 ms länger offen (Nachlauf beim
  Wischen). Eine Größenänderung des Bereichs schließt das Fenster sofort. Das Zurücksetzen durch den Browser zählt
  so nie, auch wenn es erst nach dem erneuten Schmalerwerden und kurz nach einer Taste ankommt (Browsertests
  erzwingen beide Reihenfolgen). Der Bereich ist per Tab erreichbar (Region „Netzdiagramm, mit Pfeiltasten verschieben“,
  Fokusring in Vordergrundfarbe) und lässt sich mit den Pfeiltasten verschieben. Eine axe-Prüfung gibt es
  nicht (axe-core ist keine Abhängigkeit); der Browsertest prüft die Regel „scrollable-region-focusable“
  mit einem Nachbau. Hinweise der Seite (Abnahme Runde 6): Ein Fehler von Zigbee2MQTT erscheint als deutscher
  Satz mit Weg („in ein paar Minuten erneut abrufen“, sonst Protokoll von Zigbee2MQTT prüfen); eine Ursache nennt er
  nur bei eindeutigem Rohtext (Koordinator beschäftigt: „Coordinator busy“; Zeitüberschreitung: „timed out“, „did
  not respond“, die Wartezeit von zigbee-herdsman „SRSP|AREQ … after <n>ms“ oder das Wort „Timeout“ ohne folgendes
  Wort, dann immer neutral „Bei der Abfrage kam eine Antwort nicht rechtzeitig“, wer nicht geantwortet hat, wird
  nicht geraten), sonst keine Vermutung („Router busy“, „Invalid timeout setting“, „Timeout setting is invalid“,
  eine Zeitangabe ohne Anfragebeschreibung wie „disconnected after 1000ms“ gelten als allgemein). Der englische Rohtext steht nur klein als
  „Meldung von Zigbee2MQTT: …“. Fehler, die thermoctl selbst erzeugt (Antwort über den Größengrenzen verworfen,
  „Antwort zu groß“), trägt die API als `error_source: "thermoctl"` (sonst `"zigbee2mqtt"`, ohne Fehler `null`),
  dazu den festen Code `error_code: "response_too_large"` (für alle drei Größengrenzen, sonst `null`); die Seite
  erkennt den Fehler am Code, nicht am Wortlaut, und nennt thermoctl als Quelle samt Grund und Weg (Protokoll von
  thermoctl). Sendet Zigbee2MQTT einen
  Fehler ohne Text, bleibt `error` leer, statt dass thermoctl einen Rohtext erfindet.
  Kommt auf einen Abruf binnen 180 s keine verwertbare Antwort (weder Karte noch erkannter Fehler; auch eine
  empfangene, aber unbrauchbare Antwort endet so), steht oben rot „Abruf ohne Ergebnis“, und der rote Hinweis sagt
  „Kein Ergebnis nach drei Minuten. Prüfen, ob Zigbee2MQTT läuft und denselben Broker und dasselbe Basis-Topic nutzt
  wie thermoctl (System & Betrieb › Verbindungen, Abschnitt „Zigbee2MQTT“), dann erneut abrufen. Kommt die Karte
  später, erscheint sie hier von selbst.“, bei externer Quelle „Zigbee2MQTT (extern)“; der Weg ist ein Link nur mit
  Zugriff, sonst Text mit „öffnet nur, wer die Anlage verwaltet“. Zuletzt steht wie bei „Fehler“ „Angezeigt wird die
  ältere Karte.“ bzw. „Es liegt noch keine Karte vor.“, bei einer älteren Karte ohne Geräte keiner der beiden Sätze
  (den Stand nennt die Zeile „Stand: …“ darüber). Der Server
  nimmt eine späte Karte an; die Seite lädt nach der Zeitüberschreitung alle 15 s nach, solange der Zustand anhält
  (`pollIntervalMs`), der Abrufknopf dreht sich dabei nicht. Läuft ein Abruf oder gibt es noch keine Karte, sagt
  der Hinweis „thermoctl wartet bis zu drei Minuten“; „In ein paar Minuten erneut abrufen“ bei „Fehler“ ist ein Rat
  zum nächsten Versuch und bleibt so. In der Geräteliste steht in der schmalen Ansicht „Räume:“ nur bei mehreren
  Räumen, sonst „Raum:“ (andere Seiten mit derselben Beschriftung sind davon nicht erfasst). Im Kopf steht „Karte neu abrufen“
  ab `sm` in einer eigenen rechten Spalte, bei 1280 px in jedem Zustand an derselben Stelle (Browsertest).
  Ohne MQTT verweist der Hinweis auf „System & Betrieb › Verbindungen“ (Link nur, wenn die Seite in der Navigation der
  Person steht, sonst der Weg in Worten; der Link steht im Absatz und bleibt damit auch auf Touch-Geräten Fließtext
  statt 44-px-Insel). Eine leere Karte sagt „Karte ohne Geräte“ samt Grund und nächstem Schritt.
  Der Diagrammbereich ist nur dann eigener Abschnitt („Netzdiagramm, mit Pfeiltasten verschieben“) und Tab-Halt,
  wenn er verschiebbar ist oder gerade den Fokus hat (wird das Fenster breiter, bis alles passt, bleibt der Fokus
  dort statt auf `body` zu fallen; beim Verlassen entfallen Tab-Halt und Abschnitt); sonst gäbe es zwei Abschnitte „Netzdiagramm“ (axe „landmark-unique“, Browsertest prüft
  Rolle und Namen aller Landmarken bei 390 und 1280 px).
- **Fehlertext auf getöntem Fehlergrund (Abnahme Runde 6, axe „color-contrast“):** Token `--destructive-ink`
  (hell dunkleres Rot, dunkel gleich `--destructive`) für Text auf `bg-destructive/10` bis `/30`: Hinweise
  (`Notice`), Abzeichen, Knöpfe und Alert-Variante „destructive“, Raumstatus, Gerätebefunde, Wochenplan, Matter,
  Verschleiß. Vorher hell 3,97:1, gefordert 4,5:1; der Zigbee-Browsertest misst den Kontrast aus den berechneten Stilen.
  Knopfart „destructive“ beim Überfahren dunkel `bg-destructive/25` (mit `/30` 4,40:1, jetzt rund 4,9:1; Browsertest
  `test_destructive_button_contrast.py`, hell und dunkel, in Ruhe und beim Überfahren). Die Vorschau beim Ziehen im
  Wochenplan („Besetzt“, Uhrzeit) und der Ghost beim Speichern liegen halbdurchsichtig über farbigen Blöcken; ihre
  Beschriftung trägt deshalb einen eigenen deckenden Grund (`bg-background`), 4,5:1 über jeder Blockfarbe. Beim
  Speichern pulsiert nur die Fläche des Ghosts, nicht die Beschriftung (vorher hell über leerer Spur bei halber
  Deckkraft 3,85:1). Browsertest `test_week_plan_contrast.py` misst über dem kältesten und dem wärmsten Block sowie
  „Wird gespeichert“ über leerer Spur und kaltem Block über eine ganze Pulsperiode.
  Der Kopf nennt die Quelle
  („Quelle: Zigbee2MQTT dieser Anlage“ bzw. „Quelle: externes Zigbee2MQTT (Host)“, Feld `source` der
  API, nur Hostname). Die Liste lässt sich nach Räumen gruppieren. Schwache gemessene Verbindungen
  (LQI < 60) und Geräte ohne Pfad zum Koordinator haben eigene Hinweise; kein Pfad zählt als schwach,
  auch bei gutem LQI eines getrennten Gerätepaars (Kennzahl „Schwache Geräte“, Referenz für Fleet). LQI läuft von 0 bis 255,
  mittel ist 60–129, gut ab 130. Zigbee2MQTT liefert keinen RSSI für die Karte.
  `GET /ui-api/zigbee-map` benötigt anlagenweites `device.read`, der manuelle Abruf zusätzlich
  `device.manage`. Die Sperre beträgt 300 s je Prozess, die Wartezeit auf eine Antwort 180 s.
  Die Anfrage geht an die konfigurierte Zigbee2MQTT-Quelle, auch bei externem Broker und im Trockenlauf.
  Antworten über 1 MiB, 500 Knoten oder 5000 Verbindungen werden mit Fehlerstatus verworfen.
  Mit `THERMOCTL_FLEET_ZIGBEE_SNAPSHOT` erstellt thermoctl auf einem Gateway stündlich
  eine anonyme Momentaufnahme für den Fleet-Agenten. Die Datei enthält Rollen, Abstände und LQI,
  Verbindungen über laufende Nummern und den Zeitpunkt. Siehe [MQTT-Dokumentation](mqtt.md#zigbee-netzkarte-für-fleet).
  Browser-E2E nutzt einen lokalen MQTT-Nachbau für das Zigbee2MQTT-Protokoll und prüft
  hell/dunkel mit 390, 768 und 1280 px.
  Ein Brokerfehler beim Veröffentlichen beendet den stündlichen Abruf nicht (Kreuzreview 2026-12-02): Fehler wird
  protokolliert, nach 10 s folgt der nächste Versuch, die gescheiterte Anfrage drosselt nicht.
- **Bekannter Fehler seit 0.27.0 (Karte C0EEF971):** Unter SQLite bekommt ein neuer Raum die Nummer des zuvor
  gelöschten höchsten Raums; Matter-Geräte und Automationen des alten Raums wirken dann auf den neuen. 0.29.0
  erscheint mit Warnhinweis (Entscheidung des Projektinhabers, Frage 2C2C5D33). Behebung liegt auf dem Zweig
  `fix/zone-id-stabil` (48695394), Kreuzreview und volle Testläufe offen, geplant für die Folgeversion.
- **Externe Zigbee2MQTT-Quelle:** Der thermoctl-Container kann eigene Zugangsdaten, TLS und
  Basis-Topic für einen externen Broker verwenden. Er übernimmt nur ausgewählte Geräte,
  die neu zugeordnet werden, und startet standardmäßig lesend. Der primäre Broker bedient
  weiter Home Assistant und Matter. „Verbindungen“ zeigt Broker und Brücke an. Konfiguration, Wechsel und Gateway-Pilot:
  [MQTT-Dokumentation](mqtt.md#externe-zigbee2mqtt-instanz).
- **Matter-Bridge (unveröffentlicht, Karte A5D2FCA5):** Meldet thermoctl innerhalb der 500 ms nach „Heizen“ ein
  „off“, das nicht die Quittung eines eigenen „Aus“ sein kann (Weboberfläche, API, Home Assistant), endet die Frist
  sofort: Die Bridge lehnt einen Sollwert dann ab, statt ihn als Übersteuerung zu speichern. Abwägung: Ein fremdes
  „off“ direkt nach einem eigenen „Aus“ gilt als dessen Quittung.
- **Matter-Bridge (unveröffentlicht, Karte C0EEF971):** Raum-IDs bleiben eindeutig. Erkennt die Bridge einen gelöschten Raum, entfernt sie dessen Matter-Endpunkte dauerhaft.
- **Matter-Bridge (seit 0.29.0, Karte 88547741):** Die Bridge verwirft einen
  Moduswunsch nur noch bei passender Bestätigung (ein verspätetes „off“ nach Aus → Heizen sperrt den Sollwert
  nicht mehr). Ein verspäteter Zustand von vor dem „Aus“ verwirft einen nach „Heizen“ angenommenen Sollwert
  nicht mehr (500 ms Frist).
- **Fensteralarm:** Der Regelzyklus speichert den letzten bestätigten Alarm über Messlücken und
  Neustarts hinweg. Sobald das Alarmende feststeht, meldet er die Entwarnung per MQTT und Matter.
  Nach der Migration zum virtuellen Fensterkontakt geschieht das im ersten Zyklus mit bekannten
  Eingangswerten. Ein Ende-zu-Ende-Test prüft die Migration, das gespeicherte MQTT-OFF beim Broker
  und den Zustand am virtuellen Matter-Controller.
- **Entrypoint (seit 0.29.0, Karten 1B735268, 55BBF5A2):** Im MCP-Portmodus bleibt die Ende-FIFO auf
  fd 3 offen; enden Web und MCP gleichzeitig, kann die zweite Meldung nicht mehr blockieren und den Container
  hängen lassen (Ursache der CI-Zeitüberschreitungen im Absturztest unter dash).
- **Rollback-fähige Gateway-Updates (Konzept, 3.12.2026, Karte 0B05D15A):**
  [Entscheidungsvorlage](konzept-gateway-updates.md). Empfehlung: Anwendungsupdates per Container-Austausch im Watchdog,
  Systemupdates als A/B mit RAUC (schreibgeschütztes Root, gemeinsame `/data`); Daten nach der Regel
  „N−1-kompatibel plus Datenpunkt“. btrfs/ZFS-Snapshots und Ein-Slot-System scheiden aus. Entschieden (Lino,
  2.12.2026): die vier Fragen der Vorlage wie empfohlen; Pilot-Hardware bestellt (CM5 mit 64 GB eMMC,
  CM5102064, ohne LTE-Modul), das Konzept ist auf das CM5 umgestellt. Ausstehend sind die Watchdog-Anbindung und der RAUC-Spike mit
  `tryboot` am gelieferten CM5 (Karte BAC55EB3, Ausweichweg U-Boot) ferner
  zwei getrennte MCP-Server: `thermoctl-mcp` (Gateway, auch für Mieter) und das noch nicht gebaute
  `thermoctl-fleet-mcp` (befristete Wartung ohne sensible Daten). Alle elf Fragen sind entschieden
  (SQLite, Verschleißwerte in Fleet; 3.12.2026: eingeschränkte Shell ohne Root über MCP auf allen
  Gateways, Stellprobe aus der Ferne mit einem Ausgang für höchstens 5 Minuten, Reparaturwerkzeuge
  schon im Pilot). Damit überholte Stellen im Fleet-Bestand nennt das Konzept; vor dem Pilot steht
  die Datenschutzprüfung aus.
- **Konzepte zum Wohnungs-Gateway (30.11.2026):** [Hardware](konzept-hardware.md) (überholt seit 4.12.2026,
  gültig ist `docs/konzept-wohnungs-gateway.md` im Repository thermoctl-fleet, Karte 4366C90C),
  [Rust-Architektur und Migration](konzept-rust.md), [Fleet-Zugänge und WLAN-Einrichtung](konzept-fleet.md).
  Stand 1.12.2026: Matter over Thread mit dem Dongle Max als Option, Technikerzugang als zeitlich
  begrenzte WireGuard-Konfiguration über den Fleet-Hub, offene Fleet-Fragen gesammelt für ein Meeting im Chat.
  Die Konzepte beschreiben Zielbilder für einen Pilot. Die aktuelle Implementierung steht unten.
- **0.29.0 freigegeben am 2026-12-01** (Projektinhaber über das Brain, Frage AE5F9EA3 auf Karte 1A130808: „Ja, nach
  grünen Tests und Gegenlesen veröffentlichen“): Matter gleichwertig zu MQTT, soweit Matter das hergibt, virtueller
  Fensterkontakt, Matter-Herkunftsangaben (Karten 1A130808, 3BDEF2BD, BE34F167) und die beiden Fehlerbehebungen
  oben. Davor 0.28.0 vom 2026-11-30. An der Anlage wurde nichts aktualisiert.
- **Abbild-Bau:** Die Oberfläche wird im Docker-Bau auf der Plattform des Bauhosts gebaut (statische Dateien,
  für amd64 und arm64 gleich); unter Emulation blieb `vite build` im Docker-Lauf zu 934ebd74 zweimal stehen.
  Das Abbild entsteht weiter je Architektur. Der Docker-Lauf bricht nach 30 Minuten ab.
- **Matter-Funktionen (seit 0.29.0):** Unter Verbindungen → „Matter (Apple Home)“ ist je Funktion für alle
  Räume und je Raum wählbar, was die Bridge anbietet (Raum > alle Räume > Vorgabe; Vorgabe an: Thermostat,
  Fensterkontakt, Außentemperatur; aus: Raumtemperatur als Sensor, Boost, Sensorstörung, Fensteralarm,
  „Regelung unscharf“). Ein Fensterkontakt wird nur Räumen mit Temperatursturz-Erkennung, Temperaturfühler und
  ohne echten Kontakt angeboten; echte Kontakte erscheinen nicht über Matter. thermoctl veröffentlicht die Wahl
  retained auf `<präfix>/matter/config` (jeder Zyklus nach den Aktorbefehlen und sofort nach einer Änderung, nur
  die führende Instanz; ein Sendefehler berührt die Regelung nicht). Die Bridge übernimmt sie zur Laufzeit,
  Kopplungen und Endpunktnummern bleiben; ein in gültiger Konfiguration fehlender Raum bietet nichts an. Neue
  Räume brauchen weiter einen Neustart der Bridge. Zuordnungstabelle MQTT ↔ Matter und die Prüfschritte für
  Apple Home: [matter.md](matter.md). Broker mit ACL: thermoctl muss `<präfix>/matter/config` schreiben, die
  Bridge es lesen dürfen. Geprüft mit virtuellem Matter-Controller und der echten thermoctl-Befehlsverarbeitung;
  **nicht an Apple Home, Home Assistant oder Google Home geprüft.**
- **Matter-Herkunftsangaben (seit 0.29.0):** Bridge und gebrückte Geräte melden Hersteller, Modell,
  Seriennummer und thermoctl-Version (aus `pyproject.toml`), die Bridge zusätzlich Projektseite und Betriebsart
  (Home-Assistant-Add-on, Docker, Node.js). Hersteller-ID bleibt die Test-ID 0xFFF1. Mit virtuellem Controller
  geprüft, auch der Wechsel von einem 0.28.0-Speicher ohne neues Koppeln; Ansicht in Apple Home offen
  (`matter.md`, Punkt 8).
- **Matter in der PWA (Karte 9B82F340, seit 0.28.0):**
  System & Betrieb → Verbindungen hat einen Eintrag „Matter (Apple Home)“ (Status ohne Codes) und einen eigenen
  Abschnitt: Status (an/aus, läuft/startet/gestoppt/Fehler aus `last-error.json`, Port, MQTT, Zonen, Hinweis bei
  geänderten Zonen), Liste „In Apple Home verfügbar“ (aus dem Feld
  `entities` des Bridge-Status), gekoppelte Systeme (Fabrics mit Hersteller aus der VID) je mit „Entfernen“,
  QR-Code (`uqr`, im Browser) und Zahlencode **solange ein Kopplungsfenster offen ist**: ungekoppelt das
  Erstfenster mit dem festen Code, gekoppelt über „Weiteres System koppeln“ ein 15-Minuten-Fenster mit
  **Enhanced Commissioning** (frischer Passcode und Discriminator je Fenster, vorzeitig schließbar, widerrufener
  Code wird bei PASE abgewiesen). Ein von Apple Home geöffnetes Fenster wird angezeigt und lässt sich schließen,
  den Code kennt dann nur Apple. „Kopplung zurücksetzen“ entfernt alle Fabrics, danach gilt der feste Code wieder
  (Zonen-Identitäten bleiben). Ein/Aus bleibt Startoption (Add-on `matter_bridge`, sonst
  `THERMOCTL_MATTER_BRIDGE=on`); die Seite verweist darauf. Anleitung auf der Seite (iPhone im selben Netz,
  „Trotzdem hinzufügen“, weitere Systeme, Google-Entwicklerprojekt für die Test-VID, Neustart nach
  Zonenänderungen, Host-Netz, Ports 8000/TCP, 5540/UDP+TCP, 5353/UDP).
  **Technik:** Die Bridge hat neben `health.sock` einen Steuer-Socket `control.sock` im Speicherverzeichnis
  (Modus 700; Kommandos `status`, `open-window`, `close-window`, `remove-fabric <n>`, `reset-pairing`;
  Protokoll in `matter-bridge/README.md`). thermoctl spricht ihn über `domain/matter_bridge.py` an (Pfad wie im
  Entrypoint: `THERMOCTL_MATTER_BRIDGE_STORAGE_DIR`, sonst `MATTER_BRIDGE_STORAGE_DIR`, sonst
  `<THERMOCTL_DATA_DIR>/matter-bridge`; Frist 2 s Status, 20 s Änderungen). `/ui-api/matter` (+ `/window`,
  `/fabrics/{n}/remove`, `/reset-pairing`) verlangt `setting.manage` **und** Anlagensicht (Wohnungskonten
  abgewiesen), antwortet `no-store`, Änderungen mit Bestätigung und Audit (`matter.*`, ohne Code). Kopplungscodes
  stehen nie in Log, Audit oder Fehlermeldungen; der Erstcode steht wie bisher genau einmal im Bridge-Log.
  **Geprüft:** Bridge `npm test` 56/56 (virtuelles Matter-Netz: zweite Fabric über das Zusatzfenster, Widerruf,
  Entfernen, Reset, Neustart, Debuglog ohne Codes), Python-Tests gegen einen echten Unix-Socket,
  Browsertest `browser_tests/test_matter_connections.py` (nachgebildete Bridge, hell/dunkel, 1100/390 px).
  **Nicht geprüft:** Kopplung mit echtem Apple Home, Home Assistant und Google Home, auch nicht über das
  Zusatzfenster.
- **Matter im Add-on ab 0.27.0:** `matter_bridge` (Vorgabe aus), optional `matter_port`. Bei aktivem MQTT
  werden URL, Präfix und Zugang vom wirksamen thermoctl-MQTT übernommen, soweit der Betreiber keine
  Bridge-Einstellungen vorgibt; mit eigener `MATTER_BRIDGE_CONFIG` wird nichts davon abgeleitet.
  Die Zonen liest `thermoctl matter-zones` beim Start der Bridge aus der DB.
  Die Abfrage ist auf 60 s begrenzt und läuft parallel zum Web-Start. Nach Zonenänderungen das Add-on neu starten.
  Das Add-on nutzt dauerhaft das Host-Netz für mDNS und IPv6. Ingress bleibt, die Web- und optionalen
  MCP-Ports liegen direkt am Host. Der Add-on-Smoke (Mosquitto mit Passwort, Zonenübernahme, abweichender
  Port, genau eine Code-Ausgabe über den Neustart hinweg) lief lokal auf linux/arm64 und linux/amd64
  (emuliert) und steht in CI und vor der Veröffentlichung. Ausstehend sind die Kopplung mit Apple Home und
  mDNS im echten Host-Netz.
- **Mobile Schublade und Anmelde-Hinweis (Karten 26A0A69F, 8528885E):** Fokusfalle (Inhalt `inert`, Fokus hinein und zurück auf den Auslöser) und der Hinweis nach 1 s bei der Passwortanmeldung sind seit 0.24.0 veröffentlicht. Seit 0.26.0: Nach Verweis oder Suchtreffer aus der Schublade, auch auf die aktuelle Seite, ist die Schublade zu und der Fokus im Inhalt (`Shell.svelte` fokussiert erst nach `tick()`, vorher war der Inhalt noch `inert`). Serververzögerung und Anmeldelogik unverändert. E2E: `browser_tests/test_mobile_drawer.py`, `browser_tests/test_login_logout.py` (nur lokal, nicht in der CI; `test_schedule_form_jump.py` läuft auf einem eigenen Server, weil die Raumauswahl über dem Plan mit jedem Raum anderer Tests wächst und der Link sonst unter die Grenze rutschte -- Karte 9838BEE1).
- **Regelmodule (L6, seit 0.26.0):** `domain/plant_settings.py` enthält Freigabe und globale Vorgaben, `domain/control_decision.py` die Regelentscheidung. `domain/wall_controller.py` und `domain/wall_controller_channels.py` behandeln Wandtaster und ihre Kanäle. Die [Modulübersicht](regelmodule.md) nennt Zuständigkeiten, Aufrufer und die früheren Namen.
- **I-Anteil anzeigen (Karte 5481A15A, Teil 1, seit 0.26.0):** Nur lesend und nur für das Anlagenprofil (Wohnungskonten bekommen serverseitig keine Werte): Karte auf der Raumseite (`rooms[].pi`: Wert und letzter Reset), Reihe im Verlauf (`/ui-api/history`: `buckets[].pi_integral`, `pi_resets`), Kachel „Temperaturverlauf“ mit „I-Anteil zeigen“, Kachel „Regler“ (`controller`). Der Reset-Zeitpunkt wird aus `shadow_decision` gelesen (`pi_integrator_action = zurueckgesetzt`, Index aus Migration `c7e2a9f4d813`), reicht also nur so weit wie die Aufbewahrung. Gate-, Halte- und Anlaufzyklen protokollieren seither den gehaltenen Wert; ältere Zeilen haben dort Lücken. Alle fünf PI-Zahlen der Regelentscheidung (`pi_integral_before`/`after`, `pi_raw_duty`, `pi_frozen_duty`, `pi_feedforward_duty`) sind auch in der Betriebsübersicht und im MCP-Werkzeug `shadow_decisions` für Wohnungskonten `null` (`domain.pi_view.visible_to`; Ausnahme zur Regel „allein das Recht entscheidet“, siehe `domain/ui_profile.py`). Ebenso fehlt ihnen der Tastgrad im Begründungstext von Regelentscheidung und Schaltprotokoll (`pi_view.reason_for`: ui-api, REST, MCP). Die PI-Regelparameter (z. B. Verstärkung) bleiben mit `zone.read` über REST/MCP lesbar wie zuvor. Die Linie reißt, wo Zeilen ohne Wert liegen (`buckets[].pi_break`). **I zurücksetzen / I setzen (Karte A391AABC, Teil 2, seit 0.26.0):** `domain/pi_intervention` (eine Domäne für Weboberfläche, REST, MCP): Recht `zone.manage` des Raums **und** Anlagensicht (Wohnungskonten auch mit `zone.manage` abgewiesen); Wert 0–1 (`check_value`, sechs Stellen, NaN/Wahrheitswerte/Text abgewiesen); Raum ohne PI oder ohne `zone_state` → 409 `pi_not_active`. Der Eingriff **fügt nur eine Anforderung ein** (Tabelle `pi_manual_request`, Migration `e3b7c1d9a452`, CHECK 0–1) plus Audit (`pi.integral_reset`/`pi.integral_set`, Quelle `web`/`api`/`mcp`, Detail mit altem und neuem Wert); ein späterer Eingriff ersetzt einen vorgemerkten (die jüngste Zeile gilt, der Zyklus löscht alle gesehenen). **Eigene Tabelle statt Spalten in `zone_state`, weil sonst ein Klick den Zyklus abbricht:** Der Zyklus ist eine Transaktion über alle Räume; MariaDB mit Snapshot-Isolation (ab 11.6 Standard) bricht sie mit 1020 ab, wenn sie eine seit dem Snapshot von anderen geänderte Zeile schreibt (nachgestellt und abgesichert in `tests/test_pi_manual_race.py`, nur MariaDB; in der CI gegen `mariadb:11`). Web/REST/MCP dürfen `zone_state` deshalb nie schreiben, und der Zyklus löscht die gesehenen Anforderungen **einzeln über den Primärschlüssel** (ein Sammel-`DELETE … IN` wurde ab etwa 13 Zeilen zum vollen Scan mit denselben Folgen). Dieselbe Falle für andere Schreiber derselben Zeilen (z. B. MQTT-Empfang) ist hier nicht geprüft. **SQLite:** Der Eingriff schreibt als erste Anweisung einer frischen Transaktion (vorher wird die lesende festgeschrieben); „erst lesen, dann schreiben“ gab bei gleichzeitigem Schreiber sofort `database is locked` und damit 500 (im Browsertest gesehen, `tests/test_pi_manual_sqlite_lock.py`). Bleibt die Datenbank länger belegt, kommt 409 `busy`. **Andere schreibende Endpunkte** haben unter SQLite dasselbe Muster und wurden nicht geändert. **Offener, älterer Befund (nicht geändert):** `shadow_run.cycle()` fängt je Raum jede Ausnahme und macht weiter, auch wenn die Datenbank die **ganze** Transaktion zurückgerollt hat (1020, danach 1305 „SAVEPOINT does not exist“): Der Zyklus meldet dann scheinbar Erfolg, gespeichert ist nur, was nach dem Rollback kam (Nachprüfung zu Karte A391AABC, MariaDB 12.3). Vorschlag: bei verlorener Transaktion den ganzen Zyklus abbrechen und im nächsten Intervall neu rechnen. Übernommen wird sie **im nächsten Regelzyklus** (`shadow_run._pi_outcome`, Hülle um `_pi_outcome_core`): der Wert wird zum gehaltenen I-Anteil, **bevor** Tore, Hysterese-Haltephase und sicherer Anlauf ihn wie jeden gespeicherten Wert behandeln -- sie ändern sich nicht. Schaltprotokoll: `pi_reset_reason` = `manuell_reset`/`manuell_gesetzt`, `pi_integrator_action` = `zurueckgesetzt`/`gesetzt` (neu: `INTEGRATOR_SET`), `pi_integral_before` = der verworfene Wert. Ein Zurücksetzen zählt damit als „letzter Reset“ auf der Raumkarte und als Marke im Verlauf, ein Setzen nicht. **Bewusst:** Die 24-Stunden-Regel verwirft einen manuell gesetzten Wert in genau seinem Übernahmezyklus nicht (sonst wäre „Setzen“ in einer lange kalten Anlage wirkungslos), danach gilt sie wie gewohnt -- ein gesetzter Wert über 0 in einem Raum ohne Wärmeanforderung seit 24 h fällt also im Folgezyklus wieder auf 0. Ein Raum, dessen PI inzwischen aus oder ungeeignet ist, verwirft die Anforderung mit Audit-Eintrag `pi.integral_dropped` (Quelle `system`) und Warnung im Log. Oberfläche: Raumkarte „I-Anteil“ (`PiCard`, nur mit `actions.set_pi_integral`): „I zurücksetzen“ und „I setzen“ (Prozent) je mit Bestätigung, Hinweis auf den vorgemerkten Eingriff (`rooms[].pi.pending`). REST `GET /zones/{id}/pi-state`, `POST …/pi-state/reset`, `PUT …/pi-state/integral`; MCP `read_pi_state`, `reset_pi_integral`, `set_pi_integral`. CSV `/ui-api/history.csv`: letzte Spalte `pi_integral` nur in der Anlagensicht. Der Kiosk zeigt den I-Anteil nicht und erreicht die Eingriffe nicht (`tests/test_kiosk_api.py`). Nicht an der echten Anlage geprüft; der Browsertest läuft ohne Regelschleife (Eingriff bleibt dort vorgemerkt), die Übernahme belegen `tests/test_pi_manual_intervention.py` (beide Datenbanken laufen über die CI). Der Glossarbegriff `i-anteil` ist seit 2026-11-26 auf der Projektseite veröffentlicht (Freigabe des Projektinhabers).
- **Verlauf (Temperatur & Heizzeit), seit 0.26.0:** Standard ist ein Raum (der erste sichtbare), „Alle Räume“ wählbar; die Wahl steht in der Adresse (`?zone=<id>`/`?zone=alle`) und überlebt Neuladen. Nur Frontend, nichts am Backend.
- **Matter-Bridge (optional, experimentell, `matter-bridge/`, Teil des thermoctl-Abbilds, seit 0.26.0, iPhone-Prüfung durch den Projektinhaber steht aus; CI-Job `matter-bridge`: `npm test` und Integrationstest; Abbild-Bau samt Smoke je Architektur im Job `docker-build` und vor der Veröffentlichung in `docker.yml`):** Node-Dienst (Matter.js 0.18.0) für Apple Home
  und optional Google Home, je Zone ein Heating-only-Thermostat (nur Aus/Heizen), weitere Geräte nach der Funktionswahl oben. Beim Wechsel Aus → Heizen verwirft sie 2 s lang einen unveränderten Sollwert (Geräteprüfung Punkt 4). Sollwertrad → `command/temporary_setpoint` (befristete Übersteuerung, nie
  `command/setpoint`), Aus → `operating_mode off`, Heizen → `auto`. Die thermoctl-Seite (`command/temporary_setpoint`) ist im Zweig des Sollwertrads gebaut und mit diesem Stand zusammengeführt.
  Tests: `npm test` im Verzeichnis (virtuelles Matter-Netz, Simulator statt thermoctl), `npm run test:network` (Loopback, nur macOS). Nicht an Apple Home, Google Home und
  mDNS im echten Netz geprüft; nicht zertifiziert (Test-VID). Einzelheiten und offene Geräteprüfungen: `matter-bridge/README.md`.
  **Im bestehenden Abbild, kein eigener Container (Entscheidung des Projektinhabers 2026-11-29):** `docker/Dockerfile` bringt Node 22 (`node:22-trixie-slim`,
  passend zur Debian-Version des Python-Basisabbilds) und die Bridge nach `/opt/matter-bridge` (`npm ci --omit=dev`); das Abbild wird dadurch größer, auch wenn die Bridge aus ist.
  `docker/entrypoint.sh` startet sie nur mit `THERMOCTL_MATTER_BRIDGE=on` (Standard `off`, ungültiger Wert: Warnung, aus) als Zusatzprozess unter dem Dienstbenutzer, Speicher
  `/data/matter-bridge` (Modus 700), ohne `THERMOCTL_*`-Umgebung. **Eine Störung der Bridge stoppt thermoctl nicht:** Ende der Bridge steht mit Exit-Code im Log, kein automatischer Neustart
  (anders als beim MCP-Dienst im Portmodus); SIGTERM beendet alle Prozesse. Der Docker-Healthcheck prüft weiter nur thermoctl. Geprüft: Entrypoint-Tests (beide Shells, Attrappen), Abbild
  gebaut und `docker/abbild-smoke.sh` (node, Abhängigkeiten, Konfigurationsfehler, ganzer Container mit leerer Bridge-Konfiguration: `/healthz` bleibt 200) lokal für arm64 und amd64
  (amd64 emuliert); derselbe Smoke je Architektur ist in der CI (`docker-build`) und vor der Veröffentlichung (`docker.yml`) eingerichtet. **Grenzen:** keine Abschottung (gleicher Benutzer wie thermoctl, ein übernommener Bridge-Prozess kann `/data` lesen); im MCP-Portmodus wartet der Entrypoint bei SIGTERM wie schon vor 0.26.0 nicht auf das Ende von Web- und MCP-Dienst.
- **Integrationstest Brücke ↔ echte Befehlsverarbeitung (`tests/test_matter_bridge_integration.py`, Treiber `matter-bridge/integration/driver.mjs`):** Ein Node-Unterprozess hält Aedes-Broker (127.0.0.1), die echte Brücke im virtuellen Matter-Netz und einen Matter-Controller; thermoctl hängt mit dem echten `MqttClient` (aiomqtt) am selben Broker und führt jeden Befehl durch `_process_mqtt_message` → Domäne → Audit → `_send_zone_state` (retained, zurück über den Broker), mit echter SQLite-Datenbank und Zonen mit Zeitplan (Tag 21,0 / Nacht 18,0). Beweist: Lesen konsistent mit `zone_state`; Rad = genau eine laufende Übersteuerung mit Ende an der nächsten Schaltung, Plan unverändert, Audit; Entprellung; Beenden/Zeitablauf → Planwert; Aus → `off` (Rad gesperrt, keine Übersteuerung), Heizen → `auto`; abgelehnter Befehl (auch 99 per Direktbefehl, auch Aus-Wettlauf) → unveränderter Zustand kommt zurück; Abwesenheit bleibt unberührt; Brücke sendet nie `command/setpoint`; zwei Zonen unabhängig. Beweist nicht: Broker mit Zugangsdaten/ACLs (Aedes erlaubt alles), echtes Apple/Google Home, mDNS, MariaDB (die Datenbank ist hier immer SQLite). Skipt ohne node oder `matter-bridge/node_modules` (`npm ci`). Laufzeit ca. 40 s.
- **In 0.25.0 enthalten:** Behebung der hohen Befunde 1–3 aus dem Codex-Gegenlesen (Rechteausweitung über selbst hergestellte Alleinverwalter-Ausnahme, Zukunftszeitstempel bei Messwerten, OAuth-Körperlimit) sowie Entflechten L2. 4 und 9 (siehe „Anmeldedrosselung und Verwaltungsrechte bei Gleichzeitigkeit“), 5 (MCP-Übersteuerung verlor den Zeitzonenoffset: `schedule.create_override` rechnet `ends_at` und `now` nach naive UTC um, naive Werte gelten als UTC; `start_absence` normalisiert beides am Eingang selbst, die REST-Übersteuerung nimmt kein `ends_at` an; ein aware Wert außerhalb des darstellbaren Bereichs wirft `ValueError`, der MCP-Client sieht dann nur die allgemeine SDK-Fehlermeldung), 6, 7 und 8 (Wiederholstunde der Zeitumstellung, siehe „Zeitplan über echte Zeit“) sind seit 0.26.0 behoben.
- **Anmeldedrosselung und Verwaltungsrechte bei Gleichzeitigkeit (seit 0.26.0, behebt Codex-Befunde 9 und 4):**
  *Anmeldung:* Ein Versuch wird **vor** der Wartezeit gezählt (`login.throttled_attempt`), nicht danach. Je Schlüssel laufen höchstens
  `MAX_PARALLEL_ATTEMPTS` (5) Prüfungen gleichzeitig, jede weitere wird sofort abgewiesen (Anmeldung: dieselbe Antwort wie ein
  Fehlversuch, ohne Passwortprüfung; Passwortwechsel: 429 `too_many_attempts`). Der Schlüssel hängt nur vom **getippten
  Namen** ab, nie davon, ob es das Konto gibt -- sonst verrieten die Wartezeiten die Existenz (`login.throttle_key`). **Unter
  MariaDB ist er ein Hash des Gewichts, das die Kollation der Spalte `user.username` dem Namen gibt** (`WEIGHT_STRING
  … AS CHAR(512)`; das Auffüllen mit Leerzeichen macht die Datenbank selbst, auch in mehrstufigen Gewichten): Zwei Namen
  haben denselben Zähler, wenn die Datenbank sie für denselben Namen hält, auch bei Zeichen, die `utf8mb4_uca1400_ai_ci`
  übergeht oder gleichsetzt (U+034F, Tatweel U+0640, `ø` = `o` und mehr). Unter NO-PAD-Kollationen ist das gröber als der
  Vergleich (Leerzeichen am Ende teilt den Zähler), nie feiner. Die Abfrage liest keine Zeile. Zeichensatz und Kollation
  werden einmal je Datenbank aus `information_schema` gelesen. Bewusste Ausnahme von „keine
  datenbankspezifischen Funktionen“: nur in diesem Dialektzweig; unter SQLite (binärer Vergleich) und wenn die Kollation nicht
  lesbar ist, gilt die Faltung in Python (`login.login_key`). Geprüft mit utf8mb4 (`tests/test_login_throttle_collation.py`);
  ein Latin-1-Schema ist nicht geprüft. Ein deaktiviertes Konto kostet dieselbe
  Passwortprüfung wie ein aktives (kein Zeit-Orakel). Der Nachschlag gibt seine
  Transaktion vor der Wartezeit frei. Bekannt: Wer für einen Namen 5 Anfragen offen hält, lässt die Anmeldung dieses Namens für die
  Dauer abweisen (höchstens 5 s je Runde, danach wieder möglich) -- der Preis gegen unbegrenztes Raten; eine Kontosperre gibt es
  nicht. **Datenbank-Pool:** Die Anmeldung (Passwort und Passkey) hält über keinen `await` hinweg und nach der Rückkehr keine
  Verbindung: Jeder Abschnitt committet selbst (`login.attempt_login`, `web/passkey_views.py`). Vorher blieb die Verbindung bis
  zum Aufräumen der Anfrage nach der Antwort draußen, die nächsten Anmeldungen warteten **blockierend auf der Ereignisschleife**
  (Regelschleife inklusive) auf den Pool -- bei mehr gleichzeitigen Anmeldungen als Pool-Verbindungen stand der Dienst bis zur
  Zeitgrenze und antwortete mit 500; zwei gleichzeitige Anmeldungen eines Kontos blockierten sich an der gesperrten Kontozeile.
  Geprüft: `tests/test_login_pool.py` (ganze Anwendung, Pool mit 2 Verbindungen, 20 Anfragen, beide Datenbanken). **Grenze:**
  Dasselbe Muster haben andere `async`-Endpunkte (die Datenbankarbeit läuft auf der Schleife, der Commit erst nach der Antwort),
  ohne Anmeldung erreichbar die Kiosk-Einlösung `GET /kiosk/{token}`, angemeldet unter anderem die Passwortänderung (hält die
  Verbindung während der Wartezeit); dort nicht geändert und nicht gemessen. Der Zähler bleibt im Prozessspeicher (siehe unten).
  *Verwaltungsrechte:* Zwei Verwaltende, die im selben Moment je den anderen deaktivieren, umgruppieren, ein Recht entziehen oder
  eine Gruppe löschen, würden unter MariaDB beide durchkommen, wenn jede Prüfung den anderen noch sähe, und alle aussperren. Jede solche
  Änderung nimmt jetzt zuerst `administration.lock_guarded_permissions` (die beiden geschützten Rechte-Zeilen in fester Reihenfolge,
  vor dem ersten Schreiben), und die Prüfungen sind sperrende Lesevorgänge (`_locked`): die zweite Änderung wartet und sieht, was die
  erste hinterlassen hat; **jede** Lesung, die in eine solche Entscheidung eingeht, ist eine sperrende (auch „trägt die Zielgruppe das
  Recht noch?" und die bisherigen Mitgliedschaften beim Umgruppieren -- eine einfache Lesung sähe den alten Snapshot). MariaDB mit
  Snapshot-Isolation lehnt statt zu warten mit 1020 ab, ebenso 1205/1213, die Schlüsselfehler 1062 (derselbe Name gleichzeitig
  angelegt) und 1451/1452 (Zielgruppe gleichzeitig gelöscht) und 1305 (die Transaktion ist schon zurückgerollt, der Savepoint der
  Endpunkte existiert nicht mehr; nur mit „SAVEPOINT" in der Meldung -- dieselbe Nummer für eine fehlende Funktion bleibt ein Fehler).
  Das alles gilt an jeder Stelle bis zum Commit: `administration.serialized_change` macht daraus `ConcurrentChange` (409
  `concurrent_change`, „nichts geändert, bitte erneut versuchen"; der Fehler der Datenbank steht im Log). Benutzt wird es von elf
  Endpunkten in `web/ui_api_access.py`: Konto anlegen, aktivieren/deaktivieren, Gruppe wechseln, Passwort setzen, Gruppe
  anlegen/löschen, Gruppenprofil, Gruppenrechte, eigenes Passwort, eigenen und Kiosk-Token widerrufen. Ist die Gruppe nach dem
  Commit weg, antwortet der Endpunkt 404. Gemessen über echte Anfragen (40 Runden je Fall, ON und OFF): dort keine 500 und nie ohne
  Verwalter. *Am Konto* gilt dasselbe für sieben weitere Endpunkte (`web/ui_api_access.py`, `web/ui_api.py`): alle anderen Sitzungen
  beenden, eine Sitzung beenden, Token-Rechte ändern, Token ausstellen, Passkey löschen -- je `serialized_change` (409
  `concurrent_change`), die betroffene Zeile zuerst als sperrende Lesung (`_locked_row`; die zweite Änderung wartet und sieht, was die
  erste hinterließ: beendete Sitzung/gelöschter Passkey 404, widerrufenes Token 409 `token_not_active`; die Rechte eines Tokens
  stehen danach nicht doppelt) -- und **Abmelden**: gegen eine gleichzeitige Änderung derselben Sitzung wird bis zu dreimal neu
  versucht (frischer Snapshot: schon beendet = Erfolg, sonst beendet es selbst), nur bei dauerhaftem Streit 409 „Sie sind noch
  angemeldet“; nie ein Erfolg bei lebender Sitzung. Auch das Auflösen des Cookies (`auth/dependencies._resolve_session`) schreibt
  seinen Zeitstempel (`last_seen_at`) dort, wo eine Kollision behandelt werden kann (neu lesen: beendet = 401), nicht erst im
  Autoflush der nächsten Abfrage. Geprüft: dieselben Szenarien in `tests/test_administration_race_http.py` (zehn Fälle am Konto).
  **Anmeldung gegen Passwort setzen:** `revoke_all_sessions` liest jetzt sperrend (sieht auch eine Sitzung, die nach dem Snapshot
  der Änderung entstand), und die Anmeldung liest die Kontozeile nach der Passwortprüfung gesperrt neu (`login._unchanged_since_the_check`)
  und öffnet die Sitzung nur, wenn Hash und Aktiv-Zustand noch dem entsprechen, wogegen geprüft wurde -- sonst gilt der Versuch als
  fehlgeschlagen (dieselbe Antwort wie ein falsches Passwort). Vorher lebte bei Passwort setzen parallel zur Anmeldung eine
  Sitzung mit dem alten Passwort (gemessen 6 von 6). Geprüft: `tests/test_login_password_state.py` (deterministisch, SQLite und
  MariaDB) und `test_a_login_with_the_old_password_leaves_no_session_...` (echtes Rennen, MariaDB). Die Kontosperre bei Streit
  (Anmeldung mit richtigem Passwort bei gleichzeitiger Passwortänderung) kostet einen erneuten Versuch, nichts weiter.
  Unter SQLite gibt es nur einen Schreiber, dort entfällt die Klausel (gleichzeitige Schreiber scheitern dort weiterhin
  mit „database is locked", ohne dass jemand ausgesperrt wird). Geprüft: `tests/test_administration_race.py` (echte gleichzeitige Transaktionen, nur MariaDB, je mit
  `innodb_snapshot_isolation` ON und OFF; gegenseitiges Aussperren auf vier Wegen, Umgruppieren gegen Entzug/Löschung/Leeren der
  Zielgruppe in beiden Reihenfolgen, zwei Umgruppierungen derselben Person, Fremdschlüssel; ohne die Sperre rot),
  `tests/test_administration_race_http.py` (dieselben und weitere Rennen über die echten Endpunkte: nie 5xx, nie ohne Verwalter,
  keine doppelten Rechte-Zeilen oder Namen; Standard 12 Runden, `THERMOCTL_RACE_ROUNDS` ändert sie), `tests/test_login_throttle.py`.
- **Parametergrenzen (L1, in 0.25.0):** Eine Quelle (`PARAMETERS`) für Raum und globale Standardwerte, gemeinsamer Prüfweg `zone_settings.check_parameter_value`, Test der PI-Constraints gegen die Tabelle, OpenAPI nennt die Bereiche. Das Speichern aller Raumfelder (REST, `/ui-api`) erzwingt dieselben Bereiche wie Einzelwert und MCP (`validate_inherited_parameters`); unveränderte Altwerte außerhalb des Bereichs blockieren es nicht, die Hysterese wird immer geprüft. Grenzfälle: `tests/test_parameter_limits.py`.
- **Anlage:** läuft seit 2026-09-02 scharf mit `thermoctl` und seit 2-3 Wochen im Produktivbetrieb ohne Auffälligkeiten
  (Projektinhaber, 2026-10-18). Phase 2 gilt als abgeschlossen, das Altsystem ist abgelöst. Repository öffentlich
  (AGPL-3.0), Betrieb als Docker-Container und als Home-Assistant-Add-on (eigenes Repository
  `MagicalWig34653/thermoctl-addon`).
- **PI-Erweiterungen (in 0.25.0, standardmäßig aus):** Kp bis 3,00; neue Zonenparameter
  `pi_surplus_decay_factor`, `pi_integral_separation_k`, `pi_feedforward_enabled/_gain/_smoothing_hours` (Vorgaben = bisheriges Verhalten);
  Vorsteuerung liest die Außentemperatur aus `measurement` (Quelle der Einstellung „Außenfühler“) mit dem Plan-Sollwert vor der Sonnenabsenkung;
  Entscheidungsdetails (UI-API, MCP) zeigen I vor/nach, Tastgrad roh/eingefroren und `pi_feedforward_duty`. REST hat keinen Entscheidungs-Endpunkt.
  Die Kp-Schrittprüfung der Datenbank ist neu gefasst (die alte `% 5` lehnte unter SQLite Werte wie 1,15 ab). Nicht an der Anlage gemessen.
- **Migrationskopf:** `5b71f2d0c9e4` (virtueller Fensterkontakt; davor `b7e2d94a16c3` Matter-Funktionen,
  `a4d9c7e2b815`, `e3b7c1d9a452`, `c7e2a9f4d813`, `b5d1f8a3c264`).
- **Inhalt von 0.24.0 gegenüber 0.23.0:** Hysterese bis 0,0001 K (Migration `f7c2a91d4e08`; Raumwert strikt ab 0,0001 K geprüft); PI behält den Integralanteil bei Gates und Neustart; Verbindungsanzeige mit Schreibsperre; Fehler- und Leerzustände; Touch-Ziele am Handy; lesbare deaktivierte Primärknöpfe; Raumseite (Ausfallschalter, Erben erklärt, Raumtechnik eingeklappt). Einzelheiten: `CHANGELOG.md`, Abschnitt 0.24.0.
- **Schaltprotokoll am Handy:** Unter `lg` steht jede Zeile (Befehl, Entscheidung, Absenkung) als Karte statt Tabelle, die Erläuterung ist dort eingeklappt; ab `lg` bleibt alles wie zuvor. Zeilenschlüssel ist Art plus Nummer (die Arten zählen je Tabelle, gleiche Nummern brachen die Liste ab). Test: `browser_tests/test_events_mobile.py`.
- **Browsertests (`browser_tests/`):** 72 Tests (2026-11-22, lokal; im Gesamtlauf 71 grün, 1 unter Last ausgefallen und einzeln grün; laufen nicht in der CI); im Gesamtlauf unter Last fallen einzelne, wechselnde Tests aus, einzeln laufen sie grün. Die Ingress-Tests öffnen die Navigationsgruppe „Geräte“ vor dem Klick.
- **Antwortzeit (0.22.1):** Ursache der zähen Oberfläche war `shadow_run._previous_state`: Je Zone und Zyklus wurde die gesamte
  `shadow_decision`-Historie geladen (Betrieb: ~158 000 Zeilen je Zone, Zyklus ~14 s, die Ereignisschleife stand im Takt von ~45 s still).
  Jetzt vier Index-Einzelzugriffe (Migration `d4a8e1b73c52`), Ergebnis bitgleich zur alten Fassung (Referenztest). Gemessen auf MariaDB,
  10 Zonen mit je 100 000 Zeilen: 5-6 s auf 0,03-0,08 s. Die Raumübersicht (`GET /ui-api/rooms`) aggregiert die Ersatzquelle-Vergleiche in SQL
  und lädt Notbetriebs-Daten einmal je Anfrage (`services/emergency_state.emergency_context`, `shadow_run.actuator_assignments_by_zone`;
  119 auf 28 Statements bei 10 Zonen). Ein Index `(zone_id, measured_at)` auf den Vergleichen brächte bei Daten nur im 7-Tage-Fenster nichts.
  **An der Anlage noch zu bestätigen:** Nach dem Update darf `Ereignisschleife blockiert` im Log nicht mehr erscheinen.
- **Mehrere Fühler je Raum -- bekannte Eigenschaften** (Betrieb: `docs/self-hosting.md`, Abschnitt 8c): Ein Teilausfall meldet keinen
  Notbetrieb, der Mittelwert springt sofort auf die verbleibenden Fühler; festhängende Fühler gehen weiter in den Mittelwert ein; die
  Fenstererkennung über den Temperaturverlauf löst schon bei einem einzelnen Fühler aus (konservativ, auch durch Zugluft). REST
  `POST|PUT /api/v1/zones` lehnt das alte Feld `temperature_source_device_id` mit 422 ab.
- **Messbarkeit (seit 0.22.0):** Anfragedauer (`dauer_ms`, `pool_checked_out`) und eine Messung der Schleifenverzögerung
  gehen ins Log (`thermoctl/observability.py`); der DB-Pool hat feste Werte (`db/engine.py::POOL_OPTIONS`), das Frontend bricht Anfragen nach
  30 s ab. Die Schleifenwarnung hat die Ursache sichtbar gemacht (siehe Antwortzeit oben).
- **Bekannte Folgearbeiten (Antwortzeit), nicht begonnen:** Regelschleife, MQTT-Ingest und Aufräumlauf laufen weiter als synchrone DB-Arbeit
  in `async def` (`services/shadow_loop.py`, `app.py`) und blockieren die Ereignisschleife, solange sie arbeiten; per `asyncio.to_thread` auszulagern ist
  sicherheitsrelevant (Regelkette) und braucht eigene Tests samt Gegenlesen. Dazu: `PUT /ui-api/devices/map/layout` je Verschiebung
  entprellen, die rund 50-60 Asset-Dateien beim Kaltstart bündeln, Statistik-Abfragen in SQL aggregieren, Index auf der Aktion von
  `audit_event`, `/device-commands` (DISTINCT über Raumnamen).
- **Nicht gesehen (Projektinhaber):** Gerätekarte mit drei dichten Fühlern, 409/422-Meldungen der Fühlerzuordnung, Datenflussansicht und
  mobile Ansicht.
- **Prüfstand:** keine Zahlen aus alten Läufen übernommen. Maßgeblich ist ein frischer Lauf (Ruff, mypy, Tests gegen
  SQLite und MariaDB, Alembic vorwärts/rückwärts, Docker-Bau); die Suite liest `THERMOCTL_TEST_DATABASE_URL`.

## HIG-Behebung (Karte 404D31D2, 24.12.2026)

200-%-Schrift (auch Übersichtskacheln und Raumfeld im Verlauf am Handy), Rückfrage bei ungespeicherten Eingaben
(auch Tastenbelegung) und deckende Dialoge sind behoben. Von Lino freigegeben und gebaut: Systemnamen (B2), Rohwerte
als Eingabe (B5), doppelte Wege auf Wochenplan und Verbindungen (B6). Offen: Gerätekarte am Handy (B4) und die
Zuordnungs-Wege (B6).

## Offene Entscheidungen (Projektinhaber)

Entschieden am 2026-10-18 (Projektinhaber), umgesetzt in 0.21.0: Das Gruppenprofil sperrt nichts, allein das Recht
entscheidet (das Profil steuert nur noch Darstellung wie Wortwahl und Wohnungsstart); Phase 2 abgeschlossen und das
Altsystem abgelöst; Audit-Lücken nachgezogen; OAuth-Zustimmung bleibt serverseitig; Rechteeskalation begrenzt
(nur andere verwalten); letzter Inhaber von `group.manage` gesperrt; `audit.read` filtert nach Räumen; das
Schaltprotokoll ist auf 3 Jahre und etwa 2 GiB begrenzt.

Offen:

- **Impressum der öffentlichen Seite** (`site/`, GitHub Pages): bewusst **offen gelassen** (Projektinhaber,
  2026-10-10). Für eine öffentliche Seite aus Deutschland kann ein Impressum nötig sein; es wurde nichts
  erfunden. Die Seite setzt keine Cookies, speichert nichts im Browser und stellt keine Anfragen an Dritte
  (per Test abgesichert, `tests/test_landingpage.py`). Wird eines gewünscht: `impressum.html` und ein
  Fußlink im Generator (`tools/generate_landingpage.py`) ergänzen, `site/` neu erzeugen.
- Das Paket `ghcr.io/magicalwig34653/thermoctl` ist öffentlich (Projektinhaber, 2026-10-10).
- **Automatische Übernahme der Home-Assistant-eigenen MQTT-Broker-Zugangsdaten** ins Add-on ist nicht gebaut
  (`services: ["mqtt:want"]` gewährt nur Zugriff auf die Supervisor-API und füllt `options.json` nicht von selbst).
- **Sicherheitsstand** ([sicherheitsdurchsicht-2026-09-02.md](sicherheitsdurchsicht-2026-09-02.md), Stand 2026-09-04,
  teils überholt): **Weiterhin offen:** der MQTT-Befehlspfad (dokumentiert, im Code nicht erzwingbar -- Frage der
  Broker-Konfiguration), unbegrenzte/unmaskierte Meross-Cloud-Antworten, die HTTP-Netzwerkvorgabe (`0.0.0.0` ohne
  TLS-Erzwingung) und die CSRF-Ausnahme für Login/Logout. Das unbegrenzt wachsende Schaltprotokoll ist mit 0.21.0
  erledigt.

Neu aus der Svelte-Umstellung:

- **Weiteres ohne Audit (Verdacht aus einer groben Suche, nicht Funktion für Funktion geprüft):** das anlagenweite
  Standard-Kartenlayout (`/devices/map/layout/default`), Geräteverbindungen (`connect`, `disconnect`, `regulation`),
  Raum anlegen/ändern/löschen (ob die Domäne protokolliert), REST und MCP (laufen über Domäne und Änderungsprotokoll),
  OAuth-Ausstellung (bewusst nicht je Refresh). Eigene Übersicht und Anordnung sind persönliche Einstellungen.
- **Einrichtung (`/setup`)** als SPA-Seite mit `POST /ui-api/setup` -- derzeit als eigene Seite umgesetzt; Entscheidung
  über die endgültige Form steht aus.
- **Der Fehlversuchszähler der Anmeldung liegt im Prozessspeicher** und gilt je Instanz (mehrere Prozesse bzw. beide
  Instanzen im Verbund zählen getrennt; ein Neustart setzt ihn zurück).
- **Mutationsmessungen (neu gefahren 2026-12-11/12, Karte 9DA046F3):** Überlebende vorher → nachher (cosmic-ray mit
  Operatorfilter der Konfiguration; kein `INCOMPETENT`; Prüfsumme jedes Moduls vor/nach dem Lauf gleich):
  - `authz` 15 → 0 (von 166).
  - `schedule` 794 → 71 (von 3778), alle gleichwertig; 122 echte Lücken mit neuen Tests geschlossen, 602 schon durch
    die ergänzten UI-API-Tests, 4 Endlosschleifen an der Zeitgrenze. Die frühere Angabe „794 → 0“ war falsch (Grenze
    10 s unter der Laufzeit des Testbefehls). Einzelnachweis: `mutation/cosmic-ray-remeasure-2026-12-12.md`.
  - `auth-kiosk` 14 → 0 (von 25): Messung lief gegen die falsche Testdatei (jetzt `test_kiosk_api.py`, `test_csrf.py`);
    der letzte Überlebende (`kiosk.py:82`, CSRF-Token aus dem Formularfeld) ist durch einen Test geschlossen.
  - `auth-sessions` 16 → 2 (von 182), beide gleichwertig: `:76` Schlüsselwort-Marker `*`, `:105` `populate_existing`.
  - `administration` 60 → 24 (von 718), Rest einzeln als gleichwertig begründet: 12 × Schlüsselwort-Marker `*`
    (`Mul`→`Div` ändert nichts), `:283` Zähler `revoked` wird bei `active` nicht gelesen, `:314`/`:504` `limit(1)`→`limit(2)`
    (Ergebnis nur als Wahrheitswert), `:447` `is`→`==` auf einem Enum, `:560` `assert … and …` (nur Typhinweis),
    `:621`/`:631` Sortierschlüssel nur zur Reihenfolge gleicher Rechte (das Ergebnis ist von der Reihenfolge unabhängig; der
    Absturz bei `None` gegen `int` ist durch `test_mixed_plant_wide_and_zone_permissions_can_be_set_together` getötet).
  Neue Tests: Abschnitt „Mutationslücken“ in `tests/test_administration.py`, `test_authz.py`, `test_auth_sessions.py`,
  `test_kiosk_api.py`.
- **Regelkette und übrige `auth-*`** (2026-12-12, gleicher Nachweis): geänderte Zeilen neu gemessen, Rest belegt
  unverändert; Lücken mit Tests geschlossen. `shadow_run`: 304 → 27 von 699, alle gleichwertig (Testbefehl der
  Konfiguration erweitert, Lücken in `tests/test_shadow_run_mutation_gaps.py`).
- **Mutationsläufe ohne gebaute Oberfläche:** Tests, die die SPA brauchen, tragen den Marker `needs_frontend`;
  die betroffenen Konfigurationen schließen ihn aus. Sonst scheitert schon der unveränderte Code mit 503 und
  jeder Mutant gilt als getötet.
- **Praxistest an Sonderfällen:** Passkey-Registrierung mit echtem Authenticator, Ingress-Betrieb unter Home Assistant
  und Touchgeräte (Zuordnungskarte, Wochenplan, Kiosk) sind nicht gesondert abgenommen; die Oberfläche im
  Alltag sieht laut Projektinhaber sehr gut aus.
- **Vorschau-Grenze:** Die Übersicht in der Vorschau eines Kontos rendert Raumkacheln mit den Raumdaten der
  ansehenden Person; Räume, die diese selbst nicht sieht, fehlen dort.
- **`AbsencePanel`** (Abwesenheit) erscheint nur im Mieterprofil, nicht nach Recht (`can_start`); offen, ob angleichen.

## Oberfläche auf Svelte umgestellt (2026-10-17, freigegeben mit 0.18.0)

Die Jinja/HTMX/Bootstrap-Oberfläche ist entfernt (Auftrag des Projektinhabers, „die alte UI rausschmeißen"; Bedingung
„alle Funktionen in der neuen UI" laut zweiter Paritätsprüfung erfüllt, Belege `docs/ui-migration/FUNKTIONSMATRIX.md`).
Seit 0.18.0 freigegeben.

- **Es gibt nur noch die Svelte-SPA** unter `/app` (Quelle `frontend/`, Ausgabe `thermoctl/web/static/app/`, nicht
  eingecheckt), Daten über `/ui-api` (Sitzung, CSRF-Header) und `/kiosk-api` (Kiosk-Cookie). Node für die Oberfläche nur zur Build-Zeit
  (das Endabbild enthält seit 2026-11-29 Node 22 für die optionale Matter-Bridge); CI-Job `frontend` unverändert. Ingress: Asset-Pfade relativ gebaut, der Server setzt den Präfix
  zur Laufzeit ein.
- **Entfernt:** alle Alt-HTML-Seiten und alle Alt-Formular-POSTs (21 `*_views.py`), 52 Templates, Alt-JS,
  `thermoctl.css`, Bootstrap, HTMX, Mermaid, die HTMX-Hilfen in `web/__init__.py` und `web/forms.py`, der Profil-Wächter
  web/guards (Datei entfernt), `/login`-Formular und `POST /logout`. Die Weiterleitungen in `web/legacy_redirects.py` übernehmen jeden
  alten GET-Pfad; ein alter POST antwortet 404/405.
- **Bewusst serverseitig geblieben:** OAuth-Zustimmung `/oauth/consent` (Clickjacking-Schutz, absolute Weiterleitung;
  Vorlage ohne Fremdcode), Passkey-JSON-Routen `/passkey/...`, Kiosk-Einlösung `GET /kiosk/{token}` (setzt das Cookie,
  leitet auf `/app/kiosk`) mit Hinweisseite für ein ungültiges Token, Hinweisseite „Seite veraltet" für server-
  gerenderte POSTs. Gemeinsame Hüllen: `base_plain.html` (eigener kleiner Stil, kein Fremdcode, keine Skripte).
- **Verschobene Funktionen:** `home_notice` (Wohnungshinweis) nach `web/shared/home_notice.py`; die übrigen Helfer standen
  schon in `web/shared/`.
- **Abweichungen gegenüber der Alt-Oberfläche** (Matrix, Zeilen „bewusst anders"): Sollwert −/+ nur im Raumdetail;
  Messquelle in der Zuordnung statt im Raumformular; Zeiträume 24 Std./7/30 Tage statt 24 h/3/7 Tage; Wochenplan per
  Pinsel und Inspektor statt Formular; Löschen mit „Rückgängig" statt Bestätigungsseite; Auswahlfelder statt Ziehen bei der
  Zuordnung; kein Autofill-Login; kein globaler Ladebalken; Sitzungsablauf führt zur Anmeldung. Schaltpunkte und Zeiträume ohne
  Zeiger legt das Formular „Neue Zeit anlegen“ an (`NewTimePanel.svelte`); die Notbetrieb-Aktortabelle zeigt Takt-Phase,
  Taktquelle und Frist, der Sensor-Timeout steht je Raum darüber (`RoomDecisions.svelte`).
- **Entfallen mit der Alt-Oberfläche:** die HTML-Passwortänderung ohne bisheriges Passwort (`/users/{id}/password`);
  eigenes Passwort ändert nur noch `PUT /ui-api/account/password` mit bisherigem Passwort.
- **Tests:** 328 übersprungene Alt-Tests (`legacy-ui`) und weitere reine Alt-Seiten-/Formulartests gelöscht; Wächter
  (`test_ui_profile`, `test_csrf`, `test_navigation`, `test_endpoint_coverage`, `test_smoke_test`) auf die verbleibenden
  Router umgestellt. `browser_tests/` auf Anmeldung/Abmeldung, Ingress-Präfix, Kiosk und OAuth-Zustimmung gekürzt.

## Funktionsumfang und Grenzen je Bereich

Gilt heute; Einzelheiten und Bedienung stehen in `docs/` (u. a. `bedienung.md`, `api.md`, `mcp.md`, `mqtt.md`,
`self-hosting.md`, `glossar.md`).

### Regelung (Hysterese, PI, Schaltschutz)

- **Entscheidung** trifft `decide()` in `thermoctl/domain/control_decision.py` als feste Vorrangkette; jede Entscheidung
  trägt einen Code und eine lesbare Begründung (Grundsatz 5). Vorrang des Sollwerts in `resolved_setpoint()`:
  Betriebsart „Aus" > laufende Übersteuerung > Urlaub > Zeitplan > Frostschutz.
- **Übersteuerung beenden** (`cancel_override`) trifft nur die gerade laufende Zeile (die Rücknahme im Änderungsprotokoll genau die protokollierte); das Sollwertrad übernimmt nur deren Ende, nie das einer abgelaufenen.
- **Befristete Übersteuerung (Sollwertrad, seit 0.26.0):** `remote_control.set_temporary_setpoint` legt eine Übersteuerung
  an, die von selbst endet, und **ersetzt** dabei laufende Übersteuerungen des Raums statt zu stapeln
  (`schedule.cancel_running_overrides`); die der **Abwesenheit** bleiben unberührt und gelten nach Ablauf wieder. Ende nach
  Einstellung (global, Regelvorgaben-Seite: `setting.temporary_setpoint_until_next_switch`, Standard 1 = nächste Schaltung, sonst
  feste Dauer; `temporary_setpoint_minutes`, 5–1440, Standard 120, zugleich **Ersatzfrist** ohne nächste Schaltung -- nie
  unbefristet). Betriebsart „Aus" wird abgelehnt. Audit wie bei `set_setpoint` (`zone_setpoint`, Quelle `system`). Einziger Weg
  derzeit: MQTT `command/temporary_setpoint` (für die Matter-Brücke); `command/setpoint` ändert unverändert die Modus-Temperatur.
  Einstellung nur in der Oberfläche (nicht in REST/MCP; `TEMPORARY_SETPOINT_LIMITS` bewusst außerhalb von `LIMITS`).
  **Bekannte Eigenschaft (Entscheidung des Projektinhabers, 2026-11-21):** Das Rad darf wie jede andere Übersteuerung unter den
  Frostschutz der Zone drehen (Grenzen nur −20 bis 35 °C); die Regelkette hebt das nicht an. Bewusst so gelassen, nicht ablehnen und nicht anheben.
  Gleichzeitige Radbefehle (beide Instanzen im Aktiv-Bereitschafts-Verbund wenden jeden Befehl an) sind abgesichert: Zonenzeile
  zuerst, dann die laufenden Übersteuerungen mit sperrendem Lesen (`FOR UPDATE`); trifft MariaDB mit Snapshot-Isolation dabei
  Fehler 1020, wiederholt `_process_mqtt_message` den Befehl einmal. Geprüft nur unter MariaDB (`tests/test_remote_control_race.py`,
  unter SQLite übersprungen -- dort gibt es keine Zeilensperren). Das Ende ist die nächste Schaltung als echter Zeitpunkt
  (`schedule.next_switch_utc`, siehe unten; in der Wiederholstunde der Zeitumstellung gilt der Plan über echte Zeit); die Ersatzfrist greift nur noch ohne
  Zeitplan, bei fester Dauer und als Absicherung, falls je ein Ende nicht nach „jetzt“ läge.
  Nicht an der Anlage gemessen.
- **Zeitplan über echte Zeit, nächste Schaltung und Zeitumstellung (seit 0.26.0, behebt Codex-Befund 8; Entscheidung des
  Projektinhabers „Plan über echte Zeit führen“):** Der Zeitplan wird nicht gegen die Wanduhr, sondern gegen eine monotone **Plan-Uhr**
  ausgewertet (`time.schedule_clock`; eine Stelle für `_schedule_setpoint` und damit `resolved_setpoint`, für den Modus am Ende von
  `boost` und, über `next_switch_utc`, für die nächste Schaltung). Plan-Uhr = Wanduhr, außer im zweiten Durchlauf der Wiederholstunde
  im Herbst (Europe/Berlin 02:00–03:00 kommt zweimal, `datetime.fold == 1`): dort steht sie auf dem letzten Wanduhrwert des ersten
  Durchlaufs (Berlin 02:59:59,999999; Lord Howe mit 30 Minuten Rücksprung 01:59:59,999999). Folgen: Der Plan-Sollwert springt nie
  zurück; Punkte in der Wiederholstunde feuern nur im ersten Durchlauf; ein Punkt um 03:00 feuert erst, wenn die Wanduhr 03:00
  (Winterzeit) erreicht. Den Umstellungsmoment findet `schedule_clock` per Bisektion in ganzen Sekunden (`zoneinfo` bietet keine
  Übergangstabelle), nur im zweiten Durchlauf (etwa eine Stunde im Jahr); sonst ist es ein `fold`-Test. Zonen ohne Sommerzeit und
  UTC: Plan-Uhr = Wanduhr. `current_point` und `next_point` bleiben reine Wanduhr-/Ringrechnung.
  Die nächste Schaltung ist der früheste echte Zeitpunkt **strikt nach „jetzt“**, zu dem die Plan-Uhr Wochentag und Minute eines
  Zeitplanpunkts erreicht (`schedule.next_switch_utc`, Baustein `time.wall_clock_reached_at`; eine Stelle für `end_of_next_switch`,
  `boost`, Sollwertrad, Sprung, „Als Nächstes“, MQTT-Thema `next_switch` und Vorschau). Liegt ein Punkt in der Wiederholstunde, zählt
  nur seine erste Lesart: Im zweiten Durchlauf bei 02:15 ist ein Punkt um 02:30 erst eine Woche später wieder dran, und im ersten
  Durchlauf feuert ein schon passierter Punkt (02:10) nicht noch einmal; bei mehreren Punkten ist das Ende einer Übersteuerung
  „bis zur nächsten Schaltung“ der nächste Punkt nach der Wiederholstunde. Sichtbare Folge: In der Wiederholstunde bleibt der
  Plan-Sollwert stehen, „Als Nächstes“, Boost, Sollwertrad und Sprung nennen nur Schaltungen, die noch kommen, und die Vorschau
  zeichnet einen Balken je echter Schaltung ohne Rücksprung.
  Ausgefallene Stunde (Frühjahr): ein Punkt in der Lücke gilt ab dem Umstellungsmoment, wie ihn `current_point`/`_schedule_setpoint`
  anwenden; das Ende der Übersteuerung fällt damit auf den Moment, ab dem der Zeitplan den neuen Wert liefert, und in der Vorschau
  beginnt eine Phase in der Lücke im Umstellungsmoment (01:00 UTC).
  Geprüft gegen ein unabhängiges Orakel, das Minute für Minute durch die echte Zeit läuft und die Plan-Uhr als laufendes Maximum der
  Wanduhr seit Wochenbeginn führt (`tests/test_schedule_plan_clock.py`: Europe/Berlin, America/New_York, Europe/London,
  Australia/Lord_Howe, Pacific/Chatham, UTC, Asia/Kolkata; alle Umstellungen 2026 und 2027 in beiden Richtungen; feste Seeds), dazu ein Differenztest gegen die alte Wanduhr-Rechnung (außerhalb des zweiten Durchlaufs unverändert), die Reproduktion
  an der Umstellung (`tests/test_schedule_real_time.py`) und `tests/test_dst_next_switch.py`. Nicht berührt: Regelschleife,
  Hysterese, Vorrangkette von `resolved_setpoint`. **Bekannt, bewusst nicht geändert:** Die Jetzt-Markierung im Tagesverlauf der
  Startseite (`zone_status`, `now_fraction`/Wochentag) zeigt die Wanduhr, nicht die Plan-Uhr, und springt im zweiten Durchlauf mit ihr
  zurück (reine Anzeige, wirkt nicht auf Sollwert oder Schaltung). Nicht an der Anlage gemessen.
- **Hysterese und Mindestschaltdauer** sind Pflicht (Altsystem hatte beides nicht). Ein Ventilschutzlauf, der seinen
  Vorrang mitten im Lauf verliert, hebt die Mindestschaltdauer nicht auf; `tests/test_control_decision_state_table.py` prüft
  die Vorrangkette erschöpfend.
- **PI-Regelung** je Zone optional (nur für Zonen mit gewöhnlichen Schaltaktoren). Invariante: Eine Phase, die unter
  Hysterese begonnen hat, hält deren Mindestdauer, egal wann und wie PI danach übernimmt; eine von PI begonnene Phase
  folgt PI's eigenen, weicheren Mindestdauern. Welcher Regler eine Phase begann, folgt aus der `shadow_decision`-
  Historie. Bei Sensorausfall, Frostschutz, Aus-Modus, Wiederanlauf und (bei gemischten Zonen) offenem Fenster ist PI
  ausgesetzt: der Modulator (Fensterrest, Tastgrad, Haltezeit) beginnt neu, der sichere Anlauf bleibt; die Begründung nennt dann PI's eigene Werte.
  **Der Integralanteil I bleibt dabei erhalten** (eingefroren, nicht integriert; auch bei Neustart und Update, Hysterese-Haltephase eingeschlossen) und
  wird nur auf 0 gesetzt, wenn die Zone mehr als 24 Stunden keine Heizanforderung hatte (`integral_expired_without_heating`, Grund
  `keine_heizaktivitaet_24h`, geprüft in jedem PI-Zyklus aus der `shadow_decision`-Historie; ohne Heizzeile zählt die älteste Zeile als Bezug, eine
  für eine neue Zone ohne Zeile gibt es nichts zu verwerfen). Nur wenn PI für die Zone deaktiviert oder ungeeignet wird, wird I weiterhin gelöscht.
  Ebenfalls erhalten bleibt I bei jedem
  Wechsel des Sollwertkontexts (Zeitplan-Moduswechsel, Beginn/Ende von Übersteuerung, Boost, Urlaub; auch bei anderer Temperatur;
  Modulator und Haltezeit der Phase laufen weiter) und bei einer Zeitlücke (mehr als zwei Zyklen Abstand: `angehalten`, nicht über
  die Lücke integriert, der Modulator beginnt neu; ohne vorherige Auswertung I = 0). Es bleibt die Begrenzung (Anti-Windup). Offen:
  ob der Modulator bei sehr großen Sollwertsprüngen neu starten soll (bewusst nicht, wegen der Haltezeit-Invariante). Nach langem
  Ausfall wirkt der erhaltene I beim Wiederanlauf sofort als Tastgrad (Entscheidung des Eigners, 2026-11-09). PI kann je nach Einstellung mehr Schaltspiele erzeugen.
- **Fenster:** Ein zugeordneter Kontakt entscheidet allein. In Räumen ohne Kontakt kann die ab Werk
  ausgeschaltete Temperatursturz-Erkennung (je Zone) einen **virtuellen Fensterkontakt** melden: Jeder Fühler wird
  als Stufenfunktion gelesen (eine Meldung gilt höchstens 60 min weiter). „Vorher“ ist der Median der fünf Minuten,
  die ein Zeitfenster zurückliegen, „jetzt“ der höchste Wert der letzten 2 min; Sturz = vorher − jetzt, höchstens
  das Doppelte des Abstands zum Stand zwei Fenster zurück. Auslösung ab Vorgabe **0,8 K in 15 min**,
  Plausibilitätsgrenze 6 K, ein Fühler genügt. PWA, MQTT (`window_open_by_temperature`) und Matter zeigen ihn
  **sofort**; für Regelung und Fensteralarm zählt er erst ab der einstellbaren **Abschaltverzögerung (ab Werk
  60 min)** und **nur bei verwertbarer Raumtemperatur**: Fällt sie aus, endet die Wirkung (gemeldet bleibt er),
  mit frischen Werten zählt die Verzögerung weiter ab der Erkennung, die Alarmdauer beginnt neu. Räume nur mit
  Ein/Aus-Aktoren schaltet ein offenes Fenster wie bisher nicht ab (die PWA sagt das dort). Er schließt, sobald ein beteiligter Fühler eine anhaltende Erholung um mindestens 0,3 K bestätigt,
  spätestens nach der einstellbaren **Höchstdauer (ab Werk 120 min, 60–720)**, danach pausiert die Erkennung. Nach
  einer Erholung öffnet er, solange der alte Sturz noch in den Vergleichswerten liegt, nur bei einem neuen Sturz
  seit dem Schließen. Ist die Verzögerung mindestens so lang wie die Höchstdauer, hat er keine Heizungswirkung
  (die PWA warnt). Die Wiederanlaufwartezeit nach dem Schließen gilt für echte Kontakte. **Grenzen:** mildes Wetter
  oder gekipptes Fenster bleiben unter 0,8 K oft unbemerkt; ein springender Fühler (Testfall: 1,0 K für 5 min) löst
  fälschlich aus und braucht ≥ 1,1 K oder keine Erkennung; Zugluft/offene Tür sind nicht unterscheidbar; ab
  Neuzuordnung eines Fühlers braucht es gut 35 min Vorgeschichte. Testverläufe aus echten Daten:
  `tests/window_traces.py` (kein Lüften durch Kontakt bestätigt, nur an der Form erkannt). **Nicht an der echten
  Anlage abgenommen**; ob die Zonen-Option dort gesetzt ist, ist offen (Karte B19ECD32). Nicht in REST, MCP,
  Homebridge (Vorgabe des Eigners); in Home Assistant als Diagnose-Entität. **Offen:** Die Glossarbegriffe
  `fenster-erkennung-temperatursturz`, `fenster-alarm`, `fensterkontakt` und `i-anteil` beschreiben den virtuellen
  Kontakt noch nicht; eine Änderung veröffentlicht die Projektseite und braucht Freigabe.
- **Frostschutz schlägt das offene Fenster** (Regel 3, Code `frostschutz_trotz_fenster_offen`). **Reine
  EIN/AUS-Zonen** (Fußboden, kein selbstregelndes Ventil) schalten wegen eines offenen Fensters nicht ab; gemischte
  Zonen behalten das vorsichtigere Verhalten.
- **Fenster-Alarm** (Meldung, kein Regeleingriff): Fenster länger als 30 min offen und Außentemperatur unter 5 °C;
  fehlende oder veraltete Außentemperatur ergibt „unbekannt", nie Alarm oder Entwarnung. **Festhängender Messwert**
  (Spanne < 0,05 K über 12 h): melden, aber weiterregeln (Entscheidung des Eigners).
- **Urlaubsbetrieb:** eine anlagenweite Absenkung über ein festes Zeitfenster (volle lokale Tage, DST-sicher), je Zone
  mindestens auf deren Frostschutz angehoben. Recht `vacation.manage`; REST und MCP vorhanden.
- **Zeitplan-Vorschau** der nächsten 24 Stunden (`schedule_forecast`) rechnet in UTC-Instanzen über Mitternacht und
  beide Zeitumstellungen; REST und MCP bieten sie noch nicht an (bewusst).
- **Aus dem Wohnbereich:** Abwesenheit (Mieter, nur eigene Räume, über Übersteuerungen geklammert), „Problem melden"
  (Recht `report.create`, geht über die Meldekette, steht im Audit), „Zur nächsten Schaltzeit springen"
  (`jump_to_next_switch`).
- **Bekannte Grenze:** REST, MCP und Kiosk benutzen für „nächste Schaltung vorziehen" weiter `remote_control.boost`,
  das bei laufender Übersteuerung still eine zweite danebenlegt; die Oberfläche verlangt über `jump_to_next_switch`
  eine ausdrückliche Ersetzung. Angleichung wäre eine Vertragsänderung (offen, Folgearbeit).

### Sonnenabsenkung

- Regellogik unverändert (Entscheidung des Eigners: nur sichtbar machen). Die Absenkung prüft **nicht**, ob der Raum
  gerade zu kalt ist; sie bleibt nie unter dem Frostschutz der Zone.
- `shadow_decision.scheduled_setpoint_c` ist der Sollwert **vor** der Absenkung (folgt auch Übersteuerung, Urlaub,
  Abwesenheit, Aus), `solar_setback_k` die angewandte Absenkung (NULL = keine; alte Zeilen bleiben NULL).
- Das Schaltprotokoll führt dritte Eintragsart `absenkung` (`beginn`/`aenderung`/`ende`), **abgeleitet, nicht
  gespeichert**: Aufbewahrung wie `shadow_decision`; am Beginn der Restehistorie kann eine laufende Absenkung als neuer
  „Beginn" erscheinen.
- Der Temperaturverlauf je Zone zeichnet nur, was protokollierte Zeilen belegen (Lücken über 10 min reißen die Kurve,
  unbekannt ≠ „keine Absenkung").

### Notbetrieb bei Sensorausfall

- Für **alle** Zonen automatisch aktiv (`sensor_failure_enabled`, Vorgabe an; bewusste Verhaltensänderung seit 0.11.0).
  Stufen `normal` → `ersatzquelle` → `notbetrieb` → `rueckkehrpruefung` → `normal`; eine Episode endet erst bei
  `normal`. Reine Domänenbausteine (Quellenbewertung, Zustandsautomat, Takt, Aktorplan, Hinweistexte), die
  Schattenlauf **und** Publisher gemeinsam benutzen; scharf gesendet wird nur im Publisher, scharfe Felder werden erst
  nach erfolgreichem Versand fortgeschrieben.
- **Ersatzquelle:** brauchbarer Wandfühler, sonst die **kälteste** um den Ausgleich korrigierte Messung der
  Thermostate der Zone (`korrigiert = roh − Ausgleich`). **Echo-Regel (Bosch BTH-RA):** `local_temperature` gilt erst
  30 min nach dem letzten `remote_temperature`-Sendeversuch als unabhängig. Ohne brauchbare Quelle beginnt der
  Notbetrieb; PI ist in jeder Stufe außer `normal` aus.
- **Takt der Fußbodenkreise:** Festtakt (Vorgabe 10 min an / 20 min aus), wenn die Außentemperatur fehlt, sonst
  Kennlinie nach Außentemperatur (−10 °C 20/10, 0 °C 10/20, 15 °C aus; Wiederanlaufspanne 1 K). Phasen zählen ab
  **erfolgreichem** Versand. Der Takt läuft auch im Modus „Aus" und bei offenem Fenster.
- **Thermostat-Übergabe** genau einmal je zusammenhängendem Notbetrieb und Zuordnung; geht die Zone zwischendurch in die
  Ersatzquelle, wird zurückgestellt und ein späterer Rückfall übergibt erneut (`manual` plus Notsollwert, Vorgabe 20 °C), nur für
  Geräte mit bestätigtem Gerätevertrag (`occupied_heating_setpoint` und `operating_mode` schreibbar); Rückstellung
  des zuletzt **gemeldeten** Vorwerts bei Rückkehr; ein Versuch wird vor dem Versand committet, nie wiederholt.
- **Rückkehr:** mindestens zwei verschiedene Messzeitpunkte und 60 s durchgehend brauchbar, gegen genau eine Quelle.
  Fällt die Ersatzquelle aus, während der Wandfühler geprüft wird, wechselt die Zone sofort in die Rückkehrprüfung:
  Der Takt läuft (Beginn wie immer mit der Aus-Phase), die Übergabe an Thermostate gilt, die Prüfung zählt weiter
  (Karte F4821F93, Python und Rust, `replacement-*` in `contracts/control/directed.json`).
  In der Stufe `ersatzquelle` bekommen selbstregelnde Ventile nur den Sollwert, keine Raumtemperatur (sonst Echo-Regel).
  Für Mindestdauern zählt der **reale** Relaiszustand (Befehlslog); Handschaltungen am Gerät sieht der Befehlslog nicht.
- **Meldung:** je Episode eine Störungsmeldung beim Eintritt und eine Entwarnung bei echter Rückkehr (Zustände mit
  Commit vor dem Versand; bei Absturz lieber doppelt als fehlend). Anzeige auf Start, Wohnungsstart, Kiosk und
  Betriebsseite; REST (`/zones/{id}/emergency-state`, Vorgaben und Zonenprofil) und MCP (`read_emergency_state`,
  `read/set_sensor_failure_*`).
- **Aufbewahrung:** Vergleichs- und Aktorentscheidungszeilen folgen `shadow_decision_retention_days`; Episoden bleiben.
- **Bewusste Entscheidungen:** der Warm-Aus-Punkt beendet eine laufende Ein-Phase nicht vorzeitig (2026-10-03);
  keine Mehrprofilverwaltung (nur das eine anlagenweite Profil ist bearbeitbar, Zonen erben oder wählen vorhandene).
- **Offen:** Abnahme an der echten Anlage (Wandfühler abklemmen, Ersatzquelle, Übergabe `pause` → `manual` am BTH-RA
  beobachten, Rückkehr, Rückstellung, Fußboden über mindestens zwei Taktpaare, Webhook und Entwarnung; Gerätevertrag
  vorher mit frischem Dump prüfen). Die Spalte „Ergebnis" im Schaltprotokoll zeigte bei Notbetrieb-Entscheidungen den
  Rohcode (z. B. `sensorausfall_takt_laeuft`); ob die SPA das übersetzt, ist hier **nicht** nachgeprüft.

### Schattenbetrieb, Freigabe und MQTT-Sendefreigabe (drei Riegel)

- **Schattenbetrieb/Trockenlauf:** Die Regelschleife entscheidet je Zone und Zyklus und protokolliert
  (`shadow_decision`), schaltet aber nur, wenn alle Riegel offen sind. Eine neue Anlage startet im Trockenlauf.
- **Riegel 1 -- `setting.control_armed`** („Freigabe"): geöffnet über `/control/arm` (Recht `control.arm`, bewusst in
  keinem Token-Preset); Rücknahme `control.disarm`.
- **Riegel 2 -- MQTT-Sendefreigabe:** der MQTT-Client trägt einen beim **Prozessstart** gebauten, unabhängigen Riegel
  (`control_armed_at_startup()`); Scharfschalten wirkt dort erst nach einem Neustart. Gilt auch für Meross.
- **Riegel 3 -- Primärrolle:** `cluster.is_leader` (Einzelbetrieb ohne Verbund-Datensatz gilt als primär, fail-open
  nur dort, weil die Suite ihr Schema nicht über Migrationen baut). Geprüft vor **jedem** Sendevorgang
  (`integrations/actuators.py::switching_allowed`).
- Sind alle offen, veröffentlicht der Dienst: Sollwerte an selbstregelnde Thermostatventile, Ein/Aus an gewöhnliche
  Zigbee2MQTT-Aktoren, Sollwert/`system_mode` an Zigbee2MQTT-Thermostate ohne eigene Regelung, Schaltbefehle an
  Meross über eine zwischengespeicherte Cloud-Sitzung (außerhalb jeder DB-Transaktion).
- **Ein gescheiterter Befehl wird jeden scharfen Zyklus erneut versucht** (einmal je Ausfallepisode geloggt;
  der Zwischenspeicher trägt das Ergebnis im Schlüssel). Für Meross gilt stattdessen der Anmelde-Backoff (unten).
- **Schaltprotokoll** (`device_command`, Recht `audit.read`): drei Ergebnisse `executed`/`suppressed`/`failed`
  (kein „verworfen"); Eintrag überlebt Löschen/Umbenennen von Zone oder Gerät (Namens-Momentaufnahme); Aufbewahrung höchstens 3 Jahre (`command_log_retention_days`) und etwa 2 GiB (`command_log_max_mb`, aus der Zeilengröße geschätzt), täglich im Aufbewahrungslauf. Das Recht `audit.read` ist raumbezogen: ohne anlagenweite Vergabe sieht man nur Einträge der eigenen Räume.
- **Anlaufriegel:** `app.state.sending_allowed` liest nur `control_armed`; die Primärrolle wird weiterhin je Sendevorgang
  geprüft.

### Primärrolle und Aktiv-Bereitschafts-Verbund

- Zwei Instanzen teilen eine Datenbank und einen Broker; eine regelt, die andere übernimmt nach
  `setting.cluster_takeover_cycles` (Vorgabe 5) Zyklen Ausfall. Anspruch in `cluster_claim` (nur
  `thermoctl/services/cluster.py`), Wechsel per **einer atomaren `UPDATE`-Anweisung**, Zeit ist die der Datenbank
  (`func.now()`). `try_become_leader` schreibt zuerst und liest danach (SQLite-Sperrverhalten); SQLite läuft im
  WAL-Modus.
- Die Bereitschaft lässt den ganzen Regelzyklus aus (keine Entscheidungen, keine Veröffentlichung), bleibt aber am
  MQTT verbunden und nimmt Messwerte auf; Befehle (z. B. Moduswechsel) werden auf beiden angewandt, nur die
  primäre Instanz bestätigt zurück. Geordnetes Herunterfahren gibt den Anspruch sofort frei. Die Oberfläche zeigt
  „Standby". Direkt nach einem Start steht dort „Primärrolle wird ermittelt", solange der Anspruch einer
  abgestürzten Vorgängerin noch gültig ist.
- **Bekannte Grenze:** eine gleichzeitig auf beiden Instanzen eingehende Brücken-/Störungsmeldung kann zwei
  Webhook-Sendungen auslösen (nicht gelöst). MQTT-Client-Kennungen müssen je Instanz verschieden sein
  (`docs/self-hosting.md`, Abschnitt 6d).
- **Migrationen sind abgesichert:** Datenbank-Sperre vor jedem Alembic-Lauf (`GET_LOCK` bei MariaDB, `flock`
  bei SQLite, Wartezeit `THERMOCTL_MIGRATION_LOCK_TIMEOUT_SECONDS`, Vorgabe 60 s); Anleitungen für Swarm und
  Kubernetes: `docs/docker-swarm.md`, `docs/kubernetes.md`.

### Zuordnungskarte und Ventilbetriebsarten

- **Anordnung der Karte** (Positionen, Ausschnitt, eingeklappte Knoten) liegt je Benutzer auf dem Server (Tabellen
  `map_layout*`, Version gegen Konflikte, nur sichtbare Knoten); ein Administrator mit anlagenweitem `device.manage`
  kann sie als Vorgabe für alle hinterlegen. Der Schalter „technische Werte“ bleibt im Browser; ohne Netz greift der
  `localStorage` als Rückfall. Reine Darstellung, nichts davon beeinflusst die Regelung.
- **Betriebsart je Thermostatventil** (`thermostat_mode`: `controlled` / `self_regulating` / `reading_only`,
  `domain/thermostat_mode.py`): `reading_only` schreibt nur den Istwert (kein Sollwert, kein Ein/Aus, kein Notbetrieb-
  Eintrag, keine Übergabe); `self_regulating` an einem Ventil ohne beschreibbaren Sollwert schreibt gar nichts.
  `swap_device` setzt die neue Zuordnung bewusst auf `controlled`. REST/MCP kennen das Merkmal nicht.
- **Die Betriebsart folgt aus den Linien der Zuordnungskarte** (Zone → Ventil): nur Heizbefehl = `controlled`;
  Sollwert + Raumtemperatur = `self_regulating`; nur Raumtemperatur = `reading_only`; nur Sollwert nur an Geräten ohne
  Istwert-Eingang. Abgelehnt: Sollwert ohne Raumtemperatur (wo es einen Istwert-Eingang gibt), Heizbefehl zusammen mit
  Sollwert/Raumtemperatur, Raumtemperatur in einer Zone ohne Messquelle. Die Regeln liegen in der Domäne
  (`domain/mapping_map.py`: `can_connect`, `lines_for_mode`/`mode_for_lines`), nicht in der Oberfläche. Linie
  entfernen: letzte Linie löst die Zuordnung; `detach_device` schickt dem Gerät **keinen** Ausschaltbefehl.
- **Ein Gerät, eine Zone als Aktor** (Entscheidung des Eigners): ein Gerät, das schon Aktor einer anderen Zone ist,
  nimmt keinen zweiten Heizbefehl; mehrere Aktoren je Zone gehen, eine ODER-Regel gibt es nicht. Gilt nur für **neue**
  Zuordnungen, Bestandsdoppelungen bleiben bearbeit- und lösbar. **Ein Fühler** darf Messquelle mehrerer Zonen, ein
  Kontakt Fensterkontakt mehrerer Zonen sein.
- **Mehrere Eingabefühler je Zone** (Tabelle `zone_temperature_source`, `ZoneTemperatureSource`; die Spalte
  `zone.temperature_source_device_id` gibt es nicht mehr): Der Raum-Istwert ist der **Mittelwert der brauchbaren
  Fühler** (`domain/room_temperature.py`, gebildet in `services/ingest.py::advance_zone_state`; Mindestzahl 1, `measured_at`
  = jüngster Zeitpunkt der brauchbaren, keine Glättung, bei genau einem Fühler wie zuvor). Nur **reine Fühler** sind
  zulässig; Thermostate (Fähigkeit `thermostat`, z. B. BTH-RA) werden abgelehnt, weil ihr Wert der eingespeiste Echo wäre.
  **Festhängend** wird je Fühler gemeldet (der Fühler zählt weiter mit). **Fenstererkennung per Temperatursturz** wertet
  jeden Fühler mit eigener Historie einzeln aus, einer genügt; es gibt keinen Mittelwertverlauf. **Rückkehrprüfung** des
  Notbetriebs: ein rückwärts springendes `measured_at` wird nicht ein zweites Mal gezählt (`shadow_run._apply_sensor_failure`).
  Episoden führen bei mehreren Fühlern die Namen kommagetrennt, `source_device_id` ist dann NULL. Der Messwert-Ausgleich
  gilt einmal je Zone auf den Mittelwert. Schnittstellen: UI-API `POST/DELETE /zones/{id}/devices/sources[/{device_id}]`,
  REST `temperature_source_device_ids` (Liste ersetzt, `null` = unverändert). Downgrade der Migration behält je Zone nur
  den ersten Fühler. **Nicht an der echten Anlage abgenommen.**
- **Restlücke:** zwei gleichzeitige Zuordnungen desselben Geräts zu zwei Zonen sind ohne DB-Constraint nicht ganz
  auszuschließen (Zeilensperre `SELECT ... FOR UPDATE`, unter MariaDB von Hand geprüft: keine zweite Zeile, aber DB-
  Fehler 1020 statt sauberer Meldung; SQLite sperrt keine Zeilen, dort ungeprüft).
- Zwischen zwei Geräten gibt es nur einen Entwurf (nicht gespeichert, Server antwortet 422); Luftfeuchte, Anwesenheit,
  Helligkeit haben keinen Zonen-Eingang. Die Datenfluss-Ansicht (`domain/data_flow.py`) entscheidet allein über
  `thermostat_mode`. **Nicht an der echten Anlage ausprobiert:** Karte auf Handy/Touch, Datenfluss bei vielen Aktoren,
  `reading_only` an einem echten Ventil.

### Meross

- **Netzfehler bei der Anmeldung** (DNS, Timeout, `OSError`) werden wie eine Ablehnung behandelt (kein Transport, der Zyklus läuft weiter,
  Backoff eine Minute, nicht eskalierend). Vorher stoppte ein solcher Fehler vor `cycle()` die Regelung aller Zonen (Vorfall 2026-11-09).
  Offen: `meross_discovery` ohne Backoff bei Netzfehlern; der MQTT-Zustandsversand in `publishing.py` hat kein eigenes `try` (ein Fehler
  erreicht nur die äußere Schleife).
- Schaltbefehle an Meross-Steckdosen (Fußbodenkreise, mss710) über die Cloud; Konto unter „Verbindungen“.
- **Anmeldung mit Backoff** im `MerossSessionCache` (exponentiell ab 1 min, gedeckelt bei 30 min; dauerhaft falsche
  Zugangsdaten springen sofort auf den Deckel). Ein gescheiterter Befehl verwirft die Sitzung nur noch, wenn der
  Broker sie ablehnt; Geräteabgleich und Schalten teilen eine Sitzung (etwa vier Anmeldungen am Tag). Der
  Ablehnungsgrund der Cloud erscheint im Schaltprotokoll.
- **Entschieden:** kein Sitzungstoken in der Datenbank (einem Passwort gleichwertig); `SESSION_TTL` bleibt 6 Stunden
  (Meross dokumentiert keine Lebensdauer). Meross-Antworten sind nicht maskiert/begrenzt (offener Sicherheitspunkt, s. o.).

### Zigbee2MQTT und Homebridge

- **Zigbee2MQTT:** Geräte und Messwerte per MQTT; Thermostate (Bosch BTH-RA) mit Echo-Regel und Übergabevertrag, EIN/AUS-
  Aktoren, Fensterkontakte, Außentemperatur-Quelle (genau eine für die Anlage, wie ein Zonensensor auf Alter/Ausfall
  geprüft).
- **Homebridge** (`docs/homebridge.md`): keine eigene Integration, `mqtt-thing`-Blöcke gegen dieselben Topics wie Home
  Assistant; `/interfaces` erzeugt den Block je sichtbarer Zone (Topics aus `states_topics`/`command_topics`, **nie**
  Zugangsdaten), Wächtertests halten Doku und Topic-Vertrag zusammen. `heatingCoolingStateValues` trägt thermoctls
  Vokabular (`off`/`manual`/`auto`); die Ist-Zustands-`apply`-Funktion nutzt `message.toString()`; die Temperatur
  bildet eine leere Nutzlast auf `undefined` ab (Zone ohne Messwert).

### MQTT und Home Assistant

- Optionale Integration per MQTT (Discovery, Zustände, Befehle), **keine** Voraussetzung. Zustände werden nur von der
  primären Instanz veröffentlicht. Entitäten u. a.: Außentemperatur, `state/window_open_by_temperature`,
  `state/override_active`, Befehl `command/cancel_override`, Befehl `command/temporary_setpoint` (nur für Brücken, nicht in der
  Discovery); nach einem von der Domäne **abgelehnten** Befehl geht der unveränderte Zustand zurück (nur die primäre Instanz),
  der Zustand nach einem Befehl wird mit frischem Zeitpunkt gemeldet; Störungen getrennt pro Art (`sensor:`, `fenster:`,
  `notbetrieb:`-Schlüssel). Wer den Webhook stilllegt, verliert den Problemsensor in Home Assistant nicht.
- **Schalter je Raum** (`zone.fault_notifications_enabled`, Vorgabe an, Recht `zone.manage`; UI, REST, MCP `set_fault_notifications`): unterdrückt nur die
  Webhook-Zustellung der Störungsmeldungen des Raums (Sensor, Notbetrieb samt Entwarnung, festhängender Messwert, Fenster-Alarm, Schaltbefehl);
  Anzeige und Audit (`suppressed`) bleiben, Home Assistant wird nicht berührt (Notbetrieb und Schaltbefehl gehen ohnehin nicht dorthin). Auflösung Meldung → Räume in `services/notice_routing.py`, fail-open (nicht auffindbar =
  zustellen); Gerät in mehreren Räumen: nur unterdrückt, wenn alle abgeschaltet sind. Mitten in einer Episode umgelegt: jede Meldung wird einzeln
  zum Versandzeitpunkt entschieden (Entwarnung ohne Störungsmeldung oder umgekehrt möglich, ohne Merker). Noch nicht an der Anlage abgenommen.
- Sechs Meldungsarten sind anlagenweit einzeln abschaltbar (Sensorstörung, Brücke/Broker weg, Schaltbefehl
  gescheitert, festhängender Messwert, Fenster-Alarm, Mieter-Problemmeldung), ab Werk an. Der Testknopf („send_test")
  schickt eine gekennzeichnete Meldung über denselben Weg (Abstand 10 s) und zeigt den Zustellzustand; das Audit
  unterscheidet `sent` und `suppressed`.

### REST, MCP und OAuth

- **REST** `/api/v1/...` mit Bearer-Token (Presets Read-only/Read-write/Mieter, `control.arm` in keinem, `control.disarm` für
  `force_dry_run`); jeder Endpunkt steht in `docs/api.md` (Wächtertest). **MCP** (Werkzeuge in `docs/mcp.md`, Zahl per
  Test geprüft) per stdio oder HTTP (`THERMOCTL_MCP_MODE` = `off` Vorgabe / `path` / `port`, `MCP_PATH`, `MCP_PORT`,
  `PUBLIC_URL`, `MCP_PUBLIC_URL`; Start bricht bei Fehlkonfiguration ab).
- **OAuth** am MCP (Registrierung, `/authorize`, Zustimmung `/oauth/consent`, `/token`, `/revoke`): Zugriffs-Token 1 h,
  Refresh 30 Tage rotierend, Wiederverwendung sperrt die Familie; OAuth-Token gelten nur am MCP (REST: 401).
- Neues zu Fenster/Außenwert/Zeitplan-Vorschau erscheint bewusst nicht in REST/MCP (s. o.); Schaltprotokoll und Fenster-
  Parameter liegen in eigenen Grenzen (`WINDOW_ALARM_LIMITS`, `WINDOW_TEMP_DROP_LIMITS`), nicht im gemeinsamen `LIMITS`.
- Login: Authentifizierung ist Pflicht; geschützte Seiten leiten Browser auf `/login?return_to=…` (nur sicherer eigener
  Pfad, `safe_return_to`); `/api/` und `/mcp` antworten 401. Passkeys: hinter Ingress nur mit Hostnamen
  (`passkey_rp_id`/`passkey_origin`), reiner IP-Zugriff funktioniert grundsätzlich nicht (WebAuthn).

### Kiosk

- Ein Wandtablett nutzt eine Token-Einlösung `GET /kiosk/{token}` (Cookie, Weiterleitung auf `/app/kiosk`) und die
  Daten über `/kiosk-api`. Ansichten **Tafel** (scrollend, ab 600 px) und **Panel** (480×480, 2×N-Kacheln mit
  Zustandspunkt, Detailebene mit Sollwert, „Nächste Schaltung vorziehen", „Übersteuerung aufheben", Rückkehr nach 45 s).
  Die Wahl wird im Cookie `thermoctl_kiosk_ansicht` gemerkt (kein Einfluss auf Rechte).
- Kiosk-Token tragen `KIOSK_CONTROL_PERMISSIONS` (inkl. `override.cancel`); vor der Ergänzung ausgestellte Token
  brauchen eine erneute Ausstellung. Doppeltipp auf „Sollwert anheben" darf nicht zu einem falschen Endwert führen
  (Sperre während der Anfrage). Quelltextverweis (AGPL § 13) bleibt sichtbar.
- Ein **Praxistest** auf Touchgeräten und echten Wandtabletts steht aus.

### Betrieb: Docker, Add-on, Ingress

- Ein Container (Python, FastAPI; Node für die Oberfläche nur in einer Build-Stufe; das Endabbild enthält seit 2026-11-29 Node 22 nur als Laufzeit der optionalen Matter-Bridge). Das Abbild startet als root und
  gibt Rechte über `setpriv` an den Benutzer `thermoctl` ab (der Supervisor legt `/data/options.json` als root:root
  an); mit `user:` in compose bleibt es unprivilegiert. Mehrarchitektur `linux/amd64` und `linux/arm64`
  (`armv7` nicht). `/healthz` ist direkt erreichbar.
- **Add-on:** flaches Optionsschema (`secret_key`, `log_*`, `database_*`, `mqtt_*`, `meross_*`, `notify_webhook*`,
  `matter_bridge`/`matter_port`, `mcp_*`/`public_url`, `passkey_*`, dazu ein freies Feld `env` für weitere Variablen;
  Reihenfolge: eigene Felder, `env`, gesetzte Umgebungsvariable gewinnt). Übersetzung in `docker/thermoctl_optionen.py`
  (`ABGEBILDETE_FELDER`/`BEWUSST_AUSGELASSEN`, gegen `Settings.model_fields` gewächtert); Rückrichtung
  `tools/env_to_addon.py`. `panel_admin: false`. Ab 0.27.0 lauscht der Container direkt am Host
  (Web 8000, optionaler MCP-Listener auf `mcp_port`).
- **Ingress:** der Präfix gilt **pro Anfrage** (Middleware `resolve_root_path`): nur wenn `X-Ingress-Path` exakt dem beim
  Start vom Supervisor erfragten Wert entspricht. Sitzungscookies folgen dem Präfix (`web/urls.py::cookie_path`). Ingress
  und direkter Reverse-Proxy-Zugang laufen gleichzeitig aus demselben Prozess.
- **Releases:** erst nach beiden Repositories fertig (Hauptrepo: Merge, Tag, Release, CI grün, `docker.yml`; Add-on:
  `version`, Changelog, `DOCS.md`, `pruefe-konfiguration.py`) -- Regel in `CLAUDE.md`. CI-Job `docker-build` baut das
  Abbild schon vor dem Merge; veröffentlicht wird nur durch `docker.yml` (Push auf `main` und `v*`-Tag, `latest` nur aus Tag).

### Datenbanken (SQLite, MariaDB) und Retention

- Datenbankagnostisch: kein ENUM/SET, keine JSON-Spalten; Wertemengen als CHECK-Constraints, Schema nur per
  Alembic. Die Anlage läuft auf **MariaDB**; SQLite ist Standard/Entwicklung. SQLAlchemy ist auf `<2.1` gepinnt
  (Umstieg offen).
- Die Testsuite baut ihr Schema über `create_all()`; was von Zeilen aus Migrationen abhängt (z. B. `cluster_claim`),
  braucht einen Test über `alembic upgrade head` (`tests/test_migrations.py`).
- **Retention** (`services/retention.py`): `shadow_decision_retention_days` Vorgabe **365**, `measurement_retention_days`
  Vorgabe 30; Vergleichszeilen und Aktorentscheidungen folgen der Entscheidungsfrist; das Schaltprotokoll hat Zeit- und Größengrenze (siehe oben). Das Lese-vor-Schreiben-Muster in `services/retention.py` kann unter SQLite selten einen
  Sperrfehler eines einzelnen Zyklus verursachen (bekannt, kein stiller Datenfehler).
- Die Übersicht liest je Zone die jüngste Entscheidung über `domain/zones.py::latest_decisions_by_zone` (gruppierte
  `MAX()`-Abfragen, Kosten proportional zur Zonenzahl) und `BulkSetpointContext` statt N+1; `next_switch` wird je Zone
  einzeln gerechnet (bewusst, einzige Stelle dieser Rechnung).

## Als Nächstes

1. **Notbetrieb abnehmen** (Plan Abschnitt 4; Wandfühler abklemmen, Ersatzquelle, Übergabe, Rückkehr).
2. Offene Entscheidungen oben (Fehlversuchszähler, Einrichtungsseite, Audit-Verdachtsliste, `AbsencePanel`) entscheiden.
