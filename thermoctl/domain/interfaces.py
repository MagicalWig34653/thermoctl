"""What is connected to this plant from the outside -- and whether it is really running.

The service talks to external endpoints, and up to now you had to check `.env` to
know which of them are configured. No `.env` answers two questions: whether a
configuration actually *works*, and where a value actually comes from.

**Why most settings are read-only.** Apart from the Meross account, these are read
at startup. The MQTT connection, for instance, is established exactly once during the
service's lifecycle. A switch in the interface would therefore only take effect after a
restart -- and a switch that looks like it worked is worse than no switch at all. The
page instead states which variable to set. Whatever can genuinely be flipped at runtime
lives under Operation and Settings, and is linked from here.

**Secrets never appear here.** The page shows *whether* a password or token is set,
never which one. Principle 2.
"""

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from thermoctl.config import Settings, meross_credentials_configured
from thermoctl.db.models.credential import ApiToken
from thermoctl.db.models.zone import Zone
from thermoctl.domain import matter_bridge
from thermoctl.domain.fault_notice import with_recipient
from thermoctl.domain.meross_account import MerossAttempt, with_account
from thermoctl.domain.mqtt_topics import command_topics, states_topics
from thermoctl.domain.setting_row import read_setting


@dataclass(frozen=True)
class Detail:
    """A single value of an interface, together with its origin."""

    name: str
    value: str
    source: str  # "Umgebung", "Standard" oder "Datenbank"
    variable: str | None = None


@dataclass(frozen=True)
class Interface:
    key: str
    name: str
    purpose: str
    state: str  # "running", "configured", "off", "missing", "starting", "stopped", "error"
    finding: str
    details: list[Detail] = field(default_factory=list)
    hint: str | None = None
    more: tuple[str, str] | None = None  # (Beschriftung, Pfad innerhalb der Oberfläche unter /app)
    last_attempt_at: datetime | None = None


@dataclass(frozen=True)
class HomebridgeZone:
    """One zone's ready-to-copy `mqtt-thing` accessory configuration.

    Everything but the placeholders (broker credentials) is built from what the
    production MQTT client actually uses -- the zone's real topics from
    `domain/mqtt_topics.py` and, when configured, the real broker address.
    See `docs/homebridge.md` for why the configuration looks exactly like this.
    """

    zone_id: int
    zone_name: str
    config_json: str


def homebridge_broker_url(settings: Settings) -> str | None:
    """The broker address Homebridge should connect to.

    Homebridge talks to the *same* broker thermoctl itself connects to -- just with
    its own, separately scoped account (docs/homebridge.md, "Broker-Rechte"). `None`
    when no host is configured; the caller decides what placeholder to show instead.
    """
    if settings.mqtt_host is None:
        return None
    scheme = "mqtts" if settings.mqtt_tls else "mqtt"
    return f"{scheme}://{settings.mqtt_host}:{settings.mqtt_port}"


def homebridge_zone_configs(
    zones: Sequence[Zone], settings: Settings
) -> list[HomebridgeZone]:
    """Builds one ready-to-copy `mqtt-thing` configuration per zone.

    The topics come from `states_topics`/`command_topics` -- the same functions the
    real MQTT client calls -- not from a second, hand-written copy of the strings.
    That is the whole point: this is the one place besides the production client
    itself that may know these paths, so the page and the wire can never disagree.
    The value mapping (HomeKit's 0/1/3 against thermoctl's own `off`/`manual`/`auto`)
    and the reasons behind every field are documented once, in `docs/homebridge.md`,
    and not repeated here.

    Broker credentials are never real: Homebridge needs its own, narrowly scoped
    account (principle 2, and docs/mqtt.md, "Den Broker absichern"), not thermoctl's.

    **Why `heatingCoolingStateValues` carries thermoctl's own vocabulary, not
    HomeKit's numbers.** `mqtt-thing`'s `multiCharacteristic` (used for both the
    current and the target heating/cooling state) looks up this *one* shared list
    by HomeKit index to encode, and builds its reverse lookup from the same list to
    decode -- `apply`, when present, runs *around* that lookup, not instead of it.
    Setting the list itself to `["off", "manual", "<Platzhalter>", "auto"]` means
    the target characteristic needs no `apply` at all: HomeKit's numeric set/get
    already becomes exactly the string thermoctl's `command/operating_mode` and
    `state/operating_mode` expect. Only the *current* state topic
    (`state/would_heat`, `"true"`/`"false"`) speaks a different vocabulary from the
    shared list, so it alone keeps an `apply` -- translating into the same list's
    strings, never into a HomeKit number. The placeholder at index 2 (Kühlen) is a
    value neither this `apply` nor thermoctl's own `operating_mode` topic ever
    produces, and one `commands.py::OPERATING_MODES` does not accept either -- so
    even a client that bypasses `restrictHeatingCoolingState` and sends index 2
    anyway ends up with a command thermoctl safely rejects, not one that is
    silently reinterpreted as a real mode.
    """
    broker_url = homebridge_broker_url(settings) or "mqtts://<broker-adresse>:8883"
    configs: list[HomebridgeZone] = []
    for zone in zones:
        state = states_topics(zone.id, settings.mqtt_prefix)
        command = command_topics(zone.id, settings.mqtt_prefix)
        payload = {
            "accessory": "mqttthing",
            "type": "thermostat",
            "name": zone.display_name,
            "url": broker_url,
            "username": "homebridge",
            "password": "<eigenes-broker-passwort>",
            "mqttOptions": {"protocolVersion": 5},
            "topics": {
                "getCurrentTemperature": {
                    "topic": state.current_temperature,
                    # An unmeasured zone publishes an empty payload (retain-clearing
                    # `_as_text(None)`, services/publishing.py) -- Home Assistant
                    # ignores that gracefully, but mqtt-thing's own float parser
                    # turns it into 0, which HAP then rejects as below
                    # `minTemperature`. Returning `undefined` here makes mqtt-thing
                    # drop the message instead of acting on it (mqttlib.js: "stop
                    # publish"/no-op on `decoded !== undefined`), leaving the last
                    # known value in place.
                    "apply": (
                        "return (message.toString() === '') "
                        "? undefined : parseFloat(message.toString());"
                    ),
                },
                "getTargetTemperature": {"topic": state.setpoint},
                "setTargetTemperature": {"topic": command.setpoint},
                "getCurrentHeatingCoolingState": {
                    "topic": state.would_heat,
                    # `message` is the raw MQTT payload (a Buffer), not a string --
                    # `.toString()` is required, a bare `message === 'true'` would
                    # never match. Decodes into the *same* vocabulary as
                    # `heatingCoolingStateValues` below, not into a HomeKit number.
                    "apply": (
                        "return (message.toString() === 'true') "
                        "? 'manual' : 'off';"
                    ),
                },
                "getTargetHeatingCoolingState": {"topic": state.operating_mode},
                "setTargetHeatingCoolingState": {"topic": command.operating_mode},
            },
            # Index 0/1/3 as thermoctl's own mode codes -- HomeKit's numeric
            # get/set then needs no translating `apply` at all (see the docstring
            # above). Index 2 (Kühlen) is deliberately a value nobody ever sends or
            # accepts, not a copy of one of the other three.
            "heatingCoolingStateValues": ["off", "manual", "kuehlen_nicht_unterstuetzt", "auto"],
            "restrictHeatingCoolingState": [0, 1, 3],
            "minTemperature": 10,
            "maxTemperature": 30,
        }
        configs.append(
            HomebridgeZone(
                zone_id=zone.id,
                zone_name=zone.display_name,
                config_json=json.dumps(payload, indent=4, ensure_ascii=False),
            )
        )
    return configs


def _yes_no(set_value: bool) -> str:
    """For secrets: whether something is set, never what."""
    return "hinterlegt" if set_value else "nicht hinterlegt"


def _external_zigbee(
    settings: Settings, connected: bool, bridge_reachable: bool | None,
) -> Interface:
    if not connected:
        state, finding = "missing", "Der externe MQTT-Broker ist nicht verbunden."
    elif bridge_reachable is True:
        state, finding = "running", "Die externe Zigbee2MQTT-Brücke meldet sich."
    elif bridge_reachable is False:
        state, finding = "missing", "Der Broker ist verbunden, die externe Brücke ist offline."
    else:
        state, finding = (
            "configured", "Broker verbunden, die Brücke hat noch keinen Status gemeldet."
        )
    host = settings.z2m_external_host
    if host and ":" in host:
        host = f"[{host}]"
    scheme = "mqtts" if settings.z2m_external_tls else "mqtt"
    password_configured = (
        settings.z2m_external_password is not None
        or settings.z2m_external_password_file is not None
    )
    return Interface(
        "mqtt", "Zigbee2MQTT (extern)",
        "Empfängt Messwerte der ausgewählten Geräte am externen MQTT-Broker.",
        state, finding,
        [
            Detail("Verbindung", f"{scheme}://{host}:{settings.z2m_external_port}",
                   "Umgebung", "THERMOCTL_Z2M_EXTERNAL_HOST"),
            Detail("Basis-Topic", settings.z2m_external_base_topic,
                   "Umgebung", "THERMOCTL_Z2M_EXTERNAL_BASE_TOPIC"),
            Detail("Ausgewählte Geräte", str(len(settings.z2m_external_devices)),
                   "Umgebung", "THERMOCTL_Z2M_EXTERNAL_DEVICES"),
            Detail("Betriebsart", "Lesen und schalten" if settings.z2m_external_allow_switching
                   else "Nur lesen", "Umgebung", "THERMOCTL_Z2M_EXTERNAL_ALLOW_SWITCHING"),
            Detail("Passwort", _yes_no(password_configured), "Umgebung"),
        ],
        more=("Geräte ansehen", "/geraete/liste"),
    )


_MEROSS_FINDINGS = {
    "rejected": (
        "error",
        "Meross hat die Anmeldung abgelehnt. Prüfe E-Mail und Passwort in der Meross-App "
        "und speichere die korrigierten Angaben im Abschnitt „Meross-Konto“ unter den "
        "Verbindungen.",
    ),
    "unavailable": (
        "error",
        "Die Anmeldung bei Meross ist fehlgeschlagen. Versuche es später erneut.",
    ),
    "network": (
        "error",
        "Meross ist nicht erreichbar. Prüfe die Internetverbindung und die Adresse der "
        "Meross-Wolke im Abschnitt „Meross-Konto“ unter den Verbindungen.",
    ),
    "signed_in": ("configured", "Anmeldung erfolgreich. Der Geräteabgleich steht noch aus."),
    "list_failed": (
        "error",
        "Die Geräteliste konnte nicht geladen werden. Prüfe in der Meross-App, "
        "ob deine Geräte erreichbar sind.",
    ),
    "empty": (
        "configured",
        "Anmeldung erfolgreich. Keine Geräte gefunden. Füge sie in der Meross-App hinzu.",
    ),
    "devices": ("running", "Anmeldung erfolgreich. Geräte gefunden."),
}


def overview(
    session: Session, settings: Settings, bridge_reachable: bool | None,
    *, external_connected: bool = False,
    meross_attempt: Callable[[Settings], MerossAttempt | None] | None = None,
) -> list[Interface]:
    """The state of all endpoints, in the order in which they get configured."""
    default = Settings.model_fields

    def source(field_name: str, current: object) -> str:
        default_value = default[field_name].default
        return "Standard" if current == default_value else "Umgebung"

    active_tokens = (
        session.scalar(
            select(ApiToken.id).where(ApiToken.revoked_at.is_(None)).limit(1)
        )
        is not None
    )

    items: list[Interface] = []

    # --- Zigbee2MQTT ---------------------------------------------------------
    if settings.z2m_external_host is not None:
        items.append(_external_zigbee(settings, external_connected, bridge_reachable))
    else:
        if not settings.mqtt_enabled:
            mqtt_state, mqtt_finding = (
                "off",
                "Ausgeschaltet. Ohne sie kommen keine Messwerte an und die Anlage regelt nichts.",
            )
        elif settings.mqtt_host is None:
            mqtt_state, mqtt_finding = (
                "missing",
                "Eingeschaltet, aber ohne Broker-Adresse — so kommt keine Verbindung zustande.",
            )
        elif bridge_reachable is True:
            mqtt_state, mqtt_finding = ("running", "Die Brücke meldet sich.")
        elif bridge_reachable is False:
            mqtt_state, mqtt_finding = (
                "missing",
                "Verbunden, aber die Zigbee2MQTT-Brücke meldet sich nicht.",
            )
        else:
            mqtt_state, mqtt_finding = (
                "configured",
                "Eingerichtet; seit dem Start kam noch keine Zustandsmeldung der Brücke.",
            )

        items.append(
            Interface(
                "mqtt",
                "Zigbee2MQTT",
                "Empfängt Messwerte. Erst scharf und danach neu gestartet gehen Sollwerte "
                "an selbstregelnde Thermostatventile und Ein/Aus-Befehle an gewöhnliche "
                "Aktoren.",
                mqtt_state,
                mqtt_finding,
                [
                    Detail("Eingeschaltet", "ja" if settings.mqtt_enabled else "nein",
                           source("mqtt_enabled", settings.mqtt_enabled),
                           "THERMOCTL_MQTT_ENABLED"),
                    Detail("Verbindung", settings.sanitized_mqtt_connection(),
                           source("mqtt_host", settings.mqtt_host), "THERMOCTL_MQTT_HOST"),
                    Detail("TLS", "ja" if settings.mqtt_tls else "nein",
                           source("mqtt_tls", settings.mqtt_tls), "THERMOCTL_MQTT_TLS"),
                    Detail("Basis-Topic", settings.mqtt_base_topic,
                           source("mqtt_base_topic", settings.mqtt_base_topic),
                           "THERMOCTL_MQTT_BASE_TOPIC"),
                    Detail("Passwort", _yes_no(settings.mqtt_password is not None),
                           "Umgebung" if settings.mqtt_password else "Standard",
                           "THERMOCTL_MQTT_PASSWORD"),
                ],
                more=("Geräte ansehen", "/geraete/liste"),
            )
        )

    # --- REST ----------------------------------------------------------------
    items.append(
        Interface(
            "rest",
            "REST-Schnittstelle",
            "Für eigene Skripte und fremde Systeme. Immer da, aber ohne Token nutzlos.",
            "running" if active_tokens else "configured",
            (
                "Erreichbar unter /api/v1; mindestens ein Token ist ausgestellt."
                if active_tokens
                else "Erreichbar unter /api/v1, aber es gibt kein gültiges Token — "
                "damit kommt niemand hinein."
            ),
            [Detail("Beschreibung", "/docs", "Standard")],
            more=("Tokens verwalten", "/personen/tokens"),
        )
    )

    # --- MCP -----------------------------------------------------------------
    hat_mcp = settings.mcp_token is not None
    items.append(
        Interface(
            "mcp",
            "MCP-Server",
            "Damit ein Sprachmodell die Anlage lesen und im Alltag bedienen kann.",
            "configured" if hat_mcp else "off",
            (
                "Ein Token ist hinterlegt. Der Server läuft als eigener Prozess "
                "(thermoctl-mcp), nicht in diesem hier."
                if hat_mcp
                else "Kein Token hinterlegt — der MCP-Server startet ohne eines nicht."
            ),
            [
                Detail("Token", _yes_no(hat_mcp),
                       "Umgebung" if hat_mcp else "Standard", "THERMOCTL_MCP_TOKEN"),
            ],
            hint=(
                "Scharf schalten kann der MCP-Server bewusst nicht — nur zurücknehmen."
                if hat_mcp
                else None
            ),
        )
    )

    # --- Passkeys ------------------------------------------------------------
    items.append(
        Interface(
            "passkeys",
            "Passkeys",
            "Anmeldung ohne Passwort, mit dem Gerät als Schlüssel.",
            "configured" if settings.passkeys_available() else "off",
            (
                "Eingerichtet. Wer noch keinen hinterlegt hat, meldet sich weiter "
                "mit Passwort an."
                if settings.passkeys_available()
                else "Ohne die Kennung der Gegenstelle (RP-ID) bietet die Anmeldung "
                "keine Passkeys an."
            ),
            [
                Detail("RP-ID", settings.passkey_rp_id or "—",
                       "Umgebung" if settings.passkey_rp_id else "Standard",
                       "THERMOCTL_PASSKEY_RP_ID"),
                Detail("Erlaubter Ursprung", settings.passkey_allowed_origin() or "—",
                       "Umgebung" if settings.passkey_rp_id else "Standard",
                       "THERMOCTL_PASSKEY_ORIGIN"),
            ],
            more=("Eigene Passkeys", "/konto"),
        )
    )

    # --- Notifications ---------------------------------------------------------
    recipient = with_recipient(session, settings)
    hat_webhook = recipient.notify_webhook is not None
    row = read_setting(session)

    def origin(stored: str | None, set_value: object) -> str:
        if stored is not None:
            return "Datenbank"
        return "Umgebung" if set_value else "Standard"
    items.append(
        Interface(
            "benachrichtigung",
            "Benachrichtigungen",
            "Meldet Störungen an eine Adresse — ausgefallene Sensoren, stille Brücke.",
            "configured" if hat_webhook else "off",
            (
                "Störungen gehen an die hinterlegte Adresse."
                if hat_webhook
                else "Keine Adresse hinterlegt. Störungen stehen dann nur im Protokoll "
                "und in der Oberfläche."
            ),
            [
                Detail("Adresse", recipient.notify_webhook or "—",
                       origin(row.notify_webhook if row else None, hat_webhook),
                       "THERMOCTL_NOTIFY_WEBHOOK"),
                Detail("Token", _yes_no(recipient.notify_webhook_token is not None),
                       origin(row.notify_webhook_token if row else None,
                              recipient.notify_webhook_token),
                       "THERMOCTL_NOTIFY_WEBHOOK_TOKEN"),
            ],
        )
    )

    # --- Meross --------------------------------------------------------------
    # `hat_meross` braucht E-Mail **und** Passwort -- der Abgleich (services/
    # meross_discovery.py) kann sich mit nur der Hälfte gar nicht erst anmelden.
    account = with_account(session, settings)
    email_hinterlegt = account.meross_email is not None
    hat_meross = meross_credentials_configured(account)
    attempt = meross_attempt(account) if meross_attempt else None
    if not email_hinterlegt and account.meross_password is None:
        meross_state, meross_finding = "off", "Keine Zugangsdaten hinterlegt."
    elif not hat_meross:
        meross_state, meross_finding = (
            "missing",
            "Nur die E-Mail-Adresse oder nur das Passwort ist hinterlegt — zum "
            "Anmelden fehlt die jeweils andere Hälfte.",
        )
    elif attempt is None:
        meross_state, meross_finding = (
            "starting", "Die Anmeldung steht noch aus. Der Abgleich kann eine Minute dauern."
        )
    else:
        meross_state, meross_finding = _MEROSS_FINDINGS[attempt.outcome]
    items.append(
        Interface(
            "meross",
            "Meross",
            "Schaltsteckdosen als zweiter Aktortyp neben den Zigbee-Ventilen.",
            meross_state,
            meross_finding,
            [
                Detail("Konto", account.meross_email or "—",
                       origin(row.meross_email if row else None, account.meross_email),
                       "THERMOCTL_MEROSS_EMAIL"),
                Detail("Passwort", _yes_no(account.meross_password is not None),
                       origin(row.meross_password if row else None, account.meross_password),
                       "THERMOCTL_MEROSS_PASSWORD"),
                Detail("Adresse", account.meross_api_base,
                       origin(row.meross_api_base if row else None,
                              "meross_api_base" in settings.model_fields_set),
                       "THERMOCTL_MEROSS_API_BASE"),
            ],
            last_attempt_at=attempt.at if attempt else None,
            hint=(
                "Geräteerkennung und Schaltweg sind gebaut und gegen ein echtes Konto "
                "geprüft: Anmeldung und Geräteliste über HTTP, das Schalten über MQTT. "
                "Der frühere HTTP-Pfad zum Schalten existiert nicht — die Wolke "
                "antwortet dort mit 404. Nachgemessen sind Anmeldung, Geräteliste und "
                "ein `SET Appliance.Control.ToggleX` gegen echte Geräte, bestätigt mit "
                "`SETACK` und einem hochgezählten `lmTime`. Meross-Steckdosen sind mit "
                "dem Regelkreis verdrahtet; Befehle gehen scharf und nach einem "
                "Neustart über diesen Schaltweg hinaus."
            ),
        )
    )

    # --- Home Assistant ------------------------------------------------------
    items.append(
        Interface(
            "homeassistant",
            "Home Assistant",
            "Meldet jede Zone als eigenes Gerät an, über die MQTT-Discovery: Thermostat, "
            "Boost, Solltemperatur je Modus und die Regelparameter.",
            "running" if settings.mqtt_enabled else "off",
            (
                "Läuft und nimmt Befehle entgegen — auch im Trockenlauf. Eine "
                "Zustandsmeldung bewegt nichts, und eine Anbindung, die man erst nach "
                "dem Scharfschalten ausprobieren kann, ließe sich genau dann nicht mehr "
                "gefahrlos prüfen, wenn ein Fehler noch folgenlos wäre. Die Entität "
                "„Regelung scharf“ zeigt nur den gespeicherten ersten Riegel. Erst nach "
                "einem Neustart gehen Sollwerte an selbstregelnde Thermostatventile "
                "und Ein/Aus-Befehle an gewöhnliche Aktoren."
                if settings.mqtt_enabled
                else "Ohne MQTT gibt es keinen Weg zu Home Assistant."
            ),
            [
                Detail(
                    "Discovery-Präfix",
                    "homeassistant",
                    "Standard",
                ),
                Detail(
                    "Eigenes Präfix",
                    settings.mqtt_prefix,
                    source("mqtt_prefix", settings.mqtt_prefix),
                    "THERMOCTL_MQTT_PREFIX",
                ),
            ],
            more=("Betriebszustand", "/system/betrieb"),
        )
    )

    matter = matter_bridge.status(settings, session)
    matter_findings = {
        "off": "Die Matter-Bridge ist ausgeschaltet.",
        "starting": "Die Matter-Bridge startet.",
        "running": "Die Matter-Bridge läuft.",
        "stopped": "Die Matter-Bridge antwortet nicht.",
        "error": "Die Matter-Bridge konnte nicht starten.",
    }
    items.append(
        Interface(
            "matter",
            "Matter (Apple Home)",
            "Stellt Heizungsthermostate für Matter-Systeme bereit.",
            matter.state,
            matter.error or matter_findings[matter.state],
            [
                Detail("Eingeschaltet", "ja" if matter.enabled else "nein",
                       source("matter_bridge", settings.matter_bridge), "THERMOCTL_MATTER_BRIDGE"),
                Detail("Port", str(matter.port),
                       "Bridge" if matter.window is not None else matter_bridge.port_source(),
                       "MATTER_BRIDGE_MATTER_PORT"),
                Detail("Zonen", str(len(matter.zones)) if matter.window is not None else "—",
                       "Bridge"),
                Detail("Gekoppelt", "—" if matter.commissioned is None else (
                    "ja" if matter.commissioned else "nein"
                ), "Bridge"),
            ],
            hint="Zonen geändert. Bitte Add-on oder Container neu starten."
            if matter.zones_outdated else None,
        )
    )
    return items
