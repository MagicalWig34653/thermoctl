# CLAUDE.md

Arbeitsanweisung für Claude Code in diesem Repository.

## Was das hier ist

`thermoctl` ist eine eigenständige, self-hostbare Heizungssteuerung: sensorbasierte
Raumregelung mit Zeitplänen, konfiguriert über eine Weboberfläche, ansprechbar zusätzlich
über REST-API und MCP-Server.

**Das Projekt ist ein Neubau, kein Refactoring.** Es ersetzt vier gewachsene Python-Skripte
und eine PHP-Oberfläche aus zwei anderen Projekten. Rahmenentwurf, die Spezifikationen und
Implementierungspläne der einzelnen Teilprojekte, die Bestandsaufnahme des abzulösenden
Altsystems (Services, vollständiges Ist-Schema, MQTT-Topic-Vertrag, bekannte Defekte) sowie
die Sammlung ohne Rückfrage getroffener Entscheidungen samt Begründung liegen **nicht** in
diesem Repository — sie dokumentieren den Bauprozess und ein fremdes, reales System und
bleiben deshalb lokal. Wer eine dort getroffene Entscheidung anders will, ändert sie im
Code bzw. an der Stelle, an der sie wirkt — sie sind nirgends in Stein gemeißelt.

- [`docs/technisches_konzept.md`](docs/technisches_konzept.md) — **unverbindlich.** Fachliches
  Zielbild für Bedienung und Gerätetypen aus anderem Kontext. Setzt Home Assistant als
  Einstiegspunkt voraus, was hier ausdrücklich verworfen wurde (siehe „Technischer Rahmen"
  unten). Bei Widerspruch gilt der technische Rahmen dieser Datei. Vier Punkte daraus wurden
  übernommen, dokumentiert an den jeweiligen Stellen im Quelltext.

## Stand

**Der aktuelle Stand steht in [`docs/STATUS.md`](docs/STATUS.md). Diese Datei zuerst lesen.**
Sie sagt ausschließlich, was *jetzt* gilt — kein Verlauf, keine Chronik, wie es dazu kam.
Grund dafür: Die Datei war einmal auf über tausend Zeilen gewachsen und enthielt
gleichzeitig aktuelle und längst widerlegte Aussagen; ein Freigabe-Review konnte vier davon
namentlich widerlegen. **Neues gehört oben in `STATUS.md`; was durch Neueres ersetzt ist,
wird herausgenommen statt daneben stehen zu bleiben.**
Sie sagt, welches Teilprojekt läuft, was zuletzt fertig wurde und was als Nächstes ansteht.

Git allein reicht dafür nicht: Commits sagen, was getan wurde, aber nicht, was als Nächstes
dran ist und warum. `STATUS.md` wird deshalb **im selben Commit** wie die Änderung
nachgezogen, die sie beschreibt — nicht hinterher, sonst verfällt sie.

## Technischer Rahmen (entschieden, nicht neu verhandeln)

| | |
|---|---|
| Backend | Python, FastAPI |
| Persistenz | SQLAlchemy + Alembic |
| Datenbank | Nutzerwahl beim Setup: SQLite (Standard) oder MariaDB |
| Frontend | Svelte 5 + TypeScript, shadcn-svelte/Bits UI, Tailwind; gebaut mit Vite (Node/npm zur Build-Zeit; das Endabbild enthält seit 2026-11-29 zusätzlich Node als Laufzeit der optionalen Matter-Bridge, siehe unten), Quelle `frontend/`, Ausgabe als statische Dateien nach `thermoctl/web/static/app/`, ausgeliefert vom Python-Container (siehe Änderung 2026-10-15 unten) |
| Schnittstellen | Drei dünne Adapter über gemeinsamer Domänenlogik: Weboberfläche (Svelte-SPA unter `/app` gegen den Session-JSON-Vertrag `/ui-api`, dazu `/kiosk-api` für das Wandtablett mit eigenem Cookie), REST-API, MCP-Server |
| Betrieb | Eigener Docker-Container |
| Home Assistant | Optionale Integration per MQTT, **keine** Voraussetzung |

**Geändert am 2026-10-15 (Entscheidung des Projektinhabers):** Die Festlegung „Jinja-Templates,
HTMX, Bootstrap — server-gerendert, kein Build-Schritt, kein npm" ist überholt. Die komplette
Weboberfläche wird mit Svelte 5 + TypeScript, shadcn-svelte/Bits UI und Tailwind (Vite) neu
gebaut. Es bleibt bei einem Container: Node läuft nur in einer Build-Stufe von
`docker/Dockerfile` und in der CI (`npm ci`, `npm run check`, `npm test`, `npm run build`); das
Endabbild enthält kein Node. Folgen: Das „kein npm" gilt nicht mehr; die
Abhängigkeiten stehen mit Version und Lizenz in `frontend/HERKUNFT.md`. Alles andere in der
Tabelle bleibt unverändert.

**Geändert am 2026-11-29 (Entscheidung des Projektinhabers):** „Das Endabbild enthält kein Node"
gilt nicht mehr. Die optionale Matter-Bridge (`matter-bridge/`, Node-Dienst, spricht nur per
MQTT mit thermoctl) ist ein Feature von thermoctl und kein gesonderter Container: Das bestehende
Abbild enthält Node 22 als Laufzeit und die Bridge unter `/opt/matter-bridge`. Sie startet nur
mit `THERMOCTL_MATTER_BRIDGE=on` (Standard aus); ein Absturz der Bridge stoppt thermoctl nicht.
Das Abbild wird dadurch größer; es gibt kein eigenes Abbild und kein eigenes Paket. Die
Node-Abhängigkeiten der Bridge stehen in `matter-bridge/HERKUNFT.md`.

**Umgesetzt am 2026-10-17:** Die Jinja/HTMX/Bootstrap-Oberfläche ist entfernt. Es gibt nur noch die
Svelte-SPA (`/app`, Daten über `/ui-api`, Kiosk über `/kiosk-api`). Serverseitig gerendert bleiben
bewusst nur die OAuth-Zustimmung (`/oauth/consent`, Clickjacking-Schutz und absolute Weiterleitung),
die Kiosk-Einlösung (`GET /kiosk/{token}`, setzt das Cookie) samt Hinweisseite für ein ungültiges
Token und die Hinweisseite „Seite veraltet"; die alten GET-Pfade leiten auf die SPA um
(`thermoctl/web/legacy_redirects.py`). Stand und Abweichungen: `docs/STATUS.md`.

Begründungen und verworfene Alternativen zu diesen Entscheidungen sind nicht Teil dieses
Repositories. Wenn eine dieser Entscheidungen im Weg steht, das ansprechen — nicht
stillschweigend anders bauen.

## Grundsätze

1. **Nichts hart verdrahtet.** Keine Geräte-IDs, Raumnamen, Broker-Adressen oder Zugangsdaten
   im Quelltext. Alles kommt aus Konfiguration oder Datenbank. Das ist der Hauptgrund für
   den Neubau — nicht ein Detail.
2. **Keine Secrets im Repo.** Auch nicht als Fallback-Wert, auch nicht in Beispielen, auch
   nicht zu Debug-Zwecken in Logs. Das Repo soll veröffentlichbar sein. Zugangsdaten des
   Altsystems wurden bewusst nicht übernommen.
3. **Datenbankagnostisch.** Kein `ENUM`, kein `SET`, keine JSON-Spalten als Datenmodell,
   keine datenbankspezifischen Funktionen. Jede Schemaänderung als Alembic-Migration.
   **Eine Migration darf nur ergänzen (N−1-Regel).** Spalten oder Tabellen entfernen,
   umbenennen oder verengen kommt frühestens ein Release später (Expand/Contract), denn
   nach einem Rückfall muss die Vorgängerversion auf der schon migrierten Datenbank laufen.
   Der CI-Job `vorgaenger` prüft das gegen SQLite und MariaDB. Geht es ausnahmsweise nicht
   anders, steht in der Migration `n_minus_1_ausnahme = "Begründung"`; der Job meldet sie
   dann statt rot zu werden, und der Rückfall für diese Freigabe geht nur per Datenpunkt.
   Eine solche Ausnahme macht den Job bis zur nächsten Freigabe blind für weitere
   Verstöße; Migrationen in diesem Fenster deshalb von Hand auf die Regel prüfen
   (`tools/vorgaenger_pruefung.py`, `docs/STATUS.md`).
4. **Authentifizierung ist verpflichtend.** Im Altsystem war fehlende Auth eine akzeptierte
   Heimnetz-Eigenschaft. Hier ausdrücklich nicht mehr.
5. **Debuggbarkeit ist ein Ziel, kein Nebenprodukt.** Strukturiertes Logging, nachvollziehbare
   Regelentscheidungen (warum wurde geschaltet oder nicht), aussagekräftige Fehlermeldungen.
6. **Domänenlogik gehört nicht in Adapter.** Eine Regel wird einmal implementiert und von
   UI, API und MCP gleichermaßen benutzt.
7. **Sicherheitsrelevant, weil physisch.** Der Dienst steuert eine echte Heizung. Fehler in
   der Regellogik haben reale Folgen. Änderungen daran besonders sorgfältig prüfen.

## Beim Umstieg zu beachten

Der Wechsel läuft als Parallelbetrieb: `thermoctl` entscheidet erst im Schattenbetrieb ohne
zu schalten, wird gegen das Altsystem verglichen, und erst dann scharf geschaltet — mit dem
Altsystem als Rückfallebene. Solange das nicht abgeschlossen ist, darf nichts am Altsystem
abgeschaltet oder gelöscht werden.

Zwei Defekte des Altsystems ausdrücklich **nicht** übernehmen:
- Die Regelschleife dort hat **keine Hysterese** (`if ist < soll: an, sonst aus`) und schaltet
  am Sollwert in jedem Zyklus um. `thermoctl` braucht Hysterese und Mindestschaltdauer.
- Zeitpläne liegen dort als positionell interpretierter JSON-Blob mit acht Slots. Hier werden
  sie als echte Zeilen modelliert.

## Arbeitsweise

Verbindlich für alle Sessions.

**Aufgaben gehen an Agents, nicht an die Hauptsession. Das ist eine Bedingung, keine
Empfehlung.** Grobe Zielverteilung: rund 60 % an Codex, der Rest an Claude-Code-Agents.
Codex bekommt scharf umrissene, testbare Einheiten — Modelle, Migrationen, CRUD,
Templates, Workflows. In der Hauptsession bleiben **nur** diese vier Dinge:

1. Auth- und Berechtigungslogik,
2. das Zusammenführen von Zweigen und das Auflösen von Sammeldateien,
3. das Gegenlesen von Sicherheitsrelevantem (Grundsatz 7),
4. das Zerlegen der Arbeit in Aufträge und das Verteilen.

**Alles andere wird verteilt, auch wenn es schneller ginge, es selbst zu tippen.** Genau
dieser Gedanke ist der Grund, warum die Regel überhaupt hier steht: Er kommt bei jeder
einzelnen Aufgabe, er stimmt bei jeder einzelnen Aufgabe, und in Summe landet trotzdem
das ganze Teilprojekt in einer Sitzung. Zweimal ist das passiert — zuletzt bei der
Meross-Anbindung in 0.3.0, die vollständig in der Hauptsession entstand und deren
Kreuzreview deshalb nachträglich beauftragt werden musste.

Prüffrage vor jeder Änderung an einer Quelldatei: **Steht diese Datei unter den vier
Punkten oben?** Wenn nein, gehört die Änderung in einen Auftrag, nicht in die
Hauptsession. Eine Ausnahme wird angesagt und begründet, nicht stillschweigend genommen.

**Modelle:** Claude-Agents laufen auf Sonnet, Codex auf seinem Standardmodell. **Opus nur nach
ausdrücklicher Genehmigung des Nutzers** — vorher fragen, nicht danach.

**Review kreuzweise.** Wer implementiert hat, reviewt nicht. Codex-Arbeit prüft ein
Claude-Agent und umgekehrt. Sicherheitsrelevantes (Auth, Rechteprüfung, Regellogik) wird
zusätzlich in der Hauptsession gegengelesen — Grundsatz 7.

**Jedes Review führt die Testsuite selbst aus** und berichtet das Ergebnis — gegen beide
Datenbanken, dazu Ruff und mypy. Der Bericht des Umsetzenden ist eine unbelegte Behauptung,
bis sie jemand unabhängig nachvollzogen hat. (Früher galt hier das Gegenteil, aus
Sparsamkeit: Der Umsetzende habe die Tests ja schon ausgeführt. Die Folge war, dass niemand
unabhängig prüfte.)

**Ein Worktree je Aufgabe**, eigener Branch, Merge nach bestandenem Review.

**Jede abgeschlossene Änderung wird committet**, zusammen mit dem nachgezogenen `STATUS.md`
und den Haken im Implementierungsplan. Keine Sammelcommits über mehrere Aufgaben.

**Die CI muss grün sein**, bevor etwas nach `main` geht: Ruff, Typprüfung, Tests gegen SQLite
**und** MariaDB, Alembic vorwärts und rückwärts, Docker-Image-Build, Testabdeckung über der
Mindestschwelle. Seit 2026-12-26 läuft das in drei Stufen (`tools/test_level.py`, `docs/entscheidungen.md`):
Doku nur kurzer Check, eine Änderung aus der dortigen Liste harmloser Bereiche nur deren Tests, alles andere
voll (auch nachts und vor jeder Freigabe). Maßgeblich ist der Check `test-scope (docs|small|full)`.

**Zu jeder Freigabe gehört das Add-on-Repository.** `thermoctl` wird an zwei Orten
ausgeliefert: als eigener Container und als Home-Assistant-Add-on. Das Add-on liegt in
einem **eigenen** Repository (`MagicalWig34653/thermoctl-addon`) und zeigt über
`thermoctl/config.yaml` auf eine feste Versionsnummer des ghcr.io-Abbilds. Solange die
dort nicht nachgezogen ist, installiert jeder Add-on-Betreiber weiterhin die alte
Fassung — die Freigabe im Hauptrepository erreicht ihn schlicht nicht.

Ein Release ist deshalb erst abgeschlossen, wenn **beide** Repositories stehen:

1. hier: vor dem Tag prüfen, ob es seit der letzten Freigabe eine Migration gibt; sonst
   eine leere Markierungsmigration anlegen (nur `pass` in `upgrade`/`downgrade`,
   N−1-verträglich). Die Rückfallbasis erkennt Freigaben nur an ihrem Alembic-Head; teilt
   eine Freigabe ihn mit der vorigen, vermerkt ein Sprung über sie hinweg einen Rückfall,
   den Expand/Contract nicht deckt. `docker.yml` hält einen solchen Tag vor dem Bau an
   (`tools/freigabe_pruefung.py`). Dann `main` gemergt, `v*`-Tag gesetzt und gepusht,
   GitHub-Release erstellt, CI grün
   (der Tag löst in der CI den vollen Lauf und danach `docker.yml` aus, das das Abbild samt `latest` nach ghcr.io schiebt —
   das Add-on kann erst danach darauf zeigen); danach `ROLLBACK_BASE_REVISION` in
   `thermoctl/db/schema_state.py` auf den Alembic-Head des neuen Tags setzen, sonst wird
   der CI-Job `vorgaenger` beim nächsten Commit rot (`docs/STATUS.md`, Rückfall);
   Das Nachziehen im Add-on-Repository beginnt automatisch (`.github/workflows/addon.yml`,
   Pull-Request nach erfolgreichem `CI`-Lauf des Tags); der Mensch ersetzt darin „PRÜFEN“ und merged.
   Die Freigabe ist erst fertig, wenn das Add-on dieselbe Version hat; ohne `ADDON_TOKEN` ist der Lauf rot.
2. dort: `version` in `thermoctl/config.yaml` auf dieselbe Nummer, ein Abschnitt im
   Add-on-`CHANGELOG.md` (was in der Anwendung neu ist, **und** was ein Betreiber beim
   Upgrade wissen muss), `DOCS.md` nachgezogen, falls eine Aussage darin falsch geworden
   ist, und `python3 pruefe-konfiguration.py` ohne Beanstandung.

Die Reihenfolge ist nicht beliebig: Die Versionsnummer im Add-on muss zu einem Abbild
passen, das es wirklich schon gibt. Zeigt sie auf einen Tag, den die CI noch nicht
gebaut hat, scheitert die Installation beim Betreiber, nicht bei uns.

**Zu jedem Endpunkt und jeder Funktion gehört ein Test.** Ein Test, der nur bestätigt, was
der Code ohnehin tut, zählt nicht — er hebt die Prozentzahl und suggeriert eine Sicherheit,
die es nicht gibt. Wo eine Zeile nur durch eine künstliche Konstruktion erreichbar wäre, ist
eine begründete Ausnahme mit `# pragma: no cover` die ehrlichere Antwort.

**Was Tests nicht leisten, muss jemand ansehen.** Zweimal sind grundlegende Fehler durch alle
Tests und Reviews gerutscht — eine fehlende Startseite, auf die Anmeldung und Navigation
zeigten, und eine Oberfläche ohne eingebundenes Stylesheet. Beide Male fand es der
Projektinhaber beim ersten Öffnen der Seite. Der Grund ist strukturell: Das Verfahren prüft,
ob das Gebaute dem Plan entspricht, nie ob der Plan vollständig war. `tests/test_smoke_test.py`
fängt inzwischen die häufigsten Fälle — jeder alte Pfad endet in der SPA-Hülle, Weiterleitungen führen
irgendwohin, der Kiosk-Einstieg landet auf einer Ansicht. Ersetzt aber nicht, die Anwendung
nach einem sichtbaren Teilschritt einmal wirklich zu öffnen.

### Praktisches zur Agentenarbeit

Aus der Umsetzung von Teilprojekt 1, damit es niemand erneut herausfinden muss:

- **Codex startet man direkt, nicht über den Rescue-Weiterleiter** — der startet ihn im
  aufrufenden Repo, wodurch ein Schwester-Worktree nicht beschreibbar ist:
  ```
  codex exec -C "<worktree>" --add-dir "<hauptrepo>" -s workspace-write     -c sandbox_workspace_write.network_access=true < /dev/null
  ```
  Netzzugriff muss ausdrücklich an, sonst scheitert `pip install`; `< /dev/null` ist Pflicht,
  sonst wartet Codex ohne Terminal endlos auf eine Eingabe.
- **Codex kann im Worktree nicht committen** (seine Sandbox schützt `.git`, und der
  Worktree-Index liegt im Hauptrepo). Den Commit führt die Hauptsession aus und vermerkt die
  Urheberschaft. **Das gilt für jeden git-Schreibvorgang**, auch `git merge main` — wer
  einen Worktree auf den neuesten Stand bringen will, tut das vorher aus der Hauptsession.
  Ein Auftrag, der „hol dir main" verlangt, scheitert an `ORIG_HEAD.lock`.
- **`pkill -f <muster>` trifft auch laufende Agents.** Deren Kommandozeile enthält den
  ganzen Auftragstext; ein Muster wie `thermoctl.cli` steht darin und beendet den Agenten
  mitten in der Arbeit. Prozesse gezielt über ihre PID beenden.
- **Bei parallelen Aufgaben bekommt jede eine eigene Testdatenbank.** Sonst legen mehrere
  Läufe dasselbe Schema an und räumen es einander weg; die Fehlschläge sind dann zufällig.
- **Die Testsuite liest `THERMOCTL_TEST_DATABASE_URL`, nicht `THERMOCTL_DATABASE_URL`.**
  Wer die zweite Variable setzt, läuft gegen SQLite und merkt nichts davon — der Lauf ist
  grün und beweist nichts. Genau so ist eine ganze Sitzung lang „gegen beide Datenbanken
  geprüft" berichtet worden, während jeder dieser Läufe SQLite war; aufgefallen ist es
  einem Agenten, nicht der Hauptsession. Der MariaDB-Lauf lautet:
  ```
  THERMOCTL_TEST_DATABASE_URL="mysql+pymysql://root:pruefen@127.0.0.1:3306/<eigene_db>" \
    .venv/bin/python -m pytest -q
  ```
  Die CI benutzt die richtige Variable und war nie betroffen. **Das Passwort ist
  `pruefen`, ohne Umlaut** -- hier stand bis v0.9.0 `prüfen`, und ein Lauf damit
  scheitert an `Access denied` statt an einem Fehler im Code;
  `.github/workflows/ci.yml` benutzt seit jeher die ASCII-Fassung.
- **Migrationen vertragen keine echte Parallelität.** Zweigen zwei Aufgaben vom selben Stand
  ab, tragen beide dieselbe Vorgängerrevision, und die Historie hat zwei Köpfe. Die
  Hauptsession ordnet sie beim Zusammenführen; die Agents lassen `down_revision` in Ruhe.
- **Sammeldateien nach jedem Merge von Hand prüfen.** `tests/hilfen.py` und
  `db/models/__init__.py` werden von jeder Aufgabe ergänzt und kollidieren zuverlässig. Eine
  automatisch aufgelöste Fassung kann doppelte Definitionen enthalten und trotzdem grüne
  Tests liefern.
- **Ein Mutationslauf im Worktree braucht dort einen `.venv`-Symlink, sonst lügt er.**
  Alle `mutation/cosmic-ray-*.toml` verweisen relativ auf `.venv/bin/python`. Ein Worktree hat
  keine eigene Umgebung; jeder Mutant wird dann `INCOMPETENT`, und cosmic-ray meldet
  daraufhin **null Überlebende** — ein vollständig gescheiterter Lauf sieht aus wie
  ein perfektes Ergebnis. Genau so entstand die Behauptung „662 Mutanten, 0
  überlebende" für `pi_control.py`, wo es 53 waren. Vor jedem Lauf im Worktree:
  `ln -s "<hauptrepo>/.venv" .venv`. **Und danach immer die worker_outcomes prüfen** —
  ein Lauf mit auch nur einem `INCOMPETENT` ist ungültig, unabhängig davon, wie gut
  die Ueberlebendenzahl aussieht:
  ```
  select test_outcome, count(*) from work_results group by test_outcome;
  ```
- **`cosmic-ray exec` niemals im Vordergrund unter einem Werkzeug-Timeout.** Cosmic Ray
  schreibt jede Mutation in die Datei und stellt sie nur über ein `finally` wieder her.
  Ein harter Abbruch überspringt das und hinterlässt **mutierten Produktionscode ohne
  Fehlermeldung**; ein Folgelauf misst dann gegen die kaputte Datei und liefert ein
  vollständiges, aber ungültiges Ergebnis. In der Regelkette ist das der schlimmste
  denkbare Ausgang. Im Hintergrund starten und die Prüfsumme der Datei vor und nach dem
  Lauf vergleichen.
- **`pgrep -f <muster>` findet auch die eigene Warteschleife.** Eine Schleife wie
  `while pgrep -f "cosmic-ray exec"; do sleep 30; done` trägt das Muster in ihrer eigenen
  Kommandozeile, findet sich selbst und wartet ewig. Dasselbe Problem wie bei `pkill -f`,
  nur stiller. Auf den Programmpfad prüfen (`pgrep -fl "bin/cosmic-ray"`) oder den
  Prozess über seine PID verfolgen.
- **Das Projekt liegt in einem iCloud-Ordner.** `~/Documents` ist ein Symlink nach iCloud
  Drive, und der Dienst legt bei schnellen Schreibvorgängen Konfliktkopien der Form
  `deviation 2.py` an — git-Operationen und Mutationsläufe erzeugen sie zuverlässig. Sie
  sind alte Stände. `.gitignore` hält sie aus dem Repository, `--ignore-glob` in
  `pyproject.toml` aus dem Testlauf, und `.venv` liegt als `.venv.tmp` außerhalb des
  Abgleichs. Wenn Tests an Zusicherungen scheitern, die vor Wochen gestimmt haben:
  zuerst `find . -name "* 2.*"` prüfen, bevor man den Fehler im Code sucht.
- **Agents melden Blocker, statt zu raten** — das ist die wichtigste Regel im Auftragstext.
  Fast alle Blocker in Teilprojekt 1 waren Fehler im Plan, nicht der Umsetzung. Ein Agent,
  der einen vorgegebenen Test „passend macht", verdeckt sie.

<!-- todolino:begin -->
## Todolino

Dieses Projekt wird in Todolino geplant (Projekt-ID in `.todolino.json`). Das Board laufend nutzen, nicht nur einmal am Ende:
- Start: `session_start` (Skill `todolino`) oder `get_sync_status`, `get_command_center`, `list_open_questions`, `list_pending_reviews`; ist das Board veraltet, zuerst `sync_project`.
- Vor der Arbeit: passende Aufgabe suchen oder mit `create_task` anlegen (keine Duplikate), dann `claim_task`.
- Nach jedem abgeschlossenen Teilschritt und jedem Commit: `post_progress`.
- Entscheidungen des Nutzers als `ask_question` an der Aufgabe stellen statt nur im Chat zu fragen.
- Fertig: `request_review` NUR wenn der Nutzer etwas ansehen oder entscheiden muss (sichtbares Ergebnis, Risiko, Rollout). Reine Update-Infos (Commit, Tests grün, interne Änderung) gehören in `post_progress`, nicht in ein Review. Eigene Arbeit nie selbst auf erledigt setzen. Ende: `record_sync`.
- Texte am Board kurz und in Stichpunkten: Überschrift = Aufgabentitel; Review: ein Satz Ergebnis + höchstens 4 Stichpunkte (neu, geprüft, ansehen, offen); Frage: 1 bis 2 Zeilen + 2 bis 4 Optionen, Empfehlung zuerst; Fortschritt: 1 bis 2 Sätze.
- Gestartete Agenten bekommen die Aufgaben-ID im Prompt und melden `post_progress` selbst; die Hauptsession stellt das Review.
<!-- todolino:end -->
