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
#
# Es steht kein Zugangswert in dieser Datei; der Schlüssel für Schritt 4 wird zufällig
# erzeugt und lebt nur so lange wie der Container.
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

echo "-- 4. Container mit Bridge an und leerer Bridge-Konfiguration"
schluessel="$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')"
kennung="$(docker run -d --platform "$plattform" \
    -e THERMOCTL_SECRET_KEY="$schluessel" -e THERMOCTL_DATABASE_URL=sqlite:////data/smoke.db \
    -e THERMOCTL_MATTER_BRIDGE=on "$abbild")"
aufraeumen() {
    docker rm -f "$kennung" >/dev/null 2>&1 || :
}
trap aufraeumen EXIT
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
            echo "FEHLER: $beschreibung nicht erreicht. Log des Containers:" >&2
            docker logs "$kennung" >&2 || :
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
docker logs "$kennung" 2>&1 | grep "Matter-Bridge" || :
# Code 1 samt Konfigurationsmeldung: die Bridge ist wirklich gestartet und an ihrer leeren
# Konfiguration gescheitert, nicht schon am Aufruf von node (Code 127).
docker logs "$kennung" 2>&1 | grep -q "Matter-Bridge beendet (Code 1)" \
    || { echo "FEHLER: die Bridge endete nicht mit Code 1" >&2; docker logs "$kennung" >&2; exit 1; }
docker logs "$kennung" 2>&1 | grep -q "MATTER_BRIDGE_MQTT_URL" \
    || { echo "FEHLER: Konfigurationsmeldung der Bridge fehlt" >&2; docker logs "$kennung" >&2; exit 1; }
docker logs "$kennung" 2>&1 | grep -q "thermoctl läuft weiter" \
    || { echo "FEHLER: Hinweis 'thermoctl läuft weiter' fehlt" >&2; exit 1; }
[ "$(docker inspect -f '{{.State.Running}}' "$kennung")" = "true" ] \
    || { echo "FEHLER: der Container läuft nach dem Ende der Bridge nicht mehr" >&2; exit 1; }
gesund || { echo "FEHLER: /healthz antwortet nach dem Ende der Bridge nicht" >&2; exit 1; }

echo "== Smoke bestanden: $abbild ($plattform)"
