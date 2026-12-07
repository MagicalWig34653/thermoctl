"""Fault notices and the Notbetrieb dispatch of the shadow loop.

Builds the notices a cycle reports (sensor, stuck reading, forgotten window, Notbetrieb
episodes) and delivers the Notbetrieb ones with their three-step state. The shadow loop
(`services/shadow_loop.py`) calls these; moved out of `app.py` unchanged (Entflechten L5).
"""

import logging
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from thermoctl import audit
from thermoctl.config import Settings
from thermoctl.db.background import run_sql
from thermoctl.db.engine import session_scope
from thermoctl.db.models.lookup import SensorStatus
from thermoctl.db.models.operations import Setting
from thermoctl.db.models.sensor_failure import SensorFailureEpisode
from thermoctl.db.models.state import ZoneState
from thermoctl.db.models.zone import Zone
from thermoctl.domain import emergency_operation
from thermoctl.domain.fault_notice import (
    FaultNotice,
    emergency_entered_notice,
    emergency_resolved_notice,
    sensor_notice,
    stuck_sensor_notice,
    window_alarm_notice,
)
from thermoctl.domain.schedule import frost_protection_temperature
from thermoctl.integrations.notification import deliver
from thermoctl.services.emergency_state import entered_notice_text, zone_emergency_view
from thermoctl.services.notice_routing import notification_audit_action_for

log = logging.getLogger(__name__)


def audit_notice(session: Session, notice: FaultNotice, setting_row: Setting | None) -> None:
    audit.record(
        session,
        source="system",
        action=notification_audit_action_for(session, notice, setting_row),
        object_type="fault",
        object_id=notice.key,
        summary=notice.title,
        detail=notice.text,
    )



def _sensor_states(session: Session) -> dict[int, str]:
    return {
        zone_id: code
        for zone_id, code in session.execute(
            select(ZoneState.zone_id, SensorStatus.code).join(
                SensorStatus, SensorStatus.id == ZoneState.sensor_status_id
            )
        )
    }


def _sensor_notices(
    session: Session, before: dict[int, str], setting_row: Setting | None
) -> list[FaultNotice]:
    after = _sensor_states(session)
    notices: list[FaultNotice] = []
    for zone in session.scalars(select(Zone).order_by(Zone.id)):
        # Auftrag 8b: a zone with Notbetrieb enabled gets its sensor-fault
        # lifecycle reported exclusively through `_emergency_notices` below --
        # that notice carries the actual strategy (Ersatzquelle/Notbetrieb,
        # which actuators) this generic one cannot. Without this check both
        # would fire for the same root cause (the wall probe going stale is
        # exactly what also drives `emergency_operation`'s state machine),
        # which is the "keine Doppelmeldung" requirement from the plan.
        # Deliberately keyed off `sensor_failure_enabled`, not off whether an
        # episode happens to be open right now: the *entry* into an episode
        # must also be suppressed here, not just its later cycles, and this
        # flag is already known before the first cycle of a new episode runs.
        if zone.sensor_failure_enabled:
            continue
        status = after.get(zone.id)
        if status is None:  # pragma: no cover
            # `advance_zone_state` creates a row for every existing zone. Only a row
            # deleted or corrupted concurrently could be missing here.
            continue
        notice = sensor_notice(
            f"sensor:{zone.id}",
            zone.name,
            before.get(zone.id),
            status,
            frost_protection_temperature(session, zone),
        )
        if notice is not None:
            audit_notice(session, notice, setting_row)
            notices.append(notice)
    return notices


@dataclass(frozen=True)
class EmergencyDispatch:
    """One Notbetrieb notice together with what has to happen to its episode once
    the send attempt is over (`_deliver_emergency_notice`)."""

    notice: FaultNotice
    episode_id: int
    #: The state the episode moves to once the notice counts as handled.
    final_state: str
    #: `True` for the one repeated attempt after a crash or a failed first send.
    is_retry: bool


#: Intermediate state (committed *before* the send) -> final state (set after it).
_EMERGENCY_FINAL_STATE = {
    "melden_laeuft": "gemeldet",
    "entwarnung_laeuft": "entwarnung_gesendet",
}

# Episodes whose send task of this process is still running. Without it, a slow
# webhook (up to ten seconds) could still be in flight when the next cycle finds
# the episode in its intermediate state and starts the "retry" in parallel.
_emergency_in_flight: set[int] = set()


def _emergency_notices(
    session: Session, now: datetime, setting_row: Setting | None
) -> list[EmergencyDispatch]:
    """The Notbetrieb counterpart of `_sensor_notices` above (plan Auftrag 8:
    "eine Störungsmeldung beim Eintritt ... und eine Entwarnung bei echter
    Rückkehr").

    Driven entirely by `sensor_failure_episode.notification_state`
    (`offen` -> `melden_laeuft` -> `gemeldet` -> `entwarnung_laeuft` ->
    `entwarnung_gesendet`), not by a before/after comparison like the other
    `_*_notices` functions in this module: an episode's own row already *is* the
    "has this been reported yet" state, and it survives a process restart -- the
    whole reason that column exists (plan Auftrag 7a item 4).

    Three steps instead of two, so that a crash cannot lose a notice. The
    intermediate state (`melden_laeuft` / `entwarnung_laeuft`) is committed in the
    same transaction as this read, **before** the notice is handed to the dispatch
    loop; `_deliver_emergency_notice` sets the final state once the send attempt is
    over. An episode found *in* an intermediate state (the process died between the
    commit and the send, or the first send failed) is sent **one more time** --
    `is_retry` -- and then moves to its final state whatever the outcome of that
    second attempt, so a dead webhook can never turn into a flood. Better a
    duplicate than a missing notice; never a third attempt.

    A retry is not audited again (the first attempt wrote the entry), and an
    episode whose send task of this very process is still running is skipped
    (`_emergency_in_flight`).

    `REASON_DEAKTIVIERT` episodes are closed here without ever calling
    `emergency_resolved_notice` -- advancing straight to
    `entwarnung_gesendet` all the same, so a later deactivation-reactivation
    cycle can never produce a late, wrong "all clear" for the original fault.
    """
    dispatches: list[EmergencyDispatch] = []

    pending = session.scalars(
        select(SensorFailureEpisode)
        .where(SensorFailureEpisode.notification_state.in_(_EMERGENCY_FINAL_STATE))
        .order_by(SensorFailureEpisode.id)
    ).all()
    for episode in pending:
        if episode.id in _emergency_in_flight:
            continue
        if episode.notification_state == "melden_laeuft":
            notice = _entered_notice(session, episode, now, setting_row)
        else:
            notice = emergency_resolved_notice(episode.id, episode.zone_name)
        dispatches.append(
            EmergencyDispatch(
                notice,
                episode.id,
                _EMERGENCY_FINAL_STATE[episode.notification_state],
                is_retry=True,
            )
        )

    opened = session.scalars(
        select(SensorFailureEpisode)
        .where(SensorFailureEpisode.notification_state == "offen")
        .order_by(SensorFailureEpisode.id)
    ).all()
    for episode in opened:
        notice = _entered_notice(session, episode, now, setting_row)
        episode.notification_state = "melden_laeuft"
        audit_notice(session, notice, setting_row)
        dispatches.append(EmergencyDispatch(notice, episode.id, "gemeldet", is_retry=False))

    resolved = session.scalars(
        select(SensorFailureEpisode)
        .where(
            SensorFailureEpisode.notification_state == "gemeldet",
            SensorFailureEpisode.ended_at.is_not(None),
        )
        .order_by(SensorFailureEpisode.id)
    ).all()
    for episode in resolved:
        if episode.ended_reason_code == emergency_operation.REASON_DEAKTIVIERT:
            episode.notification_state = "entwarnung_gesendet"
            continue
        notice = emergency_resolved_notice(episode.id, episode.zone_name)
        episode.notification_state = "entwarnung_laeuft"
        audit_notice(session, notice, setting_row)
        dispatches.append(
            EmergencyDispatch(notice, episode.id, "entwarnung_gesendet", is_retry=False)
        )
    return dispatches


def _entered_notice(
    session: Session,
    episode: SensorFailureEpisode,
    now: datetime,
    setting_row: Setting | None,
) -> FaultNotice:
    zone = session.get(Zone, episode.zone_id) if episode.zone_id is not None else None
    if zone is not None:
        view = zone_emergency_view(session, zone, now, setting_row)
        text = entered_notice_text(view)
    else:  # pragma: no cover -- zone rows are not deleted in normal operation
        text = "Kein Temperaturwert verfügbar. Die Heizung läuft im Notbetrieb."
    return emergency_entered_notice(episode.id, episode.zone_name, text)


async def _deliver_emergency_notice(
    factory: sessionmaker[Session],
    settings: Settings,
    dispatch: EmergencyDispatch,
    *,
    send: bool,
) -> None:
    """Sends one Notbetrieb notice and then, and only then, moves its episode on.

    `send=False` is a notice that is switched off (`notice_deliverable`: its kind
    plant-wide, or the zone's own switch): nothing
    goes out, the episode moves on all the same -- as it always did, there is no
    retry loop for a notice that is off on purpose.

    A failed attempt (`deliver` answering `False`, or raising) leaves the episode in
    its intermediate state, so the next cycle repeats the send once. A failed
    *retry* is logged and the episode moves to its final state anyway -- see
    `_emergency_notices`. The webhook failure itself is, as before, already logged
    and recorded in `setting.notify_last_*` by `deliver`.
    """
    try:
        delivered = True
        if send:
            try:
                delivered = await deliver(factory, settings, dispatch.notice) is not False
            except Exception:
                # Deliberately broad (Entflechten L5, checked): `deliver` catches its own
                # transport errors, so what lands here is an unforeseen one -- and for a
                # fault notice every kind must count as "not delivered" (episode stays in
                # its intermediate state, the next cycle repeats once), never as a task
                # that dies and leaves the episode neither reported nor retried.
                log.exception(
                    "Notbetrieb-Meldung konnte nicht versendet werden",
                    extra={"schluessel": dispatch.notice.key},
                )
                delivered = False
        if not delivered and not dispatch.is_retry:
            log.warning(
                "Notbetrieb-Meldung nicht zugestellt -- ein weiterer Versuch folgt",
                extra={"schluessel": dispatch.notice.key},
            )
            return
        if not delivered:
            log.error(
                "Notbetrieb-Meldung auch beim zweiten Versuch nicht zugestellt -- "
                "es folgt kein weiterer",
                extra={"schluessel": dispatch.notice.key},
            )
        def finish_episode() -> None:
            with session_scope(factory) as session:
                episode = session.get(SensorFailureEpisode, dispatch.episode_id)
                if (
                    episode is not None
                    and _EMERGENCY_FINAL_STATE.get(episode.notification_state)
                    == dispatch.final_state
                ):
                    episode.notification_state = dispatch.final_state

        try:
            await run_sql(finish_episode)
        except SQLAlchemyError:
            # Narrow on purpose (Entflechten L5): only a database failure is expected
            # here (locked, connection gone). Before, it ended this fire-and-forget task
            # with an exception nobody retrieves -- asyncio reported it, unstructured,
            # at garbage collection. The episode stays in its intermediate state, so the
            # next cycle repeats the notice once (a duplicate, never a missing one).
            log.exception(
                "Notbetrieb-Episode konnte nach dem Versand nicht weitergeschaltet "
                "werden -- der nächste Zyklus wiederholt die Meldung einmal",
                extra={"schluessel": dispatch.notice.key},
            )
    finally:
        _emergency_in_flight.discard(dispatch.episode_id)


def _stuck_states(session: Session) -> dict[int, bool]:
    return {
        zone_id: stuck
        for zone_id, stuck in session.execute(
            select(ZoneState.zone_id, ZoneState.sensor_stuck)
        )
    }


def _stuck_notices(
    session: Session, before: dict[int, bool], setting_row: Setting | None
) -> list[FaultNotice]:
    """The stuck-reading counterpart of `_sensor_notices` above -- same "before this
    cycle's `advance_zone_state`, after it" shape, its own state (`sensor_stuck`
    instead of `sensor_status`), and the same `sensor:<zone id>` key: the two can
    never both fire for the same zone in the same cycle (see `stuck_sensor_notice`'s
    docstring), so sharing the key never overwrites one notice with the other.
    """
    after = _stuck_states(session)
    notices: list[FaultNotice] = []
    for zone in session.scalars(select(Zone).order_by(Zone.id)):
        stuck = after.get(zone.id)
        if stuck is None:  # pragma: no cover
            # Same reasoning as `_sensor_notices`: only a concurrently deleted row
            # would be missing here.
            continue
        notice = stuck_sensor_notice(f"sensor:{zone.id}", zone.name, before.get(zone.id), stuck)
        if notice is not None:
            audit_notice(session, notice, setting_row)
            notices.append(notice)
    return notices


def _window_alarm_notices(
    session: Session, setting_row: Setting | None
) -> list[FaultNotice]:
    """The window-forgotten counterpart of `_sensor_notices`/`_stuck_notices` above.

    Its own key prefix (`fenster:<zone id>`, not `sensor:<zone id>`): unlike
    `sensor_stuck`, this condition can hold at the same time as a perfectly good
    sensor reading, so it cannot share the entity `send_fault_notice` keys by
    `sensor:<zone id>` -- see `send_window_alarm_notice` in `services/publishing.py`.

    Ingest keeps the previous confirmed state across unknown cycles. The current
    judgement can still be unknown, in which case there is no transition to report.
    """
    alarms = (
        select(Zone.id, Zone.name, ZoneState.window_alarm_previous_known, ZoneState.window_alarm)
        .join(ZoneState, ZoneState.zone_id == Zone.id)
        .order_by(Zone.id)
    )
    notices: list[FaultNotice] = []
    for zone_id, name, before, after in session.execute(alarms):
        notice = window_alarm_notice(f"fenster:{zone_id}", name, before, after)
        if notice is not None:
            audit_notice(session, notice, setting_row)
            notices.append(notice)
    return notices
