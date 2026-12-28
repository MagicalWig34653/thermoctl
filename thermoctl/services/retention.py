import logging
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, delete, func, literal, select
from sqlalchemy.orm import InstrumentedAttribute, Session

from thermoctl.db.base import Base
from thermoctl.db.models.change_log import ChangeLog
from thermoctl.db.models.measurement import Measurement
from thermoctl.db.models.metering import MeterDay, MeterReadingRow
from thermoctl.db.models.operations import Setting
from thermoctl.db.models.sensor_failure import ActuatorDecision, SensorFailureSourceComparison
from thermoctl.db.models.state import DeviceCommand, ShadowDecision
from thermoctl.domain.oauth import purge_expired
from thermoctl.domain.setting_row import read_setting
from thermoctl.domain.time import as_utc

log = logging.getLogger(__name__)

# Bekannter, dokumentierter Vorbehalt (v0.8.1, siehe docs/STATUS.md): Beide
# Funktionen hier lesen vor jedem Löschblock (`read_setting(session)`,
# die anschließende SELECT-Auswahl der zu löschenden IDs) und schreiben erst
# danach. Unter SQLite hält eine Transaktion, die zuerst liest, nur eine
# SHARED-Sperre; will sie danach schreiben, muss sie auf eine RESERVED-Sperre
# hochstufen. Läuft zeitgleich eine zweite, unabhängige Verbindung (Webzugriff,
# Regelschleife) durch denselben Ablauf, können beide gleichzeitig auf SHARED
# sitzen und beide beim Hochstufen scheitern -- sofort, nicht nach Wartezeit,
# denn genau diesen Fall retten SQLites Busy-Handler und damit auch der in
# db/engine.py gesetzte busy_timeout nicht. Siehe
# services/cluster.py::try_become_leader für die Herleitung und das
# Referenzmuster der Lösung: dort schreibt die Funktion inzwischen zuerst und
# liest nur noch nachträglich, wo nötig. Hier bewusst nicht nachgezogen -- das
# Fenster ist eng (zwei nebenläufige Aufräumläufe oder ein Aufräumlauf, der
# genau eine laufende Schreiboperation trifft), und die sichtbare Folge ist ein
# einzelner fehlgeschlagener Aufräumlauf mit Logeintrag, kein stiller
# Datenfehler -- der nächste geplante Lauf holt das Übersprungene nach.


def _require_batch_size(batch_size: int) -> None:
    if batch_size <= 0:
        raise ValueError("Blockgröße muss größer als null sein")


def _retention_settings(session: Session, batch_size: int) -> Setting:
    _require_batch_size(batch_size)
    settings = read_setting(session)
    assert settings is not None, "setting-Zeile fehlt — Einrichtung unvollständig"
    return settings


def _delete_in_blocks(
    session: Session,
    model: type[Base],
    id_column: InstrumentedAttribute[int],
    expired: ColumnElement[bool],
    *order_by: InstrumentedAttribute[Any],
    batch_size: int,
    message: str,
) -> int:
    """Löscht alles Abgelaufene blockweise, älteste nach `order_by` zuerst, und protokolliert."""
    count = 0
    while True:
        ids = list(
            session.scalars(
                select(id_column).where(expired).order_by(*order_by).limit(batch_size)
            )
        )
        if not ids:
            break
        session.execute(delete(model).where(id_column.in_(ids)))
        count += len(ids)
    log.info(message, extra={"anzahl": count})
    return count


def delete_old_measurements(session: Session, now: datetime, *, batch_size: int = 5000) -> int:
    """Deletes expired measurements in short, database-agnostic blocks."""
    settings = _retention_settings(session, batch_size)
    if settings.measurement_retention_days == 0:
        return 0

    limit = now - timedelta(days=settings.measurement_retention_days)
    return _delete_in_blocks(
        session,
        Measurement,
        Measurement.id,
        Measurement.measured_at < limit,
        Measurement.id,
        batch_size=batch_size,
        message="Alte Messwerte gelöscht",
    )


def delete_old_shadow_decisions(
    session: Session, now: datetime, *, batch_size: int = 5000
) -> int:
    """Deletes expired shadow decisions in short, database-agnostic blocks."""
    settings = _retention_settings(session, batch_size)

    limit = now - timedelta(days=settings.shadow_decision_retention_days)
    return _delete_in_blocks(
        session,
        ShadowDecision,
        ShadowDecision.id,
        ShadowDecision.decided_at < limit,
        ShadowDecision.decided_at,
        ShadowDecision.id,
        batch_size=batch_size,
        message="Alte Schattenentscheidungen gelöscht",
    )


# Schätzung der Zeilengröße im Schaltprotokoll. Datenbankagnostisch: keine
# Systemtabellen (`information_schema`, `dbstat`), nur `LENGTH` über die
# Spalten. Geschätzt wird je Zeile
#     Summe LENGTH(Textspalten) + COMMAND_LOG_ROW_OVERHEAD_BYTES.
# Die Konstante deckt die festen Spalten (Ids, Zeitstempel), Zeilenkopf und
# Indexeinträge pauschal ab. `LENGTH` zählt unter SQLite Zeichen, unter MariaDB
# Bytes -- bei Umlauten weicht die Schätzung also leicht ab; sie soll die
# Größenordnung der Platte treffen, nicht auf das Byte stimmen. Lieber etwas zu
# hoch als zu niedrig geschätzt: die Grenze ist eine Obergrenze.
COMMAND_LOG_ROW_OVERHEAD_BYTES = 160


def _device_command_row_bytes() -> ColumnElement[int]:
    text_columns = (
        DeviceCommand.zone_name,
        DeviceCommand.device_name,
        DeviceCommand.command,
        DeviceCommand.payload,
        DeviceCommand.error,
        DeviceCommand.reason,
        DeviceCommand.reason_code,
    )
    total: ColumnElement[int] = literal(COMMAND_LOG_ROW_OVERHEAD_BYTES)
    for column in text_columns:
        total = total + func.coalesce(func.length(column), 0)
    return total


def estimate_device_command_bytes(session: Session) -> int:
    """Geschätzte Gesamtgröße des Schaltprotokolls in Bytes (siehe oben)."""
    total = session.scalar(select(func.coalesce(func.sum(_device_command_row_bytes()), 0)))
    return int(total or 0)


def delete_old_device_commands(session: Session, now: datetime, *, batch_size: int = 5000) -> int:
    """Löscht Schaltprotokoll-Einträge, die älter sind als `command_log_retention_days`."""
    settings = _retention_settings(session, batch_size)

    limit = now - timedelta(days=settings.command_log_retention_days)
    return _delete_in_blocks(
        session,
        DeviceCommand,
        DeviceCommand.id,
        DeviceCommand.sent_at < limit,
        DeviceCommand.sent_at,
        DeviceCommand.id,
        batch_size=batch_size,
        message="Altes Schaltprotokoll gelöscht",
    )


def trim_device_commands_to_size(session: Session, *, batch_size: int = 5000) -> int:
    """Hält das Schaltprotokoll unter `command_log_max_mb` (geschätzt, 1 MB = 1024²).

    Ist die geschätzte Größe über der Grenze, fallen die ältesten Einträge
    (`sent_at`, `id`) in Blöcken weg, bis der Überhang gedeckt ist -- nie ein
    jüngerer vor einem älteren.
    """
    settings = _retention_settings(session, batch_size)

    limit_bytes = settings.command_log_max_mb * 1024 * 1024
    excess = estimate_device_command_bytes(session) - limit_bytes
    count = 0
    row_bytes = _device_command_row_bytes()
    while excess > 0:
        rows = session.execute(
            select(DeviceCommand.id, row_bytes)
            .order_by(DeviceCommand.sent_at, DeviceCommand.id)
            .limit(batch_size)
        ).all()
        if not rows:  # pragma: no cover - Überhang ohne Zeilen ist nicht erreichbar
            break
        ids: list[int] = []
        for row_id, size in rows:
            ids.append(row_id)
            excess -= int(size)
            if excess <= 0:
                break
        session.execute(delete(DeviceCommand).where(DeviceCommand.id.in_(ids)))
        count += len(ids)
    log.info("Schaltprotokoll auf Größengrenze gekürzt", extra={"anzahl": count})
    return count


def delete_old_sensor_failure_source_comparisons(
    session: Session, now: datetime, *, batch_size: int = 5000
) -> int:
    """Deletes expired source-quality comparison rows (Auftrag 8a, Review-Hinweis).

    Dieselbe Frist wie `ShadowDecision`
    (`setting.shadow_decision_retention_days`): beide sind Schattenlauf-Historie
    je Regelzyklus -- eine davon unabhängige, eigene Frist hätte keinen fachlichen
    Grund und wäre nur eine weitere, nirgends erklärte Zahl.
    """
    settings = _retention_settings(session, batch_size)

    limit = now - timedelta(days=settings.shadow_decision_retention_days)
    return _delete_in_blocks(
        session,
        SensorFailureSourceComparison,
        SensorFailureSourceComparison.id,
        SensorFailureSourceComparison.measured_at < limit,
        SensorFailureSourceComparison.measured_at,
        SensorFailureSourceComparison.id,
        batch_size=batch_size,
        message="Alte Quellenvergleiche (Notbetrieb) gelöscht",
    )


def delete_old_actuator_decisions(
    session: Session, now: datetime, *, batch_size: int = 5000
) -> int:
    """Deletes expired emergency-actuator decision log rows (Auftrag 8a, Review-Hinweis).

    Gleiche Frist wie `ShadowDecision` -- derselbe Grund wie oben bei
    `delete_old_sensor_failure_source_comparisons`: `actuator_decision` ist das
    Notbetriebs-Gegenstück zum Schattenprotokoll (Entscheidungsereignisse statt
    echter Befehle eingeschlossen), nicht eine andersartige Aufbewahrungsklasse.
    `sensor_failure_episode` selbst bleibt unberührt (eine Zeile je Störung, siehe
    Auftragstext) -- hier geht es nur um das feingranulare Protokoll je Zyklus.
    """
    settings = _retention_settings(session, batch_size)

    limit = now - timedelta(days=settings.shadow_decision_retention_days)
    return _delete_in_blocks(
        session,
        ActuatorDecision,
        ActuatorDecision.id,
        ActuatorDecision.decided_at < limit,
        ActuatorDecision.decided_at,
        ActuatorDecision.id,
        batch_size=batch_size,
        message="Alte Notbetriebs-Entscheidungen gelöscht",
    )


def delete_old_changes(
    session: Session, now: datetime, keep_days: int = 365, *, batch_size: int = 5000
) -> int:
    """Löscht Einträge des Änderungsprotokolls, die älter als `keep_days` Tage sind.

    Die Felder fallen per CASCADE mit. Die Selbstverweise (`reverted_by_id`, `reverts_id`)
    stehen auf SET NULL: Ein Eintrag, dessen Gegenstück gelöscht wurde, bleibt stehen und
    verliert nur den Verweis. Wie bei den Nachbarn in Blöcken, damit keine Transaktion
    zu groß wird.
    """
    _require_batch_size(batch_size)
    if keep_days < 1:
        raise ValueError("keep_days muss mindestens 1 sein")
    limit = now - timedelta(days=keep_days)
    return _delete_in_blocks(
        session,
        ChangeLog,
        ChangeLog.id,
        ChangeLog.occurred_at < limit,
        ChangeLog.occurred_at,
        ChangeLog.id,
        batch_size=batch_size,
        message="Alte Einträge des Änderungsprotokolls gelöscht",
    )


# Water meters: hourly values and days expire (`setting.meter_*_retention_days`), months
# are kept for good.


def delete_old_meter_readings(session: Session, now: datetime, *, batch_size: int = 5000) -> int:
    """Deletes hourly meter values older than the configured days."""
    settings = _retention_settings(session, batch_size)
    return _delete_in_blocks(
        session,
        MeterReadingRow,
        MeterReadingRow.id,
        MeterReadingRow.hour < now - timedelta(days=settings.meter_reading_retention_days),
        MeterReadingRow.hour,
        MeterReadingRow.id,
        batch_size=batch_size,
        message="Deleted old meter readings",
    )


def delete_old_meter_days(session: Session, now: datetime, *, batch_size: int = 5000) -> int:
    """Deletes daily consumption older than the configured number of local days."""
    settings = _retention_settings(session, batch_size)
    today = as_utc(now).astimezone(ZoneInfo(settings.timezone)).date()
    return _delete_in_blocks(
        session,
        MeterDay,
        MeterDay.id,
        MeterDay.day < today - timedelta(days=settings.meter_day_retention_days),
        MeterDay.day,
        MeterDay.id,
        batch_size=batch_size,
        message="Deleted old daily consumption",
    )


def delete_expired_oauth(session: Session) -> int:
    """Räumt abgelaufene OAuth-Zeilen mit auf (Anfragen, Codes, tote Refresh-Token).

    Die Fristen (`EXPIRED_KEEP`) liegen in der Domäne bei `purge_expired`; hier läuft sie
    nur im selben Takt wie die übrige Aufbewahrung, statt allein beim Registrieren eines
    Clients -- sonst bliebe Abgelaufenes liegen, solange sich niemand neu anmeldet.
    """
    count = purge_expired(session)
    log.info("Abgelaufene OAuth-Zeilen gelöscht", extra={"anzahl": count})
    return count
