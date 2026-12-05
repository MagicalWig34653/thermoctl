# Stufe 1: Svelte-Oberfläche bauen. Node bleibt für die Oberfläche in dieser Stufe, das
# Endabbild enthält davon nur das Ergebnis (static/app/). Die Ausgabe geht laut
# vite.config.ts nach ../thermoctl/web/static/app, daher die gespiegelte
# Verzeichnisstruktur.
#
# Geändert am 2026-11-29 (Entscheidung des Projektinhabers: die Matter-Bridge ist ein
# Feature von thermoctl, kein gesonderter Container): Das Endabbild enthält jetzt doch
# Node -- ausschließlich als Laufzeit der optionalen Matter-Bridge (Stufe 2 und unten).
# Sie läuft nur mit THERMOCTL_MATTER_BRIDGE=on; ohne den Schalter ist die Node-Laufzeit
# ungenutzt, macht das Abbild aber größer.
#
# Gebaut wird auf der Plattform des Bauhosts, nicht je Zielarchitektur: Das Ergebnis sind
# statische Dateien, die für alle Architekturen gleich sind. Unter QEMU (arm64 auf einem
# amd64-Läufer) blieb `vite build` zweimal ohne Fehlermeldung stehen.
FROM --platform=$BUILDPLATFORM node:26-slim AS frontend
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend ./
RUN npm run build

# Stufe 2: Matter-Bridge (matter-bridge/). Matter.js 0.18.0 verlangt Node 20.19 bis <21
# oder >=22.13; Node 22 erfüllt das. Dieselbe Debian-Hauptversion (trixie) wie das
# Python-Basisabbild unten, damit die aus dieser Stufe kopierte node-Binärdatei gegen
# dieselbe glibc läuft, gegen die sie gebaut wurde. Keine nativen Module in den
# Abhängigkeiten (geprüft: keine .node-Dateien, kein Installationsskript) -- `npm ci`
# liefert dieselben Dateien für beide Architekturen.
FROM node:22-trixie-slim AS matter-bridge
WORKDIR /opt/matter-bridge
COPY matter-bridge/package.json matter-bridge/package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund
COPY matter-bridge/*.mjs ./

FROM python:3.14-slim AS build
WORKDIR /build
COPY pyproject.toml LICENSE ./
COPY thermoctl ./thermoctl
COPY --from=frontend /src/thermoctl/web/static/app ./thermoctl/web/static/app
RUN pip install --no-cache-dir --prefix=/install ".[mcp]"

FROM python:3.14-slim
LABEL org.opencontainers.image.licenses="AGPL-3.0-only"
# Native Clients für konsistente MariaDB-Datenpunkte und deren Wiederherstellung.
RUN apt-get update \
    && apt-get install -y --no-install-recommends mariadb-client \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --create-home --uid 10001 thermoctl
COPY --from=build /install /usr/local
# Node-Laufzeit und Matter-Bridge, nur für die Bridge (THERMOCTL_MATTER_BRIDGE=on in
# docker/entrypoint.sh). Beides gehört root und ist für den Dienstbenutzer nur lesbar.
# Die Bridge hat keinen eigenen HEALTHCHECK mehr: der Healthcheck unten gilt thermoctl.
COPY --from=matter-bridge /usr/local/bin/node /usr/local/bin/node
COPY --from=matter-bridge /opt/matter-bridge /opt/matter-bridge
# Die Bridge meldet die Versionsnummer von thermoctl über Matter und liest sie aus
# `../pyproject.toml` -- dieselbe Datei wie im Repository, keine zweite Quelle.
COPY pyproject.toml /opt/pyproject.toml
COPY migrations /app/migrations
COPY alembic.ini /app/alembic.ini
COPY docker/entrypoint.sh /usr/local/bin/entrypoint.sh
COPY docker/thermoctl_optionen.py /usr/local/bin/thermoctl_optionen.py
COPY docker/thermoctl_ingress.py /usr/local/bin/thermoctl_ingress.py
# Kein `USER thermoctl` hier: der Home-Assistant-Supervisor legt /data/options.json
# selbst an -- root:root, nur für root lesbar -- und der Container muss sie lesen
# können, bevor er überhaupt weiß, wie er sich konfigurieren soll. Das Abbild startet
# deshalb als root; `docker/entrypoint.sh` liest die Optionsdatei, sorgt dafür, dass
# /data (SQLite-Datenbank inbegriffen) für den Dienst beschreibbar ist, und gibt die
# Rechte an den unprivilegierten Benutzer `thermoctl` ab, bevor `alembic` oder der
# Dienst selbst laufen -- der läuft also weiterhin unprivilegiert, wie zuvor.
# Für den gewöhnlichen docker-compose-Betrieb ohne eigenes `user:` ändert das nichts
# am Ergebnis, nur den Zwischenschritt; ein Operator, der den Container heute explizit
# mit `user:` festnagelt (etwa dem bisherigen Standard, uid 10001), startet weiterhin
# direkt als dieser Benutzer, und der Rechteabgabe-Block in entrypoint.sh greift dann
# gar nicht erst.
RUN chmod +x /usr/local/bin/entrypoint.sh && mkdir -p /data && chown thermoctl /data
WORKDIR /app
VOLUME ["/data"]
# Der Web-Port bleibt dokumentiert; der MCP-Port ist konfigurierbar und wird in Compose veröffentlicht.
EXPOSE 8000
# 5540 ist der Matter-Port der optionalen Bridge (TCP und UDP; mDNS braucht außerdem UDP 5353
# im selben Netz, siehe matter-bridge/README.md).
EXPOSE 5540/udp 5540/tcp
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/healthz')"
ENTRYPOINT ["entrypoint.sh"]
