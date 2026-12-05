#!/bin/sh
set -e

# THERMOCTL_ENTRYPOINT_UNPRIVILEGED markiert, dass dieser ganze Block -- Optionsdatei,
# Ingress-Pfad -- in diesem Start schon einmal lief. Gesetzt wird sie weiter unten, kurz
# bevor sich das Skript per `exec setpriv ... "$0"` selbst als unprivilegierter Benutzer
# neu startet (siehe dort). Ohne diese Markierung würde der Neustart den ganzen Block
# ein zweites Mal ausführen -- jetzt ohne die Rechte, die zum Lesen von options.json
# nötig waren, und der zweite Leseversuch schlüge fehl, obwohl der erste (als root)
# bereits erfolgreich war und die Werte schon exportiert sind (sie überleben den
# Neustart unverändert, `setpriv` gibt die Umgebung unverändert weiter).
if [ -z "${THERMOCTL_ENTRYPOINT_UNPRIVILEGED:-}" ]; then
    # Home-Assistant-Add-on-Betrieb: der Supervisor legt die Nutzereinstellungen als
    # /data/options.json ab. Ohne diese Datei (gewöhnlicher docker-compose-Betrieb)
    # ändert sich hier nichts. THERMOCTL_ADDON_OPTIONS_FILE/_SCRIPT sind nur für Tests da.
    optionsdatei="${THERMOCTL_ADDON_OPTIONS_FILE:-/data/options.json}"
    optionsskript="${THERMOCTL_ADDON_OPTIONS_SCRIPT:-/usr/local/bin/thermoctl_optionen.py}"
    if [ -f "$optionsdatei" ]; then
        # In eine Variable einlesen statt direkt in eval, damit ein Fehlschlag des
        # Python-Skripts unter `set -e` auch wirklich abbricht -- ein Fehlschlag
        # innerhalb von eval "$(...)" selbst würde sonst verschluckt. Kein `set -x`
        # in diesem Block und keine Ausgabe der Werte: Zugangsdaten dürfen nicht
        # ins Log geraten (Grundsatz 2).
        exporte="$(THERMOCTL_ADDON_OPTIONS_FILE="$optionsdatei" python3 "$optionsskript")"
        eval "$exporte"
        export THERMOCTL_ENTRYPOINT_ADDON=1
    else
        unset THERMOCTL_ENTRYPOINT_ADDON
    fi

    # Unter Ingress vergibt der Supervisor den Pfadpräfix selbst und teilt ihn nur über
    # seine eigene API mit -- ein Betreiber kann ihn nicht im Voraus kennen und also nicht
    # in options.json eintragen. Das Skript erkennt den gewöhnlichen docker-compose-Betrieb
    # selbst (kein SUPERVISOR_TOKEN) und gibt dann nichts aus; dieser Aufruf läuft also
    # immer, ohne die Datei-Existenzprüfung oben. Gleiche Begründung für die
    # Zwischenvariable wie beim Optionsskript: ein echter Fehlschlag muss unter `set -e`
    # abbrechen können, statt in einem leeren eval zu verschwinden.
    ingressskript="${THERMOCTL_INGRESS_SCRIPT:-/usr/local/bin/thermoctl_ingress.py}"
    ingress_exporte="$(python3 "$ingressskript")"
    if [ -n "$ingress_exporte" ]; then
        eval "$ingress_exporte"
    fi
fi

# Der Supervisor legt /data/options.json selbst an -- root:root, nur für root lesbar --
# und der Container muss sie lesen können, bevor irgendetwas anderes läuft. Deshalb
# startet das Abbild als root (siehe Dockerfile: kein `USER` mehr gesetzt) und hat sie
# oben bereits gelesen. Ab hier braucht niemand mehr erhöhte Rechte, und der Dienst
# selbst soll -- wie bisher -- unprivilegiert laufen: das ist eine bewusste Eigenschaft
# dieses Abbilds (siehe CLAUDE.md), keine Nachlässigkeit, die dieser Umstieg aufgeben
# darf. `setpriv` ist Teil von util-linux und im Basisabbild schon vorhanden -- kein
# zusätzliches Paket dafür.
#
# Der gewöhnliche docker-compose-Betrieb ist von diesem Block nicht betroffen: startet
# ein Operator den Container explizit mit `user:` (etwa dem bisherigen Standard, uid
# 10001), ist `id -u` hier nie `0`, und der Block läuft nie -- unverändertes Verhalten.
# Ohne `user:`-Angabe startet der Container jetzt zwar kurz als root statt direkt als
# `thermoctl`, faellt aber noch vor `alembic` auf denselben unprivilegierten Benutzer
# zurück wie bisher; der laufende Dienst selbst ist in beiden Fällen unverändert
# unprivilegiert. Die zweite Bedingung ist dieselbe Markierung wie oben -- verhindert,
# dass ein zweiter Durchlauf (falls `id -u` danach aus irgendeinem Grund wieder `0`
# meldet) sich selbst erneut re-execen würde.
datenverzeichnis="${THERMOCTL_DATA_DIR:-/data}"
if [ "$(id -u)" = "0" ] && [ -z "${THERMOCTL_ENTRYPOINT_UNPRIVILEGED:-}" ]; then
    chown thermoctl:thermoctl "$datenverzeichnis"
    export THERMOCTL_ENTRYPOINT_UNPRIVILEGED=1
    exec setpriv --reuid=thermoctl --regid=thermoctl --init-groups "$0"
fi

alembic -x container_start=1 upgrade head

# Matter-Bridge (optional, experimentell): läuft als zusätzlicher Prozess neben thermoctl,
# im selben Abbild und unter demselben unprivilegierten Benutzer. Sie spricht nur per MQTT
# mit thermoctl und benutzt dessen Datenbank nicht. Eine Trennung erzwingt das nicht:
# gleicher Benutzer heißt, dass ein übernommener Bridge-Prozess /data lesen könnte.
#
# Sicherheitsabwägung (Heizungssteuerung): Ein Absturz oder eine Fehlkonfiguration der
# Bridge darf thermoctl NICHT stoppen -- anders als beim MCP-Dienst unten, dessen Ende den
# Container beendet. Endet die Bridge, steht das mit Exit-Code im Log, thermoctl läuft
# weiter. Es gibt bewusst keinen automatischen Neustart: ein Neustart-Schleifenlärm wegen
# einer falschen MQTT-Adresse wäre schlimmer als eine Bridge, die erst mit dem nächsten
# Container-Start wieder da ist; der Betreiber sieht die Meldung im Log und behebt die
# Ursache. Der Healthcheck des Abbilds prüft weiter nur thermoctl.
matter_pid=""

matter_bridge_signal() {
    if [ -n "$matter_pid" ]; then
        kill "$matter_pid" 2>/dev/null || :
    fi
}

matter_bridge_abwarten() {
    if [ -n "$matter_pid" ]; then
        wait "$matter_pid" 2>/dev/null || :
    fi
}

matter_bridge_stoppen() {
    matter_bridge_signal
    matter_bridge_abwarten
}

matter_bridge_starten() {
    # THERMOCTL_MATTER_BRIDGE_SCRIPT ist nur für Tests da.
    bridge_skript="${THERMOCTL_MATTER_BRIDGE_SCRIPT:-/opt/matter-bridge/main.mjs}"
    # Der Speicher enthält die Schlüssel der gekoppelten Controller: Modus 700. Ein vom
    # Betreiber gesetztes MATTER_BRIDGE_STORAGE_DIR bleibt unangetastet.
    bridge_speicher="${MATTER_BRIDGE_STORAGE_DIR:-}"
    speicher_ziel="${bridge_speicher:-$datenverzeichnis/matter-bridge}"
    # Ein abgebrochenes `thermoctl datenpunkt wiederherstellen`: ein fehlender oder neu
    # angelegter Speicher hieße eine neue Matter-Fabric.
    if [ -e "${speicher_ziel%/}.restore-pending" ]; then
        echo "thermoctl: Matter-Bridge nicht gestartet: Wiederherstellung ihres Speichers ist unvollständig. Denselben Aufruf 'thermoctl datenpunkt wiederherstellen' wiederholen. thermoctl läuft weiter." >&2
        return 0
    fi
    if [ -z "$bridge_speicher" ]; then
        bridge_speicher="$datenverzeichnis/matter-bridge"
        if ! { mkdir -p "$bridge_speicher" && chmod 700 "$bridge_speicher"; }; then
            echo "thermoctl: Matter-Bridge nicht gestartet: Speicherverzeichnis '$bridge_speicher' ist nicht anlegbar. thermoctl läuft weiter." >&2
            return 0
        fi
    fi
    (
        kind_pid=""
        zonendatei=""
        # Die Subshell beendet sich im Signalfall selbst; node bekommt 5 s, sauber zu
        # schließen (Matter-Speicher). Danach SIGKILL: eine hängende Bridge darf weder den
        # Container offen halten noch die Restart-Policy blockieren. 5 s liegen unter
        # Dockers Stopp-Frist von 10 s.
        bridge_beenden() {
            if [ -n "$zonendatei" ]; then
                rm -f "$zonendatei" 2>/dev/null || :
            fi
            [ -n "$kind_pid" ] || return 0
            kill "$kind_pid" 2>/dev/null || :
            (sleep 5; kill -9 "$kind_pid") >/dev/null 2>&1 &
            waechter_pid=$!
            wait "$kind_pid" 2>/dev/null || :
            kill "$waechter_pid" 2>/dev/null || :
        }
        trap 'bridge_beenden; exit 143' HUP INT TERM
        if [ "${THERMOCTL_ENTRYPOINT_ADDON:-}" = 1 ] &&
            [ -z "${MATTER_BRIDGE_ZONES+x}" ] && [ -z "${MATTER_BRIDGE_CONFIG+x}" ]; then
            # Nur dieser Nebenprozess wartet auf die DB. stdout enthält die Zonen,
            # stderr könnte Konfigurationswerte enthalten und bleibt deshalb unterdrückt.
            # Großzügige Frist: Auf kleinen Rechnern braucht der Python-Start neben dem
            # anlaufenden Dienst deutlich mehr als ein paar Sekunden.
            zonen=""
            if zonendatei="$(mktemp 2>/dev/null)"; then
                timeout -k 1 "${THERMOCTL_MATTER_ZONE_TIMEOUT:-60}" \
                    thermoctl matter-zones > "$zonendatei" 2>/dev/null &
                kind_pid=$!
                if wait "$kind_pid"; then
                    zonen="$(cat "$zonendatei" 2>/dev/null)" || zonen=""
                fi
                kind_pid=""
                rm -f "$zonendatei" 2>/dev/null || :
                zonendatei=""
            fi
            if [ -z "$zonen" ] || [ "$zonen" = "[]" ]; then
                echo "thermoctl: Matter-Bridge nicht gestartet: keine Zonen ermittelt. Mindestens eine Zone anlegen, bei Bedarf die Datenbank prüfen und das Add-on neu starten." >&2
                exit 0
            fi
            export MATTER_BRIDGE_ZONES="$zonen"
        fi
        # Betriebsart für die Matter-Basisangaben; die Markierung selbst entfällt gleich.
        MATTER_BRIDGE_RUNTIME=docker
        if [ "${THERMOCTL_ENTRYPOINT_ADDON:-}" = 1 ]; then
            MATTER_BRIDGE_RUNTIME=addon
        fi
        export MATTER_BRIDGE_RUNTIME
        # Die Bridge braucht nur ihre MATTER_BRIDGE_*-Einstellungen. Alles, was thermoctl
        # gehört (Schlüssel, Datenbank-URL, Zugangsdaten, Supervisor-Token), bleibt dort.
        for name in $(env | sed -n 's/^\(THERMOCTL_[A-Za-z0-9_]*\)=.*/\1/p'); do
            unset "$name"
        done
        unset SUPERVISOR_TOKEN
        # node:sqlite (Matter.js-Speicher) ist in Node 22 noch experimentell; die Warnung
        # stünde sonst bei jedem Start im Log. Nur für diesen Prozess gesetzt.
        NODE_OPTIONS="${NODE_OPTIONS:---disable-warning=ExperimentalWarning}"
        export NODE_OPTIONS
        MATTER_BRIDGE_STORAGE_DIR="$bridge_speicher"
        export MATTER_BRIDGE_STORAGE_DIR
        node "$bridge_skript" & kind_pid=$!
        rc=0
        wait "$kind_pid" || rc=$?
        echo "thermoctl: Matter-Bridge beendet (Code $rc); thermoctl läuft weiter, die Bridge wird nicht neu gestartet. Ursache in den Zeilen davor." >&2
    ) &
    matter_pid=$!
}

case "${THERMOCTL_MATTER_BRIDGE:-off}" in
    on) matter_bridge_starten ;;
    off) ;;
    *)
        echo "thermoctl: THERMOCTL_MATTER_BRIDGE ist ungültig (erlaubt: on, off); die Matter-Bridge bleibt aus." >&2
        ;;
esac

if [ "${THERMOCTL_MCP_MODE:-off}" = "port" ]; then
    # POSIX-sh kennt kein portables `wait -n`: beide Kinder melden ihr Ende samt
    # Exit-Code ("web 3") über eine FIFO. Sobald eines endet, werden beide beendet und
    # der Container stoppt.
    laufzeitverzeichnis="$(mktemp -d)"
    mkfifo "$laufzeitverzeichnis/ende"
    # Die FIFO bleibt hier bis zum Schluss lesend und schreibend offen (fd 3). Früher
    # öffnete jede Runde der Leseschleife sie neu und schloss sie nach der ersten Zeile.
    # Endeten Web und MCP gleichzeitig, blockierte die zweite Teil-Shell danach beim
    # Öffnen ohne Leser; erreichte sie das SIGTERM unten knapp *vor* dem Öffnen, lief
    # ihr Trap ins Leere, und `wait` hing für immer (Container „läuft“ ohne Dienst).
    # Mit dem offenen Leser kehrt jedes Öffnen sofort zurück, eine zweite Meldung landet
    # ungelesen im Puffer, und ein durch SIGCHLD unterbrochenes `read` verliert nichts.
    # Ein FIFO mit O_RDWR öffnen ist unter Linux (fifo(7)) und macOS festgelegt.
    exec 3<>"$laufzeitverzeichnis/ende"
    web_pid=""
    mcp_pid=""
    # Der EXIT-Trap räumt nur auf und beendet nichts. Die Signal-Traps müssen dagegen
    # selbst `exit` aufrufen: ein Trap allein führt das Skript nach dem Handler fort, die
    # Leseschleife unten drehte dann mit gelöschter FIFO ohne Pause und der Container
    # stoppte nie sauber (Docker schickt nach 10 s SIGKILL). 143 = 128 + SIGTERM.
    trap 'rm -rf "$laufzeitverzeichnis"' EXIT
    trap 'kill "$web_pid" "$mcp_pid" 2>/dev/null || :; matter_bridge_stoppen; exit 143' HUP INT TERM
    # Die Subshell beendet sich im Signalfall selbst (`exit 143`), sonst würde sie nach
    # dem Handler weiterlaufen und auf die FIFO schreiben wollen.
    (
        trap 'kill "$kind_pid" 2>/dev/null || :; exit 143' HUP INT TERM
        exec 3>&-
        thermoctl & kind_pid=$!
        rc=0
        wait "$kind_pid" || rc=$?
        echo "web $rc" > "$laufzeitverzeichnis/ende"
    ) &
    web_pid=$!
    (
        trap 'kill "$kind_pid" 2>/dev/null || :; exit 143' HUP INT TERM
        exec 3>&-
        thermoctl-mcp --http & kind_pid=$!
        rc=0
        wait "$kind_pid" || rc=$?
        echo "mcp $rc" > "$laufzeitverzeichnis/ende"
    ) &
    mcp_pid=$!
    while ! read -r beendet code <&3; do
        : # SIGCHLD kann das blockierende Lesen unterbrechen; erneut warten.
    done
    kill "$web_pid" "$mcp_pid" 2>/dev/null || :
    wait "$web_pid" 2>/dev/null || :
    wait "$mcp_pid" 2>/dev/null || :
    matter_bridge_stoppen
    echo "thermoctl: Dienst '$beendet' hat sich mit Code $code beendet; der Container stoppt." >&2
    # Ein Dienst, der sich beendet hat, ist im Container immer ein Fehlerfall, auch bei
    # Code 0 -- sonst hielte `restart: on-failure` bzw. der Add-on-Watchdog den Container
    # nach einem stillen Ende eines Kindes für gesund beendet und startete nicht neu.
    if [ "$code" -gt 0 ] 2>/dev/null; then
        exit "$code"
    fi
    exit 1
fi
if [ -n "$matter_pid" ]; then
    # Mit Bridge bleibt dieses Skript Elternprozess (kein `exec`), damit SIGTERM beide
    # erreicht und die Bridge mit thermoctl endet. Ohne Bridge bleibt es beim `exec` unten.
    web_pid=""
    # Erst beide signalisieren, dann warten: fährt thermoctl langsam herunter, hat die
    # Bridge ihre Zeit zum Schließen trotzdem.
    trap 'kill "$web_pid" 2>/dev/null || :; matter_bridge_signal; wait "$web_pid" 2>/dev/null || :; matter_bridge_abwarten; exit 143' HUP INT TERM
    thermoctl & web_pid=$!
    rc=0
    wait "$web_pid" || rc=$?
    matter_bridge_stoppen
    exit "$rc"
fi
exec thermoctl
