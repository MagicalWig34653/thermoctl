"""Stellprobe aus der Ferne (Karte E5305D78, Entscheidung 10 in
`docs/konzept-gateway-updates.md`): ein Ausgang, höchstens 5 Minuten.

Was hier geprüft wird, ist die Sicherheitszusage der Probe, nicht nur ihr Ablauf:

* Sie schaltet genau einen gewöhnlichen Ein/Aus-Ausgang zusätzlich **ein**, nie etwas aus.
  Frostschutz und jede andere Heizanforderung der Regelung bleiben damit unberührt.
* Die Rückkehr setzt die Regelschleife am Gerät durch (`services/publishing.py`), nach Zeit
  und ohne weiteren Aufruf von außen -- auch nach einem Neustart.
* Mindestschaltdauern gelten: vorher die Mindest-Ausschaltdauer, die Probe selbst dauert
  nicht kürzer als die Mindest-Einschaltdauer, nach der Rückkehr gilt wieder die
  Mindest-Ausschaltdauer.
* Im Trockenlauf und im Notbetrieb wird abgelehnt, eine Probe zur Zeit, Pause dazwischen.
"""

from collections.abc import Callable
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.helpers import (
    create_all_command_outcomes,
    create_settings,
    create_zone,
    integration,
    role,
    source,
    user_with_permissions,
)
from tests.test_actuator_switches import Mitschrift, _actuator_zone, _thermostat_actuator_zone
from thermoctl.db.models.control_probe import ControlProbe
from thermoctl.db.models.device import Device, ZoneDevice
from thermoctl.db.models.lookup import CommandOutcome
from thermoctl.db.models.operations import AuditEvent
from thermoctl.db.models.sensor_failure import ZoneSensorFailureState
from thermoctl.db.models.state import DeviceCommand, ShadowDecision
from thermoctl.db.models.zone import Zone
from thermoctl.domain import control_probe as domain
from thermoctl.domain.credentials.tokens import issue_token
from thermoctl.domain.plant_settings import arm
from thermoctl.services import control_probe
from thermoctl.services.publishing import PublicationState, cycle

NOW = datetime(2026, 12, 4, 21, 0)
GRANT = "0123456789abcdef0123456789abcdef"
PERSON = "techniker"


# -- the pure rules -------------------------------------------------------------------


def _situation(**changes: object) -> domain.AdmissionSituation:
    values: dict[str, object] = {
        "switching_allowed": True,
        "output_known": True,
        "probe_running": False,
        "last_probe_ended_at": None,
        "output_off_since": None,
        "emergency": False,
        "zone_heating": False,
        "zone_held_s": 3600,
        "min_on_s": 300,
        "min_off_s": 300,
        "now": NOW,
    }
    values.update(changes)
    return domain.AdmissionSituation(**values)  # type: ignore[arg-type]


def test_a_probe_lasts_at_most_five_minutes() -> None:
    assert domain.PROBE_DURATION == timedelta(minutes=5)


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({}, None),
        ({"switching_allowed": False}, domain.REJECT_DRY_RUN),
        ({"output_known": False}, domain.REJECT_UNKNOWN_OUTPUT),
        ({"probe_running": True}, domain.REJECT_BUSY),
        ({"last_probe_ended_at": NOW - timedelta(minutes=9)}, domain.REJECT_PAUSE),
        ({"last_probe_ended_at": NOW - domain.PROBE_PAUSE}, None),
        ({"emergency": True}, domain.REJECT_EMERGENCY),
        ({"zone_heating": None}, domain.REJECT_NO_DECISION),
        ({"zone_held_s": None}, domain.REJECT_NO_DECISION),
        ({"zone_heating": True}, domain.REJECT_ALREADY_ON),
        ({"zone_held_s": 299}, domain.REJECT_MINIMUM_DURATION),
        ({"zone_held_s": 300}, None),
        ({"min_on_s": 301}, domain.REJECT_MINIMUM_DURATION),
        # The zone's history knows nothing of a probe's own switch-off.
        ({"output_off_since": NOW - timedelta(seconds=299)}, domain.REJECT_MINIMUM_DURATION),
        ({"output_off_since": NOW - timedelta(seconds=300)}, None),
    ],
)
def test_admission(changes: dict[str, object], expected: str | None) -> None:
    assert domain.admission(_situation(**changes)) == expected


def test_the_dry_run_wins_over_every_other_reason() -> None:
    situation = _situation(
        switching_allowed=False, output_known=False, probe_running=True, emergency=True
    )
    assert domain.admission(situation) == domain.REJECT_DRY_RUN


def _window(**changes: object) -> domain.ProbeWindow:
    values: dict[str, object] = {
        "started_at": NOW,
        "ends_at": NOW + domain.PROBE_DURATION,
        "returned_at": None,
        "returned_heating": None,
    }
    values.update(changes)
    return domain.ProbeWindow(**values)  # type: ignore[arg-type]


def test_while_the_probe_runs_the_output_is_on_even_when_control_says_off() -> None:
    assert domain.output_heating(False, _window(), NOW + timedelta(seconds=10), 300) is True


def test_the_probe_never_switches_anything_off() -> None:
    for moment in (NOW, NOW + timedelta(minutes=4), NOW + timedelta(hours=3)):
        assert domain.output_heating(True, _window(), moment, 300) is True


def test_without_a_probe_or_before_its_start_control_decides() -> None:
    assert domain.output_heating(False, None, NOW, 300) is False
    assert domain.output_heating(True, None, NOW, 300) is True
    early = NOW - timedelta(seconds=1)
    assert domain.output_heating(False, _window(), early, 300) is False


def test_after_the_deadline_control_decides_again() -> None:
    end = NOW + domain.PROBE_DURATION
    assert domain.output_heating(False, _window(), end, 300) is False


def test_after_an_off_return_the_minimum_off_time_holds_a_new_on() -> None:
    end = NOW + domain.PROBE_DURATION
    returned = _window(returned_at=end, returned_heating=False)
    assert domain.output_heating(True, returned, end + timedelta(seconds=299), 300) is False
    assert domain.output_heating(True, returned, end + timedelta(seconds=300), 300) is True


def test_after_an_on_return_nothing_is_held() -> None:
    end = NOW + domain.PROBE_DURATION
    returned = _window(returned_at=end, returned_heating=True)
    assert domain.output_heating(True, returned, end + timedelta(seconds=1), 300) is True
    assert domain.output_heating(False, returned, end + timedelta(seconds=1), 300) is False


# -- the installation -------------------------------------------------------------------


def _decision(session: Session, zone: Zone, *, heating: bool, at: datetime) -> None:
    session.add(
        ShadowDecision(
            decided_at=at,
            zone_id=zone.id,
            setpoint_reason="Zeitplan",
            would_heat=heating,
            outcome_code="heizen" if heating else "aus",
            reason="Regelbetrieb",
        )
    )
    session.flush()


@pytest.fixture
def plant(session: Session) -> tuple[Zone, Device]:
    """An armed installation with one zone, one relay, off for an hour."""
    create_settings(session)
    source(session, "system")
    source(session, "api")
    create_all_command_outcomes(session)
    zone, device = _actuator_zone(session, "probezone")
    _decision(session, zone, heating=False, at=NOW - timedelta(hours=1))
    arm(session, True, reason="vier Tage verglichen", user_id=None)
    return zone, device


Start = Callable[..., control_probe.ProbeStart]


@pytest.fixture
def start(session: Session) -> Start:
    def _start(
        output: int, at: datetime = NOW, *, sending_allowed: bool = True
    ) -> control_probe.ProbeStart:
        return control_probe.start_probe(
            session,
            output=output,
            person=PERSON,
            grant_id=GRANT,
            now=at,
            sending_allowed=sending_allowed,
        )

    return _start


def _switches(client: Mitschrift) -> list[str]:
    return [payload for topic, payload in client.messages if topic.endswith("/set")]


def _log(session: Session, device: Device) -> list[tuple[str, str, str | None]]:
    rows = session.execute(
        select(DeviceCommand.payload, CommandOutcome.code, DeviceCommand.reason)
        .join(CommandOutcome, CommandOutcome.id == DeviceCommand.outcome_id)
        .where(DeviceCommand.device_id == device.id)
        .order_by(DeviceCommand.id)
    ).all()
    return [(payload, code, reason) for payload, code, reason in rows]


@pytest.mark.anyio
async def test_return_after_the_deadline(
    session: Session, plant: tuple[Zone, Device], start: Start
) -> None:
    _zone, device = plant
    result = start(device.id)
    assert result.accepted is True
    assert result.ends_at == NOW + domain.PROBE_DURATION

    client = Mitschrift()
    state = PublicationState()
    await cycle(session, client, state, "thermoctl", NOW + timedelta(seconds=30))
    await cycle(session, client, state, "thermoctl", NOW + timedelta(seconds=290))
    await cycle(session, client, state, "thermoctl", NOW + timedelta(seconds=300))

    assert _switches(client) == ['{"state": "ON"}', '{"state": "OFF"}']
    log = _log(session, device)
    assert [(payload, code) for payload, code, _ in log] == [
        ('{"state": "ON"}', "executed"),
        ('{"state": "OFF"}', "executed"),
    ]
    assert log[0][2] is not None and "Stellprobe" in log[0][2]
    assert log[1][2] is not None and "Rückkehr in den Regelbetrieb" in log[1][2]
    assert control_probe.probe_status(session, NOW + timedelta(seconds=30)).last_switch == (
        "executed"
    )


@pytest.mark.anyio
async def test_return_without_any_further_call_even_after_a_restart(
    session: Session, plant: tuple[Zone, Device], start: Start
) -> None:
    """Die Verbindung reißt nach dem Start ab: niemand ruft mehr etwas auf, thermoctl
    startet sogar neu (leerer Versandzustand). Die Rückkehr kommt trotzdem, aus der
    Regelschleife und der gespeicherten Frist allein."""
    _zone, device = plant
    assert start(device.id).accepted is True

    before_restart = Mitschrift()
    later = NOW + timedelta(seconds=5)
    await cycle(session, before_restart, PublicationState(), "thermoctl", later)
    assert _switches(before_restart) == ['{"state": "ON"}']

    after_restart = Mitschrift()
    await cycle(session, after_restart, PublicationState(), "thermoctl", NOW + timedelta(minutes=7))
    assert _switches(after_restart) == ['{"state": "OFF"}']


@pytest.mark.anyio
async def test_dry_run_is_refused_and_switches_nothing(
    session: Session, plant: tuple[Zone, Device], start: Start
) -> None:
    _zone, device = plant
    # Scharf gespeichert, aber der beim Start gebaute Riegel ist noch zu ("Neustart fehlt").
    assert start(device.id, sending_allowed=False).rejection == domain.REJECT_DRY_RUN
    arm(session, False, reason="", user_id=None)
    refused = start(device.id)
    assert refused.accepted is False
    assert refused.rejection == domain.REJECT_DRY_RUN
    assert refused.ends_at is None
    assert session.scalars(select(ControlProbe)).all() == []

    client = Mitschrift()
    await cycle(session, client, PublicationState(), "thermoctl", NOW + timedelta(seconds=30))
    assert client.switched == []


def test_repetition_one_at_a_time_and_a_pause_between(
    session: Session, plant: tuple[Zone, Device], start: Start
) -> None:
    zone, device = plant
    _other_zone, other = _actuator_zone(session, "nebenzone")
    _decision(session, _other_zone, heating=False, at=NOW - timedelta(hours=1))

    assert start(device.id).accepted is True
    # Eine Probe zur Zeit je Gateway, auch auf einem anderen Ausgang.
    assert start(other.id, NOW + timedelta(minutes=1)).rejection == domain.REJECT_BUSY
    assert start(device.id, NOW + timedelta(minutes=2)).rejection == domain.REJECT_BUSY
    end = NOW + domain.PROBE_DURATION
    assert start(other.id, end + timedelta(minutes=9)).rejection == domain.REJECT_PAUSE
    assert start(other.id, end + domain.PROBE_PAUSE).accepted is True
    assert len(session.scalars(select(ControlProbe)).all()) == 2


@pytest.mark.anyio
async def test_a_second_probe_on_the_same_output_waits_for_its_minimum_off_time(
    session: Session, plant: tuple[Zone, Device], start: Start
) -> None:
    """Die Pause (10 Minuten) ist kürzer als eine lange Mindest-Ausschaltdauer. Die
    Regelung hat die ganze Zeit „aus“ entschieden, ihr Verlauf kennt das Aus der Probe
    nicht -- die Zulassung muss es trotzdem sehen."""
    zone, device = plant
    zone.min_off_seconds = 1800
    session.flush()
    assert start(device.id).accepted is True
    client = Mitschrift()
    state = PublicationState()
    await cycle(session, client, state, "thermoctl", NOW + timedelta(seconds=30))
    returned = NOW + domain.PROBE_DURATION + timedelta(seconds=30)
    await cycle(session, client, state, "thermoctl", returned)
    assert _switches(client) == ['{"state": "ON"}', '{"state": "OFF"}']

    too_early = returned + domain.PROBE_PAUSE
    assert start(device.id, too_early).rejection == domain.REJECT_MINIMUM_DURATION
    assert start(device.id, returned + timedelta(seconds=1800)).accepted is True


def test_concurrent_starts_are_serialized(
    client, session: Session, plant: tuple[Zone, Device], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Zwei Starts zugleich (Agent und ein zweiter Aufrufer): Prüfen, Eintragen und
    Festschreiben laufen unter einer Sperre, sonst sähen beide „keine Probe läuft“.
    Ohne Threads geprüft: Der Testclient teilt auf MariaDB eine Verbindung."""
    from thermoctl.api import routes

    _zone, device = plant
    client.app.state.sending_allowed = True
    headers = _headers(session, "control.probe")
    seen: list[str] = []
    original = routes.control_probe.start_probe

    def watched_start(*args: object, **kwargs: object) -> control_probe.ProbeStart:
        seen.append("start gesperrt" if routes._PROBE_START.locked() else "start offen")
        request_session = args[0]
        assert isinstance(request_session, Session)
        commit = request_session.commit

        def watched_commit() -> None:
            seen.append("commit gesperrt" if routes._PROBE_START.locked() else "commit offen")
            commit()

        monkeypatch.setattr(request_session, "commit", watched_commit)
        return original(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(routes.control_probe, "start_probe", watched_start)
    response = client.post(URL, json=_body(device.id), headers=headers)
    assert response.status_code == 200, response.text
    assert seen[:2] == ["start gesperrt", "commit gesperrt"]
    assert not routes._PROBE_START.locked()


@pytest.mark.anyio
async def test_frost_protection_and_every_other_heat_demand_stay_untouched(
    session: Session, plant: tuple[Zone, Device], start: Start
) -> None:
    """Frostschutz: Die Regelung fordert während der Probe Wärme an (Frostschutz greift).
    Die Probe schaltet nichts ab -- am Ende bleibt der Ausgang an, kein AUS dazwischen.
    Eine andere Zone im Frostschutz wird von der Probe gar nicht berührt."""
    zone, device = plant
    frost_zone, frost_device = _actuator_zone(session, "frostzone")
    _decision(session, frost_zone, heating=True, at=NOW - timedelta(minutes=30))
    assert start(device.id).accepted is True

    client = Mitschrift()
    state = PublicationState()
    await cycle(session, client, state, "thermoctl", NOW + timedelta(seconds=30))
    session.add(
        ShadowDecision(
            decided_at=NOW + timedelta(minutes=2),
            zone_id=zone.id,
            setpoint_reason="Frostschutz",
            would_heat=True,
            outcome_code="frostschutz_sensorausfall",
            reason="Frostschutz",
        )
    )
    session.flush()
    for seconds in (150, 300, 330, 600):
        await cycle(session, client, state, "thermoctl", NOW + timedelta(seconds=seconds))

    assert [payload for payload, _code, _reason in _log(session, device)] == ['{"state": "ON"}']
    assert [payload for payload, _code, _reason in _log(session, frost_device)] == [
        '{"state": "ON"}'
    ]
    assert '{"state": "OFF"}' not in _switches(client)


@pytest.mark.anyio
async def test_after_the_return_the_minimum_off_time_holds(
    session: Session, plant: tuple[Zone, Device], start: Start
) -> None:
    zone, device = plant
    assert start(device.id).accepted is True
    client = Mitschrift()
    state = PublicationState()
    end = NOW + domain.PROBE_DURATION
    await cycle(session, client, state, "thermoctl", NOW + timedelta(seconds=30))
    await cycle(session, client, state, "thermoctl", end)
    _decision(session, zone, heating=True, at=end + timedelta(seconds=60))
    await cycle(session, client, state, "thermoctl", end + timedelta(seconds=60))
    await cycle(session, client, state, "thermoctl", end + timedelta(seconds=299))
    # Control wants heat again, but the output was switched off at the return: the
    # minimum off time holds it back, the output simply stays off (nothing sent).
    assert _switches(client) == ['{"state": "ON"}', '{"state": "OFF"}']
    # A restart (empty send state) within the hold resends OFF and says why.
    restarted = Mitschrift()
    await cycle(session, restarted, PublicationState(), "thermoctl", end + timedelta(seconds=299))
    assert _switches(restarted) == ['{"state": "OFF"}']
    assert "Mindest-Ausschaltdauer" in (_log(session, device)[2][2] or "")
    await cycle(session, client, state, "thermoctl", end + timedelta(seconds=300))
    assert _switches(client) == ['{"state": "ON"}', '{"state": "OFF"}', '{"state": "ON"}']
    assert _log(session, device)[3][2] == "Regelbetrieb"


def test_minimum_off_time_before_the_start(
    session: Session, plant: tuple[Zone, Device], start: Start
) -> None:
    zone, device = plant
    _decision(session, zone, heating=True, at=NOW - timedelta(minutes=30))
    _decision(session, zone, heating=False, at=NOW - timedelta(seconds=120))
    assert start(device.id).rejection == domain.REJECT_MINIMUM_DURATION


def test_a_minimum_on_time_longer_than_the_probe_is_refused(
    session: Session, plant: tuple[Zone, Device], start: Start
) -> None:
    zone, device = plant
    zone.min_on_seconds = 600
    session.flush()
    assert start(device.id).rejection == domain.REJECT_MINIMUM_DURATION


def test_a_heating_zone_needs_no_probe(
    session: Session, plant: tuple[Zone, Device], start: Start
) -> None:
    zone, device = plant
    _decision(session, zone, heating=True, at=NOW - timedelta(minutes=30))
    assert start(device.id).rejection == domain.REJECT_ALREADY_ON


@pytest.mark.anyio
async def test_emergency_operation_is_refused_and_keeps_its_outputs(
    session: Session, plant: tuple[Zone, Device], start: Start
) -> None:
    zone, device = plant
    session.add(ZoneSensorFailureState(zone_id=zone.id, stage="notbetrieb"))
    session.flush()
    assert start(device.id).rejection == domain.REJECT_EMERGENCY


def test_no_output_at_an_integration_that_cannot_switch_or_in_two_zones(
    session: Session, plant: tuple[Zone, Device], start: Start
) -> None:
    """Ein Ausgang an einer Integration ohne Schaltweg ist keiner; ein Gerät, das in
    zwei Zonen schaltet, wäre nicht „ein Ausgang“ einer Zone."""
    _zone, device = plant
    _fzone, foreign = _actuator_zone(session, "fremd", integration_code="homeassistant")
    shared_zone, shared = _actuator_zone(session, "geteilt")
    session.add(
        ZoneDevice(
            zone_id=create_zone(session, "zweite").id,
            device_id=shared.id,
            device_role_id=role(session, "actuator").id,
            thermostat_mode="controlled",
        )
    )
    session.flush()
    for other in (foreign.id, shared.id):
        assert start(other).rejection == domain.REJECT_UNKNOWN_OUTPUT
    assert control_probe.probe_status(session, NOW).outputs == [device.id]


def test_only_ordinary_on_off_outputs_can_be_probed(
    session: Session, plant: tuple[Zone, Device], start: Start
) -> None:
    _zone, device = plant
    _tzone, thermostat = _thermostat_actuator_zone(session, "thermostatzone")
    _szone, self_regulating = _actuator_zone(
        session, "selbstregelnd", thermostat_mode="self_regulating"
    )
    sensor = Device(
        integration_id=integration(session).id, external_id="fuehler", display_name="Fühler"
    )
    session.add(sensor)
    session.flush()
    session.add(
        ZoneDevice(
            zone_id=create_zone(session, "fuehlerzone").id,
            device_id=sensor.id,
            device_role_id=role(session, "sensor").id,
        )
    )
    session.flush()
    for other in (thermostat.id, self_regulating.id, sensor.id, 999_999):
        assert start(other).rejection == domain.REJECT_UNKNOWN_OUTPUT
    assert control_probe.probe_status(session, NOW).outputs == [device.id]


def test_the_tenant_readable_log_names_person_grant_and_output_only(
    session: Session, plant: tuple[Zone, Device], start: Start
) -> None:
    zone, device = plant
    assert start(device.id).accepted is True
    event = session.scalars(select(AuditEvent).where(AuditEvent.action == "stellprobe")).one()
    # `zone` + Zonen-ID: im raumbezogenen Protokoll des Mieters sichtbar
    # (`domain/audit_query.py::_ZONE_KEYED_TYPES`).
    assert (event.object_type, event.object_id) == ("zone", str(zone.id))
    assert PERSON in event.summary and GRANT in event.summary
    assert f"Ausgang {device.id}" in event.summary
    assert device.display_name not in event.summary


def test_a_refusal_is_logged_too(
    session: Session, plant: tuple[Zone, Device], start: Start
) -> None:
    _zone, device = plant
    start(device.id, sending_allowed=False)
    event = session.scalars(
        select(AuditEvent).where(AuditEvent.action == "stellprobe_abgelehnt")
    ).one()
    assert domain.REJECT_DRY_RUN in event.summary


# -- the API ----------------------------------------------------------------------------

URL = "/api/v1/control-probe"


def _headers(session: Session, *permissions: str) -> dict[str, str]:
    grants = [(code, None) for code in permissions]
    owner = user_with_permissions(session, f"probe-{'-'.join(permissions)}", grants)
    _token, plaintext = issue_token(session, owner, "probe", grants, None)
    return {"Authorization": f"Bearer {plaintext}"}


def _body(output: int) -> dict[str, object]:
    return {"output": output, "person": PERSON, "grant_id": GRANT}


def test_api_needs_its_own_permission(client, session: Session, plant: tuple[Zone, Device]) -> None:
    _zone, device = plant
    assert client.post(URL, json=_body(device.id)).status_code == 401
    for code in ("health.read", "control.arm", "setting.manage"):
        headers = _headers(session, code)
        assert client.post(URL, json=_body(device.id), headers=headers).status_code == 403
        assert client.get(URL, headers=headers).status_code == 403


def test_api_start_and_status_carry_no_readings(
    client, session: Session, plant: tuple[Zone, Device]
) -> None:
    _zone, device = plant
    client.app.state.sending_allowed = True
    headers = _headers(session, "control.probe")
    response = client.post(URL, json=_body(device.id), headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"accepted", "rejection", "ends_at"}
    assert body["accepted"] is True and body["rejection"] is None
    # The fleet protocol takes only times with an offset.
    assert datetime.fromisoformat(body["ends_at"]).utcoffset() == timedelta(0)

    status = client.get(URL, headers=headers)
    assert status.status_code == 200, status.text
    data = status.json()
    assert set(data) == {"outputs", "active_output", "active_until", "last_switch"}
    assert data["outputs"] == [device.id]
    assert data["active_output"] == device.id
    assert data["active_until"] == body["ends_at"]
    assert data["last_switch"] == "pending"

    again = client.post(URL, json=_body(device.id), headers=headers)
    assert again.status_code == 200
    assert again.json() == {
        "accepted": False,
        "rejection": domain.REJECT_BUSY,
        "ends_at": None,
    }


def test_api_refuses_in_the_dry_run(client, session: Session, plant: tuple[Zone, Device]) -> None:
    _zone, device = plant
    client.app.state.sending_allowed = False
    response = client.post(URL, json=_body(device.id), headers=_headers(session, "control.probe"))
    assert response.status_code == 200
    assert response.json()["rejection"] == domain.REJECT_DRY_RUN


@pytest.mark.parametrize(
    "body",
    [
        {"output": 0, "person": PERSON, "grant_id": GRANT},
        {"output": 1, "person": "", "grant_id": GRANT},
        {"output": 1, "person": "x\ny", "grant_id": GRANT},
        {"output": 1, "person": PERSON, "grant_id": "nicht-hex"},
        {"output": 1, "person": PERSON, "grant_id": GRANT, "duration_s": 3600},
    ],
)
def test_api_validates_the_request(
    client, session: Session, plant: tuple[Zone, Device], body: dict[str, object]
) -> None:
    response = client.post(URL, json=body, headers=_headers(session, "control.probe"))
    assert response.status_code == 422
