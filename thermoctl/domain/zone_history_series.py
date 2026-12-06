"""Verlauf einer Zone als Zahlenreihe -- für Adapter, die nicht zeichnen (MCP).

Die Oberfläche (Svelte-SPA) zeichnet den Verlauf aus den Zahlen von `history_report`;
hier steht dieselbe Messreihe als verdichtete Liste, damit ein Modell oder ein Entwickler
die Frage „warum war es gestern Abend kalt" mit Zahlen beantworten kann. Gelesen wird mit
`read_samples` (unten) -- dieselben indizierten Spalten für Reihe und Auswertung, kein
zweiter Weg zu den Messwerten. Eine Woche sind rund zehntausend Zeilen; sie werden in
Python verdichtet, nicht in SQL, damit die Auswertung datenbankagnostisch bleibt.

**Lücken bleiben Lücken.** Ein Zeitfach ohne Messung erscheint nicht in `points`, wird
nicht interpoliert und nicht mit 0 gefüllt; `buckets_without_data` zählt sie, damit ein
Aufrufer sie erkennt, ohne die Zeitachse nachzurechnen. Unbekanntes bleibt `None`:
Zeilen aus der Zeit vor den Spalten für Sollwert vor Absenkung und Absenkung tragen dazu
keine Aussage, und `0.0` heißt dort belegt „keine Absenkung".

**`heat_share`** ist der Anteil der Messungen, bei denen die Regelung eine Heizanforderung
ausgab (`would_heat`). Es ist eine Aussage über die Entscheidung der Regelung, keine über
den Raum; ob und wie ein Gerät daraufhin schaltete, steht im Schaltprotokoll
(`domain/device_commands.py`).

Keine Rechteprüfung hier: Die Adapter prüfen, wie bei `list_commands`.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from math import ceil, floor

from sqlalchemy import select
from sqlalchemy.orm import Session

from thermoctl.db.models.state import ShadowDecision
from thermoctl.domain.pi_control import INTEGRATOR_RESET
from thermoctl.domain.time import naive_utc

MAX_SPAN = timedelta(days=7)
MIN_HOURS, MAX_HOURS = 1, 168
DEFAULT_HOURS = 24
MIN_POINTS, MAX_POINTS = 10, 1000
DEFAULT_POINTS = 300
# Ein Zyklus dauert rund eine Minute. Ein Stück, das länger ohne Zeile bleibt (Neustart,
# Ausfall), gilt nicht als durchgehender Zustand: Reihen und Auswertung brechen dort ab.
GAP = timedelta(minutes=10)


@dataclass(frozen=True)
class Sample:
    at: datetime
    temperature: float | None
    effective: float | None
    scheduled: float | None
    heat: bool
    # None = unbekannt: Zeilen aus der Zeit vor der Aufzeichnung tragen keine Aussage über die
    # Absenkung. 0.0 heißt dagegen belegt: keine Absenkung.
    solar_k: float | None = 0.0
    # I-Anteil (0..1) nach dieser Entscheidung; None = die Zeile trägt keinen (kein PI).
    pi_integral: float | None = None
    # Der I-Anteil wurde in dieser Entscheidung zurückgesetzt, mit diesem Grund.
    pi_reset: bool = False
    pi_reset_reason: str | None = None


def read_samples(
    session: Session,
    zone_id: int,
    start: datetime,
    end: datetime,
    limit: int | None = None,
) -> list[Sample]:
    """Liest ausschließlich die indizierten Spalten einer Zone im Zeitfenster.

    `limit` begrenzt die Zeilenzahl hart (die ältesten zuerst); der Aufrufer, der ein
    Überschreiten erkennen will, fragt `limit + 1` an.
    """
    query = (
        select(
            ShadowDecision.decided_at,
            ShadowDecision.temperature_c,
            ShadowDecision.setpoint_c,
            ShadowDecision.scheduled_setpoint_c,
            ShadowDecision.would_heat,
            ShadowDecision.solar_setback_k,
            ShadowDecision.pi_integral_after,
            ShadowDecision.pi_integrator_action,
            ShadowDecision.pi_reset_reason,
        )
        .where(
            ShadowDecision.zone_id == zone_id,
            ShadowDecision.decided_at >= start,
            ShadowDecision.decided_at <= end,
        )
        .order_by(ShadowDecision.decided_at, ShadowDecision.id)
    )
    if limit is not None:
        query = query.limit(limit)
    rows = session.execute(query)
    return [
        Sample(
            at,
            _float(temp),
            _float(effective),
            # Zeilen aus der Zeit vor der Spalte `scheduled_setpoint_c` kennen weder den
            # Sollwert vor der Absenkung noch die Absenkung. Beides bleibt unbekannt: weder wird der
            # wirksame Soll als dieser Sollwert ausgegeben noch "keine Absenkung" behauptet.
            _float(scheduled),
            heat,
            None if scheduled is None and solar is None else _solar_value(solar),
            _float(integral),
            action == INTEGRATOR_RESET,
            reason,
        )
        for at, temp, effective, scheduled, heat, solar, integral, action, reason in rows
    ]


def _float(value: Decimal | None) -> float | None:
    return float(value) if value is not None else None


def _solar_value(value: Decimal | None) -> float:
    return float(value) if value is not None and value > 0 else 0.0


class HistoryRangeError(ValueError):
    """Eine Angabe zum Verlauf liegt außerhalb dessen, was zulässig ist.

    Eigene Klasse, damit Adapter die deutsche Meldung weitergeben können, ohne jeden
    `ValueError` (auch fremde, mit Eingaben des Aufrufers im Text) preiszugeben.
    """


@dataclass(frozen=True)
class HistoryPoint:
    at: datetime  # Beginn des Zeitfachs, UTC mit Zeitzone
    measured_c: float | None
    measured_min_c: float | None
    measured_max_c: float | None
    setpoint_c: float | None
    scheduled_setpoint_c: float | None
    solar_setback_k: float | None
    heat_share: float


@dataclass(frozen=True)
class HistorySummary:
    sample_count: int
    first_at: datetime | None
    last_at: datetime | None
    measured_min_c: float | None
    measured_avg_c: float | None
    measured_max_c: float | None
    heat_share: float | None
    buckets_without_data: int


@dataclass(frozen=True)
class HistorySeries:
    start: datetime  # UTC mit Zeitzone
    end: datetime
    bucket_minutes: int
    summary: HistorySummary
    points: tuple[HistoryPoint, ...]


def resolve_window(
    *,
    hours: int = DEFAULT_HOURS,
    from_at: datetime | None = None,
    to_at: datetime | None = None,
    now: datetime,
) -> tuple[datetime, datetime]:
    """Zeitfenster als naive UTC: `from_at`/`to_at`, sonst die letzten `hours` bis `now`.

    Fehlt nur eines der beiden, ergänzt `hours` es (Ende `now`, wenn `to_at` fehlt).
    Naive Angaben gelten als UTC (wie beim Schaltprotokoll).
    """
    if hours < MIN_HOURS or hours > MAX_HOURS:
        raise HistoryRangeError(f"hours muss zwischen {MIN_HOURS} und {MAX_HOURS} liegen")
    end = naive_utc(to_at) if to_at is not None else now
    assert end is not None
    start = naive_utc(from_at) if from_at is not None else end - timedelta(hours=hours)
    assert start is not None
    if start >= end:
        raise HistoryRangeError("from_at muss vor to_at liegen")
    if end - start > MAX_SPAN:
        raise HistoryRangeError("Das Zeitfenster darf höchstens 7 Tage umfassen")
    return start, end


def history_series(
    session: Session,
    zone_id: int,
    start: datetime,
    end: datetime,
    max_points: int = DEFAULT_POINTS,
) -> HistorySeries:
    """Messreihe einer Zone in `[start, end]`, in gleich breite Zeitfächer verdichtet."""
    if max_points < MIN_POINTS or max_points > MAX_POINTS:
        raise HistoryRangeError(f"max_points muss zwischen {MIN_POINTS} und {MAX_POINTS} liegen")
    start_utc, end_utc = naive_utc(start), naive_utc(end)
    assert start_utc is not None and end_utc is not None
    if start_utc >= end_utc:
        raise HistoryRangeError("start muss vor end liegen")

    span_seconds = (end_utc - start_utc).total_seconds()
    width_minutes = max(1, ceil(ceil(span_seconds / 60) / max_points))
    width_seconds = width_minutes * 60
    bucket_count = max(1, ceil(span_seconds / width_seconds))

    buckets: dict[int, list[Sample]] = {}
    samples = read_samples(session, zone_id, start_utc, end_utc)
    for sample in samples:
        # Eine Messung genau auf `end` gehört noch ins letzte Fach.
        index = min(
            floor((sample.at - start_utc).total_seconds() / width_seconds), bucket_count - 1
        )
        buckets.setdefault(index, []).append(sample)

    points = tuple(
        _point(start_utc + timedelta(seconds=index * width_seconds), buckets[index])
        for index in sorted(buckets)
    )
    temperatures = [s.temperature for s in samples if s.temperature is not None]
    summary = HistorySummary(
        sample_count=len(samples),
        first_at=_aware(samples[0].at) if samples else None,
        last_at=_aware(samples[-1].at) if samples else None,
        measured_min_c=min(temperatures) if temperatures else None,
        measured_avg_c=_mean(temperatures, 1),
        measured_max_c=max(temperatures) if temperatures else None,
        heat_share=_share(samples),
        buckets_without_data=bucket_count - len(buckets),
    )
    return HistorySeries(
        start=_aware(start_utc),
        end=_aware(end_utc),
        bucket_minutes=width_minutes,
        summary=summary,
        points=points,
    )


def _point(at: datetime, samples: list[Sample]) -> HistoryPoint:
    temperatures = [s.temperature for s in samples if s.temperature is not None]
    setbacks = [s.solar_k for s in samples if s.solar_k is not None]
    share = _share(samples)
    assert share is not None  # ein Fach entsteht nur aus mindestens einer Messung
    return HistoryPoint(
        at=_aware(at),
        measured_c=_mean(temperatures, 1),
        measured_min_c=min(temperatures) if temperatures else None,
        measured_max_c=max(temperatures) if temperatures else None,
        setpoint_c=samples[-1].effective,
        scheduled_setpoint_c=samples[-1].scheduled,
        solar_setback_k=max(setbacks) if setbacks else None,
        heat_share=share,
    )


def _aware(moment: datetime) -> datetime:
    return moment.replace(tzinfo=UTC)


def _round(value: float, places: int) -> float:
    exact = Decimal(repr(value)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_EVEN)
    return float(exact)


def _mean(values: list[float], places: int) -> float | None:
    return _round(sum(values) / len(values), places) if values else None


def _share(samples: list[Sample]) -> float | None:
    if not samples:
        return None
    return _round(sum(1 for s in samples if s.heat) / len(samples), 2)
