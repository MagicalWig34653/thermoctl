"""Small chosen situations on exact boundaries, which random ones hit too rarely.

Only the events are chosen here; what they lead to is calculated by the real Python code.
"""

import copy
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from typing import Any

from common import case, case_file, plain
from random_cases import BASE_TOPIC, CAPABILITIES, MODES, Json, Recorder

from thermoctl.domain import pi_control
from thermoctl.domain.temperature_source_health import ECHO_INDEPENDENCE_DELAY

# A past winter day: new time zone data must not change a recorded case.
START = datetime(2023, 1, 9, 12, 0)
DAY = 86_400
WALL, CONTACT, RELAY, SECOND_RELAY, VALVE = 1, 5, 7, 8, 9
ECHO = int(ECHO_INDEPENDENCE_DELAY.total_seconds())


def _assignment(identifier: int, device: int, role: str = "actuator") -> Json:
    mode = "self_regulating" if device == VALVE else "controlled"
    return {"id": identifier, "device_id": device, "role": role, "thermostat_mode": mode,
            "temperature_backup_offset_k": None}


RELAY_ASSIGNMENT = _assignment(1, RELAY)
VALVE_ASSIGNMENT = _assignment(2, VALVE)
CONTACT_ASSIGNMENT = _assignment(3, CONTACT, "window_contact")


def _zone(zone_id: int = 1, **changes: Any) -> Json:
    zone: Json = {
        "id": zone_id, "display_name": f"Raum {zone_id}", "operating_mode": "auto",
        "created_at": START, "hysteresis_k": None, "min_on_seconds": None,
        "min_off_seconds": None, "sensor_timeout_seconds": None, "temperature_offset_k": None,
        "window_resume_delay_seconds": None, "solar_setback_max_k": None,
        "solar_gain_factor": D("0.00"), "window_temp_drop_detection_enabled": False,
        "valve_protection_enabled": False, "valve_protection_interval_days": 1,
        "valve_protection_duration_minutes": 5, "pi_enabled": False,
        "pi_gain_per_k": D("0.50"), "pi_integral_time_minutes": 180, "pi_min_on_seconds": 120,
        "pi_min_off_seconds": 120, "pi_surplus_decay_factor": D("1.00"),
        "pi_integral_separation_k": D("0.00"), "pi_feedforward_enabled": False,
        "pi_feedforward_gain": D("0.0200"), "pi_feedforward_smoothing_hours": 1,
        "pi_pulse_guard_enabled": False, "sensor_failure_enabled": True,
        "sensor_failure_profile_id": None, "sensor_failure_emergency_setpoint_c": None,
        "setpoints": [{"setpoint_mode_id": mode, "temperature_c": temperature}
                      for mode, temperature in ((1, D("7.0")), (2, D("21.0")))],
        "schedule": [{"weekday": 1, "minute_of_day": 0, "setpoint_mode_id": 2}],
        "temperature_sources": [WALL], "devices": [RELAY_ASSIGNMENT],
    }
    return zone | changes


def _configuration(*zones: Json, **settings: Any) -> Json:
    defaults: Json = {
        "timezone": "Europe/Berlin", "control_armed": True, "shadow_interval_seconds": 60,
        "frost_protection_mode_id": 1, "outdoor_temperature_source_device_id": None,
        "default_hysteresis_k": D("0.3000"), "default_min_on_seconds": 180,
        "default_min_off_seconds": 180, "default_sensor_timeout_seconds": 900,
        "default_window_resume_delay_seconds": 0, "default_solar_setback_max_k": D("0.0"),
        "solar_setback_lookahead_hours": 3, "sensor_failure_default_profile_id": None,
        "sensor_failure_default_emergency_setpoint_c": D("17.00"), "stuck_reading_hours": 12,
        "window_alarm_open_minutes": 30, "window_alarm_outdoor_threshold_c": D("5.0"),
        "window_temp_drop_window_minutes": 5, "window_temp_drop_threshold_k": D("0.5"),
        "window_temp_drop_heating_off_minutes": 0,
        "window_temp_drop_max_suspected_minutes": 20, "window_temp_drop_silence_minutes": 10,
        "measurement_retention_days": 30, "shadow_decision_retention_days": 365,
        "command_log_retention_days": 1095,
    }
    return {
        "base_topic": BASE_TOPIC, "settings": defaults | settings,
        "modes": [{"id": i, "code": c, "name": n} for i, (c, n) in MODES.items()],
        "devices": [{"id": i, "external_id": f"dev-{i}", "display_name": f"Gerät {i}",
                     "capabilities": c} for i, c in CAPABILITIES.items()],
        "profiles": [
            {"id": 1, "name": "Notbetrieb Vorgabe", "version": 1, "fixed_on_seconds": 600,
             "fixed_off_seconds": 1200, "recovery_seconds": 60, "recovery_samples": 2,
             "warm_restart_hysteresis_k": D("1.0000"), "curve_points": []},
        ],
        "zones": list(zones),
    }


def _message(device: int, payload: Json) -> Json:
    return {"type": "mqtt", "topic": f"{BASE_TOPIC}/dev-{device}", "payload": json.dumps(payload)}


def _temperature(value: float, device: int = WALL) -> Json:
    name = "local_temperature" if device == VALVE else "temperature"
    return _message(device, {name: value})


def _switch(state: str, device: int = RELAY) -> Json:
    return {"type": "device_command", "device_id": device, "command": "switch",
            "payload": json.dumps({"state": state}), "outcome": "executed"}


def _write(outcome: str = "executed") -> Json:
    return {"type": "device_command", "device_id": VALVE, "command": "setpoint",
            "payload": '{"remote_temperature": 20.5}', "outcome": outcome}


def _confirmed(zone_device_id: int, state: bool | None) -> Json:
    return {"type": "relay_confirmed", "zone_id": 1, "zone_device_id": zone_device_id,
            "state": state}


def _configured(configuration: Json) -> Json:
    return {"type": "configuration", "configuration": configuration}


CYCLE: Json = {"type": "cycle"}
RESTART: Json = {"type": "restart"}
RETENTION: Json = {"type": "retention"}

# A reading, a cycle, and a cycle after the reading went stale: emergency operation begins.
EMERGENCY = [(0, _temperature(20.0)), (0, CYCLE), (1000, CYCLE)]


def _recovery(start: int) -> list[tuple[int, Json]]:
    return [(start + offset, event) for offset in (0, 80, 160, 240)
            for event in (_temperature(20.0), CYCLE)]


def _runs() -> dict[str, tuple[Json, list[tuple[int, Json]]]]:
    plain_zone = _configuration(_zone())
    with_valve = _configuration(_zone(devices=[RELAY_ASSIGNMENT, VALVE_ASSIGNMENT]))
    windowed = _zone(sensor_failure_enabled=False, devices=[VALVE_ASSIGNMENT])
    contact = _configuration(_zone(sensor_failure_enabled=False,
                                   devices=[VALVE_ASSIGNMENT, CONTACT_ASSIGNMENT]))
    two_relays = _configuration(
        _zone(devices=[RELAY_ASSIGNMENT, _assignment(4, SECOND_RELAY)]))
    echo_read = _temperature(19.0, VALVE)
    replaced = [(0, _temperature(17.0)), (0, CYCLE), (200, _temperature(17.0, VALVE)),
                (1000, CYCLE)]

    def override(value: str) -> Json:
        return {"type": "override", "zone_id": 1, "temperature_c": D(value), "ends_at": None}

    both = _configuration(_zone(), _zone(2, devices=[], temperature_sources=[2]))
    one = _configuration(_zone())
    detached = _configuration(_zone(devices=[]))
    short_log = _configuration(
        _zone(devices=[RELAY_ASSIGNMENT, VALVE_ASSIGNMENT]), command_log_retention_days=1)
    return {
        "newest-override-wins": (plain_zone, [
            (0, _temperature(20.0)), (10, override("19")), (20, override("22")), (30, CYCLE)]),
        "pi-needs-the-configured-interval": (
            _configuration(_zone(pi_enabled=True), shadow_interval_seconds=300),
            [(0, _temperature(20.0)), (0, CYCLE), (300, CYCLE)]),
        "emergency-phase-overdue-within-five-intervals": (
            _configuration(_zone(), shadow_interval_seconds=600), [*EMERGENCY, (2700, CYCLE)]),
        "switch-command-from-the-future-off": (
            plain_zone, [(0, _temperature(20.0)), (0, CYCLE), (1300, _switch("OFF")),
                         (1000, CYCLE)]),
        "switch-command-from-the-future-on": (
            plain_zone, [(0, _temperature(20.0)), (0, CYCLE), (1300, _switch("ON")),
                         (1000, CYCLE)]),
        "valve-reading-exactly-after-the-echo-delay": (with_valve, [
            (0, _temperature(20.0)), (0, CYCLE), (100, _write()), (100 + ECHO, echo_read),
            (160 + ECHO, CYCLE)]),
        "window-suspicion-ends-exactly-at-the-maximum": (_configuration(windowed | {
            "window_temp_drop_detection_enabled": True}), [
            (0, _temperature(21.0)), (0, CYCLE), (120, _temperature(19.5)), (120, CYCLE),
            (1300, _temperature(19.5)), (1320, CYCLE)]),
        "window-closed-by-a-clock-that-runs-ahead": (contact, [
            (0, _temperature(19.0)), (0, _message(CONTACT, {"contact": False})), (0, CYCLE),
            (60, _message(CONTACT, {"contact": True, "last_seen": "2023-01-09T12:01:30Z"})),
            (60, CYCLE)]),
        "valve-protection-due-exactly-at-the-interval": (
            _configuration(_zone(sensor_failure_enabled=False, valve_protection_enabled=True)),
            [(0, _temperature(25.0)), (0, CYCLE), (DAY, _temperature(25.0)), (DAY, CYCLE)]),
        "temperature-write-survives-a-restart": (with_valve, [
            (0, _temperature(20.0)), (0, CYCLE), (900, _write()), (900, RESTART),
            (905, echo_read), (1000, CYCLE)]),
        "switch-command-survives-a-restart": (plain_zone, [
            (0, _temperature(20.0)), (0, CYCLE), (990, _switch("ON")), (990, RESTART),
            (1000, CYCLE)]),
        "retention-of-zero-days-keeps-readings": (
            _configuration(_zone(), measurement_retention_days=0),
            [(0, _temperature(20.0)), (0, CYCLE), (100 * DAY, RETENTION), (100 * DAY, CYCLE)]),
        "retention-forgets-contacts": (
            _configuration(_zone(sensor_failure_enabled=False,
                                 devices=[VALVE_ASSIGNMENT, CONTACT_ASSIGNMENT]),
                           measurement_retention_days=1),
            [(0, _temperature(19.0)), (0, _message(CONTACT, {"contact": False})),
             (2 * DAY, RETENTION), (10, CYCLE)]),
        "failed-temperature-write-counts": (with_valve, [
            (0, _temperature(20.0)), (0, CYCLE), (900, _write("failed")), (905, echo_read),
            (1000, CYCLE)]),
        "relay-confirmation-leads-back-from-emergency": (plain_zone, [
            *EMERGENCY, (1010, _confirmed(1, True)), *_recovery(1100)]),
        # The wall probe goes stale (900 s), the valve takes over; its reading of 200 s is too
        # old from 1101 s on, while the wall probe is being checked (F4821F93).
        "replacement-fails-during-the-return-check": (with_valve, [
            *replaced, (1060, _temperature(17.0)), (1060, CYCLE), (1105, _temperature(17.0)),
            (1105, CYCLE), (1110, CYCLE), (1120, CYCLE)]),
        "replacement-fails-as-the-wall-probe-returns": (with_valve, [
            *replaced, (1110, _temperature(17.0)), (1110, CYCLE), (1140, CYCLE),
            (1150, _temperature(17.0, VALVE)), (1150, CYCLE), (1200, _temperature(17.0)),
            (1200, CYCLE)]),
        # A sensor that reports once an hour: the check outlasts the first off phase (1200 s).
        "emergency-cycle-heats-during-a-long-return-check": (
            _configuration(_zone(sensor_timeout_seconds=3600,
                                 devices=[RELAY_ASSIGNMENT, VALVE_ASSIGNMENT])),
            [(0, _temperature(17.0)), (0, CYCLE), (800, _temperature(17.0, VALVE)),
             (3700, CYCLE), (4500, _temperature(17.0)), (4500, CYCLE), (5650, CYCLE),
             (5710, CYCLE), (6320, CYCLE), (6400, _temperature(17.0)), (6400, CYCLE)]),
        "both-sources-fail-during-the-return-check": (with_valve, [
            *replaced, (1110, _temperature(17.0)), (1110, CYCLE), (2020, CYCLE),
            (2030, _temperature(17.0, VALVE)), (2030, CYCLE)]),
        "two-relays-give-no-answer-on-the-way-back": (two_relays, [
            *EMERGENCY, (1010, _confirmed(1, True)), (1011, _confirmed(4, True)),
            *_recovery(1100)]),
        "unknown-relay-confirmation-replaces-the-known-one": (plain_zone, [
            *EMERGENCY, (1010, _confirmed(1, True)), (1020, _confirmed(1, None)),
            *_recovery(1100)]),
        "relay-state-does-not-outlive-its-episode": (plain_zone, [
            *EMERGENCY, (1010, _confirmed(1, True)), *_recovery(1100),
            (1400, _confirmed(1, False)), (2500, CYCLE), *_recovery(2600)]),
        "removed-zone-starts-over": (both, [
            (0, _temperature(20.0)), (0, _temperature(20.0, 2)),
            (0, {"type": "override", "zone_id": 2, "temperature_c": D("23"), "ends_at": None}),
            (0, CYCLE), (10, _configured(one)), (10, CYCLE), (20, _configured(both)),
            (20, CYCLE)]),
        "removed-assignment-starts-over": (plain_zone, [
            *EMERGENCY, (1010, _confirmed(1, True)), (1020, _configured(detached)),
            (1020, CYCLE), (1030, _configured(plain_zone)), (1030, CYCLE), *_recovery(1100)]),
        "old-switch-command-is-forgotten": (short_log, [
            (0, _switch("OFF")), (2 * DAY, RETENTION), (2 * DAY, _temperature(20.0)),
            (2 * DAY, CYCLE), (2 * DAY + 1000, CYCLE)]),
        "old-temperature-write-is-forgotten": (short_log, [
            (0, _temperature(20.0)), (0, CYCLE), (900, _write()), (2 * DAY, RETENTION),
            (905, echo_read), (1000, CYCLE)]),
    }


def _run(configuration: Json, events: list[tuple[int, Json]]) -> Json:
    recorder = Recorder(START, copy.deepcopy(configuration))
    for seconds, event in events:
        recorder.record(START + timedelta(seconds=seconds), copy.deepcopy(event))
    return recorder.case()


def _pi(interval: int, pauses: list[int]) -> Json:
    """PI alone, with a constant error and the given seconds between the cycles."""
    state = pi_control.NEUTRAL_PI_STATE
    now = START.replace(tzinfo=UTC)
    given, expected = [], []
    for pause in [0, *pauses]:
        now += timedelta(seconds=pause)
        cycle = pi_control.PiCycleInput(
            now=now, error_k=D("0.50"), setpoint_context_key="zeitplan:1",
            expected_cycle_seconds=interval, gain_per_k=D("0.50"),
            integral_time_minutes=D(180), pi_min_on_seconds=120, pi_min_off_seconds=120)
        output = pi_control.pi_cycle(state, cycle)
        state = output.state
        given.append(plain(cycle))
        expected.append(plain(output))
    return {"kind": "pi", "input": given, "expected": expected}


def build() -> dict[str, str]:
    drawn = {f"run-{name}": _run(*scenario) for name, scenario in _runs().items()}
    drawn["pi-gap-of-two-short-intervals"] = _pi(30, [30, 60, 61, 90, 30])
    drawn["pi-gap-of-two-long-intervals"] = _pi(300, [300, 600, 601, 300])
    drawn["pi-clock-runs-backwards"] = _pi(60, [60, -30, 60, 0, 60])
    sources = ["thermoctl/domain/pi_control.py", "thermoctl/domain/emergency_cycle.py",
               "thermoctl/services/ingest.py", "thermoctl/services/shadow_run.py",
               "thermoctl/services/publishing.py", "thermoctl/services/retention.py"]
    return case_file("control/directed.json", sources, [
        case(name, drawn_case["input"], drawn_case["expected"])
        for name, drawn_case in drawn.items()])
