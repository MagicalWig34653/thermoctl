# thermoctl

`thermoctl` ist eine selbst gehostete Heizungssteuerung: sensorbasierte Raumregelung mit
Zeitplänen, konfiguriert über eine Weboberfläche, ansprechbar zusätzlich über eine
REST-Schnittstelle und einen MCP-Server.

Die Weboberfläche ist eine Svelte-Anwendung unter `/app` (Daten über `/ui-api`, das
Wandtablett über `/kiosk-api`); alte Adressen wie `/zones` oder `/login` leiten dorthin um.
Es gibt **zwei Sichten**. Welche jemand bekommt, hängt an
seiner Gruppe: die **Anlagensicht** für Verwaltung und Technik — Zonen, Geräte, Betrieb,
Protokolle, Rechte —, oder die **Wohnungssicht** für die Bewohner eines einzelnen Raums:
nur die eigenen Räume, in Alltagssprache, mit Temperatur, Wochenplan, Heizzeit, „für eine
Weile wärmer" und einem Abwesenheitszeitraum. Wie beide aussehen und sich bedienen lassen,
zeigt die **[Bedienungsanleitung](docs/bedienung.md)**.

<table>
<tr>
<td width="50%">

**Anlagensicht** — alle Zonen im Blick, mit Übersteuerung und Tagesplan je Raum.

<img src="docs/bilder/anlage-startseite.png" alt="Übersicht der Verwaltungssicht mit Aktorfreigabe, MQTT-Ausgabe, Rolle im Verbund, einem Notbetriebs-Hinweis und den Kennzahlen „Auf einen Blick“" width="100%">

<img src="docs/bilder/anlage-startseite-2.png" alt="Übersicht weiter unten: Anlagenstatus, Temperaturverlauf eines Raums und die Liste „Heute relevant“" width="100%">

</td>
<td width="50%">

**Wohnungssicht (mobil)** — nur die eigenen Räume, in Alltagssprache.

<img src="docs/bilder/wohnung-startseite-mobil.png" alt="Übersicht der Wohnungssicht am Telefon: Notbetriebs-Hinweis und Kennzahlen" width="390">

</td>
</tr>
</table>

**Ein Wandtablet-Dashboard** rundet das ab — großformatig, ohne Anmeldung, hinter einem
jederzeit widerrufbaren Kiosk-Token:

<img src="docs/bilder/kiosk-dashboard.png" alt="Kiosk-Ansicht für ein Wandtablet: Räume als Karten mit Ist-Wert, Sollwert-Reglern und Zustand" width="70%">

Was heute läuft: Sensoren werden über Zigbee2MQTT eingelesen, Messwerte fortgeschrieben,
ausgefallene Sensoren erkannt und gemeldet. Räume, Geräte, Sollwerte und Zeitpläne lassen
sich vollständig über die Oberfläche pflegen — Geräte über die Zuordnungskarte. Für jede Zone
wird protokolliert, **was geschaltet würde und warum**.

Dazu: Bediengeräte und Zigbee-Heizkörperthermostate frei konfigurierbar (ein Thermostat
kann das Ventil auch selbst regeln und bekommt dann nur Soll- und Ist-Temperatur), eine
optionale Absenkung, wenn die Sonnenprognose sie erlaubt, ein Dashboard für ein Wandtablet
hinter einem widerrufbaren Kiosk-Token, und die Home-Assistant-Anbindung über
MQTT-Discovery. Störungen — ausgefallene Sensoren, eine tote MQTT-Verbindung, ein
gescheiterter Schaltbefehl — lassen sich einzeln per Webhook melden, mit Testknopf und
sichtbarem Zustellzustand unter „Einstellungen".

`thermoctl` läuft sowohl als eigener Docker-Container (`docker compose`) als auch als
Home-Assistant-Add-on, mit Ingress-Einbindung und automatischer Rechteanpassung beim
Start. Wer bereits per `docker compose` betreibt, findet den Umstiegsweg in
[self-hosting.md](docs/self-hosting.md#6b-umstieg-von-docker-compose-auf-das-home-assistant-add-on).

Seit 0.5.0 gibt es zusätzlich eine **PI-Regelung als Beta**, je Zone einschaltbar und aus
als Vorgabe. Sie ersetzt für eine eingeschaltete Zone die Hysterese durch einen
Proportional-Integral-Regler mit zeitproportionalem Ausgang und gilt nur für gewöhnliche
Schaltaktoren — selbstregelnde Ventile und Geräte mit `thermostat`-Fähigkeit sind
ausgeschlossen, weil dort zwei Regler auf derselben Regelstrecke säßen. Der Preis steht am
Schalter: PI kann je nach Einstellung mehr Schaltspiele erzeugen als die Hysterese.
Wie viele Schaltspiele eine Zone tatsächlich hat, zeigt die Seite **Relaisverschleiß** je Gerät und
Tag mit Jahreshochrechnung — auch ohne PI nützlich.

Die Ausgabe hat drei klar getrennte Stufen: Im **Trockenlauf** werden Regelentscheidungen
nur protokolliert. **Scharf ohne Neustart** ändert den gespeicherten ersten Riegel, der beim
Start gebaute MQTT-Riegel bleibt aber zu — es wird weiterhin nichts gesendet. Erst **scharf
und neu gestartet** öffnet auch diesen zweiten Riegel und sendet wirklich: Sollwerte an
selbstregelnde Thermostatventile ebenso wie Ein/Aus-Befehle an gewöhnliche Aktoren
(Zigbee2MQTT-Schalter, Zigbee-Thermostatventile ohne eigene Regelung, Meross-Steckdosen).

## Weiterlesen

- **[Webseite](https://magicalwig34653.github.io/thermoctl/)** (sobald veröffentlicht) —
  Überblick, Installation und das Glossar im Netz. Sie wird aus dem Verzeichnis `site/`
  veröffentlicht, das `python -m tools.landingpage_erzeugen` aus `thermoctl/data/glossar.json`
  und `docs/bilder/` erzeugt.
- **[Bedienungsanleitung](docs/bedienung.md)** — für alle, die thermoctl benutzen statt
  betreiben: Anlagensicht und Wohnungssicht, Bild für Bild.
- **[Glossar](docs/glossar.md)** — die Fachbegriffe der Oberfläche in einfachen Worten
  (Hysterese, Notbetrieb, Trockenlauf …); dieselben Texte stehen in der Oberfläche unter
  `/glossar`.
- **[Ihre Wohnung online steuern](docs/wohnung.md)** — die technikfreie Kurzanleitung
  zum Weitergeben an Bewohner, die nur die Wohnungssicht sehen.
- **[Den Schattenbetrieb in Gang setzen](docs/inbetriebnahme-schattenbetrieb.md)** — der
  nächste Schritt an der echten Anlage.
- **[Eine eigene Instanz betreiben](docs/self-hosting.md)** — Schritt für Schritt, mit
  Sicherung, Aktualisierung, dem, was bei TLS zu beachten ist, und dem Werkzeug
  `tools/env_nach_addon.py`, das eine bestehende `.env` in die Konfiguration des
  Home-Assistant-Add-ons übersetzt.
- **[REST-Schnittstelle](docs/api.md)** — Endpunkte, Tokens, Rechte.
- **[MCP-Server](docs/mcp.md)** — derselbe Funktionsumfang für einen MCP-Client.
- **[MQTT](docs/mqtt.md)** — was gelesen wird, und die entworfene eigene Topic-Struktur.
- **[Homebridge](docs/homebridge.md)** — Zonen über `mqtt-thing` gegen dieselben Topics
  in Apple Home anzeigen und bedienen.
- **[Sicherheitsdurchsicht](docs/sicherheitsdurchsicht.md)** — was geprüft wurde und was offen ist.
- **[Roadmap](docs/roadmap.md)** und **[Stand](docs/STATUS.md)** — was da ist und was folgt.
- **[Änderungen](CHANGELOG.md)** — was sich je Version geändert hat, samt dem, was beim
  Umstieg zu beachten ist.
- **[Beispiel-Compose](docker/compose.beispiel.yml)** — kopieren, `.env` ausfüllen, starten.

## Start mit Docker

Vorausgesetzt werden Docker und eine erreichbare SQLite- oder MariaDB-Datenbank. Zuerst
eine lokale `.env` mit mindestens diesen Pflichtangaben anlegen:

- `THERMOCTL_DATABASE_URL`: SQLAlchemy-Verbindungs-URL zur Datenbank
- `THERMOCTL_SECRET_KEY`: zufälliger Schlüssel mit mindestens 32 Zeichen; erzeugen mit
  `python -c "import secrets; print(secrets.token_urlsafe(48))"`

Optional sind `THERMOCTL_BIND_HOST`, `THERMOCTL_BIND_PORT`, `THERMOCTL_LOG_LEVEL`,
`THERMOCTL_LOG_FORMAT` und `THERMOCTL_SECURE_COOKIES`. Die Erläuterungen und Vorgabewerte
stehen in `.env.example`. Bei Betrieb hinter TLS muss `THERMOCTL_SECURE_COOKIES` aktiviert
werden.

```bash
docker build -f docker/Dockerfile -t thermoctl .
docker run --rm --env-file .env -p 8000:8000 -v thermoctl-data:/data thermoctl
```

Für die Datenbank im Container muss `THERMOCTL_DATABASE_URL` auf einen Pfad im Volume
zeigen, etwa `sqlite:////data/thermoctl.db` — ein relativer Pfad landet sonst im Container
und ist beim nächsten Start verschwunden.

## Örtlich starten, ohne Container

```bash
python3.14 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python -m alembic upgrade head
.venv/bin/python -c "from thermoctl.cli import main; main()"
```

Der Konsolenbefehl `.venv/bin/thermoctl` funktioniert bei einer editierbaren Installation
nicht zuverlässig: Sein Modulpfad beginnt im `.venv/bin`, und die Datei, die das Paket dort
auffindbar macht, wird unter macOS als versteckt markiert und beim Start übersprungen. Der
Aufruf über `python -c` nimmt stattdessen das Projektverzeichnis in den Modulpfad. Im
Container tritt das nicht auf, dort ist das Paket regulär installiert.

## Oberfläche bauen und entwickeln (Svelte)

Die Weboberfläche (Svelte 5, TypeScript, shadcn-svelte/Bits UI, Tailwind, gebaut mit Vite)
liegt in `frontend/`. Node (Version 26) wird nur zum Bauen gebraucht; das Docker-Abbild baut
die Oberfläche in einer eigenen Stufe. Das Abbild enthält seit 0.26.0 dennoch Node 22, aber nur als Laufzeit
der optionalen Matter-Bridge (`THERMOCTL_MATTER_BRIDGE=on`, standardmäßig aus; siehe `matter-bridge/README.md`).

```bash
cd frontend
npm ci                # Abhängigkeiten exakt nach package-lock.json
npm run dev           # Vite-Entwicklungsserver, leitet API-Aufrufe an das lokal laufende Backend weiter
npm run check         # Typprüfung (svelte-check)
npm test              # Tests
npm run build         # Ausgabe nach thermoctl/web/static/app/ (nicht eingecheckt)
```

Für `npm run dev` muss das Backend parallel laufen (siehe oben). Der Entwicklungsserver
leitet `/ui-api`, `/static` und `/login` an `http://127.0.0.1:8000` weiter (Vite-Option
`server.proxy` in `frontend/vite.config.ts`; andere Adresse über `THERMOCTL_DEV_BACKEND`).
Die Oberfläche öffnet man unter `/app/`. Ohne `npm run build` gibt es
unter `static/app/` nichts auszuliefern. Die Herkunft der npm-Pakete steht in
[`frontend/HERKUNFT.md`](frontend/HERKUNFT.md). Die CI führt `npm ci`, `check`, `test` und
`build` vor dem Python-Lauf aus.

## Tests

```bash
.venv/bin/pytest                                   # SQLite, mit Abdeckungsbericht
THERMOCTL_TEST_DATABASE_URL=mysql+pymysql://… .venv/bin/pytest    # gegen MariaDB
```

Die Suite läuft gegen beide Datenbanken; die CI verlangt 100 % Abdeckung.

Die CI wählt aus den geänderten Dateien eine von drei Stufen (`tools/test_level.py`): nur Doku, eine
harmlose kleine Änderung (die Tests dieses Bereichs, SQLite, amd64) oder alles. Ergebnis ist der Check
`test-scope (docs|small|full)`; das Label `full-tests` am Pull Request erzwingt alles.

Beim ersten Start stehen die Datenbankmigrationen und anschließend der Dienststart an. Ist
noch kein Benutzer vorhanden, erscheint das einmalig verwendbare Einrichtungs-Token im
Container-Log. Damit wird die Einrichtung unter `/setup` abgeschlossen. Logs mit diesem
Token sind wie Zugangsdaten zu schützen.

### Browsertests

Eine zweite, unabhängige Suite unter `browser_tests/` prüft im echten Browser (Playwright),
was ein HTTP-Test nicht sehen kann: Anmeldung und Abmeldung der Svelte-Oberfläche, nirgends ein
404 auf Assets (auch hinter dem Ingress-Präfix), die Kiosk-Einlösung und die serverseitige
OAuth-Zustimmung. Fehler in der Browserkonsole lassen jeden Test scheitern. Sie startet einen echten Server gegen
eine eigene, frische SQLite-Datenbank und läuft **nicht** in der gewöhnlichen Suite und
**nicht** in der CI — ausschließlich lokal, auf Wunsch, mit beliebig vielen Tests.

Einmalig einzurichten:

```bash
.venv/bin/pip install -e ".[browser-tests]"
.venv/bin/python -m playwright install chromium
```

Aufruf (das Verzeichnis muss auf der Kommandozeile stehen — ohne es sucht pytest, wie unten
in `browser_tests/pytest.ini` erklärt, im gesamten Arbeitsverzeichnis statt nur hier):

```bash
.venv/bin/pytest -c browser_tests/pytest.ini browser_tests
```

**Zusehen statt raten.** Ein fehlgeschlagener Browsertest ist aus der Fehlermeldung oft
nicht zu verstehen. `THERMOCTL_BROWSER_HEADED=1` öffnet deshalb ein echtes Fenster und
verlangsamt jede Geste um `THERMOCTL_BROWSER_SLOWMO` Millisekunden (Vorgabe 300):

```bash
THERMOCTL_BROWSER_HEADED=1 .venv/bin/pytest -c browser_tests/pytest.ini browser_tests
```

Über eine Umgebungsvariable und nicht über `--headed`, weil diese Vorrichtung Playwright
unmittelbar startet und nicht über das Zusatzpaket `pytest-playwright`.

**In PyCharm** liegen dafür zwei Startkonfigurationen bereit: *Browsertests (Playwright)*
und *Browsertests sichtbar (Playwright)*. Sie stehen in `.idea/runConfigurations/` und sind
damit örtlich — `.idea/` ist nicht im Repository.

Wer sie nachbaut: Der Pfad zur Konfigurationsdatei muss dort **relativ** stehen
(`-c browser_tests/pytest.ini`). PyCharm zerlegt die Zusatzargumente einer Testkonfiguration
naiv an Leerzeichen, und ein absoluter Pfad zerbricht deshalb, sobald das Projekt in einem
Verzeichnis mit Leerzeichen liegt — hier „Code Projekte".

**Screenshots neu erzeugen.** Das Werkzeug startet einen eigenen Server mit frischer
SQLite-Datenbank und erfundenen Demodaten; es liest keine `.env`. Es nimmt ausgewählte
Seiten der Svelte-Oberfläche (`/app/...`) auf: Einrichtung und Anmeldung, die
Verwaltungssicht, die Wohnungssicht (zusätzlich als Telefon-Sichtbereich mit
390 × 844 Pixeln) und den Kiosk. Aufnahmen sind der sichtbare Bildschirmausschnitt
(1280 × 900 Pixel am Schreibtisch); Bilder mit `-2` bzw. `-mobil-2` zeigen eine
Bildschirmhöhe weiter unten.

```bash
.venv/bin/python -m tools.screenshots
.venv/bin/python -m tools.screenshots --nur 'wohnung-*'
.venv/bin/python -m tools.screenshots --doku
```

`--nur` filtert die Namen `<profil>-<ansicht>` mit einem Shell-Muster. Ohne `--doku`
entstehen die PNGs standardmäßig im ignorierten `var/bilder/`; gleichnamige Bilder werden
ersetzt. `--doku` schreibt stattdessen ausschließlich die als `documented` gekennzeichneten
Ansichten nach `docs/bilder/` (und ignoriert dabei `--ausgabe`) -- nur diese Bilder werden
versioniert. Demodaten werden relativ zum Laufzeitpunkt angelegt, damit Messwerte frisch
bleiben. HTTP- und Browserfehler brechen den Lauf ab. Der Abgleich
zwischen `documented`-Kennzeichen und den tatsächlich in der Dokumentation eingebundenen
Bildern prüft `tests/test_docs_current.py`.

## Noch nicht enthalten

Der Regelkreis ist gebaut und erschöpfend getestet, und alle vier Aktorwege sind mit ihm
verdrahtet: Zigbee2MQTT-Schalter, Zigbee-Thermostatventile ohne eigene Regelung,
Meross-Steckdosen und selbstregelnde Ventile. Sein gespeicherter erster Riegel lässt sich
scharf schalten; wirklich gesendet wird aber erst nach einem anschließenden Neustart, der
den zweiten, beim Prozessstart gebauten Riegel öffnet — das gilt für Sollwerte an
selbstregelnde Thermostatventile genauso wie für Ein/Aus-Befehle an gewöhnliche Aktoren.
Der Trockenlauf bleibt die Vorgabe, und ein mehrtägiger Vergleichsbetrieb gegen das
Altsystem wurde auf Wunsch des Projektinhabers übersprungen: Dieser Code läuft als Erstes
an einer echten Heizung.

Die **PI-Regelung ist ausdrücklich Beta**: keine bestätigte Relaisfreigabe, kein
versprochener Verbrauchsvorteil, je Zone aus als Vorgabe und jederzeit rückgängig. Ihr
Nutzen ist einer — ein Zweipunktregler pendelt um den Sollwert, der Integralanteil
beseitigt genau das. Weniger Verbrauch oder schnelleres Aufheizen folgt daraus nicht.

Die Home-Assistant-Anbindung ist dagegen angeschlossen: Sie meldet die Zonen an,
veröffentlicht ihren Zustand und nimmt Sollwert und Betriebsart entgegen. Die Ausgabe eines
Sollwerts an ein selbstregelndes Thermostat folgt den drei Stufen oben.

Der Stand im Einzelnen: [docs/STATUS.md](docs/STATUS.md) und [docs/roadmap.md](docs/roadmap.md).

## Lizenz

`thermoctl` steht unter der [GNU Affero General Public License, Version 3](LICENSE)
(AGPL-3.0-only). Praktisch bedeutet das: Wer den Code verändert und weitergibt, muss den
veränderten Quelltext mitgeben. Und wer `thermoctl` anderen **über das Netz** zugänglich
macht — auch ohne die Software selbst weiterzugeben —, muss ihnen ebenfalls den
Quelltext anbieten, einschließlich eigener Änderungen.
