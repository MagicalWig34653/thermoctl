# Eine eigene Instanz betreiben

Diese Anleitung richtet sich an jemanden, der `thermoctl` selbst betreibt und das Projekt
nicht kennt. Sie setzt Docker voraus und dauert etwa zehn Minuten.

> **Stand der Dinge.** Regelkreis und Geräte-Anbindung sind vorhanden. Im voreingestellten
> Trockenlauf werden Entscheidungen nur protokolliert. Sind der gespeicherte Riegel und der
> beim Start gebaute zweite Riegel offen, werden die Entscheidungen wirklich ausgegeben:
> Sollwerte an selbstregelnde Thermostatventile und Ein/Aus-Befehle an Zigbee2MQTT- und
> Meross-Aktoren. Die Einzelheiten stehen in der [Roadmap](roadmap.md).

## 1. Was Sie brauchen

- Docker mit Compose.
- Einen Rechner, der durchläuft — eine Heizungssteuerung, die nachts aus ist, ist keine.
- Für die Zigbee-Geräte-Anbindung: einen MQTT-Broker mit Zigbee2MQTT. Sobald MQTT
  aktiviert wird, braucht der Broker Authentifizierung, getrennte Zugänge und eng
  begrenzte Topic-Rechte; [mqtt.md](mqtt.md#den-broker-absichern-er-ist-eine-vertrauensgrenze)
  erklärt die Vertrauensgrenze und enthält eine Rechtematrix samt EMQX-Beispiel.

Eine Datenbank brauchen Sie **nicht** mitzubringen. Voreingestellt ist SQLite in einer
Datei; für eine Wohnung genügt das vollständig.

## 2. Einrichten

```bash
git clone <dieses Repository> thermoctl && cd thermoctl
cp docker/compose.beispiel.yml compose.yml
cp .env.example .env
```

Dann `.env` ausfüllen. Zwei Angaben sind Pflicht:

```dotenv
THERMOCTL_DATABASE_URL=sqlite:////data/thermoctl.db
THERMOCTL_SECRET_KEY=<hier den erzeugten Schlüssel einsetzen>
```

Den Schlüssel erzeugen Sie so — **nicht** ausdenken, nicht wiederverwenden:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

Er unterschreibt Sitzungen und CSRF-Token. Wer ihn kennt, kann Sitzungen fälschen. Wird er
später geändert, sind alle Anmeldungen ungültig — das ist gewollt und der Weg, alle
Sitzungen auf einmal zu beenden.

> **Vier Schrägstriche in der SQLite-URL sind kein Tippfehler.** `sqlite:////data/…` ist ein
> absoluter Pfad und liegt im Volume. `sqlite:///data/…` mit dreien wäre relativ, landete im
> Container und wäre beim nächsten Start weg — mitsamt allen Benutzern.

## 3. Starten

```bash
docker compose up -d
docker compose logs -f thermoctl
```

Beim ersten Start laufen die Datenbankmigrationen, danach erscheint im Log eine Zeile:

```
Einrichtung erforderlich. Einmal-Token: <ein langer zufälliger Wert>
```

**Dieses Token ist ein Zugangsdatum.** Es ist der einzige Weg, den ersten Verwalter
anzulegen — ohne es gewinnt im ungünstigen Fall der Erste im Netz, der die
Einrichtungsseite findet. Es wird genau einmal erzeugt, gilt genau einmal, und ein
Neustart erzeugt kein zweites. Behandeln Sie das Log entsprechend.

Dann `http://127.0.0.1:8000/setup` im Browser öffnen, Token einsetzen, ersten Verwalter
anlegen. Danach ist `/setup` dauerhaft geschlossen, nicht nur ausgeblendet.

![Ersteinrichtung mit den Feldern Einrichtungs-Token, Benutzername, Anzeigename, Passwort und Zeitzone](bilder/oeffentlich-einrichtung.png)

Von da an führt jeder Aufruf ohne gültige Sitzung auf dieselbe Anmeldeseite —
Benutzername und Passwort des gerade angelegten Kontos.

![Anmeldeseite von thermoctl mit den Feldern Benutzername und Passwort](bilder/oeffentlich-anmeldung.png)

## 4. Ins Netz stellen — nur mit TLS

Das Beispiel-Compose bindet den Port bewusst nur an `127.0.0.1`. Wer den Dienst im Netz
erreichbar machen will, stellt einen Reverse-Proxy mit TLS davor und setzt in `.env`:

```dotenv
THERMOCTL_SECURE_COOKIES=true
```

Damit werden Sitzungscookies nur noch über HTTPS gesendet. Ohne TLS ist die Anmeldung im
Klartext unterwegs — im eigenen WLAN wie überall sonst.

Ein Beispiel für Caddy, das TLS von selbst besorgt:

```
heizung.example.org {
    reverse_proxy 127.0.0.1:8000
}
```

Mit nginx entsprechend `proxy_pass`, dazu `proxy_set_header X-Forwarded-Proto $scheme;`.

**Ins offene Internet gehört dieser Dienst nicht.** Er steuert eine Heizung in einer
bewohnten Wohnung. Ein VPN ins Heimnetz ist der richtige Weg; ein öffentlicher Name mit
Passwortanmeldung ist es nicht.

### Warnung „THERMOCTL_SECURE_COOKIES ist aus“, obwohl der Port nur an `127.0.0.1` hängt

Im Container lauscht thermoctl auf `0.0.0.0`. Dass Docker den Port nur an `127.0.0.1` des Rechners weitergibt, kann der
Dienst nicht sehen; er warnt deshalb beim Start trotzdem. Wer die Oberfläche nur auf dem Rechner selbst oder durch
einen SSH-Tunnel öffnet, lässt `THERMOCTL_SECURE_COOKIES` aus: Der Tunnel verschlüsselt den Weg, und mit der
Einstellung nehmen WebKit-Browser (Safari) das Cookie über `http://` nicht an, die Anmeldung scheitert.

So läuft auch das Gateway-Abbild von [thermoctl-fleet](https://github.com/MagicalWig34653/thermoctl-fleet): Port nur an
`127.0.0.1`, Zugang über SSH am USB-C-Kabel, keine sicheren Cookies.

## 5. Sichern

Es gibt genau zwei Dinge zu sichern:

- **die Datenbank** — bei SQLite das Volume `thermoctl-data`, bei MariaDB ein `mysqldump`;
- **die `.env`** — ohne `THERMOCTL_SECRET_KEY` sind nach dem Zurückspielen alle Sitzungen
  ungültig, was verkraftbar ist; ohne die Datenbank ist alles weg.

```bash
docker compose stop thermoctl
docker run --rm -v thermoctl-data:/daten -v "$PWD":/sicherung alpine \
  tar czf /sicherung/thermoctl-$(date +%F).tar.gz -C /daten .
docker compose start thermoctl
```

Der Dienst wird dafür angehalten: Eine SQLite-Datei, die währenddessen geschrieben wird,
ergibt eine Sicherung, die erst beim Zurückspielen als unbrauchbar auffällt.

## 6. Aktualisieren und zurückgehen

```bash
docker compose pull
docker compose up -d
```

Die Migrationen laufen beim Start von selbst. **Vorher einen Blick in
[CHANGELOG.md](../CHANGELOG.md) werfen** — dort steht je Version, was beim Umstieg zu tun
ist; zu 0.2.0 gehört etwa eine umbenannte Variable in der `.env`.

**Zurück von 0.4.0 auf 0.3.0: erst die Datenbank mit dem noch neuen Abbild
zurücksetzen, dann das Abbild wechseln.** Zwischen diesen Fassungen liegen zwei
Migrationen. Den Dienst anhalten und die Datenbank zielgenau auf den Kopf von 0.3.0
zurücksetzen:

```bash
docker compose stop thermoctl
docker compose run --rm --no-deps --entrypoint alembic thermoctl downgrade 3a3e44c560fb
```

Erst danach in `compose.yml` die Marke des Dienstes `thermoctl` von `:latest` auf
`:0.3.0` ändern und starten:

```bash
docker compose up -d
```

Nur das alte Abbild zu holen genügt nicht: Dessen `alembic upgrade head` geht nicht
rückwärts. Die Datenbank bliebe auf der neueren Revision, und der alte Code verweigert
mit beiden Revisionsnummern und dem nötigen Alembic-Befehl den Start. Migrationen werden
in diesem Projekt ausdrücklich vorwärts und rückwärts gegen SQLite und MariaDB geprüft;
der Rückweg ist vorgesehen, aber absichtlich nicht automatisch.

**Vor einem Versionssprung trotzdem sichern.** Die Marke `latest` entsteht ausschließlich
aus einer Veröffentlichung, nie aus einem Zwischenstand — eine feste Marke ist dennoch
die ruhigere Wahl, wenn der Dienst wirklich heizt.

## 6a. PI-Regelung (Beta) und Relaisverschleiß

Seit 0.5.0 kann eine Zone statt der Hysterese einen Proportional-Integral-Regler benutzen.
**Aus als Vorgabe, auch nach einer Aktualisierung** — nichts schaltet sich von selbst ein.

Der Schalter steht bei den Regelparametern der Zone. Er ist **gesperrt**, wenn die Zone
nicht dafür taugt, und darüber steht der Grund. Es gibt genau zwei:

- *Kein gewöhnlicher Schaltaktor zugeordnet* — PI braucht etwas, das ein und aus kann.
- *Ein Gerät mit der Fähigkeit `thermostat` ist der Zone zugeordnet* — ein
  Thermostatventil ohne eigene Regelung bekäme die PI-Entscheidung als Sollwertsprung
  weitergereicht, und genau die schnelle Taktung von PI wäre dafür falsch.

**Die Prüfung ist gerätegenau, nicht zonenweit.** Ursprünglich schloss schon ein
einziges selbstregelndes Ventil die ganze Zone von PI aus, unabhängig davon, was sonst
noch daran hängt. Das war strenger als nötig: Ein selbstregelndes Ventil bekommt seinen
Sollwert über einen eigenen Weg (`domain/self_regulating.py`) und sieht die PI-Entscheidung
nie — `switch_commands()` und `thermostat_commands()` (`domain/switch_commands.py`)
schließen es aus beiden Befehlswegen aus. Seit dieser Aenderung zählt nur noch, was die
PI-Entscheidung tatsächlich als Ein/Aus-Befehl erreichen würde: ein selbstregelndes
Ventil **neben** einem gewöhnlichen Schaltaktor schließt die Zone nicht mehr aus, PI
steuert dann ausschließlich den Schaltaktor an — etwa ein selbstregelndes
Heizkörperthermostat neben einem Meross-Schalter im selben Raum. Ein Thermostatventil
**ohne** eigene Regelung bleibt weiterhin ein Ausschlussgrund, egal ob allein oder
gemischt mit anderen Aktoren.

Beim Einschalten ist außerdem ein Haken zu bestätigen, dass mehr Schaltspiele und die
Folgen einer falschen Parametrierung verstanden sind. Ohne ihn wird das Formular mit einer
Meldung abgewiesen.

**Danach die Seite „Relaisverschleiß" ansehen.** Sie zeigt Schaltspiele je Gerät und Tag
mit Jahreshochrechnung und braucht das Recht `audit.read` (anlagenweit oder für einzelne
Räume; dann nur deren Geräte). Sie ist auch ohne PI nützlich —
Verschleiß entsteht auch durch die Hysterese, nur langsamer. Wird die Jahreshochrechnung
einer Zone auffällig, schalten Sie PI dort wieder aus; der Reglerzustand wird dabei
vollständig neutralisiert, ein späteres Wiedereinschalten faengt sauber an.

Die Hochrechnung rechnet gegen eine **angenommene** Relais-Lebensdauer, Vorgabe
500.000 Schaltspiele — keine Herstellerangabe, denn öffentliche Meross-Daten nennen
keine. Einstellbar unter „Regelvorgaben" (`/settings`) bzw. `PUT /api/v1/control/defaults`
(`setting.manage`), Grenzen 1.000 bis 10.000.000. Wer sie ändert, ändert eine Annahme,
keine Messung.

## 6b. Umstieg von `docker compose` auf das Home-Assistant-Add-on

Wer bislang per `docker compose` mit einer `.env` betreibt und auf das
Home-Assistant-Add-on umsteigt, müsste jede Einstellung sonst von Hand in das
Add-on-Konfigurationsformular übertragen. Das Werkzeug `tools/env_nach_addon.py`
nimmt das ab: Es liest die vorhandene `.env` und erzeugt daraus den YAML-Block, den Sie
unter *Add-on → Konfiguration → YAML bearbeiten* einfügen.

```bash
python3 tools/env_nach_addon.py .env
```

Auf der Standardausgabe erscheint ausschließlich die YAML-Konfiguration — leitbar in
eine Datei (`python3 tools/env_nach_addon.py .env > addon-konfiguration.yaml`).
Hinweise (übersprungene oder unbekannte Einstellungen) stehen getrennt davon auf der
Fehlerausgabe. **Die Ausgabe enthält Zugangsdaten im Klartext** — genau wie die `.env`,
aus der sie stammt: nicht committen, nicht offen liegen lassen.

Werte wie Bind-Adresse, Port, `secure_cookies` oder der Pfadpräfix werden dabei
übersprungen — hinter Ingress bedeutungslos oder vom Supervisor ohnehin automatisch
ermittelt. Eine `THERMOCTL_*`-Variable ohne eigenes Add-on-Feld (etwa
`THERMOCTL_MEROSS_API_BASE`) landet im freien `env`-Feld des Add-ons, das genau dafür
da ist — Näheres zu diesem Feld in [`docs/STATUS.md`](STATUS.md). Passkeys
(`passkey_rp_id`, `passkey_rp_name`, `passkey_origin`) und das MCP-Token
(`mcp_token`) haben inzwischen eigene Add-on-Felder — siehe Abschnitt 6c für die
Passkey-Besonderheit hinter Ingress und Abschnitt 8 für beide im Einzelnen.

### Wenn im Add-on schon eine eigene Datenbank steht

Läuft die Anlage bereits mit einer eigenen Datenbank — üblicherweise MariaDB, im
Add-on selbst eingetragen, etwa mit dem Host der offiziellen MariaDB-Erweiterung
(`core-mariadb`, Port 3306) —, darf die erzeugte YAML-Konfiguration diese Einstellung
nicht überschreiben, nur weil in der `.env` noch eine
`THERMOCTL_DATABASE_URL=sqlite:///...`-Zeile aus einer lokalen Entwicklungsumgebung
steht. Für genau diesen — üblichen — Fall gibt es den Schalter `--ohne-datenbank`:

```bash
python3 tools/env_nach_addon.py --ohne-datenbank .env
```

Die Ausgabe lässt dann sämtliche `database_*`-Felder aus. Beim Einfügen in
*Add-on → Konfiguration → YAML bearbeiten* bleibt die dort bereits eingetragene
Datenbank unangetastet — alle übrigen Einstellungen werden trotzdem übertragen.

Ohne diesen Schalter gilt weiterhin: Enthält die `.env` eine aktive SQLite-Zeile,
daneben aber eine **auskommentierte** `THERMOCTL_DATABASE_URL=mysql+pymysql://...`-Zeile
— eine gängige Art, sich beim Wechseln zwischen SQLite und MariaDB die jeweils andere
Verbindung aufzubewahren —, erkennt das Werkzeug das und verwendet die MariaDB-Angaben
statt SQLite. Reicht die auskommentierte Zeile nicht für eine vollständige Verbindung
(fehlt z. B. das Passwort), fällt das Werkzeug auf SQLite zurück und sagt auf der
Fehlerausgabe, warum. Gibt das Werkzeug SQLite aus, obwohl die Zieldatenbank
möglicherweise eine andere ist, weist der zugehörige Hinweis auf der Fehlerausgabe auf
`--ohne-datenbank` hin.

## 6c. Gleichzeitig über Ingress und direkt erreichbar

*Svelte-Oberfläche:* Sie wird als statische Dateien aus dem Container ausgeliefert (gebaut in
einer Node-Stufe von `docker/Dockerfile`; für die Oberfläche ist zum Betrieb kein Node nötig, auch nicht beim
Bauen aus `docker build`; das Abbild enthält Node nur für die optionale Matter-Bridge). Ihre Asset-Pfade sind beim Bauen relativ (`base: './'`), weil der
Ingress-Präfix erst zur Laufzeit feststeht: Der Server setzt den Präfix pro Anfrage in die
ausgelieferte Hülle ein (`<meta name="thermoctl-prefix">` und die Asset-Adressen), die
Oberfläche hängt ihn an alle Pfade. Der Präfix folgt derselben Regel wie unten beschrieben.

Ab 0.27.0 verwendet das Add-on das Host-Netz für Matter, auch wenn die Bridge aus ist.
Port 8000 lauscht direkt auf den IPv4-Adressen des Home-Assistant-Hosts. Die bisherige
Portzuordnung unter *Konfiguration → Netzwerk* entfällt. Ist Port 8000 belegt, scheitert
der Start und thermoctl regelt nicht. Ein eigener Reverse Proxy verwendet als Ziel
die Host-Adresse und den Port 8000 über HTTP. Ingress bleibt verfügbar.

Der Präfix wird pro Anfrage bestimmt. Eine Anfrage über Ingress trägt
die Kopfzeile `X-Ingress-Path`, die Home Assistant selbst setzt (zuverlässig, auf jeder
über Ingress weitergereichten Anfrage) — stimmt sie mit dem Pfad überein, den der
Supervisor beim Start dieser Instanz genannt hat (`THERMOCTL_ROOT_PATH`), gilt der
Präfix für genau diese Anfrage. Jede andere Anfrage — ohne die Kopfzeile, oder mit
einem abweichenden Wert — wird ohne Präfix behandelt, unabhängig davon, was
konfiguriert ist. Die Kopfzeile ist damit nur innerhalb der eigenen, beim Start
bestätigten Grenze wirksam; von außerhalb gesetzt bewirkt sie nichts.

Sitzungscookies sind entsprechend auf ihren jeweiligen Pfad begrenzt — eine Anmeldung
über Ingress und eine über den direkten Zugang stören sich nicht gegenseitig, solange
beide unter unterschiedlichen Adressen erreichbar sind (der übliche Fall: Ingress läuft
unter dem Hostnamen von Home Assistant, der eigene Reverse-Proxy meist unter einem
eigenen). Zeigt der eigene Reverse-Proxy stattdessen auf denselben Hostnamen wie Home
Assistant selbst (nur ein anderer Port), ignoriert der Browser beim Cookie-Abgleich den
Port — im ungünstigen Fall verlangt das Ergebnis dann eine erneute Anmeldung, aber kein
Konto wird dabei einem anderen zugänglich.

**Einbettung (bewusste Entscheidung):** `/app` trägt weder `frame-ancestors` noch
`X-Frame-Options`, weil Home Assistant die Oberfläche per Ingress in einem iframe einbettet;
ein Verbot würde das Add-on unbenutzbar machen. Schutz vor Clickjacking leisten stattdessen
`SameSite`-Cookies und das CSRF-Token. Ausgenommen davon ist die OAuth-Zustimmung
(`/oauth/consent`), die `frame-ancestors 'none'` behält. `/ui-api`, `/kiosk-api`, `/app`
und `/static` setzen `X-Content-Type-Options: nosniff`, die beiden APIs zusätzlich
`Cache-Control: no-store`.

**Passkeys** sind an einen einzigen Hostnamen gebunden (`THERMOCTL_PASSKEY_RP_ID`).
Unterscheiden sich die Hostnamen von Ingress und direktem Zugang, funktioniert die
Passkey-Anmeldung nur unter dem konfigurierten — unter dem jeweils anderen bleibt die
Anmeldung mit Benutzername und Passwort möglich.

**Wer die Seitenleiste (Ingress) benutzt, trägt dort den Hostnamen von Home
Assistant ein — nicht den von thermoctl.** Unter Ingress lädt der Browser die Seite
unter der Adresse von Home Assistant selbst (z. B. `https://homeassistant.local:8123`);
Home Assistant Core reicht die Anfrage intern an den Add-on-Container weiter und
setzt dabei die Kopfzeile `X-Ingress-Path` (siehe `docs/STATUS.md`, Abschnitt zum
Ingress-Präfix, und `thermoctl/app.py::_ingress_header_prefix`). WebAuthn bindet einen
Passkey an den Origin, den der Browser in der Adresszeile sieht — und das ist bei
Ingress der von Home Assistant, nie der des Containers, den der Betreiber ohnehin
nicht direkt anspricht. Praktisch heißt das:

- `passkey_rp_id` bekommt den Hostnamen, unter dem Home Assistant selbst erreichbar
  ist (etwa `homeassistant.local`, die eigene Domain hinter einem Reverse-Proxy vor
  Home Assistant, oder die `*.ui.nabu.casa`-Adresse bei Nabu-Casa-Fernzugriff) —
  **nicht** irgendein Hostname des thermoctl-Containers selbst, den der Browser unter
  Ingress nie sieht.
- `passkey_origin` trägt zusätzlich das Schema und, falls abweichend vom
  Standardport, den Port, den der Browser tatsächlich in der Adresszeile hat — Home
  Assistant läuft oft auf Port 8123, z. B. `https://homeassistant.local:8123`. Ohne
  diese Angabe nimmt thermoctl `https://<passkey_rp_id>` ohne Port an, was bei einem
  von 443 abweichenden Port fehlschlägt.
- **Wird Home Assistant nur über eine nackte IP-Adresse aufgerufen** (kein
  Hostname, etwa `http://192.168.1.20:8123`), funktionieren Passkeys unter Ingress
  grundsätzlich nicht: WebAuthn verlangt für die Relying-Party-Id einen gültigen
  Domainnamen, keine IP-Adresse, und das lässt sich durch keine Add-on-Einstellung
  umgehen. In diesem Fall bleibt nur die Anmeldung mit Benutzername und Passwort,
  oder ein Hostname für Home Assistant (DNS-Eintrag oder `.local`-Name).
- Der direkte Zugang über den freigegebenen Port (Abschnitt 6c, oben) hat dagegen
  seinen eigenen Hostnamen und braucht — falls dort ebenfalls Passkeys gewünscht
  sind — eine eigene, davon unabhängige Relying-Party-Id; beide gleichzeitig gehen
  nicht, siehe der vorige Absatz.

## 6d. Aktiv-Bereitschafts-Verbund

Zwei `thermoctl`-Instanzen können dieselbe Datenbank und denselben MQTT-Broker
teilen: eine regelt (die *aktive*), die andere steht bereit (die *Bereitschaft*)
und übernimmt, sobald die aktive ausbleibt. Das ist kein Cluster im Sinne mehrerer
Datenbanken, die sich untereinander abgleichen — beide Instanzen sprechen dieselbe
eine Datenbank an, die den Anspruch verwaltet, wer gerade regelt.

**Einrichten:**

1. Beide Instanzen zeigen auf **dieselbe** `THERMOCTL_DATABASE_URL`.
2. Beide Instanzen zeigen auf **denselben** Broker, aber mit **je eigener**
   `THERMOCTL_MQTT_CLIENT_ID` — sonst wirft der Broker sich gegenseitig
   endlos hinaus (Abschnitt 7, "MQTT-Verbindung verloren im Sekundentakt").
3. `THERMOCTL_INSTANCE_ID` ist optional, aber empfohlen: ein kurzer, für den
   Betreiber sprechender Name je Instanz (z. B. `nas`, `rpi-ersatz`) — er
   erscheint im Log bei jeder Übernahme und jedem Verlust der aktiven Rolle. Ohne
   diese Einstellung erzeugt jede Instanz sich selbst eine zufällige Kennung beim
   Start; die genügt dem Verbund selbst, macht das Log aber schwerer lesbar.
4. Beide Instanzen migrieren beim Start automatisch (der Entrypoint ruft
   `alembic upgrade head` unbedingt auf). Starten beide gleichzeitig, sichert eine
   Sperre in `migrations/env.py` das ab: Wer zuerst dran ist, migriert; die andere
   wartet, findet danach nichts mehr zu tun und startet ganz normal weiter.
5. Startreihenfolge spielt keine Rolle: Der Anspruch beginnt unbeansprucht, die
   erste Instanz, die danach fragt, bekommt ihn sofort.

**Wie die Übernahme funktioniert.** Jeder Regelzyklus (Dauer: `Einstellung ›
shadow_interval_seconds`, Vorgabe 60 Sekunden) versucht zuerst, atomar den
Anspruch zu werden oder zu erneuern — eine einzige `UPDATE`-Anweisung, gegen die
Datenbank selbst geprüft und geschrieben, nie gegen die Uhr des jeweiligen
Rechners (zwei Rechner stimmen ihre Uhren nie genau genug ab). Bleibt die aktive
Instanz **fünf Zyklen** (`Einstellung › cluster_takeover_cycles`, einstellbar)
ohne Erneuerung, gilt ihr Anspruch als abgelaufen, und die Bereitschaft übernimmt
im nächsten eigenen Zyklus. Ein geordneter Neustart der aktiven Instanz gibt den
Anspruch beim Herunterfahren sofort frei, statt die Bereitschaft die vollen fünf
Zyklen warten zu lassen.

**Was die Bereitschaft tut und was nicht.** Ansehen und Konfigurieren funktionieren
auf beiden Instanzen gleich — beide arbeiten ohnehin auf derselben Datenbank.
Verschlossen bleiben der Bereitschaft der Regelzyklus selbst (keine
Schattenentscheidungen, keine Veröffentlichung an Home Assistant) und jeder Weg zu
einem Aktor (Zigbee2MQTT wie Meross) — geprüft bei jedem einzelnen Schaltversuch,
nicht nur einmal am Zyklusanfang. Die Startseite zeigt einen eigenen
"Bereitschaft"-Chip, solange diese Instanz nicht führt.

**Nur eine gleich neue oder neuere Version geht in Bereitschaft.** Trägt eine
Instanz eine ältere Version als das Datenbankschema, verweigert bereits der
bestehende Schema-Abgleich beim Start den Dienst ganz (`Das Datenbankschema
steht auf …, der Code erwartet …`, Abschnitt 7) — sie migriert nicht und nimmt
am Verbund gar nicht erst teil. Praktisch heißt das: **beide Instanzen auf
demselben Stand halten**, bevor eine dritte Version dazukommt. Ein Update fährt
man am einfachsten nacheinander — erst die Bereitschaft aktualisieren (sie
migriert die gemeinsame Datenbank vor), dann die bis dahin noch aktive Instanz.

**Was aus der Bereitschaft nicht ausgeliefert wird.** Der MQTT-Client bleibt auf
beiden Instanzen verbunden und nimmt weiter Messwerte auf — beide müssen ihre
eigene Kopie der Zonenzustände aktuell halten, damit, wer übernimmt, sofort mit
frischen Daten arbeitet, nicht erst nach einer vollen Aufwärmphase. Ein
eingehender Befehl aus Home Assistant (ein Moduswechsel, ein Sollwert) wird
deshalb auf beiden Instanzen angewendet — das ist eine Konfigurationsschreibung,
kein Schaltvorgang, und ergibt auf beiden Instanzen dieselbe Datenbankzeile.
Zurückbestätigt an Home Assistant wird er aber nur von der Instanz, die gerade
führt: Zwei Instanzen, die denselben zurückbehaltenen Zustands-Topic beschreiben,
wäre die Art Unschönheit, die dieser Verbund vermeiden soll, und nur eine von
beiden hat gerade tatsächlich entschieden, was gilt.

Bekannter, unaufgelöster Grenzfall: Meldet die Zigbee2MQTT-Brücke einen
Zustandswechsel (erreichbar/nicht erreichbar), verarbeiten ihn derzeit **beide**
Instanzen — inklusive je eines eigenen Meldungsversands, falls eine Adresse eingerichtet
ist. Selten genug (die Brücke fällt nicht laufend aus), dass dies bewusst offen
gelassen wurde, statt die Nachrichtenverarbeitung zusätzlich zu verzweigen.

**Unter einem Orchestrierer betrieben:** [docs/docker-swarm.md](docker-swarm.md) für
Docker Swarm, [docs/kubernetes.md](kubernetes.md) für Kubernetes — beide bauen auf
diesem Abschnitt auf und zeigen zusätzlich, wie sich je Nachbildung eine eigene
MQTT-Client-Kennung ableiten lässt, was `/healthz` auf der Bereitschaft antwortet,
und dass die Migrationssperre oben auch dann greift, wenn ein Orchestrierer zwei
Nachbildungen gleichzeitig startet (Swarm ignoriert `depends_on`, ein Kubernetes
Rolling Update lässt alte und neue Nachbildung kurz nebeneinander laufen).

## 6e. Selbst bauen

`docker build -f docker/Dockerfile .` baut alles, einschließlich der Svelte-Oberfläche
(Stufe `node:26-slim`: `npm ci`, `npm run build`). Wer ohne Docker aus dem Quelltext startet,
muss die Oberfläche einmal selbst bauen: `cd frontend && npm ci && npm run build` (siehe
README, Abschnitt „Oberfläche bauen und entwickeln"). Ohne gebaute Oberfläche liefert der
Dienst unter `/static/app/` nichts aus.

## 7. Wenn etwas nicht geht

| Symptom | Ursache und Abhilfe |
|---|---|
| Container startet, `/healthz` antwortet nicht | Log ansehen: `docker compose logs thermoctl`. Meist fehlt `THERMOCTL_DATABASE_URL` oder der Schlüssel ist kürzer als 32 Zeichen. |
| `Die Datenbank hat kein Schema` | Die Migrationen liefen nicht. Der Entrypoint erledigt sie; wer den Dienst ohne ihn startet (etwa `uvicorn` von Hand), führt `alembic upgrade head` selbst aus. |
| `Das Datenbankschema steht auf …, der Code erwartet …` | Dieselbe Ursache nach einem Update: `alembic upgrade head` nachholen. Der Dienst startet dann nicht mehr halb und scheitert später an einer fehlenden Spalte. |
| Nach dem Neustart sind alle Benutzer weg | Die SQLite-URL ist relativ. Abschnitt 2, die Sache mit den vier Schrägstrichen. |
| Kein Einrichtungs-Token im Log | Es gibt bereits einen Benutzer — dann ist die Einrichtung abgeschlossen und `/setup` zu Recht geschlossen. |
| Anmeldung wirft die Sitzung sofort weg | `THERMOCTL_SECURE_COOKIES=true` ohne TLS davor. Entweder TLS einrichten oder die Einstellung zurücknehmen. |
| `MQTT-Verbindung verloren` im Sekundentakt, oft mit `code:128 Unspecified error` | **Zwei Clients mit derselben Kennung.** Ein MQTT-Broker duldet eine Kennung nur einmal und wirft beim zweiten Verbinden den ersten hinaus — der verbindet erneut und wirft den zweiten hinaus, endlos. Häufigster Fall: Eine ältere Instanz läuft noch (lokal gestartet oder ein alter Container). Prüfen mit `docker ps` und einem Blick auf den Rechner, auf dem zuletzt entwickelt wurde. Sollen zwei Instanzen wirklich parallel an einen Broker, bekommt jede ihre eigene `THERMOCTL_MQTT_CLIENT_ID`. Der Dienst schreibt diesen Hinweis nach dem dritten sofortigen Abbruch selbst ins Log. |

Das Log ist strukturiert (`THERMOCTL_LOG_FORMAT=json`, für Menschen `text`) und maskiert
Geheimnisse. Jede Antwort trägt eine `X-Request-ID`, die in jeder zugehörigen Logzeile
wieder auftaucht — damit lässt sich ein einzelner Aufruf durch das ganze Log verfolgen.

**Wenn die Oberfläche zeitweise zäh ist:** Jede Anfrage schreibt eine Zeile `Anfrage` mit
`dauer_ms`, `status`, `path` (die Routenvorlage, ohne Query und ohne Token) und
`pool_checked_out` (gerade ausgeliehene Datenbankverbindungen); ab 1000 ms als WARNING
`Langsame Anfrage`. Zusätzlich meldet `Ereignisschleife blockiert` (mit `verzoegerung_ms`),
wenn der Dienst länger als 500 ms nichts anderes tun konnte. Einstellungen:

| Variable | Vorgabe | Bedeutung |
|---|---|---|
| `THERMOCTL_LOOP_MONITOR_ENABLED` | true | Schleifenmesser ein/aus |

Im Home-Assistant-Add-on gehört dieser Wert in das freie `env`-Feld. Der Verbindungspool für MariaDB ist
fest eingestellt (10 Verbindungen, 20 zusätzlich, 30 s Wartezeit, Erneuerung nach 1800 s).

## 7a. Ein Wandtablet

Unter `/kiosk` gibt es eine eigene, große Ansicht für ein Tablet an der Wand: je Zone
Ist-Temperatur, Sollwert und Betriebsart, und — wenn erlaubt — zwei Knöpfe für den
Sollwert, einer für den Boost, und, sobald tatsächlich eine Übersteuerung läuft, einer, um
sie wieder aufzuheben — auch eine per Boost ausgelöste.

**Sie ist nicht öffentlich.** Ein Dashboard ohne Anmeldung widerspräche dem Grundsatz, dass
Authentifizierung Pflicht ist. Stattdessen wird unter *Einstellungen → Kiosk-Tokens* ein
Token ausgestellt:

1. Namen vergeben, damit man das Gerät später wiedererkennt.
2. Die Zonen ankreuzen, die das Tablet sehen darf.
3. „Auch bedienen" nur setzen, wenn am Tablet wirklich verstellt werden soll — sonst zeigt
   es nur an.
4. Optional eine Gültigkeit in Tagen. Ein befristetes Token ist die sicherere Wahl.

![Seite „Kiosk-Zugänge“ mit dem ausgestellten Zugang „Demo-Wandtablet“ und der Schaltfläche „Zugang ausstellen“](bilder/anlage-kiosk-token.png)

Das Ergebnis auf dem Tablet: eine große, für den Abstand zur Wand lesbare Kachel je Zone.

![Kiosk-Ansicht für ein Wandtablet: Räume als Karten mit Ist-Wert, Sollwert-Reglern und Zustand](bilder/kiosk-dashboard.png)

Für kleine Wandpanels gibt es eine eigene Panel-Ebene: Bei 480×480 Pixeln passen
sechs Zonen als Raster ohne Scrollen auf den Bildschirm. Die Zustandspunkte zeigen
Regelentscheidungen. Antippen einer Kachel öffnet die Details mit Ist-Temperatur,
Sollwert und den erlaubten Bedienelementen; „Zurück“ oder 45 Sekunden ohne Bedienung
führen zur Übersicht. Auf der geöffneten Kiosk-Seite wählt `/kiosk?ansicht=panel`
das Panel, `/kiosk?ansicht=tafel` die große Tafel und `/kiosk?ansicht=auto`
automatisch das Panel unter 600 Pixeln Breite, sonst die Tafel. Die Auswahl wird
in einem eigenen Cookie gemerkt. Ohne JavaScript bleibt die scrollende Tafel.

![Kiosk-Panel auf 480×480 Pixeln mit Raumkacheln, Ist- und Sollwert](bilder/kiosk-panel-uebersicht.png)

![Kiosk-Panel, Raum Bad nach Antippen der Kachel, mit Sollwert-Reglern und „Zurück zur Übersicht“](bilder/kiosk-panel-detail.png)

Die Adresse erscheint **einmal** im Klartext, in der Form `/kiosk/<token>`. Diese Adresse
als Lesezeichen auf dem Tablet ablegen; danach lebt das Token nur noch in einem Cookie, und
die Adresszeile zeigt das nackte `/kiosk`. Gespeichert wird nur ein Hash — geht die Adresse
verloren, stellt man ein neues Token aus und widerruft das alte.

Was ein Kiosk-Token **nicht** kann: Einstellungen, Benutzer, Geräte, Protokoll, andere
Zonen, Scharfschalten. Es antwortet dort mit `401`.

Zwei Dinge, die man wissen sollte:

- **Wer das Tablet in der Hand hat, kann das Token auslesen.** Es steht im Cookie des
  Browsers. Das ist der Preis eines Lesezeichens statt einer Anmeldung; abgefedert wird es
  durch den engen Rechtesatz und dadurch, dass sich das Token jederzeit widerrufen lässt.
- **Im Trockenlauf ändert das Tablet nur die Regelentscheidung.** Solange die Regelung
  unscharf ist, werden weder Sollwerte noch Ein/Aus-Befehle an Aktoren gesendet.

## 8. Passkeys

Ein Passkey ersetzt das Passwort: Der geheime Teil verlässt das Gerät nie, und er lässt
sich nicht auf einer nachgemachten Seite eingeben — er gilt nur für den Hostnamen, für den
er angelegt wurde. Das ist der Unterschied, auf den es ankommt; ein Passwort können Sie
verraten, einen Passkey nicht.

```dotenv
THERMOCTL_PASSKEY_RP_ID=heizung.example.org
```

Mehr braucht es nicht. Ohne diese Angabe sind Passkeys abgeschaltet, und die Anmeldeseite
bietet sie gar nicht erst an — statt eine Schaltfläche zu zeigen, die nichts tun kann.

Drei Dinge, die dabei oft übersehen werden:

- **Die Angabe ist der nackte Hostname**, ohne `https://` und ohne Port. Sie wird
  absichtlich nicht aus der Anfrage abgeleitet: Die `Host`-Kopfzeile setzt der Aufrufer,
  und eine Relying-Party-ID unter seiner Kontrolle hebt genau den Schutz auf, um den es
  geht.
- **WebAuthn verlangt HTTPS.** Die einzige Ausnahme ist `localhost`. Wer den Dienst also
  ohne TLS im Netz betreibt, bekommt keine Passkeys — und sollte ihn ohnehin nicht so
  betreiben (Abschnitt 4).
- **Weicht die Adresse vom Hostnamen ab** — etwa bei der Entwicklung auf
  `http://localhost:8000` —, muss `THERMOCTL_PASSKEY_ORIGIN` genau diese Adresse tragen.

Hinterlegt werden Passkeys nach der Anmeldung unter **`/passkeys`**, ein Gerät je Eintrag.
Legen Sie mindestens zwei an, wenn Sie sich darauf verlassen wollen: Ein verlorenes Telefon
ist sonst ein verlorener Zugang — das Passwort bleibt zwar bestehen, aber genau das wollten
Sie ja loswerden.

**Im Home-Assistant-Add-on** gibt es dafür die drei Felder `passkey_rp_id`,
`passkey_rp_name` und `passkey_origin` — mit derselben Wirkung wie die drei
gleichnamigen `THERMOCTL_*`-Variablen oben. Beim Betrieb über Ingress unbedingt
zuerst Abschnitt 6c lesen: Dort steht, welcher Hostname dafür gilt — nicht der von
thermoctl, sondern der von Home Assistant selbst — und der Fall, in dem Passkeys
hinter Ingress grundsätzlich nicht funktionieren (reiner IP-Zugriff ohne Hostname).

## 8a. Das MCP-Token

`mcp_token` (Add-on) bzw. `THERMOCTL_MCP_TOKEN` (`.env`) ist das Geheimnis, mit dem
sich der [MCP-Server](mcp.md) bei thermoctl anmeldet — im Add-on-Formular als
Passwortfeld angelegt, der Supervisor zeigt es deshalb verdeckt an. Es ist ein
gewöhnliches, unter „Einstellungen" ausgestelltes API-Token mit den Rechten der
Werkzeuge, die der MCP-Server nutzen soll (siehe Abschnitt 9 und
[`docs/api.md`](api.md) zur Token-Ausgabe).

**Das Eintragen dieses Tokens allein startet keinen MCP-Server.** Der MCP-Server ist
ein eigener, optionaler Einstiegspunkt (`thermoctl-mcp`, separate Abhängigkeit
`thermoctl[mcp]`) — Näheres zu Installation und Start in [`docs/mcp.md`](mcp.md).
Das Feld sorgt lediglich dafür, dass ein an anderer Stelle betriebener MCP-Server
(stdio), der auf dieselbe Datenbank zugreift, das richtige Token vorfindet, ohne über
das freie `env`-Feld gehen zu müssen. Den HTTP-Zugang zum MCP-Server stellt das Add-on
selbst bereit, sobald `mcp_mode` auf `path` oder `port` steht (Abschnitt 8c).

## 8c. MCP über HTTP

Wie der HTTP-Zugang zum [MCP-Server](mcp.md) funktioniert, die Einstellungen und der
Ablauf stehen in `docs/mcp.md`. Hier nur, was der Betrieb davon braucht. Vorgabe ist
`THERMOCTL_MCP_MODE=off`; ohne Einstellung ändert sich nichts.

**TLS ist Pflicht.** Ein Bearer-Token im Klartext lässt sich mitlesen und weiterverwenden. thermoctl
akzeptiert `http` in den öffentlichen Adressen nur für `localhost`; im Netz gehört ein
Reverse Proxy mit TLS davor (Abschnitt 4).

**Modus `path`** (`THERMOCTL_MCP_MODE=path`, `THERMOCTL_PUBLIC_URL=https://…`):

- Der Endpunkt liegt unter `THERMOCTL_MCP_PATH` (Vorgabe `/mcp`) auf dem Web-Port. Am Proxy
  ist nichts Besonderes einzustellen — er leitet ohnehin alles an die Web-App.
- **Der Proxy muss den `Host`-Header unverändert weitergeben** (nginx: `proxy_set_header
  Host $host;`). thermoctl vergleicht `Host` und `Origin` mit der öffentlichen Adresse
  (Schutz gegen DNS-Rebinding); ein umgeschriebener `Host` führt zu abgewiesenen Anfragen.
- Der Proxy darf `/.well-known/` und die OAuth-Pfade unter dem MCP-Pfad nicht blockieren.

**Modus `port`** (`THERMOCTL_MCP_MODE=port`, `THERMOCTL_MCP_PORT`,
`THERMOCTL_MCP_PUBLIC_URL`, `THERMOCTL_PUBLIC_URL`):

- Im Container startet `docker/entrypoint.sh` einen zweiten Prozess (`thermoctl-mcp --http`)
  neben dem Web-Dienst. Beendet sich einer von beiden, stoppt der Container, damit
  `restart: unless-stopped` greift.
- Der Port muss freigegeben werden (`ports:`) und ein Proxy mit TLS davor, der unter der
  Adresse aus `THERMOCTL_MCP_PUBLIC_URL` antwortet und den `Host`-Header erhält. Die
  `/.well-known/`-Pfade müssen den Listener erreichen.
- Die Zustimmungsseite liegt weiterhin in der Weboberfläche (`THERMOCTL_PUBLIC_URL`).

**Beispiel:** `docker/compose.beispiel.yml` enthält die auskommentierte Port-Freigabe für den
Modus `port`; die Werte kommen aus der `.env` (Vorlage `.env.example`, Abschnitt
„MCP-Server").

**Hinter einem Reverse Proxy** zählt die Ratenbegrenzung der Registrierung (20 je Stunde)
je Quelladresse, und das ist ohne Zutun die Adresse des Proxys. Wer die Adresse des
Besuchers will, trägt den Proxy in `FORWARDED_ALLOW_IPS` ein (Umgebungsvariable von
uvicorn).

**Im Home-Assistant-Add-on** gibt es dafür seit 0.14.1 eigene Felder: `mcp_mode`, `mcp_path`,
`mcp_port`, `public_url` und `mcp_public_url` (Zuordnung zu den `THERMOCTL_*`-Variablen
wie oben benannt). Ab 0.27.0 lauscht der MCP-Prozess im Modus `port` direkt am
Home-Assistant-Host auf `mcp_port` (Vorgabe 8001). Externe MCP-Clients verwenden
den Zugang über einen eigenen TLS-Proxy, da Ingress eine Home-Assistant-Anmeldung
verlangt. Einzelheiten in der `DOCS.md`
des Add-ons.

## 8b. Urlaubsbetrieb

Unter „Urlaub" (auch von der Startseite aus verlinkt, dort außerdem als Hinweis
sichtbar, solange einer läuft oder erst geplant ist) lässt sich ein einziger
Absenkwert für **die ganze Anlage** über einen festen Zeitraum ansetzen — erster und
letzter Tag jeweils in Ortszeit, beide eingeschlossen. Der Zeitplan läuft danach von
selbst weiter; ein vorzeitiges Beenden ist jederzeit möglich.

Der Urlaub wirkt wie eine Übersteuerung über alle Zonen, ohne eine einzelne Zone
gesondert anzufassen: Fenster, Sensorausfall, Mindestschaltdauern und Ventilschutz
gelten unverändert weiter, und eine Zone in Betriebsart „Aus" bleibt aus. Eine bereits
laufende, von Hand gesetzte Übersteuerung einer einzelnen Zone geht dabei **nicht**
verloren — sie gilt weiter, bis sie selbst endet, erst danach übernimmt der Urlaub
auch für diese Zone. Es kann immer nur ein Urlaub gleichzeitig laufen oder geplant
sein; ein zweiter muss den bestehenden erst beenden.

Eigenes Recht `vacation.manage`, nicht das zonenbezogene `override.create` — ein
Urlaub gilt nie für eine einzelne Zone. REST (`GET`/`POST`/`DELETE /api/v1/vacation`,
siehe [`docs/api.md`](api.md)) und MCP (`read_vacation`, `vacation`,
`cancel_vacation`, siehe [`docs/mcp.md`](mcp.md)) bieten dieselbe Funktion.

## 8c. Mehrere Temperaturfühler je Raum

Ein Raum kann beliebig viele Temperaturfühler haben. Der Istwert, nach dem geregelt wird,
ist der **Mittelwert aller Fühler, die gerade verwertbar messen**. Drei Folgen, die man
kennen sollte:

- **Ein Teilausfall meldet keinen Notbetrieb.** Fällt von drei Fühlern einer aus, rechnet
  der Raum mit den beiden übrigen weiter; es gibt weder eine Sensorstörung noch einen
  Wechsel in den Notbetrieb. Der Mittelwert springt dabei sofort auf den Wert der
  verbleibenden Fühler -- ohne Übergang. Erst wenn **kein** Fühler mehr verwertbar misst,
  greifen Sensor-Timeout, Ersatzquelle und Notbetrieb.
- **Festhängende Fühler gehen weiter in den Mittelwert ein.** Ein Fühler, dessen Wert sich
  nicht mehr bewegt, zählt als messend und wird mitgemittelt; die Meldung „Messwert bewegt
  sich nicht" weist darauf hin, ändert aber die Rechnung nicht.
- **Die Fenstererkennung über den Temperaturverlauf** (nur für Räume ohne Fensterkontakt
  und mit eingeschaltetem Schalter) **prüft jeden Fühler einzeln; ein einziger genügt.**
  Dadurch kann Zugluft an einem Fühler die Erkennung auslösen, obwohl kein Fenster offen
  ist. Das ist bewusst konservativ: im Zweifel wird abgesenkt. Einen Mittelwertverlauf gibt es nicht, damit ein ausfallender oder
  zurückkehrender Fühler nie einen Abfall vortäuschen kann.

## 9. Die Schnittstelle ausprobieren

Unter `/docs` liegt eine Swagger-Oberfläche: jeder Weg der REST-Schnittstelle zum
Anklicken, mit **Authorize** oben rechts für das API-Token. Sie kommt vollständig aus dem
Dienst selbst und funktioniert deshalb auch ohne Internetzugang.

## Meross-Konto

**System & Betrieb → Verbindungen → Zum Meross-Konto** (Recht `setting.manage`).
Speichern Sie E-Mail und Passwort. Im Formular sehen Sie, wann thermoctl zuletzt versucht
hat, sich anzumelden oder die Geräteliste abzurufen, und ob es geklappt hat. Lehnt Meross
die Anmeldung ab, prüfen Sie E-Mail und Passwort in der Meross-App und speichern Sie die
korrigierten Angaben. Bei falschen Zugangsdaten wartet thermoctl vor einem erneuten
Anmeldeversuch mit denselben Daten 30 Minuten, um eine Kontosperre zu vermeiden.
Erneutes Speichern derselben Daten verkürzt diese Wartezeit nicht. Geänderte Zugangsdaten
prüft thermoctl beim nächsten Abgleich ohne diese Wartezeit.

Nach einem Neustart erscheint das Ergebnis beim ersten Versuch.
Die Adresse der Meross-Wolke (`https://iotx-eu.meross.com`) nur ändern, wenn das Konto in
einer anderen Region liegt; dann muss das Passwort neu eingegeben werden. Das Passwort wird
nie wieder angezeigt. Es liegt in der Datenbank -- ein Datenbank-Backup enthält es.

`THERMOCTL_MEROSS_EMAIL`, `_PASSWORD` und `_API_BASE` (Add-on: `meross_email`,
`meross_password`) sind nur noch der **Startwert**: Sie gelten, bis in der Oberfläche etwas
gespeichert oder gelöscht wurde. Auch wenn Sie nur ein Feld ändern, übernimmt thermoctl die
anderen Werte mit. Löschen entfernt E-Mail und Passwort aus thermoctl und setzt die Adresse
auf Europa zurück. Die Steckdosen und ihre Raumzuordnung bleiben erhalten. Die ursprünglichen
Add-on-Optionen oder Einträge in der `.env` bleiben unberührt und werden nicht mehr verwendet.

## 10. Benachrichtigungen

Fällt ein Sensor aus, ist die Zigbee2MQTT-Brücke nicht mehr erreichbar, oder scheitert ein
Schaltbefehl an einem Aktor, schreibt der Dienst eine Warnung ins Log. Ist zusätzlich eine
Adresse eingerichtet, geht dieselbe Meldung als JSON dorthin.

**Einrichten unter „System & Betrieb → Meldungen“** (Recht `setting.manage`): Adresse und,
falls die Adresse einen verlangt, Token speichern, dann „Testmeldung senden“. Beides wird
nie wieder angezeigt (die Adresse nur als Schema und Rechner). Eine neue Adresse ersetzt auch
den Token. Die Werte liegen in der Datenbank -- ein Datenbank-Backup enthält sie.

Die beiden Variablen (Add-on: `notify_webhook`, `notify_webhook_token`) sind nur noch der
**Startwert**: Sie gelten, bis in der Oberfläche etwas gespeichert oder gelöscht wurde.

```dotenv
THERMOCTL_NOTIFY_WEBHOOK=https://…/hooks/heizung
THERMOCTL_NOTIFY_WEBHOOK_TOKEN=…      # optional, als Authorization: Bearer
```

**Gemeldet wird der Wechsel, nicht der Zustand.** Eine Störung, die drei Tage besteht,
ergibt eine Meldung und später eine Entwarnung — nicht eine je Regelzyklus. Das ist
Absicht: Wer stündlich dieselbe Meldung bekommt, schaltet sie ab und verpasst die nächste
echte.

**Vier Arten lassen sich unter „Einstellungen" einzeln abschalten**: Sensorstörung
(samt Entwarnung), Brücke oder Broker weg, gescheiterter Schaltbefehl, und ein Messwert,
der sich länger als eingestellt nicht bewegt. Alle vier sind ab Werk an. Wer die Adresse
löscht, verliert deswegen nicht den zugehörigen Problemsensor in Home Assistant — die
beiden Meldewege sind unabhängig.

Die vierte Art ist bewusst **keine** Sensorstörung: Die Zone regelt unverändert mit dem
festhängenden Wert weiter, es findet **kein** Wechsel in den Frostschutz statt — anders
als bei einer echten Sensorstörung. Siehe `docs/inbetriebnahme-schattenbetrieb.md`,
Abschnitt 4.

Ein **Testknopf** unter „Einstellungen" schickt eine gekennzeichnete Testmeldung über
denselben Weg wie eine echte und zeigt Statuscode, Dauer und im Fehlerfall den Grund
unmittelbar auf der Seite; ohne eingetragene Adresse wird er nicht angeboten. Daneben
steht der **Zustellzustand**: wann zuletzt versucht, mit welchem Ergebnis.

Antwortet die Adresse nicht, wird das protokolliert und sonst nichts. Die Regelung läuft
weiter — eine Heizungssteuerung, die stehenbleibt, weil eine Adresse hängt, ist schlimmer
als eine, die eine Meldung verliert.

## 11. Was der Dienst über Sie nach außen gibt

Keine Telemetrie. Ausgehende Verbindungen entstehen erst durch eine hinterlegte
Konfiguration: zum MQTT-Broker, zur Adresse für Meldungen, zur Meross-Cloud bei eingetragenem
Meross-Konto oder zu Open-Meteo, wenn Sonnenprognose und Standort in den Einstellungen
gesetzt sind. Die Meross-Wolke wird dann stündlich nach neuen Geräten gefragt. MQTT wird
in der `.env` eingerichtet. Für Meldungen und Meross liefert sie nur Startwerte. Die
Sonnenprognose wird in der Oberfläche aktiviert.
