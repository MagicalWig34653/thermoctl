"""Stellprobe aus der Ferne (Karte E5305D78): start, status, and what the publication
cycle sends to the probed output. The rules themselves are in
`thermoctl.domain.control_probe`; this module only gathers what they look at.

The caller is the REST API (`POST /api/v1/control-probe`, permission `control.probe`),
which the fleet agent on the same gateway calls for the maintenance tool
`control_probe` of thermoctl-fleet-mcp. There is no other way in, and none to the
outputs: the probe only becomes a switching command inside the ordinary publication
cycle (`services/publishing.py::_send_actuator_switches`), through the same adapters,
bolts and command log as every decision of control.
"""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from thermoctl import audit
from thermoctl.db.models.control_probe import ControlProbe
from thermoctl.db.models.operations import Setting
from thermoctl.db.models.sensor_failure import ZoneSensorFailureState
from thermoctl.db.models.zone import Zone
from thermoctl.domain import control_probe as rules
from thermoctl.domain.emergency_operation import STAGE_NOTBETRIEB, STAGE_RUECKKEHRPRUEFUNG
from thermoctl.domain.switch_commands import switch_commands
from thermoctl.domain.zone_settings import control_parameters
from thermoctl.integrations.actuators import switching_allowed
from thermoctl.services.shadow_run import _previous_state as previous_state

# Same set as `services/publishing.py::_WIRED_INTEGRATIONS`, which imports this module:
# an output at an integration that cannot switch is no output for a probe.
_WIRED_INTEGRATIONS = frozenset({"zigbee2mqtt", "meross"})
_EMERGENCY_STAGES = frozenset({STAGE_NOTBETRIEB, STAGE_RUECKKEHRPRUEFUNG})
_PERSON_IN_SUMMARY = 80


@dataclass(frozen=True)
class ProbeStart:
    accepted: bool
    rejection: str | None
    ends_at: datetime | None


@dataclass(frozen=True)
class ProbeStatus:
    outputs: list[int]
    active_output: int | None
    active_until: datetime | None
    # Outcome of the latest probe's ON: executed | failed | suppressed | pending.
    last_switch: str | None


def probe_outputs(session: Session) -> dict[int, Zone]:
    """Every output a probe may switch, by its number (the device id), with its zone.

    Exactly the ordinary on/off actuators of `switch_commands()` at a wired
    integration. A device that serves as such an output in more than one zone is left
    out: "one output" would not be one zone's.
    """
    outputs: dict[int, Zone] = {}
    duplicates: set[int] = set()
    for zone in session.scalars(select(Zone).order_by(Zone.id)):
        for command in switch_commands(session, zone):
            if command.integration_code not in _WIRED_INTEGRATIONS:
                continue
            if command.device.id in outputs and outputs[command.device.id].id != zone.id:
                duplicates.add(command.device.id)
            outputs[command.device.id] = zone
    return {number: zone for number, zone in outputs.items() if number not in duplicates}


def _minimums(session: Session, zone: Zone) -> tuple[int, int]:
    parameter = control_parameters(session, zone)
    return (
        max(parameter.min_on_seconds, parameter.pi_min_on_seconds),
        max(parameter.min_off_seconds, parameter.pi_min_off_seconds),
    )


def _emergency(session: Session, zone: Zone) -> bool:
    row = session.get(ZoneSensorFailureState, zone.id)
    return row is not None and row.stage in _EMERGENCY_STAGES


def _short(person: str) -> str:
    return person if len(person) <= _PERSON_IN_SUMMARY else person[: _PERSON_IN_SUMMARY - 1] + "…"


def start_probe(
    session: Session,
    *,
    output: int,
    person: str,
    grant_id: str,
    now: datetime,
    sending_allowed: bool,
    source: str = "api",
    user_id: int | None = None,
    token_id: int | None = None,
) -> ProbeStart:
    """Checks and, if admitted, records one probe. Both outcomes go into the audit log,
    for the zone, so the tenant reads them in the log of their own rooms."""
    # One start at a time across processes: the plant's single settings row stays
    # locked until the caller commits (MariaDB; on SQLite see the route's lock).
    session.execute(select(Setting.id).where(Setting.id == 1).with_for_update()).all()
    zone = probe_outputs(session).get(output)
    running = session.scalar(
        select(func.count()).select_from(ControlProbe).where(
            ControlProbe.started_at <= now, ControlProbe.ends_at > now
        )
    )
    last_end = session.scalar(
        select(func.max(ControlProbe.ends_at)).where(ControlProbe.ends_at <= now)
    )
    previous_probe = session.scalars(
        select(ControlProbe)
        .where(ControlProbe.device_id == output, ControlProbe.ends_at <= now)
        .order_by(ControlProbe.ends_at.desc(), ControlProbe.id.desc())
        .limit(1)
    ).first()
    output_off_since = None
    if previous_probe is not None and previous_probe.returned_heating is not True:
        # Not returned yet (no cycle since the deadline): its OFF is still to come.
        output_off_since = previous_probe.returned_at or previous_probe.ends_at
    zone_heating: bool | None = None
    held_s: int | None = None
    min_on_s = min_off_s = 0
    if zone is not None:
        heating, held_s, previous, _started_by = previous_state(session, zone.id, now)
        zone_heating = heating if previous is not None else None
        min_on_s, min_off_s = _minimums(session, zone)
    situation = rules.AdmissionSituation(
        switching_allowed=sending_allowed and switching_allowed(session),
        output_known=zone is not None,
        probe_running=bool(running),
        last_probe_ended_at=last_end,
        output_off_since=output_off_since,
        emergency=zone is not None and _emergency(session, zone),
        zone_heating=zone_heating,
        zone_held_s=held_s,
        min_on_s=min_on_s,
        min_off_s=min_off_s,
        now=now,
    )
    rejection = rules.admission(situation)
    who = f"Wartung: {_short(person)}, Freigabe {grant_id}"
    if rejection is not None:
        audit.record(
            session,
            source=source,
            action="stellprobe_abgelehnt",
            object_type="zone" if zone is not None else "setting",
            object_id=str(zone.id) if zone is not None else "1",
            summary=f"Stellprobe für Ausgang {output} abgelehnt: {rejection} ({who})",
            detail=f"Person: {person}",
            user_id=user_id,
            token_id=token_id,
        )
        return ProbeStart(accepted=False, rejection=rejection, ends_at=None)

    assert zone is not None  # admitted only for a known output
    # Whole seconds: MariaDB keeps no fractions, so the deadline in the answer is the
    # one the device holds (the probe gets shorter by less than a second).
    started_at = now.replace(microsecond=0)
    ends_at = started_at + rules.PROBE_DURATION
    session.add(
        ControlProbe(
            device_id=output,
            zone_id=zone.id,
            started_at=started_at,
            ends_at=ends_at,
            person=person,
            grant_id=grant_id,
        )
    )
    minutes = int(rules.PROBE_DURATION.total_seconds() // 60)
    audit.record(
        session,
        source=source,
        action="stellprobe",
        object_type="zone",
        object_id=str(zone.id),
        summary=(
            f"Stellprobe aus der Ferne: Ausgang {output} für höchstens {minutes} Minuten an, "
            f"danach wieder Regelbetrieb ({who})"
        ),
        detail=f"Person: {person}",
        user_id=user_id,
        token_id=token_id,
    )
    session.flush()
    return ProbeStart(accepted=True, rejection=None, ends_at=ends_at)


def probe_status(session: Session, now: datetime) -> ProbeStatus:
    """Output numbers and the state of the latest probe -- no reading, no name."""
    latest = session.scalars(
        select(ControlProbe)
        .where(ControlProbe.started_at <= now)
        .order_by(ControlProbe.started_at.desc(), ControlProbe.id.desc())
        .limit(1)
    ).first()
    active = latest is not None and latest.ends_at > now
    return ProbeStatus(
        outputs=sorted(probe_outputs(session)),
        active_output=latest.device_id if active and latest is not None else None,
        active_until=latest.ends_at if active and latest is not None else None,
        last_switch=(latest.switch_outcome or "pending") if latest is not None else None,
    )


@dataclass(frozen=True)
class OutputDecision:
    heating: bool
    reason: str
    probe: ControlProbe | None


def output_decision(
    session: Session,
    zone: Zone,
    device_id: int,
    regular_heating: bool,
    regular_reason: str,
    now: datetime,
) -> OutputDecision:
    """What one ordinary output of `zone` gets this cycle. Without a probe on it:
    exactly control's decision. The first cycle after the deadline records what control
    wanted then (`returned_at`/`returned_heating`), so the minimum off time can follow a
    switch-off at the return."""
    probe = session.scalars(
        select(ControlProbe)
        .where(
            ControlProbe.device_id == device_id,
            ControlProbe.zone_id == zone.id,
            ControlProbe.started_at <= now,
        )
        .order_by(ControlProbe.started_at.desc(), ControlProbe.id.desc())
        .limit(1)
    ).first()
    if probe is None:
        return OutputDecision(regular_heating, regular_reason, None)
    returning = now >= probe.ends_at and probe.returned_at is None
    if returning:
        probe.returned_at = now
        probe.returned_heating = regular_heating
    _min_on_s, min_off_s = _minimums(session, zone)
    window = rules.ProbeWindow(
        started_at=probe.started_at,
        ends_at=probe.ends_at,
        returned_at=probe.returned_at,
        returned_heating=probe.returned_heating,
    )
    heating = rules.output_heating(regular_heating, window, now, min_off_s)
    if now < probe.ends_at:
        minutes = int(rules.PROBE_DURATION.total_seconds() // 60)
        reason = (
            f"Stellprobe aus der Ferne (Wartung: {_short(probe.person)}): Ausgang für "
            f"höchstens {minutes} Minuten an, danach wieder Regelbetrieb."
        )
        return OutputDecision(heating, reason, probe)
    if returning:
        return OutputDecision(
            heating, f"Stellprobe beendet — Rückkehr in den Regelbetrieb. {regular_reason}", None
        )
    if heating != regular_heating:
        return OutputDecision(
            heating,
            (
                f"Nach der Stellprobe gilt die Mindest-Ausschaltdauer von {min_off_s} s — "
                f"der Ausgang bleibt aus. {regular_reason}"
            ),
            None,
        )
    return OutputDecision(heating, regular_reason, None)

