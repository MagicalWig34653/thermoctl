from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from thermoctl import audit
from thermoctl.db.base import utcnow
from thermoctl.db.models.lookup import ActorSource
from thermoctl.db.models.operations import AuditEvent, Setting
from thermoctl.db.models.override import ZoneOverride
from thermoctl.db.models.schedule import SchedulePoint
from thermoctl.db.models.vacation import Vacation
from thermoctl.db.models.zone import SetpointMode, Zone, ZoneSetpoint
from thermoctl.domain.modes import check_temperature
from thermoctl.domain.setting_row import read_setting
from thermoctl.domain.time import (
    local_day_start_utc,
    local_time,
    naive_utc,
    schedule_clock,
    wall_clock_reached_at,
)

MINUTES_PER_WEEK = 7 * 24 * 60


@dataclass(frozen=True)
class Setpoint:
    """The result together with its reasoning — principle 5 from CLAUDE.md."""

    temperature_c: Decimal
    reason: str
    mode_code: str | None
    # The mode whose stored temperature currently applies -- None if the setpoint does
    # not come from a mode (fixed override). The interface needs it for the thermostat
    # on the start page: whoever adjusts it there adjusts *this* mode, not "right now".
    mode_id: int | None = None


@dataclass(frozen=True)
class BulkSetpointContext:
    """Pre-fetched, plant-wide data for `resolved_setpoint()`, one row per zone
    of what would otherwise be its own query -- built once by a caller that
    resolves many zones at once (the start page's `zone_status_context`) instead
    of once per zone.

    This does not change what `resolved_setpoint` computes, only where the data
    it reads comes from: every helper below falls back to its original,
    per-call query whenever `ctx` is `None`, which is every call site except the
    one that builds this. The precedence chain (principle 6) lives in exactly
    one place either way -- this only swaps its data source.
    """

    settings: Setting
    # `SetpointMode.code` for the plant-wide frost-protection mode -- resolved
    # once instead of once per zone, since it does not depend on the zone at all.
    frost_code: str | None
    # `(zone_id, mode_id) -> temperature_c`, covering every mode a zone has a
    # stored temperature for -- feeds `temperature_for_mode` for frost
    # protection, the schedule and mode-based overrides alike.
    temperatures: dict[tuple[int, int], Decimal]
    modes_by_id: dict[int, SetpointMode]
    # The one running override per zone, if any -- same precedence as
    # `_running_override` (`created_at` desc, `id` desc as tiebreak).
    overrides_by_zone: dict[int, ZoneOverride]
    # Plant-wide, so a single value serves every zone -- unlike overrides and
    # the schedule, this is not zone-specific at all.
    vacation: Vacation | None
    points_by_zone: dict[int, list[SchedulePoint]]


# Deliberately NOT `frozen=True`: Python attaches a traceback to an exception when it
# is raised, and a frozen dataclass refuses exactly that. The bug only surfaces once
# the exception is passed far enough — in our case through FastAPI's dependency
# resolution — and then shows up as `FrozenInstanceError` instead of the error you are
# actually looking for.
@dataclass
class ScheduleError(Exception):
    field: str
    notice: str


@dataclass(frozen=True)
class DaySegment:
    """A contiguous schedule bar, cut off at a day boundary."""

    weekday: int
    start_minute: int
    end_minute: int
    mode_name: str
    # The id of the mode currently in effect. The interface resolves the setpoint
    # through it -- without it, the day plan could only be named, not rendered as
    # heat.
    mode_id: int = 0
    # The point that starts this bar -- None for the remainder carrying over from the
    # previous day. The interface needs it to be able to drag a bar; a bar without its
    # own point belongs to another day and stays fixed.
    point_id: int | None = None


ScheduleSnapshot = tuple[tuple[int, int, int], ...]
ScheduleGesture = tuple[ScheduleSnapshot, ScheduleSnapshot, int]


def schedule_snapshot(points: list[SchedulePoint]) -> ScheduleSnapshot:
    """Returns the stable, identifier-free representation used for one-step undo."""
    return tuple(
        sorted(
            (point.weekday, point.minute_of_day, point.setpoint_mode_id)
            for point in points
        )
    )


def zone_points(session: Session, zone_id: int) -> list[SchedulePoint]:
    return list(
        session.scalars(
            select(SchedulePoint)
            .where(SchedulePoint.zone_id == zone_id)
            .order_by(SchedulePoint.weekday, SchedulePoint.minute_of_day)
        )
    )


def _mode_at(points: list[SchedulePoint], week_minute: int, fallback: int) -> int:
    if not points:
        return fallback
    before = [point for point in points if _point_minute(point) <= week_minute]
    return max(before or points, key=_point_minute).setpoint_mode_id


def _replace_snapshot(
    session: Session, zone: Zone, snapshot: ScheduleSnapshot
) -> None:
    session.execute(delete(SchedulePoint).where(SchedulePoint.zone_id == zone.id))
    session.add_all(
        SchedulePoint(
            zone_id=zone.id,
            weekday=weekday,
            minute_of_day=minute,
            setpoint_mode_id=mode_id,
        )
        for weekday, minute, mode_id in snapshot
    )
    session.flush()


def _canonical_snapshot(entries: dict[int, int]) -> ScheduleSnapshot:
    """Drops switches whose mode is already in effect on the weekly ring."""
    ordered = sorted(entries.items())
    while len(ordered) > 1 and ordered[0][1] == ordered[-1][1]:
        ordered.pop(0)
    reduced: list[tuple[int, int]] = []
    for minute, mode_id in ordered:
        if reduced and reduced[-1][1] == mode_id:
            continue
        reduced.append((minute, mode_id))
    return tuple(
        (minute // 1440 + 1, minute % 1440, mode_id)
        for minute, mode_id in reduced
    )


def _schedule_revision(session: Session, event: AuditEvent) -> int:
    """Returns the exact persisted revision created by this schedule gesture."""
    session.flush()
    revision = event.id
    if revision is None:  # pragma: no cover - callers record before asking for it
        raise RuntimeError("Die Zeitplanrevision fehlt.")
    return revision


def _schedule_point_audit_id(zone_id: int, point_id: int) -> str:
    """Keeps point audit entries attributable to their schedule after deletion."""
    return f"{zone_id}:{point_id}"


def _current_schedule_revision(session: Session, zone_id: int) -> int | None:
    """Returns the latest audit event that changed one zone's schedule.

    Schedule changes come from painting, copying a day, adopting another zone's
    schedule, undoing a gesture, and creating, moving, deleting, or changing the
    mode of an individual point. Whole-schedule operations use the zone id directly;
    point operations use ``zone_id:point_id`` so even a deleted point remains
    attributable to the correct schedule.
    """
    zone_key = str(zone_id)
    point_prefix = f"{zone_id}:%"
    return session.scalar(
        select(func.max(AuditEvent.id)).where(
            (
                (AuditEvent.object_type == "schedule")
                & (AuditEvent.object_id == zone_key)
            )
            | (
                (AuditEvent.object_type == "schedule_point")
                & AuditEvent.object_id.like(point_prefix)
            )
            # Before zone-qualified point ids were introduced, an audit entry only
            # stored the point id. Such an entry cannot safely be assigned to a zone
            # after that point was deleted. Include every legacy point event: this may
            # reject an old undo token after an unrelated zone edit, but never accepts
            # a stale token across an upgrade. New gestures have a later revision and
            # therefore are unaffected by these fixed historical ids.
            | (
                (AuditEvent.object_type == "schedule_point")
                & AuditEvent.object_id.not_like("%:%")
            )
        )
    )


def paint_schedule_interval(
    session: Session,
    zone: Zone,
    *,
    weekday: int,
    start_minute: int,
    end_minute: int,
    mode_id: int,
    user_id: int | None,
    token_id: int | None = None,
    source: str = "web",
) -> ScheduleGesture | None:
    """Paints one half-open interval and stores its minimal switch-point form.

    Painting is deliberately confined to one day. An end at 24:00 is valid; an end
    before or equal to the start would cross midnight and is rejected. The configured
    frost-protection mode is the background of an empty schedule.
    """
    if not 1 <= weekday <= 7:
        raise ScheduleError("weekday", "Bitte einen Wochentag auswählen.")
    if not 0 <= start_minute < 1440 or not 0 < end_minute <= 1440:
        raise ScheduleError("time_range", "Bitte einen gültigen Zeitraum auswählen.")
    if end_minute <= start_minute:
        raise ScheduleError(
            "time_range", "Malen über Mitternacht ist nicht möglich; bitte tageweise malen."
        )
    if session.get(SetpointMode, mode_id) is None:
        raise ScheduleError("mode_id", "Dieser Modus ist nicht bekannt.")
    settings = read_setting(session)
    if settings is None:  # pragma: no cover - setup and every normal request guarantee it
        raise RuntimeError("Die Grundeinstellungen fehlen.")

    points = zone_points(session, zone.id)
    before = schedule_snapshot(points)
    absolute_start = (weekday - 1) * 1440 + start_minute
    absolute_end = (weekday - 1) * 1440 + end_minute
    fallback = settings.frost_protection_mode_id
    # A one-point schedule applies that mode around the complete weekly ring. Painting
    # the same mode on Monday therefore is a genuine no-op, even if its only stored
    # point is on Wednesday: no effective minute would change.
    if (
        _mode_at(points, absolute_start, fallback) == mode_id
        and all(
            point.setpoint_mode_id == mode_id
            for point in points
            if absolute_start < _point_minute(point) < absolute_end
        )
    ):
        return None
    end_mode = _mode_at(points, absolute_end % MINUTES_PER_WEEK, fallback)
    entries = {_point_minute(point): point.setpoint_mode_id for point in points}
    for minute in [minute for minute in entries if absolute_start <= minute < absolute_end]:
        del entries[minute]
    entries[absolute_start] = mode_id
    if absolute_end < MINUTES_PER_WEEK:
        entries[absolute_end] = end_mode
    else:
        entries[0] = end_mode
    after = _canonical_snapshot(entries)
    # The semantic no-op is caught before rewriting `entries`. Keep the comparison as
    # a final guard against a future normalization rule that produces the old plan.
    if after == before:  # pragma: no cover - unreachable with today's normalization
        return None
    _replace_snapshot(session, zone, after)
    event = audit.record(
        session,
        source=source,
        action="update",
        object_type="schedule",
        object_id=str(zone.id),
        summary=f"Zeitplan für Zone '{zone.display_name}' gemalt",
        detail=(
            f"{_DAYS[weekday]} {_label_time(start_minute)}–{_label_time(end_minute)}"
        ),
        user_id=user_id,
        token_id=token_id,
    )
    return before, after, _schedule_revision(session, event)


def _label_time(minute: int) -> str:
    if minute == 1440:
        return "24:00"
    return f"{minute // 60:02d}:{minute % 60:02d}"


def copy_schedule_day(
    session: Session,
    zone: Zone,
    *,
    source_weekday: int,
    target_weekdays: list[int],
    user_id: int | None,
    token_id: int | None = None,
    source: str = "web",
) -> ScheduleGesture | None:
    """Copies a source day's effective pattern to target days as one gesture."""
    if not 1 <= source_weekday <= 7 or any(not 1 <= day <= 7 for day in target_weekdays):
        raise ScheduleError("weekday", "Bitte einen Wochentag auswählen.")
    points = zone_points(session, zone.id)
    if not points:
        return None
    before = schedule_snapshot(points)
    entries = {_point_minute(point): point.setpoint_mode_id for point in points}

    def day_pattern(weekday: int) -> list[tuple[int, int]]:
        day_start = (weekday - 1) * 1440
        pattern = [(0, _mode_at(points, day_start, 0))]
        for point in points:
            if (
                point.weekday == weekday
                and point.minute_of_day > 0
                and point.setpoint_mode_id != pattern[-1][1]
            ):
                pattern.append((point.minute_of_day, point.setpoint_mode_id))
        return pattern

    source_pattern = day_pattern(source_weekday)
    target_days = sorted(set(target_weekdays) - {source_weekday})
    if all(day_pattern(day) == source_pattern for day in target_days):
        return None
    target_day_set = set(target_days)
    for day in target_days:
        day_start = (day - 1) * 1440
        next_start = day_start + 1440
        for minute in [minute for minute in entries if day_start <= minute < next_start]:
            del entries[minute]
        for offset, copied_mode in source_pattern:
            entries[day_start + offset] = copied_mode
    # Restore the old ring only where a copied day is followed by an untouched day.
    # Writing every boundary while iterating would overwrite Monday 00:00 when Sunday
    # happens to be the last copied target.
    for day in target_days:
        next_day = day % 7 + 1
        if next_day not in target_day_set:
            next_start = (day * 1440) % MINUTES_PER_WEEK
            entries[next_start] = _mode_at(points, next_start, 0)
    after = _canonical_snapshot(entries)
    # The effective-pattern check catches current no-ops. Keep this final guard for
    # future normalization changes that may arrive at the old storage representation.
    if after == before:  # pragma: no cover
        return None
    _replace_snapshot(session, zone, after)
    event = audit.record(
        session, source=source, action="update", object_type="schedule",
        object_id=str(zone.id),
        summary=f"Tag im Zeitplan für Zone '{zone.display_name}' übertragen",
        detail=(
            f"{_DAYS[source_weekday]} → "
            f"{', '.join(_DAYS[d] for d in sorted(set(target_weekdays)))}"
        ),
        user_id=user_id, token_id=token_id,
    )
    return before, after, _schedule_revision(session, event)


def undo_schedule_gesture(
    session: Session,
    zone: Zone,
    *,
    before: ScheduleSnapshot,
    expected_after: ScheduleSnapshot,
    expected_revision: int,
    user_id: int | None,
    token_id: int | None = None,
    source: str = "web",
) -> None:
    """Restores one gesture only if no later schedule edit has intervened."""
    current_revision = _current_schedule_revision(session, zone.id)
    if (
        current_revision != expected_revision
        or schedule_snapshot(zone_points(session, zone.id)) != expected_after
    ):
        raise ScheduleError("undo", "Der Zeitplan wurde inzwischen geändert.")
    _replace_snapshot(session, zone, before)
    audit.record(
        session, source=source, action="update", object_type="schedule",
        object_id=str(zone.id),
        summary=(
            f"Letzte Zeitplangeste für Zone '{zone.display_name}' rückgängig gemacht"
        ),
        user_id=user_id, token_id=token_id,
    )


# -- Block operations -----------------------------------------------------------------
#
# The schedule is a ring of switch points: every minute of the week belongs to the block of
# the latest point before it, so a non-empty plan has no gaps. A *block* is the run from
# one switch point to the next (it may cross midnight and the Sunday/Monday seam; a lone
# point owns the whole week). "Free" therefore means: no other block starts inside the
# target range -- the range lies in the interior of a single block (the background), which
# the new block then splits. Whatever a block leaves behind takes the mode that was in
# effect before the block began (the preceding block simply continues; with no other block
# left, the configured frost-protection mode is the background of the empty plan).
# All operations either write one complete new plan plus one audit event or raise before
# touching anything.


def _block_entries(session: Session, zone: Zone) -> tuple[list[SchedulePoint], dict[int, int]]:
    points = zone_points(session, zone.id)
    return points, {_point_minute(point): point.setpoint_mode_id for point in points}


def _frost_mode(session: Session) -> int:
    settings = read_setting(session)
    if settings is None:  # pragma: no cover - setup and every normal request guarantee it
        raise RuntimeError("Die Grundeinstellungen fehlen.")
    return settings.frost_protection_mode_id


def _ring_mode(entries: dict[int, int], minute: int, fallback: int) -> int:
    if not entries:
        return fallback
    earlier = [m for m in entries if m <= minute]
    return entries[max(earlier) if earlier else max(entries)]


def _in_ring(minute: int, start: int, length: int) -> bool:
    return (minute - start) % MINUTES_PER_WEEK < length


def _locate_block(
    entries: dict[int, int], weekday: int, start_minute: int, end_minute: int
) -> tuple[int, int, int]:
    """Returns (absolute start, length, mode) of exactly the addressed block."""
    if not 1 <= weekday <= 7:
        raise ScheduleError("weekday", "Bitte einen Wochentag auswählen.")
    if not 0 <= start_minute < 1440 or not (
        start_minute < end_minute <= start_minute + MINUTES_PER_WEEK
    ):
        raise ScheduleError("time_range", "Bitte einen gültigen Zeitraum auswählen.")
    start = (weekday - 1) * 1440 + start_minute
    length = end_minute - start_minute
    others = [(m - start) % MINUTES_PER_WEEK for m in entries if m != start]
    actual = min(others, default=MINUTES_PER_WEEK)
    if start not in entries or actual != length:
        raise ScheduleError("block", "Dieser Block existiert nicht (mehr).")
    return start, length, entries[start]


def _check_target(weekday: int, start_minute: int) -> int:
    if not 1 <= weekday <= 7:
        raise ScheduleError("weekday", "Bitte einen Wochentag auswählen.")
    if not 0 <= start_minute < 1440:
        raise ScheduleError("time_range", "Bitte einen gültigen Zeitraum auswählen.")
    return (weekday - 1) * 1440 + start_minute


# The range is free (`_ensure_free`), so there is nothing to delete, only the way back to
# the previous mode to write at its end.
def _paint_ring(entries: dict[int, int], start: int, length: int, mode: int, fallback: int) -> None:
    end = (start + length) % MINUTES_PER_WEEK
    end_mode = _ring_mode(entries, end, fallback)
    entries[start] = mode
    if length < MINUTES_PER_WEEK:
        entries[end] = end_mode


def _ensure_free(entries: dict[int, int], start: int, length: int) -> None:
    if any(_in_ring(minute, start, length) for minute in entries):
        raise ScheduleError("overlap", "Dort liegt bereits ein anderer Block.")


def _commit_block_change(
    session: Session,
    zone: Zone,
    points: list[SchedulePoint],
    entries: dict[int, int],
    *,
    what: str,
    detail: str,
    user_id: int | None,
    token_id: int | None,
    source: str,
) -> ScheduleGesture | None:
    before = schedule_snapshot(points)
    after = _canonical_snapshot(entries)
    if after == before:
        return None
    _replace_snapshot(session, zone, after)
    event = audit.record(
        session,
        source=source,
        action="update",
        object_type="schedule",
        object_id=str(zone.id),
        summary=f"Zeitplan für Zone '{zone.display_name}': Block {what}",
        detail=detail,
        user_id=user_id,
        token_id=token_id,
    )
    return before, after, _schedule_revision(session, event)


def _block_label(start: int, length: int) -> str:
    first = _label_for(start // 1440 + 1, start % 1440)
    last = (start + length) % MINUTES_PER_WEEK
    return f"{first}–{_label_for(last // 1440 + 1, last % 1440)}"


def move_schedule_block(
    session: Session,
    zone: Zone,
    *,
    weekday: int,
    start_minute: int,
    end_minute: int,
    to_weekday: int,
    to_start_minute: int,
    user_id: int | None,
    token_id: int | None = None,
    source: str = "web",
) -> ScheduleGesture | None:
    """Moves a block (same length) to a free place; its old range falls back."""
    points, entries = _block_entries(session, zone)
    start, length, mode = _locate_block(entries, weekday, start_minute, end_minute)
    target = _check_target(to_weekday, to_start_minute)
    del entries[start]
    _ensure_free(entries, target, length)
    _paint_ring(entries, target, length, mode, _frost_mode(session))
    return _commit_block_change(
        session, zone, points, entries, what="verschoben",
        detail=f"{_block_label(start, length)} → {_block_label(target, length)}",
        user_id=user_id, token_id=token_id, source=source,
    )


def duplicate_schedule_block(
    session: Session,
    zone: Zone,
    *,
    weekday: int,
    start_minute: int,
    end_minute: int,
    to_weekday: int,
    to_start_minute: int,
    user_id: int | None,
    token_id: int | None = None,
    source: str = "web",
) -> ScheduleGesture | None:
    """Copies a block to a free place; the source stays."""
    points, entries = _block_entries(session, zone)
    start, length, mode = _locate_block(entries, weekday, start_minute, end_minute)
    target = _check_target(to_weekday, to_start_minute)
    _ensure_free(entries, target, length)
    _paint_ring(entries, target, length, mode, _frost_mode(session))
    return _commit_block_change(
        session, zone, points, entries, what="dupliziert",
        detail=f"{_block_label(start, length)} → {_block_label(target, length)}",
        user_id=user_id, token_id=token_id, source=source,
    )


def delete_schedule_block(
    session: Session,
    zone: Zone,
    *,
    weekday: int,
    start_minute: int,
    end_minute: int,
    user_id: int | None,
    token_id: int | None = None,
    source: str = "web",
) -> ScheduleGesture | None:
    """Removes a block; the preceding block continues over its range."""
    points, entries = _block_entries(session, zone)
    start, length, _mode = _locate_block(entries, weekday, start_minute, end_minute)
    del entries[start]
    return _commit_block_change(
        session, zone, points, entries, what="gelöscht",
        detail=_block_label(start, length),
        user_id=user_id, token_id=token_id, source=source,
    )


def resize_schedule_block(
    session: Session,
    zone: Zone,
    *,
    weekday: int,
    start_minute: int,
    end_minute: int,
    new_start_minute: int,
    new_end_minute: int,
    adjacent: bool,
    user_id: int | None,
    token_id: int | None = None,
    source: str = "web",
) -> ScheduleGesture | None:
    """Moves exactly one edge of a block (minutes relative to the weekday, unwrapped).

    Shrinking: the freed range takes the mode before the block (with `adjacent`, the
    following block grows back over a freed tail instead). Growing swallows part of the
    neighbour and is only allowed with `adjacent`, which moves the shared edge; it
    collides if the neighbour would vanish completely.
    """
    points, entries = _block_entries(session, zone)
    start, length, mode = _locate_block(entries, weekday, start_minute, end_minute)
    start_changed = new_start_minute != start_minute
    end_changed = new_end_minute != end_minute
    if start_changed and end_changed:
        raise ScheduleError("time_range", "Es kann nur eine Kante auf einmal geändert werden.")
    if not new_start_minute < new_end_minute <= new_start_minute + MINUTES_PER_WEEK:
        raise ScheduleError("time_range", "Bitte einen gültigen Zeitraum auswählen.")
    if not start_changed and not end_changed:
        return None
    fallback = _frost_mode(session)
    new_start = (start + new_start_minute - start_minute) % MINUTES_PER_WEEK
    new_length = new_end_minute - new_start_minute
    del entries[start]
    before_mode = _ring_mode(entries, start, fallback)
    end = (start + length) % MINUTES_PER_WEEK
    neighbour = entries.get(end) if end != start else None
    if start_changed:
        shift = new_start_minute - start_minute
        if shift > 0:
            entries[(start + shift) % MINUTES_PER_WEEK] = mode
        else:
            if not adjacent or any(
                _in_ring(minute, start + shift, -shift) for minute in entries
            ):
                raise ScheduleError("overlap", "Dort liegt bereits ein anderer Block.")
            entries[(start + shift) % MINUTES_PER_WEEK] = mode
    else:
        entries[start] = mode
        shift = new_end_minute - end_minute
        if shift < 0:
            if adjacent and neighbour is not None:
                del entries[end]
                entries[(end + shift) % MINUTES_PER_WEEK] = neighbour
            else:
                entries[(end + shift) % MINUTES_PER_WEEK] = before_mode
        else:
            if not adjacent or neighbour is None or any(
                0 < (minute - end) % MINUTES_PER_WEEK <= shift for minute in entries
            ):
                raise ScheduleError("overlap", "Dort liegt bereits ein anderer Block.")
            del entries[end]
            entries[(end + shift) % MINUTES_PER_WEEK] = neighbour
    return _commit_block_change(
        session, zone, points, entries, what="angepasst",
        detail=f"{_block_label(start, length)} → {_block_label(new_start, new_length)}",
        user_id=user_id, token_id=token_id, source=source,
    )


# Only for the readable audit text. The interface's labeling lives in the view; here
# it is about an entry that should still be understandable weeks later.
_DAYS = {1: "Mo", 2: "Di", 3: "Mi", 4: "Do", 5: "Fr", 6: "Sa", 7: "So"}


def _label_for(weekday: int, minute: int) -> str:
    return f"{_DAYS[weekday]} {minute // 60:02d}:{minute % 60:02d}"


def time_of_day_in_minutes(time_of_day: str) -> int:
    """Converts local `HH:MM` form input into the DB representation."""
    parts = time_of_day.strip().split(":")
    if len(parts) != 2 or not all(part.isdigit() for part in parts):
        raise ScheduleError("time_of_day", "Bitte eine gültige Uhrzeit eingeben.")
    hour, minute = (int(part) for part in parts)
    if hour > 23 or minute > 59:
        raise ScheduleError("time_of_day", "Bitte eine gültige Uhrzeit eingeben.")
    return hour * 60 + minute


def week_segments(
    points: list[SchedulePoint], mode_names: dict[int, str]
) -> list[DaySegment]:
    """Splits the weekly ring into bars, without breaking the ring at Monday 00:00."""
    if not points:
        return []
    sorted_points = sorted(points, key=_point_minute)
    segments: list[DaySegment] = []
    for weekday in range(1, 8):
        day_start = (weekday - 1) * 1440
        limits = [
            day_start,
            *(
                _point_minute(point)
                for point in sorted_points
                if point.weekday == weekday and point.minute_of_day > 0
            ),
            day_start + 1440,
        ]
        for start, end_at in zip(limits, limits[1:], strict=False):
            before_it = [point for point in sorted_points if _point_minute(point) <= start]
            gilt = max(before_it or sorted_points, key=_point_minute)
            starts_here = next(
                (point for point in sorted_points if _point_minute(point) == start), None
            )
            segments.append(
                DaySegment(
                    weekday=weekday,
                    start_minute=start - day_start,
                    end_minute=end_at - day_start,
                    mode_name=mode_names[gilt.setpoint_mode_id],
                    mode_id=gilt.setpoint_mode_id,
                    point_id=starts_here.id if starts_here else None,
                )
            )
    return segments


def _moment_taken(session: Session, zone_id: int, weekday: int, minute: int) -> bool:
    """Its own function instead of an embedded query — same as with the zone names.

    This makes the race condition testable that the check right after it guards
    against: if the pre-check says 'free' because a concurrent request has just
    claimed the same slot, the `IntegrityError` must turn into an understandable
    message instead of a 500.
    """
    return (
        session.scalar(
            select(SchedulePoint.id).where(
                SchedulePoint.zone_id == zone_id,
                SchedulePoint.weekday == weekday,
                SchedulePoint.minute_of_day == minute,
            )
        )
        is not None
    )


def create_schedule_point(
    session: Session,
    zone: Zone,
    *,
    weekday: int,
    minute: int,
    mode_id: int,
    user_id: int | None,
    token_id: int | None = None,
    source: str = "web",
) -> SchedulePoint:
    if not 1 <= weekday <= 7:
        raise ScheduleError("weekday", "Bitte einen Wochentag auswählen.")
    if not 0 <= minute <= 1439:
        raise ScheduleError("time_of_day", "Bitte eine gültige Uhrzeit eingeben.")
    if session.get(SetpointMode, mode_id) is None:
        raise ScheduleError("mode_id", "Dieser Modus ist nicht bekannt.")
    if _moment_taken(session, zone.id, weekday, minute):
        raise ScheduleError("time_of_day", "Zu diesem Zeitpunkt gibt es bereits einen Punkt.")
    point = SchedulePoint(
        zone_id=zone.id,
        weekday=weekday,
        minute_of_day=minute,
        setpoint_mode_id=mode_id,
    )
    try:
        with session.begin_nested():
            session.add(point)
            session.flush()
            audit.record(
                session,
                source=source,
                action="create",
                object_type="schedule_point",
                object_id=_schedule_point_audit_id(zone.id, point.id),
                summary=f"Zeitplanpunkt für Zone '{zone.display_name}' angelegt",
                user_id=user_id,
                token_id=token_id,
            )
            session.flush()
    except IntegrityError as exc:
        raise ScheduleError(
            "time_of_day", "Zu diesem Zeitpunkt gibt es bereits einen Punkt."
        ) from exc
    return point


def move_schedule_point(
    session: Session,
    zone: Zone,
    point: SchedulePoint,
    *,
    weekday: int,
    minute: int,
    user_id: int | None,
    token_id: int | None = None,
    source: str = "web",
) -> SchedulePoint:
    """Moves an existing point to a different time.

    Functionally the same as deleting and recreating it, but as one operation: the
    point keeps its id, the audit log shows a move instead of two unrelated entries,
    and no gap appears in the plan in between.

    The collision check is the same function used at creation -- two separate checks
    would be two that can drift apart.
    """
    if not 1 <= weekday <= 7:
        raise ScheduleError("weekday", "Bitte einen Wochentag auswählen.")
    if not 0 <= minute <= 1439:
        raise ScheduleError("time_of_day", "Bitte eine gültige Uhrzeit eingeben.")
    if point.weekday == weekday and point.minute_of_day == minute:
        return point
    if _moment_taken(session, zone.id, weekday, minute):
        raise ScheduleError("time_of_day", "Zu diesem Zeitpunkt gibt es bereits einen Punkt.")

    before = _label_for(point.weekday, point.minute_of_day)
    after = _label_for(weekday, minute)
    try:
        with session.begin_nested():
            point.weekday = weekday
            point.minute_of_day = minute
            session.flush()
            audit.record(
                session,
                source=source,
                action="update",
                object_type="schedule_point",
                object_id=_schedule_point_audit_id(zone.id, point.id),
                summary=f"Zeitplanpunkt für Zone '{zone.display_name}' verschoben",
                detail=f"{before} → {after}",
                user_id=user_id,
                token_id=token_id,
            )
            session.flush()
    except IntegrityError as exc:
        raise ScheduleError(
            "time_of_day", "Zu diesem Zeitpunkt gibt es bereits einen Punkt."
        ) from exc
    return point


def empty_day_modes(session: Session, zone: Zone) -> tuple[tuple[int, str], tuple[int, str]] | None:
    """The two modes a still empty day is set up with -- or `None`.

    The simplified day editor has two fields, "warm from" and "cooler from". Which two
    modes those are for **this** zone cannot be guessed by the interface: modes are freely
    named and carry their own setpoints per zone. The two warmest setpoints of the zone are
    taken, the warmer one first. Frost protection stays out: it is the lower bound of the
    control, not a stretch of a daily routine. `None` if the zone has fewer than two
    usable setpoints.
    """
    settings = read_setting(session)
    frost_id = settings.frost_protection_mode_id if settings is not None else None
    rows = session.execute(
        select(SetpointMode.id, SetpointMode.name, ZoneSetpoint.temperature_c)
        .join(ZoneSetpoint, ZoneSetpoint.setpoint_mode_id == SetpointMode.id)
        .where(ZoneSetpoint.zone_id == zone.id)
    ).all()
    usable = sorted(
        ((mode_id, name, temperature) for mode_id, name, temperature in rows
         if mode_id != frost_id),
        key=lambda row: row[2],
        reverse=True,
    )
    if len(usable) < 2:
        return None
    return (usable[0][0], usable[0][1]), (usable[1][0], usable[1][1])


def set_schedule_day_times(
    session: Session,
    zone: Zone,
    *,
    weekday: int,
    first_minute: int,
    second_minute: int,
    user_id: int | None,
    token_id: int | None = None,
    source: str = "web",
) -> ScheduleGesture | None:
    """Sets the two switch times of one day as a single gesture (tenant day editor).

    A day with no switch point is set up: the warmer of the zone's two warmest setpoints
    starts at `first_minute`, the next cooler one at `second_minute` (`empty_day_modes`). A
    day with exactly two points keeps the modes of its points: `first_minute` belongs to the
    earlier point, `second_minute` to the later one -- so a swap of the times swaps the
    stretches. Any other day is refused: a third switch time cannot be shown with two
    fields without silently dropping one. All other days stay untouched; `None` if the
    day already looks like this. Midnight (00:00) is a valid time.
    """
    if not 1 <= weekday <= 7:
        raise ScheduleError("weekday", "Bitte einen Wochentag auswählen.")
    if not 0 <= first_minute <= 1439 or not 0 <= second_minute <= 1439:
        raise ScheduleError("time_of_day", "Bitte eine gültige Uhrzeit eingeben.")
    if first_minute == second_minute:
        raise ScheduleError("time_of_day", "Die beiden Zeiten müssen sich unterscheiden.")
    points = zone_points(session, zone.id)
    day = sorted(
        (point for point in points if point.weekday == weekday),
        key=lambda point: point.minute_of_day,
    )
    if not day:
        modes = empty_day_modes(session, zone)
        if modes is None:
            raise ScheduleError(
                "mode_id",
                "Für diesen Raum sind noch keine zwei Temperaturen hinterlegt -- "
                "ohne sie gibt es nichts, wozwischen ein Tag umschalten könnte.",
            )
        mode_ids = [modes[0][0], modes[1][0]]
    elif len(day) == 2:
        mode_ids = [day[0].setpoint_mode_id, day[1].setpoint_mode_id]
    else:
        raise ScheduleError(
            "weekday",
            f"Dieser Tag hat {len(day)} Schaltzeiten und lässt sich nicht vereinfacht "
            "bearbeiten.",
        )
    before = schedule_snapshot(points)
    after = tuple(
        sorted(
            [
                (p.weekday, p.minute_of_day, p.setpoint_mode_id)
                for p in points
                if p.weekday != weekday
            ]
            + [(weekday, first_minute, mode_ids[0]), (weekday, second_minute, mode_ids[1])]
        )
    )
    if after == before:
        return None
    _replace_snapshot(session, zone, after)
    event = audit.record(
        session, source=source, action="update", object_type="schedule",
        object_id=str(zone.id),
        summary=f"Tageszeiten im Zeitplan für Zone '{zone.display_name}' gesetzt",
        detail=(
            f"{_DAYS[weekday]} {_label_time(first_minute)} / {_label_time(second_minute)}"
        ),
        user_id=user_id, token_id=token_id,
    )
    return before, after, _schedule_revision(session, event)


def change_schedule_point_mode(
    session: Session,
    zone: Zone,
    point: SchedulePoint,
    *,
    mode_id: int,
    user_id: int | None,
    token_id: int | None = None,
    source: str = "web",
) -> SchedulePoint:
    """Changes a point's mode without replacing the point."""
    mode = session.get(SetpointMode, mode_id)
    if mode is None:
        raise ScheduleError("mode_id", "Dieser Modus ist nicht bekannt.")
    if point.setpoint_mode_id == mode_id:
        return point

    previous_mode = session.get(SetpointMode, point.setpoint_mode_id)
    previous_name = previous_mode.name if previous_mode is not None else str(point.setpoint_mode_id)
    point.setpoint_mode_id = mode_id
    session.flush()
    audit.record(
        session,
        source=source,
        action="update",
        object_type="schedule_point",
        object_id=_schedule_point_audit_id(zone.id, point.id),
        summary=f"Modus des Zeitplanpunkts für Zone '{zone.display_name}' geändert",
        detail=f"{previous_name} → {mode.name}",
        user_id=user_id,
        token_id=token_id,
    )
    return point


def delete_schedule_point(
    session: Session,
    zone: Zone,
    point: SchedulePoint,
    *,
    user_id: int | None,
    token_id: int | None = None,
    source: str = "web",
) -> None:
    point_id = point.id
    session.delete(point)
    audit.record(
        session,
        source=source,
        action="delete",
        object_type="schedule_point",
        object_id=_schedule_point_audit_id(zone.id, point_id),
        summary=f"Zeitplanpunkt für Zone '{zone.display_name}' gelöscht",
        user_id=user_id,
        token_id=token_id,
    )


def adopt_schedule(
    session: Session,
    target: Zone,
    # `vorlage` and not `quelle`: throughout the project, the name `quelle` stands for
    # the origin of an audit entry (web, api, mcp). Two meanings in one signature would
    # be a trap for the next caller.
    template: Zone,
    *,
    user_id: int | None,
    token_id: int | None = None,
    source: str = "web",
) -> None:
    """Replaces the target plan atomically with independent copies of the source plan."""
    source_points = list(
        session.scalars(
            select(SchedulePoint).where(SchedulePoint.zone_id == template.id)
        )
    )
    session.execute(delete(SchedulePoint).where(SchedulePoint.zone_id == target.id))
    session.add_all(
        SchedulePoint(
            zone_id=target.id,
            weekday=point.weekday,
            minute_of_day=point.minute_of_day,
            setpoint_mode_id=point.setpoint_mode_id,
        )
        for point in source_points
    )
    audit.record(
        session,
        source=source,
        action="update",
        object_type="schedule",
        object_id=str(target.id),
        summary=(
            f"Zeitplan für Zone '{target.display_name}' von "
            f"'{template.display_name}' übernommen"
        ),
        user_id=user_id,
        token_id=token_id,
    )


def _week_minute(moment: datetime) -> int:
    return (moment.isoweekday() - 1) * 24 * 60 + moment.hour * 60 + moment.minute


def _point_minute(point: SchedulePoint) -> int:
    return (point.weekday - 1) * 24 * 60 + point.minute_of_day


def current_point(
    points: list[SchedulePoint], moment: datetime
) -> SchedulePoint | None:
    """The last point before or exactly at the given time.

    The week is a ring: if no point lies before it, the last point of the week
    applies. So there can be neither gaps nor overlaps, as long as at least one point
    exists at all.
    """
    if not points:
        return None
    now = _week_minute(moment)
    before_it = [p for p in points if _point_minute(p) <= now]
    return max(before_it or points, key=_point_minute)


def next_point(points: list[SchedulePoint], moment: datetime) -> datetime | None:
    """When the next schedule point falls on the *wall clock* -- naive local time in,
    naive local time out.

    Pure wall-clock arithmetic: it knows nothing about clock changes. It must not be
    turned into a real moment with `replace(tzinfo=...)` (a repeated hour reads as its
    first occurrence, a skipped one lands off by the width of the gap); `next_switch_utc`
    is the function that answers "when, in real time".
    """
    if not points:
        return None
    now = _week_minute(moment)
    candidates = sorted(_point_minute(p) for p in points)
    later = [m for m in candidates if m > now]
    target = later[0] if later else candidates[0] + MINUTES_PER_WEEK
    week_start = (moment - timedelta(days=moment.isoweekday() - 1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    return week_start + timedelta(minutes=target)


def create_override(
    session: Session,
    zone: Zone,
    temperature_c: Decimal,
    ends_at: datetime | None,
    *,
    now: datetime | None = None,
    user_id: int | None = None,
    token_id: int | None = None,
    source: str = "web",
) -> ZoneOverride:
    """Creates a concrete override; web, API and MCP share this mutation.

    **Moments are normalized here, once.** `starts_at` and `ends_at` are naive UTC
    columns, which drop a timezone offset without a word: the MCP tool `override`
    accepts any ISO 8601 value, and `2026-11-23T20:00:00+02:00` used to be stored as
    20:00 -- two hours late. An aware `ends_at` (or `now`) is converted to UTC and
    stripped of its zone (`naive_utc`); a **naive value is taken as UTC**, as everywhere
    else in the project, and `None` stays `None` (an open end). The adapters (web, REST,
    MCP, boost, setpoint dial) all end up in this function, so none of them needs -- or
    can forget -- its own conversion. **Absence is the exception:**
    `start_absence` compares `ends_at` with `now` and stores `ends_at` in its own row
    *before* it gets here, so it normalizes both itself at its entry (`naive_utc`). An
    aware value with no UTC equivalent in range (`9999-12-31T23:59-05:00`) raises
    `ValueError`. Not checked, as before: that `ends_at` lies after `starts_at`; an
    override that ends before it starts simply never applies.

    `now` is the moment the override starts from, and callers that already have one
    must pass it. Reading the clock again here looked harmless -- the two values are
    milliseconds apart in normal operation -- but they are not the same value, and
    `resolved_setpoint` only counts an override whose `starts_at` has already been
    reached. A boost stamped a hair later than the moment the decision was made for
    is an override that does not yet apply, and the caller sees its own change have
    no effect. The same defect was fixed once already in `end_of_next_switch`; this
    is the other half of it.

    The temperature bound is checked **here** and not in the adapter. Until the final
    review it appeared three different ways: the interface checked by hand with no
    decimal places, the REST interface through its schema — and the MCP server not at
    all. A tool could have created `temperature_c=99` there, and that value flows
    unfiltered into the armed control decision in sub-project 4. An input bound that
    depends on which adapter you chose is not a bound at all.
    """
    temperature_c = check_temperature(temperature_c)
    # Used to be hardcoded to "api" even when the override came from the interface:
    # the `zone_override.source_id` column answers the question "how was this set",
    # and it answered it wrongly for two out of three adapters.
    source_id = session.scalar(select(ActorSource.id).where(ActorSource.code == source))
    if source_id is None:
        raise ValueError(f"Unbekannte Quelle {source!r}")
    entry = ZoneOverride(
        zone_id=zone.id,
        temperature_c=temperature_c,
        starts_at=naive_utc(now) if now is not None else utcnow(),
        ends_at=naive_utc(ends_at),
        created_by_user_id=user_id,
        created_by_token_id=token_id,
        source_id=source_id,
    )
    session.add(entry)
    session.flush()
    return entry


def cancel_override(
    session: Session, zone: Zone, *, now: datetime | None = None
) -> ZoneOverride | None:
    """Ends the override that is running at `now`, without deleting history.

    Exactly the one `resolved_setpoint` counts (see `running_override`): a row that
    has already expired or has not started yet is left alone, and so is an older one
    below the running one. Returns None, changing nothing, if none is running.
    """
    now = now if now is not None else utcnow()
    entry = running_override(session, zone, now)
    if entry is not None:
        entry.cancelled_at = now
    return entry


def cancel_running_overrides(session: Session, zone: Zone, now: datetime) -> list[ZoneOverride]:
    """Ends **every** override of the zone that is running at `now` -- except an absence's.

    For whoever replaces an override instead of stacking another one beside it (the
    setpoint dial, `remote_control.set_temporary_setpoint`). Stacked rows were the
    defect: each turn of the dial added a running row, and ending "the" override then
    uncovered the previous dial value instead of the schedule.

    "Running" is the window `resolved_setpoint` counts (`running_override`): not
    cancelled, already started, not yet ended. A row that has not started yet is not
    running and stays.

    **An absence's rows are not touched** (`absence_id IS NOT NULL`). Their overlap with
    a short manual override is deliberate (`_running_override`): once the manual one
    ends, the setback of the absence applies again. Cancelling it here would end an
    absence the tenant started, as a side effect of turning a dial.

    The rows are ended the usual way, `cancelled_at = now`, never deleted.
    """
    running = list(
        session.scalars(
            select(ZoneOverride)
            .where(
                ZoneOverride.zone_id == zone.id,
                ZoneOverride.absence_id.is_(None),
                ZoneOverride.cancelled_at.is_(None),
                ZoneOverride.starts_at <= now,
                or_(ZoneOverride.ends_at.is_(None), ZoneOverride.ends_at > now),
            )
            # A locking read: it sees the latest committed state, not the snapshot of
            # the transaction (REPEATABLE READ). Without it, a row another session has
            # committed since this transaction's first read stays invisible here and
            # survives as a second running override. SQLite has no row locks and
            # ignores this; there, writers are serialised by the database itself.
            .with_for_update()
        )
    )
    for entry in running:
        entry.cancelled_at = now
    return running


def running_override(session: Session, zone: Zone, now: datetime) -> ZoneOverride | None:
    """The override actually in effect at `now`, or None -- the same window
    `resolved_setpoint` counts as running: not cancelled, already started, not yet
    ended. A boost is an override like any other, so this is also the answer to
    "is there a boost to undo right now" -- the question the kiosk's and Home
    Assistant's cancel buttons need answered before they show themselves at all.
    """
    return session.scalars(
        select(ZoneOverride)
        .where(
            ZoneOverride.zone_id == zone.id,
            ZoneOverride.cancelled_at.is_(None),
            ZoneOverride.starts_at <= now,
            or_(ZoneOverride.ends_at.is_(None), ZoneOverride.ends_at > now),
        )
        .order_by(ZoneOverride.created_at.desc(), ZoneOverride.id.desc())
    ).first()


def create_vacation(
    session: Session,
    *,
    start_date: date,
    end_date: date,
    setback_temperature_c: Decimal,
    timezone_name: str,
    now: datetime | None = None,
    user_id: int | None = None,
    token_id: int | None = None,
    source: str = "web",
) -> Vacation:
    """Creates the plant-wide vacation window; web, API and MCP share this mutation.

    `start_date`/`end_date` are local calendar dates, inclusive on both ends -- "from
    the 1st to the 10th" means ten full local days off, not nine. Converted through
    `local_day_start_utc` exactly once each, the same conversion `statistics` and the
    audit log already use for a local day's boundary, so a vacation set across the
    daylight-saving change gets the same correct, DST-safe instants they do instead
    of a second, hand-rolled version of the same arithmetic.

    Only one vacation may be pending or running at a time. Two overlapping windows
    would leave `resolved_setpoint()` an arbitrary choice between two setback values
    with nothing in the data explaining which one a caller should have expected --
    the caller has to cancel the existing one first, exactly like a still-running
    schedule gesture has to be undone before a new one paints over it.

    `now` is the moment the overlap check is judged from and defaults to the real
    clock; a caller that already has one (or a test that needs a fixed one instead
    of the wall clock racing against dates chosen for the scenario) passes it
    explicitly -- the same reasoning `create_override` documents for its own `now`.
    """
    if end_date < start_date:
        raise ScheduleError("end_date", "Das Ende darf nicht vor dem Beginn liegen.")
    setback_temperature_c = check_temperature(setback_temperature_c)
    now = now if now is not None else utcnow()
    existing = current_or_upcoming_vacation(session, now)
    if existing is not None:
        raise ScheduleError(
            "start_date",
            "Es gibt bereits einen laufenden oder geplanten Urlaub -- "
            "erst den bestehenden beenden.",
        )
    starts_at = local_day_start_utc(start_date, timezone_name)
    ends_at = local_day_start_utc(end_date + timedelta(days=1), timezone_name)
    source_id = session.scalar(select(ActorSource.id).where(ActorSource.code == source))
    if source_id is None:
        raise ValueError(f"Unbekannte Quelle {source!r}")
    entry = Vacation(
        starts_at=starts_at,
        ends_at=ends_at,
        setback_temperature_c=setback_temperature_c,
        created_by_user_id=user_id,
        created_by_token_id=token_id,
        source_id=source_id,
    )
    session.add(entry)
    session.flush()
    audit.record(
        session,
        source=source,
        action="create",
        object_type="vacation",
        object_id=str(entry.id),
        summary="Urlaubsbetrieb angesetzt",
        detail=f"{start_date.isoformat()} – {end_date.isoformat()}, {setback_temperature_c} °C",
        user_id=user_id,
        token_id=token_id,
    )
    return entry


def cancel_vacation(
    session: Session,
    *,
    now: datetime | None = None,
    user_id: int | None = None,
    token_id: int | None = None,
    source: str = "web",
) -> Vacation | None:
    """Ends the pending or running vacation early, without deleting history.

    Cancelling before the vacation has even started is deliberately allowed --
    "vorzeitig beenden" (the project owner's own requirement) does not distinguish
    between undoing a mistake before it takes effect and cutting a running one
    short, and a caller who only just noticed a wrong date should not have to wait
    for the start to arrive before they can take it back.
    """
    now = now if now is not None else utcnow()
    entry = current_or_upcoming_vacation(session, now)
    if entry is not None:
        entry.cancelled_at = now
        audit.record(
            session,
            source=source,
            action="update",
            object_type="vacation",
            object_id=str(entry.id),
            summary="Urlaubsbetrieb vorzeitig beendet",
            user_id=user_id,
            token_id=token_id,
        )
    return entry


def running_vacation(session: Session, now_utc: datetime) -> Vacation | None:
    """The vacation actually in effect at `now_utc`, or None -- not cancelled,
    already started, not yet ended. Mirrors `running_override()`'s window exactly,
    the same "is this actually in force right now" question for the plant-wide case.
    """
    return session.scalars(
        select(Vacation)
        .where(
            Vacation.cancelled_at.is_(None),
            Vacation.starts_at <= now_utc,
            Vacation.ends_at > now_utc,
        )
        .order_by(Vacation.starts_at)
    ).first()


def current_or_upcoming_vacation(session: Session, now_utc: datetime) -> Vacation | None:
    """The vacation that still matters going forward: running now, or scheduled to
    start later. Cancelled and already-ended rows never match.

    This is what the interface needs to show the "a vacation is running or planned"
    banner without anyone having to look for it (the project owner's own wording),
    and what `create_vacation()` uses to refuse a second, overlapping window.
    """
    return session.scalars(
        select(Vacation)
        .where(Vacation.cancelled_at.is_(None), Vacation.ends_at > now_utc)
        .order_by(Vacation.starts_at)
    ).first()


def temperature_for_mode(
    session: Session, zone: Zone, mode_id: int, ctx: BulkSetpointContext | None = None
) -> Decimal | None:
    """The temperature stored for this zone for a mode, or None.

    Public, because the thermostat on the start page needs the same value to add half
    a step to it -- and because an underscore that three modules ignore anyway is not
    protection, only a false signal.

    With `ctx` given, looks the value up in its pre-fetched `temperatures` map
    instead of querying -- see `BulkSetpointContext`.
    """
    if ctx is not None:
        return ctx.temperatures.get((zone.id, mode_id))
    return session.scalar(
        select(ZoneSetpoint.temperature_c).where(
            ZoneSetpoint.zone_id == zone.id, ZoneSetpoint.setpoint_mode_id == mode_id
        )
    )


def frost_protection_temperature(
    session: Session, zone: Zone, ctx: BulkSetpointContext | None = None
) -> Decimal:
    """The zone's frost-protection setpoint.

    Extracted because a second caller appeared: a self-regulating valve is told this
    number when a window is open. Computed twice, the two would eventually differ, and
    the difference would be a room that freezes in one path and not in the other.

    The fallback of 16 degrees applies when the frost mode has no setpoint for this
    zone -- a plant that is not fully set up should still not freeze.
    """
    settings = ctx.settings if ctx is not None else read_setting(session)
    assert settings is not None, "setting-Zeile fehlt — Einrichtung unvollstaendig"
    return temperature_for_mode(
        session, zone, settings.frost_protection_mode_id, ctx
    ) or Decimal("16.0")


def _running_override(
    session: Session, zone: Zone, now_utc: datetime, ctx: BulkSetpointContext | None = None
) -> ZoneOverride | None:
    """The override row that would win at `now_utc`, ignoring whether it actually
    resolves to a usable temperature -- that check is `_override_setpoint`'s job.
    Split out because the forecast needs the row's own `ends_at` (to know *when* the
    override stops applying), which the resolved `Setpoint` below no longer carries.

    **Es zählt nur, was gerade wirklich läuft.** Die Bedingung auf `ends_at` stand
    bis v0.9.0 nicht hier, sondern erst eine Ebene höher in `_override_setpoint`:
    diese Abfrage nahm die jüngste *begonnene* Zeile, und wenn die abgelaufen war,
    gab der Aufrufer schlicht `None` zurück -- ohne auf eine ältere, noch laufende
    zurückzufallen. Zwei sich überlappende Übersteuerungen genügten also, damit die
    ältere lautlos aufhörte zu wirken, sobald die jüngere endete.

    Das war lange folgenlos, weil sich Übersteuerungen selten überlappten. Mit der
    Abwesenheit (`domain/absence.py`) ist die Überlappung der Normalfall: wer
    während seiner Abwesenheit einen Raum kurz aufheizt, bekam ihn danach für den
    **Rest der Abwesenheit** normal beheizt, obwohl die Absenkung noch lief. Der
    Filter gehört deshalb in die Auswahl selbst -- dann übernimmt beim Ablauf der
    jüngeren wieder die ältere, die ja weiterhin gilt.

    With `ctx` given, reads the already-fetched `overrides_by_zone` map instead
    of querying -- built with the identical order (`created_at` desc, `id` desc),
    so the row it returns is the same one this query would have returned.
    """
    if ctx is not None:
        return ctx.overrides_by_zone.get(zone.id)
    return session.scalars(
        select(ZoneOverride)
        .where(
            ZoneOverride.zone_id == zone.id,
            ZoneOverride.cancelled_at.is_(None),
            ZoneOverride.starts_at <= now_utc,
            or_(ZoneOverride.ends_at.is_(None), ZoneOverride.ends_at > now_utc),
        )
        # `id` as a second criterion: MariaDB stores DATETIME with second precision.
        # Two overrides within the same second -- say, one replacing another -- would
        # otherwise share the same timestamp, and which one applies would be decided
        # by the database at its own discretion.
        .order_by(ZoneOverride.created_at.desc(), ZoneOverride.id.desc())
    ).first()


def _override_setpoint(
    session: Session, zone: Zone, now_utc: datetime, ctx: BulkSetpointContext | None = None
) -> tuple[Setpoint, datetime | None] | None:
    """The override in effect at `now_utc`, together with when it stops applying
    (`None` meaning it does not end on its own) -- or `None` if no override applies,
    whether because none is running or because a running one has neither a fixed
    temperature nor a usable mode temperature (then the schedule takes over, exactly
    as it always has).

    Shared by `resolved_setpoint` and `schedule_forecast`, so the two can never
    disagree about when an override counts -- a forecast that used its own,
    slightly different copy of this precedence could show a bar the live decision
    would never actually produce.
    """
    # `_running_override` filtert das Ende inzwischen selbst -- was hier ankommt,
    # läuft tatsächlich. Die zweite Prüfung stand hier, solange die Abfrage auch
    # abgelaufene Zeilen lieferte; sie war genau die Stelle, an der eine ältere,
    # noch laufende Übersteuerung verlorenging (siehe dort).
    running = _running_override(session, zone, now_utc, ctx)
    if running is None:
        return None
    if running.temperature_c is not None:
        return (
            Setpoint(running.temperature_c, "Übersteuerung (feste Temperatur)", None, None),
            running.ends_at,
        )
    temp = temperature_for_mode(session, zone, running.setpoint_mode_id or 0, ctx)
    code = (
        ctx.modes_by_id[running.setpoint_mode_id].code
        if ctx is not None and running.setpoint_mode_id in ctx.modes_by_id
        else session.scalar(
            select(SetpointMode.code).where(SetpointMode.id == running.setpoint_mode_id)
        )
    )
    if temp is not None:
        return (
            Setpoint(temp, f"Übersteuerung auf Modus {code}", code, running.setpoint_mode_id),
            running.ends_at,
        )
    return None


def _schedule_setpoint(
    session: Session,
    zone: Zone,
    settings: Setting,
    now_utc: datetime,
    ctx: BulkSetpointContext | None = None,
) -> Setpoint | None:
    """The schedule's own answer at `now_utc`, or `None` if no point applies or the
    point in effect has no usable zone temperature -- then frost protection is the
    caller's own responsibility, exactly as before this was split out of
    `resolved_setpoint`.
    """
    # Schedules are stored in local time, so the night setback does not shift when
    # clocks change for daylight saving. They are evaluated against the schedule clock,
    # which is the wall clock except in the second pass of a repeated hour, where it
    # stands still: the plan runs over real time and never steps back.
    plan_clock = schedule_clock(now_utc, settings.timezone)
    points = (
        ctx.points_by_zone.get(zone.id, [])
        if ctx is not None
        else list(session.scalars(select(SchedulePoint).where(SchedulePoint.zone_id == zone.id)))
    )
    gilt = current_point(points, plan_clock)
    if gilt is None:
        return None
    temp = temperature_for_mode(session, zone, gilt.setpoint_mode_id, ctx)
    mode = (
        ctx.modes_by_id.get(gilt.setpoint_mode_id)
        if ctx is not None
        else session.get(SetpointMode, gilt.setpoint_mode_id)
    )
    if temp is None or mode is None:
        return None
    time_of_day = f"{gilt.minute_of_day // 60:02d}:{gilt.minute_of_day % 60:02d}"
    return Setpoint(temp, f"Zeitplan: Modus {mode.name} ab {time_of_day}", mode.code, mode.id)


def _vacation_setpoint(
    session: Session, zone: Zone, now_utc: datetime, ctx: BulkSetpointContext | None = None
) -> Setpoint | None:
    """The plant-wide vacation setback in effect at `now_utc`, or `None`.

    Frost protection is an absolute floor here, never a rule this function might
    override (the same principle `solar_setback.apply` documents for its own
    correction): the plant-wide setback is raised to *this* zone's own
    frost-protection setpoint if it would otherwise fall below it. The setback is
    entered once for the whole plant, but frost protection is configured per zone --
    a zone whose frost protection sits above the entered setback must not be
    regulated below its own floor just because another zone's floor is lower.

    A `mode_id` of `None`: like a fixed-temperature override, a vacation names a
    temperature directly, not a mode -- callers that key off a mode (the PI wiring's
    setpoint-context key in `services/shadow_run.py`) tell the two apart by asking
    whether a vacation is running, exactly as they already do for a fixed override.
    """
    vacation = ctx.vacation if ctx is not None else running_vacation(session, now_utc)
    if vacation is None:
        return None
    frost_temp = frost_protection_temperature(session, zone, ctx)
    if vacation.setback_temperature_c < frost_temp:
        return Setpoint(
            frost_temp, "Urlaubsbetrieb — Absenkung durch Frostschutz angehoben", None, None
        )
    return Setpoint(vacation.setback_temperature_c, "Urlaubsbetrieb — Absenkung", None, None)


def resolved_setpoint(
    session: Session, zone: Zone, now_utc: datetime, ctx: BulkSetpointContext | None = None
) -> Setpoint:
    """Which setpoint currently applies, and why.

    Precedence: operating mode 'off' beats everything; then a running per-zone
    override -- set by hand, so it must not silently vanish under a vacation that
    starts while it is already running; then the plant-wide vacation setback; then
    the schedule; and last of all frost protection.

    The existing precedence chain in `control_decision.decide()` is untouched by this:
    vacation only changes which temperature `resolved_setpoint()` hands to it. A
    zone whose operating mode is 'off' returns above, before the vacation check is
    even reached, and therefore stays off during a vacation exactly as it does
    outside one -- the project owner's explicit requirement. Window handling,
    sensor-failure fallback, minimum switch durations and valve protection all run
    in `decide()` on whatever setpoint arrives here, unaware that a vacation exists
    at all, the same way they are unaware an override does.

    `ctx`, a `BulkSetpointContext`, lets a caller that resolves many zones at once
    (`web/shared/zone_status.py`) supply every query below's answer
    up front instead of one query per zone per helper -- the precedence and every
    branch here are unchanged, only where the data comes from.
    """
    settings = ctx.settings if ctx is not None else read_setting(session)
    assert settings is not None, "setting-Zeile fehlt — Einrichtung unvollstaendig"
    frost_id = settings.frost_protection_mode_id
    frost_temp = frost_protection_temperature(session, zone, ctx)
    frost_code = (
        ctx.frost_code
        if ctx is not None
        else session.scalar(select(SetpointMode.code).where(SetpointMode.id == frost_id))
    )

    if zone.operating_mode.code == "off":
        return Setpoint(frost_temp, "Betriebsart Aus — Frostschutz", frost_code, frost_id)

    override = _override_setpoint(session, zone, now_utc, ctx)
    if override is not None:
        return override[0]

    vacation_setpoint = _vacation_setpoint(session, zone, now_utc, ctx)
    if vacation_setpoint is not None:
        return vacation_setpoint

    schedule_setpoint = _schedule_setpoint(session, zone, settings, now_utc, ctx)
    if schedule_setpoint is not None:
        return schedule_setpoint

    return Setpoint(
        frost_temp, "Kein Zeitplan hinterlegt — Frostschutz", frost_code, frost_id
    )


# How far ahead the schedule preview looks -- a full day, so whoever opens it in the
# evening still sees tomorrow morning's wake-up temperature, the exact question the
# feature exists to answer without doing the arithmetic by hand.
FORECAST_HORIZON = timedelta(hours=24)

# Safety bound on how many schedule switches `schedule_forecast` will walk through
# per zone. A week has at most `MINUTES_PER_WEEK / 15` switches at the finest grid
# the interface offers (15 minutes); no real 24h forecast needs anywhere near that
# many, but a future bug in `next_switch_utc` producing a boundary that fails to advance
# must not turn into an infinite loop instead of a slightly wrong bar.
_MAX_FORECAST_SWITCHES = MINUTES_PER_WEEK // 15


@dataclass(frozen=True)
class ForecastSegment:
    """One bar of the schedule preview: what applies, from when to when.

    Both timestamps are naive UTC, the project's stored representation -- the
    interface converts to local time for display, the same way every other view
    does.
    """

    starts_at: datetime
    ends_at: datetime
    setpoint: Setpoint


def schedule_forecast(
    session: Session,
    zone: Zone,
    now_utc: datetime,
    horizon: timedelta = FORECAST_HORIZON,
) -> list[ForecastSegment]:
    """What will apply for this zone over the next `horizon` (a day by default),
    cut into bars at every moment the effective setpoint changes.

    Deliberately reuses `resolved_setpoint`'s own precedence through the two helpers
    above instead of re-deriving it: operating mode 'off' beats everything and is
    shown as a single, unchanging bar for the whole window (an operator flips it by
    hand; nothing in the data says it will flip again within the horizon). Otherwise
    a running override is shown until it ends (or the horizon runs out, whichever is
    sooner) -- a boost due to end at 03:00 must not be drawn as if it lasted the
    whole night, that would show a warm room that will in fact be cold by then. What
    follows is the schedule, walked switch by switch with `next_switch_utc`, in local
    time -- exactly as `resolved_setpoint` itself resolves it -- so a day boundary or
    a weekday with a different plan falls out of the same weekly-ring model the rest
    of the schedule already uses, with no separate midnight-crossing logic here to
    drift out of sync with it. Summer time needs no special case either: `now_utc`
    and the horizon are real UTC instants (24 real hours, not "24 on the wall
    clock"), and every local-time lookup along the way goes through `zoneinfo` via
    `schedule_clock`/`next_switch_utc`, the same conversion `resolved_setpoint` and
    `end_of_next_switch` rely on -- so a 23- or 25-hour local day changes how many bars
    come out, never whether the instants themselves are correct. In the repeated hour
    the plan runs over real time (the schedule clock stands still in the second pass),
    so the setpoint never steps back there: one bar per real switch, and a bar spans
    from one switch to the next with the value at its start.

    A zone without any schedule point is not a special case either: `next_switch_utc`
    returns `None`, the loop below draws one bar for the remaining window, and
    `resolved_setpoint` resolves it to frost protection precisely as it would for
    that zone at any single instant.

    A plant-wide vacation is drawn the same way an override is, except it can begin
    *inside* the window instead of only being checked at its start: the loop below
    adds the vacation's own start and end as extra bar boundaries next to the next
    schedule switch, so a vacation beginning or ending between two schedule points
    still shows up as its own bar instead of being silently absorbed into whichever
    schedule bar happens to span that moment.
    """
    window_end = now_utc + horizon
    if zone.operating_mode.code == "off":
        return [ForecastSegment(now_utc, window_end, resolved_setpoint(session, zone, now_utc))]

    segments: list[ForecastSegment] = []
    cursor = now_utc

    override = _override_setpoint(session, zone, cursor)
    if override is not None:
        setpoint, ends_at = override
        boundary = min(ends_at, window_end) if ends_at is not None else window_end
        segments.append(ForecastSegment(cursor, boundary, setpoint))
        cursor = boundary

    if cursor >= window_end:
        return segments

    settings = read_setting(session)
    assert settings is not None, "setting-Zeile fehlt — Einrichtung unvollstaendig"
    points = list(
        session.scalars(select(SchedulePoint).where(SchedulePoint.zone_id == zone.id))
    )
    # Fetched once, up front: at most one non-cancelled vacation can be running or
    # upcoming at any instant (`create_vacation` refuses a second, overlapping one),
    # so its own start and end -- if either falls inside this window -- are two more
    # candidate bar boundaries alongside the next schedule switch. Without them, a
    # vacation that begins or ends between two schedule switches would not show up
    # as its own bar at all: `resolved_setpoint` already returns the right value at
    # the cursor position where each bar starts, but the bar's *width* was, until
    # this looked at vacation boundaries too, decided purely by when the schedule
    # itself next changes, and would silently paint straight through the moment a
    # vacation starts or ends in between.
    vacation = current_or_upcoming_vacation(session, cursor)

    remaining_switches = _MAX_FORECAST_SWITCHES
    while cursor < window_end:
        setpoint = resolved_setpoint(session, zone, cursor)
        boundary = window_end
        if points and remaining_switches > 0:
            next_utc = next_switch_utc(points, cursor, settings.timezone)
            remaining_switches -= 1
            # `next_utc <= cursor` would mean the walk stopped advancing. The helper
            # guarantees a strictly later instant (also in the repeated hour of a clock
            # change, which used to resolve "backwards"), so this only guards against a
            # future change to it: falling through to the full window then draws one
            # wider bar instead of looping forever.
            if next_utc is not None and next_utc > cursor:
                boundary = min(next_utc, window_end)
        if vacation is not None:
            if cursor < vacation.starts_at < boundary:
                boundary = vacation.starts_at
            elif cursor < vacation.ends_at < boundary:
                boundary = vacation.ends_at
        segments.append(ForecastSegment(cursor, boundary, setpoint))
        cursor = boundary

    return _merge_adjacent_forecast_segments(segments)


def _merge_adjacent_forecast_segments(
    segments: list[ForecastSegment],
) -> list[ForecastSegment]:
    """Collapses neighbouring bars that resolve to the same setpoint into one.

    Two schedule points can carry the same mode back to back -- nothing forbids it,
    it just never happens through painting, which already collapses that case. The
    preview should not show a seam where nothing actually changes.
    """
    merged: list[ForecastSegment] = []
    for segment in segments:
        previous = merged[-1] if merged else None
        if (
            previous is not None
            and previous.setpoint.temperature_c == segment.setpoint.temperature_c
            and previous.setpoint.mode_id == segment.setpoint.mode_id
        ):
            merged[-1] = ForecastSegment(previous.starts_at, segment.ends_at, previous.setpoint)
        else:
            merged.append(segment)
    return merged


def next_switch_utc(
    points: list[SchedulePoint], now_utc: datetime, timezone_name: str | None
) -> datetime | None:
    """The next schedule switch as a real moment (naive UTC), strictly after `now_utc`.

    Defined as: the earliest real moment after `now_utc` at which the schedule clock
    (`time.schedule_clock`) reaches the weekday and minute of a schedule point -- or
    `None` without any point. This is the single place that turns the wall-clock schedule
    into an instant; the end of a boost or dial override, the "next switch" display and
    the forecast all use it, so they cannot disagree about when a point falls, and it
    agrees with `_schedule_setpoint`, which evaluates the plan against the same clock.

    **Repeated hour** (clocks go back): the wall clock shows a time twice, but the plan
    runs over real time -- a point inside the repeated hour fires once, in the *first*
    pass; only that reading counts (`wall_clock_reached_at` returns it first). At 02:15
    CET in the second pass, a point at 02:30 has already fired (as 02:30 CEST) and is next
    due a week later, not 15 minutes ahead; conversely, in the first pass at 02:15 CEST a
    point at 02:10 has fired and does *not* come again within the hour. The next switch in
    the second pass is the next point after the repeated hour -- at 03:00 CET and later the
    wall clock is the schedule clock again.

    **Skipped hour** (clocks go forward): a point inside the gap never shows on the
    clock. It applies from the moment the clock jumps past it, exactly like
    `_schedule_setpoint` (via `current_point`) decides, so the end of an override
    coincides with the moment the schedule delivers the new value
    (`wall_clock_reached_at`).

    Strictly after: a point whose moment equals `now_utc` has just fallen, it is not the
    next one -- as `next_point` always treated the current minute.

    The candidates are the occurrences of every point in the current and the next week
    of the local calendar (the next always holds a moment after `now_utc`). Week starts
    are built by wall-clock arithmetic on naive local time, which is what a weekly
    schedule means. With only the first reading of a point counting, a clock change near
    the Sunday/Monday boundary needs no extra margin: a late point of the previous week
    has no second reading after `now_utc`. The cost is a few hundred cheap conversions per
    call (two weeks times the distinct point minutes), small next to the database read
    before it.
    """
    if not points:
        return None
    local_now = local_time(now_utc, timezone_name).replace(tzinfo=None)
    week_start = (local_now - timedelta(days=local_now.isoweekday() - 1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    minutes = {_point_minute(point) for point in points}
    first_readings = (
        wall_clock_reached_at(
            week_start + timedelta(weeks=week, minutes=minute), timezone_name
        )[0]
        for week in (0, 1)
        for minute in minutes
    )
    return min((moment for moment in first_readings if moment > now_utc), default=None)


def end_of_next_switch(
    session: Session, zone: Zone, now_utc: datetime | None = None
) -> datetime | None:
    """When the next schedule change falls, as naive UTC — or None without a schedule.

    Lives here and not in the adapter, because both the interface and the REST
    interface ask for it. Until the final review of sub-project 3, the computation
    appeared twice, separately in both adapters: a later fix to timezone handling
    would have been applied to one path and forgotten in the other, and the same zone
    would have gotten a different end depending on which way it was reached.

    `jetzt_utc` can be explicitly supplied because boost needs both at once: the point
    that would come next, *and* its point in time. If this function reached for the
    real clock while the caller was computing against a supplied moment, the two
    halves would refer to different instants -- the override would then end at some
    point, just not at its actual schedule point.

    The conversion from the wall-clock schedule to a real moment, including the
    clock-change cases (repeated and skipped hour), is `next_switch_utc`. The result
    is always after `now_utc`, never in the past.
    """
    settings = read_setting(session)
    configured_timezone = settings.timezone if settings is not None else "Europe/Berlin"
    points = list(
        session.scalars(select(SchedulePoint).where(SchedulePoint.zone_id == zone.id))
    )
    return next_switch_utc(points, now_utc or utcnow(), configured_timezone)


@dataclass(frozen=True)
class NextSwitch:
    """Wann die nächste reguläre Zeitplanphase beginnt, und was dann gilt.

    Getrennt von `Setpoint` selbst, weil hier zusätzlich der Zeitpunkt gebraucht wird
    -- die Anzeige "Als Nächstes: 18,0 °C um 23:00" und `jump_to_next_switch` können
    beide nichts damit anfangen, wenn sie den Sollwert und seinen Beginn getrennt neu
    zusammensuchen müssten.
    """

    at: datetime
    setpoint: Setpoint


def next_switch(session: Session, zone: Zone, now_utc: datetime) -> NextSwitch | None:
    """Die nächste reguläre Zeitplanphase: wann sie beginnt und was sie bringt.

    Rein lesend, für die Anzeige "Als Nächstes: 18,0 °C um 23:00" -- und die einzige
    Stelle, an der diese Rechnung steht. `jump_to_next_switch` ruft ausschließlich
    diese Funktion auf, damit die Anzeige und der tatsächliche Sprung nie
    auseinanderlaufen können.

    Der Sollwert kommt bewusst aus `_schedule_setpoint`, nicht aus
    `resolved_setpoint`: eine gerade laufende Übersteuerung soll nicht ihr eigenes
    Ziel liefern, wenn sie doch gleich durch die neue, vorgezogene Phase ersetzt
    wird -- sonst würde ein Sprung, der einen Sollwert vorzieht, im Kreis auf sich
    selbst zeigen.

    Abgefragt wird `_schedule_setpoint` nicht exakt bei `at`, sondern eine Sekunde
    danach. Der Grund ist die Rundung: `end_of_next_switch` rechnet über `next_switch_utc`
    und Zeitzonenumrechnungen, und exakt auf der Grenze bestünde ein winziges
    Risiko, noch die alte statt der neuen Phase zu treffen.

    Eine **Sekunde**, nicht eine Minute. Zeitplanpunkte sind minutengenau, zwei
    davon können also eine Minute auseinanderliegen -- mit einem Abstand von einer
    Minute läge die Abfrage dann schon in der übernächsten Phase, und der Sprung
    zöge den falschen Sollwert vor. Eine Sekunde kann eine Phase dieser kürzesten
    möglichen Länge nicht überspringen und reicht gegen jede Rundung.
    """
    at = end_of_next_switch(session, zone, now_utc)
    if at is None:
        return None
    settings = read_setting(session)
    assert settings is not None, "setting-Zeile fehlt — Einrichtung unvollstaendig"
    setpoint = _schedule_setpoint(session, zone, settings, at + timedelta(seconds=1))
    if setpoint is None:
        return None
    return NextSwitch(at, setpoint)


@dataclass
class OverrideAlreadyRunning(ScheduleError):
    """Ein Sprung zur nächsten Schaltzeit soll keine zweite Übersteuerung neben
    einer bereits laufenden anlegen, still und ohne dass irgendjemand es bemerkt.

    Führt die laufende Übersteuerung als eigenes Feld mit, damit die aufrufende
    Oberfläche sie anzeigen und ihre Beendigung anbieten kann, statt nur einen
    Fehlertext zu zeigen.
    """

    running_override: ZoneOverride


def jump_to_next_switch(
    session: Session,
    zone: Zone,
    *,
    now: datetime | None = None,
    replace: bool = False,
    user_id: int | None = None,
    token_id: int | None = None,
    source: str = "web",
) -> ZoneOverride:
    """Zieht die nächste reguläre Zeitplanphase sofort vor.

    Was der Nutzer sieht: die Phase, die als Nächstes ohnehin gekommen wäre, gilt ab
    sofort -- nicht erst zu ihrer regulären Uhrzeit. Der Wochenplan selbst bleibt dabei
    unangetastet: es wird kein Schaltpunkt angelegt, verschoben oder gelöscht, genau
    wie bei `remote_control.boost`. Umgesetzt ist der Sprung als eine gewöhnliche
    Übersteuerung, deren Temperatur die der vorgezogenen Phase ist und die exakt in
    dem Moment endet, in dem diese Phase ohnehin regulär begonnen hätte
    (`NextSwitch.at`, aus `next_switch`). Danach übernimmt der Zeitplan von selbst
    wieder -- die Übersteuerung läuft ja bereits ab, sobald ihre reguläre Zeit
    erreicht ist, ohne dass diese Funktion oder wer sie aufgerufen hat noch etwas
    dafür tun müsste.

    `next_switch` liefert sowohl die Zielzeit als auch den Zielsollwert -- diese
    Funktion rechnet sie nicht selbst noch einmal nach, damit es dafür nur eine
    einzige Fassung der Rechnung gibt. Liefert sie `None`, unterscheidet diese
    Funktion zwei Fälle für die Fehlermeldung: gar kein Zeitplan (`end_of_next_switch`
    selbst liefert `None`) gegenüber einem Zeitplan, dessen nächste Phase keinen
    nutzbaren Sollwert hat.

    Läuft für die Zone bereits eine Übersteuerung, wird ihr standardmäßig **keine**
    zweite stillschweigend danebengestellt -- das würde `resolved_setpoint`s
    Rangfolge (jüngste Übersteuerung gewinnt) unbemerkt zu einem Rennen zwischen zwei
    Zeilen machen. Stattdessen wird `OverrideAlreadyRunning` ausgelöst, mit der
    laufenden Übersteuerung als Attribut, damit die Oberfläche sie anzeigen und ihre
    Beendigung anbieten kann. Mit `replace=True` wird die laufende Übersteuerung
    zuerst über `cancel_override` beendet und danach die neue angelegt.

    `now` ist derselbe Augenblick, gegen den sowohl die nächste Schaltzeit als auch
    der Beginn der neuen Übersteuerung berechnet werden -- aus demselben Grund, den
    `create_override` für seinen eigenen `now`-Parameter dokumentiert: zwei separat
    gelesene Uhrzeiten dürfen hier nicht auseinanderfallen.
    """
    now = now if now is not None else utcnow()
    result = next_switch(session, zone, now)
    if result is None:
        if end_of_next_switch(session, zone, now) is None:
            raise ScheduleError("schedule", "Für diesen Raum ist kein Zeitplan hinterlegt.")
        raise ScheduleError(
            "schedule",
            "Für die nächste Zeitplanphase ist keine Temperatur hinterlegt.",
        )

    running = running_override(session, zone, now)
    if running is not None:
        if not replace:
            raise OverrideAlreadyRunning(
                "override",
                "Für diese Zone läuft bereits eine Übersteuerung -- "
                "diese zuerst beenden oder ersetzen.",
                running_override=running,
            )
        cancel_override(session, zone, now=now)

    return create_override(
        session,
        zone,
        result.setpoint.temperature_c,
        result.at,
        now=now,
        user_id=user_id,
        token_id=token_id,
        source=source,
    )
