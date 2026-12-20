#!/bin/sh
# Smoke des gebauten thermoctl-Abbilds, eine Architektur je Aufruf. Wird von der CI
# (.github/workflows/ci.yml) und vor der Veröffentlichung (.github/workflows/docker.yml)
# benutzt; lokal:
#
#   docker build -f docker/Dockerfile -t thermoctl-smoke .
#   sh docker/abbild-smoke.sh thermoctl-smoke
#
# Geprüft wird, was im Abbild zusätzlich zu thermoctl steckt: die Node-Laufzeit und die
# Matter-Bridge (siehe docker/Dockerfile, Stufe 2). Der Lauf der Python-Anwendung selbst
# ist Sache der Testsuite.
#
#   1. `node --version` läuft auf dieser Architektur (die kopierte Binärdatei passt zur
#      glibc des Python-Basisabbilds).
#   2. Die Abhängigkeiten der Bridge laden (@matter/*, mqtt, node:sqlite) -- als
#      unprivilegierter Benutzer des Abbilds, also auch lesbar für ihn.
#   3. `node /opt/matter-bridge/main.mjs` ohne Konfiguration endet mit der erwarteten
#      Konfigurationsfehlermeldung und Code 1.
#   4. Der ganze Container mit THERMOCTL_MATTER_BRIDGE=on und absichtlich leerer
#      Bridge-Konfiguration: die Bridge meldet ihren Fehler im Log, thermoctl läuft
#      trotzdem weiter und beantwortet /healthz (Absturz der Bridge stoppt thermoctl nicht).
#   5. Erstinstallation nach Anleitung: docker/compose.beispiel.yml mit der ausgefüllten
#      .env.example startet bis /healthz.
#   6. Start wie im Add-on, zuerst mit deaktivierter Bridge, dann mit einer Zone, privatem
#      Mosquitto-Broker und abweichendem Matter-Port. Nach Neustart bleibt der Code einmalig.
#
# Zugangsdaten entstehen zufällig zur Laufzeit. Container-Logs bleiben intern, damit
# auch ein fehlgeschlagener Smoke keinen Kopplungscode ausgibt.
set -eu

abbild="${1:?Aufruf: abbild-smoke.sh <abbild> [plattform]}"
plattform="${2:-$(docker image inspect -f '{{.Os}}/{{.Architecture}}' "$abbild")}"
benutzer="10001:10001"

echo "== Smoke: $abbild ($plattform)"

echo "-- 1. node --version"
docker run --rm --platform "$plattform" --user "$benutzer" --entrypoint node "$abbild" \
    -p "process.version + ' ' + process.arch"

echo "-- 2. Abhängigkeiten der Bridge laden"
docker run --rm --platform "$plattform" --user "$benutzer" --workdir /opt/matter-bridge \
    --entrypoint node "$abbild" --input-type=module -e "
await import('@matter/main');
await import('@matter/nodejs');
await import('mqtt');
await import('node:sqlite');
console.log('Abhängigkeiten der Bridge geladen');
"

echo "-- 3. Bridge ohne Konfiguration"
rc=0
ausgabe="$(docker run --rm --platform "$plattform" --user "$benutzer" --entrypoint node \
    "$abbild" /opt/matter-bridge/main.mjs 2>&1)" || rc=$?
echo "$ausgabe"
[ "$rc" -eq 1 ] || { echo "FEHLER: erwartet Code 1, bekommen $rc" >&2; exit 1; }
echo "$ausgabe" | grep -q "MATTER_BRIDGE_MQTT_URL" \
    || { echo "FEHLER: erwartete Konfigurationsfehlermeldung fehlt" >&2; exit 1; }

zufall() {
    head -c "$1" /dev/urandom | od -An -tx1 | tr -d ' \n'
}
name="thermoctl-smoke-$(zufall 8)"
compose="$name-compose"
addon="$name-addon"
optionshelfer="$name-optionen"
netz="$name-netz"
daten="$name-daten"
broker="$name-broker"
anleitung="$name-anleitung"
anleitung_ordner="$(mktemp -d)"
anleitung_compose() {
    docker compose -p "$anleitung" --project-directory "$anleitung_ordner" \
        -f "$anleitung_ordner/compose.yml" -f "$anleitung_ordner/smoke.yml" "$@"
}
aufraeumen() {
    anleitung_compose down -v >/dev/null 2>&1 || :
    rm -rf "$anleitung_ordner"
    docker rm -fv -v "$compose" "$addon" "$broker" "$optionshelfer" >/dev/null 2>&1 || :
    docker volume rm "$daten" >/dev/null 2>&1 || :
    docker network rm "$netz" >/dev/null 2>&1 || :
}
trap aufraeumen EXIT
trap 'exit 1' HUP INT TERM

echo "-- 4. Container mit Bridge an und leerer Bridge-Konfiguration"
schluessel="$(zufall 32)"
kennung="$compose"
THERMOCTL_SECRET_KEY="$schluessel" docker run -d --name "$kennung" --platform "$plattform" \
    -e THERMOCTL_SECRET_KEY -e THERMOCTL_DATABASE_URL=sqlite:////data/smoke.db \
    -e THERMOCTL_MATTER_BRIDGE=on "$abbild" >/dev/null
gesund() {
    docker exec "$kennung" python -c \
        "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/healthz')" \
        >/dev/null 2>&1
}
warte() {  # warte <beschreibung> <befehl ...>; bis zu 8 Minuten (QEMU ist langsam)
    beschreibung="$1"
    shift
    versuche=0
    until "$@"; do
        versuche=$((versuche + 1))
        if [ "$versuche" -gt 240 ]; then
            echo "FEHLER: $beschreibung nicht erreicht." >&2
            exit 1
        fi
        sleep 2
    done
}
bridge_gemeldet() {
    docker logs "$kennung" 2>&1 | grep -q "Matter-Bridge beendet"
}
warte "thermoctl antwortet auf /healthz" gesund
warte "Meldung zum Ende der Bridge im Log" bridge_gemeldet
# Code 1 samt Konfigurationsmeldung: die Bridge ist wirklich gestartet und an ihrer leeren
# Konfiguration gescheitert, nicht schon am Aufruf von node (Code 127).
docker logs "$kennung" 2>&1 | grep -q "Matter-Bridge beendet (Code 1)" \
    || { echo "FEHLER: die Bridge endete nicht mit Code 1" >&2; exit 1; }
docker logs "$kennung" 2>&1 | grep -q "MATTER_BRIDGE_MQTT_URL" \
    || { echo "FEHLER: Konfigurationsmeldung der Bridge fehlt" >&2; exit 1; }
docker logs "$kennung" 2>&1 | grep -q "thermoctl läuft weiter" \
    || { echo "FEHLER: Hinweis 'thermoctl läuft weiter' fehlt" >&2; exit 1; }
[ "$(docker inspect -f '{{.State.Running}}' "$kennung")" = "true" ] \
    || { echo "FEHLER: der Container läuft nach dem Ende der Bridge nicht mehr" >&2; exit 1; }
gesund || { echo "FEHLER: /healthz antwortet nach dem Ende der Bridge nicht" >&2; exit 1; }

# Die CLI muss im gebauten Wheel und die MariaDB-Clients im Laufzeitabbild stecken.
docker exec --user "$benutzer" "$kennung" sh -ec 'command -v mariadb; command -v mariadb-dump'
punkt="$(docker exec --user "$benutzer" "$kennung" \
    thermoctl datenpunkt --ablage /data/smoke-datenpunkte erstellen \
    | sed -n 's/.*"datenpunkt": "\([^"]*\)".*/\1/p')"
[ -n "$punkt" ] || { echo "FEHLER: erstellen nannte keine Kennung" >&2; exit 1; }

# Rückfallweg des Watchdogs: Dienst stoppen, aus dem Abbild mit dem Befehl als Einmal-Container
# wiederherstellen (ohne Entrypoint, also ohne Migration), danach startet der Dienst wieder.
docker stop "$kennung" >/dev/null
THERMOCTL_SECRET_KEY="$schluessel" docker run --rm --platform "$plattform" \
    --volumes-from "$kennung" --network none \
    -e THERMOCTL_SECRET_KEY -e THERMOCTL_DATABASE_URL=sqlite:////data/smoke.db \
    --entrypoint sh "$abbild" -ec '
        besitzer="$(stat -c %u /data/smoke.db)"
        printf "defekt%.0s" $(seq 40) | dd of=/data/smoke.db conv=notrunc 2>/dev/null
        thermoctl datenpunkt --ablage /data/smoke-datenpunkte wiederherstellen "$1" \
            --grund db-beschaedigt --dienste-gestoppt
        [ "$(stat -c %u /data/smoke.db)" = "$besitzer" ]
        [ ! -e /data/smoke.db.restore-pending ]
    ' sh "$punkt"
docker start "$kennung" >/dev/null
warte "thermoctl antwortet nach der Wiederherstellung" gesund
# Nach der Wiederherstellung als root muss das Dienstkonto weiter sichern und freigeben können.
docker exec --user "$benutzer" "$kennung" sh -ec '
    thermoctl datenpunkt --ablage /data/smoke-datenpunkte erstellen
    thermoctl datenpunkt --ablage /data/smoke-datenpunkte kopplung freigeben
    [ -z "$(find /data -maxdepth 1 -name ".vor-wiederherstellung-*")" ]
'

echo "-- 5. Erstinstallation nach Anleitung: compose.beispiel.yml und ausgefüllte .env.example"
docker rm -fv -v "$compose" >/dev/null
quelle="$(cd "$(dirname "$0")/.." && pwd)"
cp "$quelle/docker/compose.beispiel.yml" "$anleitung_ordner/compose.yml"
# Ausgefüllt werden nur die beiden Pflichtzeilen; sonst bleibt die Vorlage, wie sie ist.
sed -e 's|^THERMOCTL_DATABASE_URL=$|THERMOCTL_DATABASE_URL=sqlite:////data/thermoctl.db|' \
    -e "s|^THERMOCTL_SECRET_KEY=\$|THERMOCTL_SECRET_KEY=$(zufall 32)|" \
    "$quelle/.env.example" >"$anleitung_ordner/.env"
# Nur für den Smoke: das geprüfte Abbild statt `latest`, kein belegter Port auf dem Host.
printf 'services:\n  thermoctl:\n    image: %s\n    platform: %s\n    pull_policy: never\n    ports: !reset []\n' \
    "$abbild" "$plattform" >"$anleitung_ordner/smoke.yml"
anleitung_compose up -d >/dev/null
kennung="$(anleitung_compose ps -aq thermoctl)"
warte "Erstinstallation nach Anleitung antwortet auf /healthz" gesund
anleitung_compose down -v >/dev/null

echo "-- 6. Add-on-Start mit und ohne Matter-Bridge"
kennung="$addon"
docker network create --internal --ipv6 "$netz" >/dev/null
docker volume create "$daten" >/dev/null
passwort="$(zufall 24)"
SMOKE_MQTT_PASSWORD="$passwort" docker run -d --name "$broker" --network "$netz" \
    --network-alias broker -e SMOKE_MQTT_PASSWORD --entrypoint sh eclipse-mosquitto:2 -ec '
        umask 077
        mosquitto_passwd -b -c /tmp/smoke.passwd smoke "$SMOKE_MQTT_PASSWORD"
        unset SMOKE_MQTT_PASSWORD
        chown mosquitto:mosquitto /tmp/smoke.passwd
        printf "%s\n" "listener 1883" "allow_anonymous false" "password_file /tmp/smoke.passwd" \
            > /tmp/smoke.conf
        chmod 644 /tmp/smoke.conf
        exec mosquitto -c /tmp/smoke.conf
    ' >/dev/null

matter_port=15540
optionen_schreiben() {
    printf '%s\n' "$schluessel" "$passwort" | docker run --rm -i --name "$optionshelfer" \
        --platform "$plattform" --network none \
        --mount "type=volume,src=$daten,dst=/data" --entrypoint python "$abbild" -c '
import json, os, sys
from pathlib import Path

switch, port = sys.argv[1:]
secret, password = sys.stdin.read().splitlines()
os.umask(0o077)
options = Path("/data/options.json")
options.write_text(json.dumps({
    "secret_key": secret,
    "matter_bridge": switch == "on",
    "matter_port": int(port),
    "mqtt_enabled": True,
    "mqtt_host": "broker",
    "mqtt_username": "smoke",
    "mqtt_password": password,
}))
assert (options.stat().st_uid, options.stat().st_gid, options.stat().st_mode & 0o777) == (0, 0, 0o600)
' "$1" "$matter_port"
}
addon_starten() {
    docker run -d --name "$kennung" --platform "$plattform" --network "$netz" \
        --mount "type=volume,src=$daten,dst=/data" "$abbild" >/dev/null
}
optionen_schreiben off
addon_starten
warte "Add-on mit ausgeschalteter Bridge antwortet auf /healthz" gesund
docker exec "$kennung" test ! -e /data/matter-bridge \
    || { echo "FEHLER: ausgeschaltete Bridge hat Speicher angelegt" >&2; exit 1; }
if docker logs "$kennung" 2>&1 | grep -q 'Matter-Bridge'; then
    echo "FEHLER: Bridge sollte ausgeschaltet sein" >&2
    exit 1
fi

docker exec --user "$benutzer" "$kennung" python -c '
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from thermoctl.db.models.lookup import OperatingMode
from thermoctl.db.models.zone import Zone

with Session(create_engine("sqlite:////data/thermoctl.db")) as session:
    mode = session.scalars(select(OperatingMode).where(OperatingMode.code == "auto")).one()
    session.add(Zone(name="smoke", display_name="Smoke", operating_mode_id=mode.id))
    session.commit()
'
docker rm -fv "$kennung" >/dev/null
optionen_schreiben on
unset passwort schluessel
addon_starten

loganzahl() {
    docker logs "$kennung" 2>&1 | grep -cF "$1" || :
}
bridge_gestartet() {
    [ "$(loganzahl "Matter-Bridge gestartet (1 Zone, Port $matter_port)")" -eq "$1" ]
}
bridge_gesund() {
    # docker exec erbt die vom Entrypoint abgeleiteten Variablen nicht. Der Client
    # liest die Konfiguration nur für den Speicherpfad und prüft dort den Socket
    # der laufenden Bridge. Er verbindet sich selbst nicht mit MQTT.
    docker exec --user "$benutzer" -e MATTER_BRIDGE_STORAGE_DIR=/data/matter-bridge \
        -e MATTER_BRIDGE_MQTT_URL=mqtt://broker -e 'MATTER_BRIDGE_ZONES=[{"id":1,"name":"Smoke"}]' \
        "$kennung" node /opt/matter-bridge/healthcheck.mjs >/dev/null 2>&1
}
matter_port_belegt() {
    docker exec "$kennung" python -c '
import sys
from pathlib import Path

port = f"{int(sys.argv[1]):04X}"
sockets = (Path(f"/proc/net/{table}") for table in ("udp", "udp6"))
assert any(
    row.split()[1].endswith(":" + port)
    for table in sockets if table.exists()
    for row in table.read_text().splitlines()[1:]
)
' "$matter_port" >/dev/null 2>&1
}
pruefe_kopplungscode() {
    [ "$(loganzahl "Matter-Kopplungscode:")" -eq 1 ] \
        || { echo "FEHLER: Kopplungscode muss genau einmal im Log stehen" >&2; exit 1; }
}

warte "Add-on mit Bridge antwortet auf /healthz" gesund
warte "Bridge ist mit einer Zone auf Port $matter_port gestartet" bridge_gestartet 1
warte "Matter-Knoten ist online und am passwortgeschützten Broker angemeldet" bridge_gesund
warte "Matter lauscht auf UDP-Port $matter_port" matter_port_belegt
pruefe_kopplungscode
docker restart "$kennung" >/dev/null
warte "Add-on antwortet nach Neustart auf /healthz" gesund
warte "Bridge ist nach Neustart wieder mit einer Zone gestartet" bridge_gestartet 2
warte "Matter-Knoten ist nach Neustart wieder online und am Broker angemeldet" bridge_gesund
pruefe_kopplungscode

echo "== Smoke bestanden: $abbild ($plattform)"
