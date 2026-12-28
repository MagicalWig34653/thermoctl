from sqlalchemy import Boolean, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from thermoctl.db.base import Base


class _Lookup(Base):
    """Common shape of all lookup tables: an id, a code, a plain-text label."""

    __abstract__ = True

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    label: Mapped[str] = mapped_column(String(64), nullable=False)


class OperatingMode(_Lookup):
    """auto, manual, off. 'off' means frost protection, not powered off."""

    __tablename__ = "operating_mode"


class Integration(_Lookup):
    """How a device is reached: zigbee2mqtt, meross."""

    __tablename__ = "integration"


class DeviceCapability(_Lookup):
    """What a device can do: temperature, switch, setpoint_display, contact, battery."""

    __tablename__ = "device_capability"


class DeviceRole(_Lookup):
    """What a device is used for in a zone: actuator, window_contact, controller."""

    __tablename__ = "device_role"


class SensorStatus(_Lookup):
    """Validity of the sensor data currently used for a zone."""

    __tablename__ = "sensor_status"


class ControllerCommand(_Lookup):
    """What a controller can trigger: warmer, colder, boost, operating mode.

    A lookup table and not an enumeration in code: Principle 3 forbids ENUM, and the
    interface should be able to offer the possible commands from the database, without
    having to maintain a second list in the source code.
    """

    __tablename__ = "controller_command"


class ChannelKind(_Lookup):
    """Source or effect of a configured controller channel."""

    __tablename__ = "channel_kind"


class ActorSource(_Lookup):
    """Via which adapter something happened: web, api, mcp, cli, system."""

    __tablename__ = "actor_source"


class CommandOutcome(_Lookup):
    """What became of one command sent towards an actuator.

    `executed`: actually sent, and the client confirmed it. `suppressed`: withheld
    by a dry-run bolt -- the command was computed but deliberately not sent.
    `failed`: sending was attempted and did not succeed. `decided_no_command`:
    no command was ever computed for this assignment -- Notbetrieb silence
    without a confirmed device contract (see `COMMAND_OUTCOMES`).
    """

    __tablename__ = "command_outcome"


class Permission(Base):
    __tablename__ = "permission"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    is_zone_scoped: Mapped[bool] = mapped_column(Boolean, nullable=False)


OPERATING_MODES = [("auto", "Automatik"), ("manual", "Manuell"), ("off", "Aus")]
INTEGRATIONS = [("zigbee2mqtt", "Zigbee2MQTT"), ("meross", "Meross")]
DEVICE_CAPABILITIES = [
    ("temperature", "Temperaturmessung"),
    ("switch", "Schaltausgang"),
    ("setpoint_display", "Sollwertanzeige"),
    ("contact", "Kontakt"),
    ("battery", "Batteriestand"),
    ("humidity", "Luftfeuchtigkeit"),
    ("illuminance", "Beleuchtungsstärke"),
    ("occupancy", "Anwesenheit"),
    ("link_quality", "Verbindungsqualität"),
    ("power", "Leistung"),
    ("energy", "Energie"),
    ("valve_position", "Ventilstellung"),
    ("setpoint", "Sollwert"),
    ("availability", "Erreichbarkeit"),
    ("soil_moisture", "Bodenfeuchte"),
    ("action", "Tastendruck"),
    ("thermostat", "Thermostatventil"),
    ("running_state", "Heizbetrieb"),
    ("window_open", "Fenster erkannt offen"),
]
SENSOR_STATUS = [
    ("ok", "In Ordnung"),
    ("veraltet", "Veraltet"),
    ("keine_quelle", "Keine Quelle"),
]
DEVICE_ROLES = [
    ("actuator", "Aktor"),
    ("window_contact", "Fensterkontakt"),
    ("controller", "Bediengerät"),
]
# Deliberately kept small: what a button press on the wall triggers should be
# explainable in one sentence. Everything beyond that belongs at a place where you can
# see what you are doing -- not on a button someone presses in passing.
CONTROLLER_COMMANDS = [
    ("setpoint_up", "Wärmer"),
    ("setpoint_down", "Kälter"),
    ("boost", "Nächste Schaltung vorziehen"),
    ("mode_off", "Betriebsart Aus"),
    ("mode_auto", "Betriebsart Automatik"),
]
CHANNEL_KINDS = [
    ("sensor_temperature", "Temperatur eines Geräts"),
    ("zone_temperature", "Ist-Temperatur der Zone"),
    ("zone_setpoint", "Sollwert der Zone"),
    ("fixed", "Fester Wert"),
    ("operating_mode", "Betriebsart der Zone"),
    # Karte 4214B981, Runde 2: Luftfeuchtigkeit eines Fühlers für die Fremdwert-Anzeige
    # (`remote_humidity`); Migration `b7e2d4a1c9f3` ergänzt die Zeile in bestehenden Anlagen.
    ("sensor_humidity", "Luftfeuchtigkeit eines Geräts"),
]
ACTOR_SOURCES = [
    ("web", "Weboberfläche"),
    ("api", "REST-API"),
    ("mcp", "MCP"),
    ("cli", "Kommandozeile"),
    ("system", "System"),
]
COMMAND_OUTCOMES = [
    ("executed", "Ausgeführt"),
    ("suppressed", "Unterdrückt (Trockenlauf)"),
    ("failed", "Gescheitert"),
    # Notbetrieb (plan Auftrag 7b item 4): an assignment this version has no
    # confirmed device contract for (no writable operating_mode/Notsollwert
    # property) and therefore was never even going to be attempted -- distinct
    # from `suppressed` (computed, withheld by the dry-run bolt) and `failed`
    # (attempted, did not succeed).
    ("decided_no_command", "Entscheidung ohne Befehlsversand"),
]
# "kiosk" is deliberately NOT listed here, even though it is a fully real actor
# source from here on (see the migration `d07073d9abdf`). The very first migration,
# `3685e30419a4_nachschlagetabellen.py`, imports this constant *live* instead of
# embedding a frozen literal list the way every migration after it does (see the
# comment in `8b2d6e8a7f10_schema_schattenbetrieb.py` for why that discipline
# exists) -- so growing `ACTOR_SOURCES` here would make that decade-old migration
# insert "kiosk" too, colliding with the dedicated migration that is supposed to be
# the only place that row comes from. Tests that need it call
# `tests.helpers.source(session, "kiosk")`, the same way they already do for every
# other source.

# (code, description, zone-scoped) — the list from section 2.6 of the specification
#
# The description is **visible text**, not a note: it appears on the group page next
# to each checkbox and is the first thing anyone reads there. Hence with umlauts,
# unlike comments and docstrings in this project.
PERMISSIONS: list[tuple[str, str, bool]] = [
    ("zone.read", "Zonen und ihren Zustand sehen", True),
    ("zone.manage", "Zonen anlegen, ändern, löschen", True),
    ("setpoint.write", "Sollwerte je Modus ändern", True),
    ("schedule.manage", "Zeitpläne ändern", True),
    ("override.create", "Übersteuern", True),
    ("override.cancel", "Fremde Übersteuerung aufheben", True),
    ("device.read", "Geräte und Zuordnungen sehen", True),
    ("device.manage", "Geräte zuordnen, tauschen, entfernen", True),
    ("mode.manage", "Sollwert-Modi anlegen und ändern", False),
    ("setting.manage", "Globale Einstellungen ändern", False),
    ("user.manage", "Benutzer verwalten", False),
    ("group.manage", "Gruppen und Rechte verwalten", False),
    ("token.self", "Eigene Tokens ausstellen und widerrufen", False),
    ("token.manage", "Fremde Tokens verwalten", False),
    # Raumbezogen seit 0.20.4: anlagenweit vergeben sieht das Recht alles, auf Räume
    # beschränkt nur die Einträge dieser Räume (`domain.authz.audit_scope`).
    ("audit.read", "Audit-Protokoll einsehen", True),
    # A dedicated permission instead of `setting.manage`: arming is the only setting
    # whose flip immediately moves a valve. Whoever is allowed to maintain time zone and
    # retention period should not incidentally be able to arm the heating with it.
    ("control.arm", "Die Regelung scharf schalten", False),
    # Not `setting.manage`: a vacation acts as an override over every zone at once
    # (see `domain.schedule`), which is closer to `override.create` in kind than to a
    # global default -- but `override.create` is zone-scoped and a vacation is not,
    # so neither existing permission fits without either narrowing it to one zone or
    # widening an all-zone grant to cover something it was never meant to. Its own,
    # plant-wide permission instead.
    ("vacation.manage", "Urlaubsbetrieb ansetzen und vorzeitig beenden", False),
    # Eigenes Schreibrecht und nicht `zone.read`: eine Problemmeldung verlässt die
    # Anlage über den konfigurierten Webhook. Etwas nach außen auszulösen darf nicht
    # aus einem reinen Leserecht folgen.
    #
    # **Angehängt, nicht einsortiert.** Ein neues Recht gehört ans Ende dieser Liste,
    # auch wenn es thematisch woandershin passte: die Seed-Migration
    # `3685e30419a4_nachschlagetabellen` spielte den Stand von damals einmal über
    # einen *positionellen* Schnitt in genau diese Liste ein. Ein in der Mitte
    # eingefügtes Recht schob das letzte aus dem Schnitt heraus, und die frisch
    # eingerichtete Anlage bekam es nie -- genau so ist `audit.read` in der
    # Entwicklung von v0.9.0 verschwunden, samt Protokoll, Schaltprotokoll und
    # Relaisverschleiß. Der Schnitt ist inzwischen durch eine feste Liste ersetzt,
    # die Regel gilt trotzdem weiter: ein neues Recht kommt ans Ende und bekommt
    # seine eigene Migration.
    ("report.create", "Ein Problem aus einem Raum melden", True),
    # Die sichere Richtung von `control.arm`: zurück in den Trockenlauf. Ein Token (etwa
    # eines Sprachmodells) soll die Regelung anhalten dürfen, ohne sie scharf schalten
    # zu können; `force_dry_run` im MCP-Server prüft deshalb dieses Recht und nicht
    # `control.arm`. Angehängt, nicht einsortiert (siehe oben).
    ("control.disarm", "Die Regelung in den Trockenlauf zurücknehmen", False),
    # Das einzige Recht, das der Fernüberwachungs-Agent braucht: `GET /api/v1/health`
    # liest Betriebszustand, nie Temperaturen, Sollwerte oder Zeitpläne.
    ("health.read", "Betriebszustand für die Fernüberwachung lesen", False),
    # Stellprobe aus der Ferne (Karte E5305D78): ein Ausgang, höchstens 5 Minuten, für
    # das Token des Fleet-Agenten. Liest keine Messwerte; jede Regel steht in
    # `domain/control_probe.py`. Angehängt, nicht einsortiert (siehe oben).
    ("control.probe", "Stellprobe: einen Ausgang höchstens 5 Minuten einschalten", False),
    # Water meters (card 0E1BC613). `meter.read` shows consumption, which says who is at
    # home: per room, and nobody gets it by itself (no example group, no token preset).
    # `meter.manage` administers meters and on purpose shows no consumption. Appended.
    ("meter.read", "Wasserverbrauch und Zählerstände sehen", True),
    ("meter.manage", "Zähler übernehmen, tauschen, entfernen und einstellen", False),
]
