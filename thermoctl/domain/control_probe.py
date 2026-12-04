"""Stellprobe aus der Ferne (Karte E5305D78; Entscheidung 10 in
`docs/konzept-gateway-updates.md`): the rules, without database or clock.

The probe answers one question a technician has for "ein Raum bleibt kalt": can a
single output be switched, and does anything arrive at the room? It is the only
exception to "no interventions into control from the maintenance side", so its
promise is kept narrow, and enforced here and in `services/publishing.py`, not by
whoever asks for it:

* **One ordinary on/off output, at most five minutes.** The probe only ever adds an
  ON to that one output. It never switches anything off -- so frost protection, valve
  protection and every other heat demand of control stay exactly what they are. It
  does switch on against an OFF of control, whatever its reason (an open window, say):
  that is the probe. Self-regulating valves and thermostats are no outputs here.
* **The return is control's own.** After `PROBE_DURATION` the publication cycle simply
  carries control's decision to the output again. No call from outside is needed, a
  lost connection or a restart does not keep the output on.
* **Minimum switching times stay.** Before the start the zone must have been off for
  its minimum off time, and so must the output since an earlier probe's switch-off
  (control's history does not know it); the probe does not start when the zone's minimum on time is
  longer than the probe; after a switch-off at the return, the minimum off time holds
  a new ON back like after any other switch-off.
* **Not in the dry run, not in emergency operation** (`Notbetrieb`; while a zone is in
  it, the emergency path owns its outputs and the ordinary path -- the probe's -- is
  skipped altogether), **one probe at a time per gateway, a pause between two.**
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

PROBE_DURATION = timedelta(minutes=5)
PROBE_PAUSE = timedelta(minutes=10)

# Fixed refusal codes: the maintenance side only ever sees one of these.
REJECT_DRY_RUN = "trockenlauf"
REJECT_UNKNOWN_OUTPUT = "unbekannter_ausgang"
REJECT_BUSY = "probe_laeuft"
REJECT_PAUSE = "pause"
REJECT_EMERGENCY = "notbetrieb"
REJECT_NO_DECISION = "keine_entscheidung"
REJECT_ALREADY_ON = "bereits_an"
REJECT_MINIMUM_DURATION = "mindestdauer"

REJECTIONS = (
    REJECT_DRY_RUN,
    REJECT_UNKNOWN_OUTPUT,
    REJECT_BUSY,
    REJECT_PAUSE,
    REJECT_EMERGENCY,
    REJECT_NO_DECISION,
    REJECT_ALREADY_ON,
    REJECT_MINIMUM_DURATION,
)


@dataclass(frozen=True)
class AdmissionSituation:
    """Everything the decision to start a probe looks at.

    `switching_allowed`: both bolts open -- the stored arming (`control_armed`, plus
    the cluster leadership) and the one built at process start; "armed, restart
    missing" is still the dry run. `zone_heating`/`zone_held_s`: control's latest
    decision for the output's zone and how long it has held (`None`: no history).
    `output_off_since`: when an earlier probe switched this output off again (`None`:
    no such probe, or control kept it on).
    """

    switching_allowed: bool
    output_known: bool
    probe_running: bool
    last_probe_ended_at: datetime | None
    output_off_since: datetime | None
    emergency: bool
    zone_heating: bool | None
    zone_held_s: int | None
    min_on_s: int
    min_off_s: int
    now: datetime


def admission(situation: AdmissionSituation) -> str | None:
    """`None` to start, otherwise the first refusal in this fixed order."""
    if not situation.switching_allowed:
        return REJECT_DRY_RUN
    if not situation.output_known:
        return REJECT_UNKNOWN_OUTPUT
    if situation.probe_running:
        return REJECT_BUSY
    if (
        situation.last_probe_ended_at is not None
        and situation.now < situation.last_probe_ended_at + PROBE_PAUSE
    ):
        return REJECT_PAUSE
    if situation.emergency:
        return REJECT_EMERGENCY
    if situation.zone_heating is None or situation.zone_held_s is None:
        # Without a decision history there is no minimum off time to check against.
        return REJECT_NO_DECISION
    if situation.zone_heating:
        # The output is on already; switching it on again would prove nothing.
        return REJECT_ALREADY_ON
    if situation.zone_held_s < situation.min_off_s:
        return REJECT_MINIMUM_DURATION
    if (
        situation.output_off_since is not None
        and situation.now < situation.output_off_since + timedelta(seconds=situation.min_off_s)
    ):
        return REJECT_MINIMUM_DURATION
    if situation.min_on_s > PROBE_DURATION.total_seconds():
        return REJECT_MINIMUM_DURATION
    return None


@dataclass(frozen=True)
class ProbeWindow:
    started_at: datetime
    ends_at: datetime
    returned_at: datetime | None
    returned_heating: bool | None


def output_heating(
    regular_heating: bool, probe: ProbeWindow | None, now: datetime, min_off_s: int
) -> bool:
    """What the probed output gets this cycle. Never less than control wants, except
    for the minimum off time after the probe's own switch-off."""
    if probe is None or now < probe.started_at:
        return regular_heating
    if now < probe.ends_at:
        return True
    if (
        regular_heating
        and probe.returned_at is not None
        and probe.returned_heating is False
        and now < probe.returned_at + timedelta(seconds=min_off_s)
    ):
        return False
    return regular_heating
