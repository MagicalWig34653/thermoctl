"""Welche Funktionen eine Integration nach außen zeigt -- zuerst: was über Matter erscheint.

Der Katalog (Codes, Bezeichnungen, Ebene, Vorgabe) steht hier; die Datenbank hält nur die
Abweichungen. Wirksam ist: Raumwert > Anlagenwert > Katalogvorgabe, und nur, wo die Funktion
verfügbar ist. Verfügbarkeit wird nie gespeichert, sondern bei jedem Lesen abgeleitet -- eine
Einstellung überlebt so, dass eine Voraussetzung vorübergehend fehlt.

Nichts davon wirkt auf die Regelung: Es bestimmt nur, was die Matter-Bridge anbietet.
"""

import sqlite3
from dataclasses import dataclass
from typing import Literal, TypedDict

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from thermoctl import audit
from thermoctl.db.models.device import ZoneDevice, ZoneTemperatureSource
from thermoctl.db.models.integration_function import IntegrationFunction, IntegrationFunctionZone
from thermoctl.db.models.lookup import DeviceCapability, DeviceRole
from thermoctl.db.models.operations import Setting
from thermoctl.db.models.zone import Zone
from thermoctl.domain.administration import is_collision
from thermoctl.domain.principal import Principal

MATTER = "matter"
Level = Literal["room", "plant"]


@dataclass(frozen=True)
class Function:
    code: str
    label: str
    level: Level
    default: bool


@dataclass(frozen=True)
class FixedFunction:
    """Etwas, das die Integration nie anbietet -- gezeigt mit Grund, damit niemand sucht."""

    code: str
    label: str
    reason: str


@dataclass(frozen=True)
class Catalog:
    functions: tuple[Function, ...]
    fixed: tuple[FixedFunction, ...]


CATALOGS: dict[str, Catalog] = {
    MATTER: Catalog(
        functions=(
            Function("thermostat", "Thermostat (Ist, Soll, Aus/Heizen)", "room", True),
            Function(
                "window_contact", "Fensterkontakt (virtuell, aus Temperaturverlauf)", "room", True
            ),
            Function("temperature", "Raumtemperatur als eigener Sensor", "room", False),
            Function("boost", "Boost (An = Übersteuerung läuft, Aus beendet sie)", "room", False),
            Function("sensor_fault", "Sensorstörung", "room", False),
            Function("window_alarm", "Fenster vergessen offen", "room", False),
            Function("outdoor_temperature", "Außentemperatur", "plant", True),
            Function("armed", "Regelung unscharf (offen = Trockenlauf)", "plant", False),
        ),
        fixed=(
            FixedFunction(
                "operating_mode", "Betriebsart",
                "Im Matter-Thermostat stehen Aus und Heizen zur Wahl. Heizen wählt Automatik.",
            ),
            FixedFunction(
                "setpoints_parameters", "Sollwerte je Modus und Regelparameter",
                "Die Bridge bietet dafür keine Eingabe an. In der PWA oder über MQTT einstellen.",
            ),
            FixedFunction(
                "timestamps", "Letzte Schaltung und nächster Moduswechsel",
                "Die Bridge gibt diese Zeitstempel nicht aus. In der PWA oder über MQTT sichtbar.",
            ),
            FixedFunction(
                "vacation", "Urlaub und Abwesenheit",
                "Braucht Zeitraum und Temperatur. In der PWA einstellen.",
            ),
            FixedFunction(
                "texts", "Texte und Sensorstatus",
                "Die Bridge gibt Sensorstatus und Meldungstexte nicht aus.",
            ),
        ),
    ),
}


class UnknownFunction(ValueError):
    pass


class UnknownZone(ValueError):
    pass


class NotSwitchable(ValueError):
    pass


class WrongLevel(ValueError):
    pass


class FunctionUnavailable(ValueError):
    pass


class ConcurrentFunctionChange(ValueError):
    pass


@dataclass(frozen=True)
class ZoneState:
    zone_id: int
    name: str
    enabled: bool
    #: Eigener Wert des Raums; None folgt dem Anlagenwert.
    override: bool | None
    available: bool
    reason: str | None


@dataclass(frozen=True)
class FunctionState:
    code: str
    label: str
    level: Level
    default: bool
    #: Anlagenwert, ohne Eintrag die Vorgabe.
    enabled: bool
    #: Ob ein Anlagenwert gespeichert ist.
    custom: bool
    #: Anlagenfunktion verfügbar bzw. Raumfunktion in mindestens einem Raum (ohne Räume: ja).
    available: bool
    reason: str | None
    zones: list[ZoneState]


@dataclass(frozen=True)
class Overview:
    functions: list[FunctionState]
    fixed: list[FixedFunction]


class PublishedConfig(TypedDict):
    """Vertrag mit der Matter-Bridge (`<prefix>/matter/config`)."""

    version: int
    zones: dict[str, list[str]]
    plant: list[str]


def _unavailable(session: Session, code: str, zones: list[Zone]) -> dict[int | None, str]:
    """Wo `code` gerade nicht geht: Zone (bzw. None für die Anlage) → Grund."""
    if code == "window_contact":
        # Dieselben Voraussetzungen wie in `services.ingest._window_open` und
        # `_window_open_from_temperature`: kein echter Kontakt, aktive Erkennung und
        # mindestens eine zugeordnete Raumtemperaturquelle.
        with_contact = set(session.scalars(
            select(ZoneDevice.zone_id)
            .join(DeviceRole, DeviceRole.id == ZoneDevice.device_role_id)
            .where(DeviceRole.code == "window_contact")
        ))
        temperature_capability = select(DeviceCapability.id).where(
            DeviceCapability.code == "temperature"
        ).exists()
        with_temperature_source = set(session.scalars(
            select(ZoneTemperatureSource.zone_id).where(temperature_capability).distinct()
        ))
        reasons: dict[int | None, str] = {}
        for zone in zones:
            if zone.id in with_contact:
                reasons[zone.id] = "Der Raum hat einen echten Fensterkontakt."
            elif not zone.window_temp_drop_detection_enabled:
                reasons[zone.id] = "Die Temperatursturz-Erkennung ist in diesem Raum ausgeschaltet."
            elif zone.id not in with_temperature_source:
                reasons[zone.id] = (
                    "Für den virtuellen Fensterkontakt braucht der Raum einen "
                    "zugeordneten Temperaturfühler."
                )
        return reasons
    if code == "outdoor_temperature":
        row = session.get(Setting, 1)
        if row is None or row.outdoor_temperature_source_device_id is None:
            return {None: "Keine Außentemperatur-Quelle zugeordnet."}
    return {}


def _zones(session: Session) -> list[Zone]:
    return list(session.scalars(select(Zone).order_by(Zone.sort_order, Zone.id)))


def overview(session: Session, integration: str) -> Overview:
    catalog = CATALOGS[integration]
    zones = _zones(session)
    plant = {
        row.function: row.enabled
        for row in session.scalars(
            select(IntegrationFunction).where(IntegrationFunction.integration == integration)
        )
    }
    rooms = {
        (row.function, row.zone_id): row.enabled
        for row in session.scalars(
            select(IntegrationFunctionZone).where(
                IntegrationFunctionZone.integration == integration
            )
        )
    }
    states = []
    for function in catalog.functions:
        enabled = plant.get(function.code, function.default)
        reasons = _unavailable(session, function.code, zones)
        per_zone = []
        if function.level == "room":
            for zone in zones:
                override = rooms.get((function.code, zone.id))
                per_zone.append(ZoneState(
                    zone.id, zone.display_name,
                    enabled if override is None else override, override,
                    zone.id not in reasons, reasons.get(zone.id),
                ))
            available = not per_zone or any(z.available for z in per_zone)
        else:
            available = None not in reasons
        states.append(FunctionState(
            function.code, function.label, function.level, function.default, enabled,
            function.code in plant, available, reasons.get(None), per_zone,
        ))
    return Overview(states, list(catalog.fixed))


def published_config(session: Session, integration: str) -> PublishedConfig:
    """Nur wirksam eingeschaltete und verfügbare Funktionen, alle Räume, stabil sortiert."""
    states = overview(session, integration).functions
    zones: dict[int, list[str]] = {
        zone_id: [] for zone_id in session.scalars(select(Zone.id).order_by(Zone.id))
    }
    plant = []
    for state in sorted(states, key=lambda item: item.code):
        if state.level == "plant":
            if state.enabled and state.available:
                plant.append(state.code)
            continue
        for zone in state.zones:
            if zone.enabled and zone.available:
                zones[zone.zone_id].append(state.code)
    return {
        "version": 1,
        "zones": {str(zone_id): codes for zone_id, codes in zones.items()},
        "plant": plant,
    }


def set_function(
    session: Session,
    principal: Principal,
    integration: str,
    code: str,
    zone_id: int | None,
    enabled: bool | None,
    *,
    source: str = "web",
) -> None:
    """Setzt den Anlagen- (`zone_id=None`) oder Raumwert; `enabled=None` entfernt ihn.

    Zurücksetzen geht immer, Ein- und Ausschalten nur, wo die Funktion verfügbar ist. Beim
    Anlagenwert einer Raumfunktion zählt die Verfügbarkeit nicht: Er wirkt in jedem Raum,
    sobald der sie kann.
    """
    catalog = CATALOGS.get(integration)
    if catalog is None:
        raise UnknownFunction("Diese Integration ist unbekannt.")
    if any(item.code == code for item in catalog.fixed):
        raise NotSwitchable("Für diese Funktion gibt es keine eigene Matter-Freigabe.")
    function = next((item for item in catalog.functions if item.code == code), None)
    if function is None:
        raise UnknownFunction("Diese Funktion ist unbekannt.")
    zone = None
    if zone_id is not None:
        if function.level != "room":
            raise WrongLevel("Diese Funktion gilt für die ganze Anlage, nicht je Raum.")
        zone = session.get(Zone, zone_id)
        if zone is None:
            raise UnknownZone("Diesen Raum gibt es nicht.")
    if enabled is not None and (zone is not None or function.level == "plant"):
        reasons = _unavailable(session, code, [] if zone is None else [zone])
        if zone_id in reasons:
            raise FunctionUnavailable(reasons[zone_id])

    row: IntegrationFunction | IntegrationFunctionZone | None
    if zone_id is None:
        row = session.get(IntegrationFunction, (integration, code))
    else:
        row = session.get(IntegrationFunctionZone, (integration, code, zone_id))
    if enabled is None:
        if row is None:
            return
        session.delete(row)
    elif row is not None:
        if row.enabled == enabled:
            return
        row.enabled = enabled
    elif zone_id is None:
        session.add(IntegrationFunction(integration=integration, function=code, enabled=enabled))
    else:
        session.add(IntegrationFunctionZone(
            integration=integration, function=code, zone_id=zone_id, enabled=enabled,
        ))
    session.flush()

    value = "auf Standard zurückgesetzt" if enabled is None else "ein" if enabled else "aus"
    if zone is not None:
        scope = f"Raum '{zone.display_name}'"
    else:
        scope = "alle Räume" if function.level == "room" else "Anlage"
    audit.record(
        session,
        source=source,
        action=f"{integration}.functions",
        object_type=integration,
        object_id=None if zone_id is None else str(zone_id),
        summary=f"Funktion '{function.label}' für {scope}: {value}",
        user_id=principal.user_id,
        token_id=principal.token_id,
    )


def save_function(
    session: Session,
    principal: Principal,
    integration: str,
    code: str,
    zone_id: int | None,
    enabled: bool | None,
) -> None:
    """Schreibt Freigabe und Audit gemeinsam fest, bei einer Kollision mit einem neuen Versuch."""
    for attempt in range(2):
        try:
            set_function(session, principal, integration, code, zone_id, enabled)
            session.commit()
        except (IntegrityError, OperationalError) as exc:
            sqlite_code = getattr(exc.orig, "sqlite_errorcode", None)
            sqlite_collision = sqlite_code is not None and (
                (sqlite_code & 0xFF) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
                or sqlite_code in (
                    sqlite3.SQLITE_CONSTRAINT_PRIMARYKEY, sqlite3.SQLITE_CONSTRAINT_UNIQUE,
                )
            )
            if not (sqlite_collision or is_collision(exc)):
                raise
            session.rollback()
            if attempt == 1:
                raise ConcurrentFunctionChange(
                    "Die Matter-Freigabe konnte wegen einer gleichzeitigen Änderung nicht "
                    "gespeichert werden. Bitte erneut versuchen."
                ) from exc
        else:
            return
