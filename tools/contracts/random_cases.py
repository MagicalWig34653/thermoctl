"""Random but valid cases of the control rules, calculated by the real Python code.

The Rust test `differential` (rust/crates/control) reads them and compares. Thousands of cases go
to a directory outside the repository; `build` puts a small sample into the recorded contracts.

    python tools/contracts/random_cases.py /tmp/cases --runs 60 --jobs 4 --seed 1
"""

import argparse
import asyncio
import copy
import json
import logging
import random
import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(Path(__file__).resolve().parent)]

from common import case, case_file, plain  # noqa: E402
from sqlalchemy import create_engine, func, select  # noqa: E402
from sqlalchemy.event import listen  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from tests import helpers  # noqa: E402
from thermoctl.db.base import Base  # noqa: E402
from thermoctl.db.models.device import (  # noqa: E402
    DeviceCapabilityLink,
    ZoneDevice,
    ZoneTemperatureSource,
)
from thermoctl.db.models.lookup import SensorStatus  # noqa: E402
from thermoctl.db.models.operations import AuditEvent, Setting  # noqa: E402
from thermoctl.db.models.override import ZoneOverride  # noqa: E402
from thermoctl.db.models.schedule import SchedulePoint  # noqa: E402
from thermoctl.db.models.sensor_failure import (  # noqa: E402
    ActuatorDecision,
    ActuatorEmergencyState,
    SensorFailureCurvePoint,
    SensorFailureEpisode,
    SensorFailureProfile,
    SensorFailureSourceComparison,
    ZoneSensorFailureState,
)
from thermoctl.db.models.state import (  # noqa: E402
    DeviceCommand,
    PiManualRequest,
    ShadowDecision,
    ZoneState,
)
from thermoctl.db.models.vacation import Vacation  # noqa: E402
from thermoctl.db.models.zone import SetpointMode, Zone, ZoneSetpoint  # noqa: E402
from thermoctl.domain import (  # noqa: E402
    emergency_cycle,
    emergency_operation,
    pi_control,
    pi_feedforward,
    pi_intervention,
    schedule,
)
from thermoctl.domain import window_temperature_drop as drop  # noqa: E402
from thermoctl.domain.control_decision import Situation, decide  # noqa: E402
from thermoctl.domain.modes import DomainError  # noqa: E402
from thermoctl.domain.reading import readings_from_payload  # noqa: E402
from thermoctl.domain.solar_setback import HourlyForecast  # noqa: E402
from thermoctl.domain.temperature_source_health import ECHO_INDEPENDENCE_DELAY  # noqa: E402
from thermoctl.domain.time import local_day_start_utc, schedule_clock  # noqa: E402
from thermoctl.domain.zone_settings import ControlParameters  # noqa: E402
from thermoctl.services import ingest, publishing, retention, shadow_run  # noqa: E402

Json = dict[str, Any]
BASE_TOPIC = "zigbee2mqtt"
MINUTE = timedelta(minutes=1)
# This one runs a cycle exactly when an override begins and ends.
SAMPLE_SEED = 184
TIME_ZONES = [
    "Europe/Berlin", "Europe/Dublin", "Europe/London", "America/New_York", "America/St_Johns",
    "America/Santiago", "Australia/Lord_Howe", "Antarctica/Troll", "Asia/Kolkata", "UTC",
]


def number(rng: random.Random, low: float, high: float, places: int) -> D:
    return D(f"{rng.uniform(low, high):.{places}f}")


def moment(rng: random.Random, first_year: int = 2024, last_year: int = 2032) -> datetime:
    start = datetime(rng.randint(first_year, last_year), 1, 1)
    return start + timedelta(microseconds=rng.randrange(365 * 86_400 * 1_000_000))


def near_clock_change(rng: random.Random, zone: str, first_year: int, last_year: int) -> datetime:
    """A naive UTC moment within a few hours of a change of the offset, if the zone has one."""
    info = ZoneInfo(zone)
    day = datetime(rng.randint(first_year, last_year), 1, 1, tzinfo=UTC)
    days = [day + timedelta(days=n) for n in range(366)]
    changes = [
        a for a, b in zip(days, days[1:], strict=False)
        if a.astimezone(info).utcoffset() != b.astimezone(info).utcoffset()
    ]
    if not changes:
        return moment(rng, first_year, last_year)
    offset = timedelta(seconds=rng.randrange(-3 * 3600, 27 * 3600))
    if rng.random() < 0.3:
        offset = timedelta(minutes=30 * (offset // timedelta(minutes=30)))
    elif rng.random() < 0.3:
        offset += timedelta(microseconds=rng.randrange(1_000_000))
    return (rng.choice(changes) + offset).replace(tzinfo=None)


# -- single rules ---------------------------------------------------------------------


def decide_case(rng: random.Random) -> Json:
    hysteresis = rng.choice([D("0.30"), D("0.3000"), number(rng, 0, 2, 4)])
    parameter = ControlParameters(
        hysteresis, rng.randrange(0, 900), rng.randrange(0, 900), 1800,
        rng.choice([D("0.00"), number(rng, -2, 2, 2)]), rng.randrange(0, 300), D("2.0"),
        valve_protection_enabled=rng.random() < 0.4,
        valve_protection_duration_minutes=rng.randrange(1, 60),
    )
    setpoint, frost = number(rng, 5, 25, 1), number(rng, 4, 16, 1)
    near = rng.choice([setpoint, frost]) - parameter.temperature_offset_k
    measured = rng.choice([
        None, near, near - hysteresis, near + hysteresis,
        near + number(rng, -3, 3, 2), number(rng, -15, 35, 3),
    ])
    situation = Situation(
        measured, setpoint, rng.choice(["Zeitplan: Modus Komfort ab 06:00", ""]), frost,
        rng.choice(["auto", "manual", "off"]), rng.random() < 0.5,
        rng.choice([None, 0, parameter.min_on_seconds, parameter.min_off_seconds,
                    rng.randrange(0, 1200)]),
        rng.random() < 0.35,
        rng.choice([None, None, parameter.window_resume_delay_seconds, rng.randrange(0, 400)]),
        rng.choice(["ok", "ok", "ok", "veraltet", "keine_quelle"]), parameter,
        override_active=rng.random() < 0.2,
        valve_protection_due=rng.random() < 0.3,
        valve_protection_active=rng.random() < 0.3,
        on_off_actuators_only=rng.random() < 0.4,
        window_open_by_temperature=rng.random() < 0.3,
    )
    return {"kind": "decide", "input": situation, "expected": decide(situation)}


def pi_case(rng: random.Random) -> Json:
    now = moment(rng).replace(tzinfo=UTC)
    state = pi_control.NEUTRAL_PI_STATE
    interval = rng.choice([20, 30, 60, 120, 300])
    fixed: Json = {
        "gain_per_k": number(rng, 0.01, 2, 2),
        "integral_time_minutes": D(rng.randrange(30, 600)),
        "pi_min_on_seconds": rng.choice([60, 120, 300, 900]),
        "pi_min_off_seconds": rng.choice([60, 120, 300, 900]),
        "surplus_decay_factor": rng.choice([D("1.00"), number(rng, 0, 1, 2)]),
        "integral_separation_k": rng.choice([D("0.00"), number(rng, 0, 2, 2)]),
        "surplus_block_k": rng.choice([None, D("0.1")]),
        "live_duty": rng.random() < 0.5,
        "pulse_credit": rng.random() < 0.5,
    }
    error = number(rng, -1, 2, 2)
    given, expected = [], []
    for _ in range(40):
        cycle = pi_control.PiCycleInput(
            now=now, error_k=error,
            setpoint_context_key=rng.choice(["zeitplan:1", "zeitplan:1", "override:2"]),
            expected_cycle_seconds=interval,
            feedforward_duty=rng.choice([D(0), number(rng, 0, 1, 4)]), **fixed)
        output = pi_control.pi_cycle(state, cycle)
        given.append(plain(cycle))
        expected.append(plain(output))
        state = output.state
        jitter = rng.choice([0, 0, rng.randrange(-2_000_000, 2_000_000)])
        pause = rng.choice(
            [interval] * 30 + [interval * 2, interval * 2 + 1, interval * 3, 7200, -interval, 0])
        if pause == interval * 2:
            jitter = rng.choice([0, 1])
        now += timedelta(seconds=pause, microseconds=jitter)
        error += number(rng, -0.2, 0.2, 2)
    return {"kind": "pi", "input": given, "expected": expected}


def schedule_case(rng: random.Random, last_year: int = 2060) -> Json:
    zone = rng.choice(TIME_ZONES)
    # Beyond 2037 the zones only follow their rule, no longer a table.
    now = near_clock_change(rng, zone, 2015, last_year)
    minutes = rng.sample(range(7 * 1440), rng.choice([0, 1, 3, 20]))
    if rng.random() < 0.7:
        around = schedule_clock(now, zone)
        base = (around.isoweekday() - 1) * 1440 + around.hour * 60 + around.minute
        minutes += [(base + shift) % (7 * 1440) for shift in (-61, -1, 0, 1, 30)]
    points = [
        SchedulePoint(weekday=m // 1440 + 1, minute_of_day=m % 1440, setpoint_mode_id=1)
        for m in dict.fromkeys(minutes)
    ]
    clock = schedule_clock(now, zone)
    current = schedule.current_point(points, clock)
    day = clock.date() + timedelta(days=rng.randrange(-1, 2))
    return {
        "kind": "schedule",
        "input": {"timezone": zone, "now": now, "day": day,
                  "points": [{"weekday": p.weekday, "minute_of_day": p.minute_of_day,
                              "setpoint_mode_id": 1} for p in points]},
        "expected": {
            "clock": clock.isoformat(),
            "point": current and [current.weekday, current.minute_of_day],
            "day_start": local_day_start_utc(day, zone),
        },
    }


def emergency_case(rng: random.Random) -> Json:
    points = tuple(
        emergency_cycle.CurvePoint(
            D(c) + number(rng, 0, 4, 2), rng.choice([0, rng.randrange(1, 1800)]),
            rng.randrange(1, 3600))
        for c in rng.sample(range(-20, 25, 5), rng.choice([0, 1, 2, 4]))
    )
    profile = emergency_cycle.CycleProfile(
        rng.randrange(0, 1800), rng.randrange(1, 3600), number(rng, 0, 3, 4), points)
    now, state = moment(rng), None
    outdoor = number(rng, -15, 22, 2)
    given, expected = [], []
    minimum = rng.randrange(0, 900)
    for _ in range(40):
        outdoor += number(rng, -2, 2, 2)
        value = rng.choice([outdoor, outdoor, outdoor, None])
        sample = emergency_cycle.OutdoorSample(value, now, value is not None and rng.random() < 0.9)
        prior = rng.choice([None, emergency_cycle.PriorPhaseHint(
            rng.random() < 0.5, rng.randrange(0, 4000))])
        cycle = emergency_cycle.CycleInput(now, profile, sample, minimum, minimum, 300, prior)
        output = emergency_cycle.advance(state, cycle)
        given.append(plain(cycle))
        expected.append(plain(output))
        state = output.state
        now += timedelta(seconds=rng.choice([60, 60, 180, 300, 900, 4000, -600]))
    return {"kind": "emergency", "input": given, "expected": expected}


def window_case(rng: random.Random) -> Json:
    start = moment(rng)
    value = number(rng, 17, 24, 2)
    samples = []
    at = start
    for _ in range(rng.randrange(0, 90)):
        samples.append((at, value))
        at += timedelta(seconds=rng.choice([20, 60, 60, 120, 600, 1900]),
                        microseconds=rng.choice([0, rng.randrange(1_000_000)]))
        value += rng.choice([D("0.00"), D("0.01"), number(rng, -0.3, 0.3, 2),
                             number(rng, -2, 2, 2)])
    now = at + timedelta(seconds=rng.randrange(0, 200))
    opened = now - timedelta(seconds=rng.randrange(0, 5400))
    window, threshold = rng.choice([5, 10, 15, 30]), number(rng, 0.3, 2, 1)
    cap = rng.choice([D("6.0"), D("1.5")])
    return {
        "kind": "window",
        "input": {"samples": samples, "now": now, "window_minutes": window, "opened_at": opened,
                  "closed_at": opened, "drop_threshold_k": threshold, "max_plausible_drop_k": cap},
        "expected": {
            "drop_k": drop.temperature_drop_k(
                samples, now=now, window_minutes=window, max_plausible_drop_k=cap),
            "suspected": drop.window_open_suspected(
                samples, now=now, window_minutes=window, drop_threshold_k=threshold,
                max_plausible_drop_k=cap),
            "recovered": drop.temperature_recovered(
                samples, opened_at=opened, now=now, window_minutes=window,
                drop_threshold_k=threshold),
            "dropped_since_opened": drop.temperature_dropped_since(
                samples, closed_at=opened, now=now, drop_threshold_k=threshold),
        },
    }


def outdoor_case(rng: random.Random) -> Json:
    now, hours = moment(rng), rng.randrange(1, 13)
    at = now - timedelta(hours=hours + 3, minutes=rng.randrange(0, 60))
    samples: list[tuple[datetime, D | None]] = []
    while at < now + timedelta(minutes=5) and len(samples) < 60:
        samples.append((at, rng.choice([None, number(rng, -15, 20, 3), number(rng, -15, 20, 3)])))
        at += timedelta(seconds=rng.randrange(0, 5000), microseconds=rng.randrange(1_000_000))
    return {"kind": "outdoor", "input": {"now": now, "samples": samples, "hours": hours},
            "expected": pi_feedforward.smoothed_outdoor(samples, now, hours)}


def _stamp(rng: random.Random, near: datetime) -> Any:
    at = near + timedelta(seconds=rng.choice([0, -5, -300, 200, 299, 301, 4000]),
                          milliseconds=rng.choice([0, rng.randrange(1000)]))
    text = at.isoformat(timespec="milliseconds")
    return rng.choice([
        f"{text}Z", f"{text}+00:00", f"{at:%Y-%m-%d %H:%M:%S}Z", f"{at:%Y-%m-%dT%H:%M}Z",
        f"{(at + timedelta(hours=2)).isoformat(timespec='milliseconds')}+02:00",
        f"{(at - timedelta(hours=3, minutes=30)).isoformat(timespec='seconds')}-03:30",
        f"{at:%Y%m%dT%H%M%S}Z", f"{at.isoformat(timespec='seconds')}.123456789Z",
        text, f"{text}z", f"{text}Z[UTC]", f"{at:%Y-%m-%dT%H:%M}:60Z", f"{at:%Y-%m-%d}", "gestern",
        "", int(at.replace(tzinfo=UTC).timestamp() * 1000), None, True,
    ])


def payload_case(rng: random.Random) -> Json:
    received = moment(rng)
    fields: list[tuple[str, Any]] = []
    for _ in range(rng.randrange(0, 7)):
        name = rng.choice(["temperature", "local_temperature", "contact", "last_seen", "battery"])
        fields.append((name, _stamp(rng, received) if name == "last_seen" else rng.choice([
            True, False, "true", "false", None, "unavailable", [], {"a": 1}, 0, -0.0, 21,
            round(rng.uniform(-30, 40), rng.randrange(0, 6)), 1.5e-3, 2.1e1,
        ])))
    text = "{" + ", ".join(f"{json.dumps(k)}: {json.dumps(v)}" for k, v in fields) + "}"
    text = rng.choice([text] * 12 + [text[:-1], "[1]", "7", '"x"', "", f"\ufeff{text}"])
    readings = [r for r in readings_from_payload(text.encode(), received)
                if r.capability in ("temperature", "contact")]
    return {
        "kind": "payload",
        "input": {"payload": text, "received_at": received},
        "expected": [
            {"at": r.measured_at, "capability": r.capability, "text": r.text,
             "number": None if r.number is None else f"{float(r.number):.3f}"}
            for r in readings
        ],
    }


RULES = {
    decide_case: 4000, pi_case: 250, schedule_case: 4000, emergency_case: 250,
    window_case: 2000, outdoor_case: 1500, payload_case: 3000,
}


# -- whole installations --------------------------------------------------------------

SENSORS, OUTDOOR, CONTACTS, RELAYS, VALVES, MIXED = [1, 2, 3], 4, [5, 6], [7, 8], [9, 10], 11
CAPABILITIES: dict[int, list[str]] = {
    **{i: ["temperature"] for i in [*SENSORS, OUTDOOR]}, **{i: ["contact"] for i in CONTACTS},
    **{i: ["switch"] for i in RELAYS}, **{i: ["thermostat", "temperature"] for i in VALVES},
    MIXED: ["switch", "thermostat", "temperature"],
}
MODES = {1: ("frost", "Frost"), 2: ("comfort", "Komfort"), 3: ("night", "Nacht"),
         4: ("away", "Außer Haus")}


def installation(rng: random.Random, start: datetime, timezone: str) -> Json:
    """The configuration in the form the Rust core reads."""
    maybe = lambda value, chance=0.4: value if rng.random() < chance else None  # noqa: E731
    settings = {
        "timezone": timezone,
        "control_armed": rng.random() < 0.5,
        "shadow_interval_seconds": rng.choice([20, 30, 60, 60, 60, 120, 300, 600]),
        "frost_protection_mode_id": 1,
        "outdoor_temperature_source_device_id": maybe(OUTDOOR, 0.7),
        "default_hysteresis_k": number(rng, 0.1, 0.6, 4),
        "default_min_on_seconds": rng.choice([60, 180, 300]),
        "default_min_off_seconds": rng.choice([60, 180, 300]),
        "default_sensor_timeout_seconds": rng.choice([600, 900, 1800]),
        "default_window_resume_delay_seconds": rng.choice([0, 120, 300]),
        "default_solar_setback_max_k": number(rng, 0, 3, 1),
        "solar_setback_lookahead_hours": rng.randrange(1, 6),
        "sensor_failure_default_profile_id": maybe(2, 0.2),
        "sensor_failure_default_emergency_setpoint_c": number(rng, 15, 22, 2),
        "stuck_reading_hours": rng.choice([1, 2, 12]),
        "window_alarm_open_minutes": rng.randrange(1, 40),
        "window_alarm_outdoor_threshold_c": number(rng, 0, 15, 1),
        "window_temp_drop_window_minutes": rng.choice([5, 10, 15]),
        "window_temp_drop_threshold_k": number(rng, 0.5, 1.5, 1),
        "window_temp_drop_heating_off_minutes": rng.choice([0, 5, 15]),
        "window_temp_drop_max_suspected_minutes": rng.choice([20, 40, 90]),
        "window_temp_drop_silence_minutes": rng.choice([0, 10, 30]),
        "measurement_retention_days": rng.choice([0, 1, 30]),
        "shadow_decision_retention_days": rng.choice([1, 365]),
        "command_log_retention_days": rng.choice([1, 1095]),
    }
    sensors, contacts, relays, valves = (
        rng.sample(items, len(items)) for items in (SENSORS, CONTACTS, RELAYS, VALVES))
    zones = []
    assignment = 0
    for zone_id in range(1, rng.choice([1, 2, 2]) + 1):
        devices = []
        for device, role in (
            [(d, "window_contact") for d in contacts[: rng.choice([0, 0, 1, 2])]]
            + [(relays.pop(), "actuator")] * (rng.random() < 0.85)
            + [(valves.pop(), "actuator")] * (rng.random() < 0.45)
            + [(MIXED, "actuator")] * (rng.random() < 0.05 and zone_id == 1)
        ):
            assignment += 1
            thermostat = device in (*VALVES, MIXED)
            devices.append({
                "id": assignment, "device_id": device, "role": role,
                "thermostat_mode": rng.choice(
                    ["controlled", "self_regulating", "self_regulating", "reading_only"])
                if thermostat else "controlled",
                "temperature_backup_offset_k": maybe(number(rng, -1, 3, 2)) if thermostat else None,
            })
        points = rng.sample(range(0, 7 * 1440, 15), rng.choice([0, 2, 14, 40]))
        zones.append({
            "id": zone_id, "display_name": rng.choice(["Küche", "Bad", "Flur"]) + f" {zone_id}",
            "operating_mode": rng.choice(["auto", "auto", "auto", "manual", "off"]),
            "created_at": start - timedelta(days=rng.choice([0, 1, 7, 40])),
            "hysteresis_k": maybe(number(rng, 0.05, 1, 4)),
            "min_on_seconds": maybe(rng.choice([0, 60, 600])),
            "min_off_seconds": maybe(rng.choice([0, 60, 600])),
            "sensor_timeout_seconds": maybe(rng.choice([300, 1200])),
            "temperature_offset_k": maybe(number(rng, -1, 1, 2)),
            "window_resume_delay_seconds": maybe(rng.choice([0, 60, 600])),
            "solar_setback_max_k": maybe(number(rng, 0, 4, 1)),
            "solar_gain_factor": rng.choice([D("0.00"), number(rng, 0, 1, 2)]),
            "window_temp_drop_detection_enabled": rng.random() < 0.7,
            "valve_protection_enabled": rng.random() < 0.6,
            "valve_protection_interval_days": rng.choice([1, 7, 30]),
            "valve_protection_duration_minutes": rng.choice([1, 5, 10]),
            "pi_enabled": rng.random() < 0.65,
            "pi_gain_per_k": D(rng.randrange(1, 61)) * D("0.05"),
            "pi_integral_time_minutes": rng.choice([60, 180, 390]),
            "pi_min_on_seconds": rng.choice([60, 120, 300]),
            "pi_min_off_seconds": rng.choice([60, 120, 300]),
            "pi_surplus_decay_factor": rng.choice([D("1.00"), D("0.00"), D("0.55")]),
            "pi_integral_separation_k": rng.choice([D("0.00"), D("0.80")]),
            "pi_feedforward_enabled": rng.random() < 0.5,
            "pi_feedforward_gain": D(rng.randrange(5, 51)) * D("0.0010"),
            "pi_feedforward_smoothing_hours": rng.choice([1, 3]),
            "pi_pulse_guard_enabled": rng.random() < 0.5,
            "sensor_failure_enabled": rng.random() < 0.8,
            "sensor_failure_profile_id": maybe(2),
            "sensor_failure_emergency_setpoint_c": maybe(number(rng, 15, 22, 2)),
            "setpoints": [
                {"setpoint_mode_id": mode,
                 "temperature_c": rng.choice([D("0.0"), D("5.0"), D("7.0"), D("7.0")])
                 if mode == 1 else number(rng, 16, 23, 1)}
                for mode in MODES if rng.random() < 0.93
            ],
            "schedule": [{"weekday": m // 1440 + 1, "minute_of_day": m % 1440,
                          "setpoint_mode_id": rng.choice([1, 2, 2, 3, 3, 4])} for m in points],
            "temperature_sources": [sensors.pop() for _ in range(
                rng.choice([0, 1, 1, 1, 2, 2]) if zone_id == 1 else 1) if sensors],
            "devices": devices,
        })
    curve = sorted(rng.sample(range(-15, 20), rng.choice([0, 2, 4])))
    default_name = "Notbetrieb Vorgabe" if rng.random() < 0.95 else "umbenannt"
    return {
        "base_topic": BASE_TOPIC, "settings": settings,
        "modes": [{"id": i, "code": c, "name": n} for i, (c, n) in MODES.items()],
        "devices": [{"id": i, "external_id": f"dev-{i}", "display_name": f"Gerät {i}",
                     "capabilities": c} for i, c in CAPABILITIES.items()],
        "profiles": [
            {"id": 1, "name": default_name, "version": 1, "fixed_on_seconds": 600,
             "fixed_off_seconds": 1200, "recovery_seconds": 60, "recovery_samples": 2,
             "warm_restart_hysteresis_k": D("1.0000"), "curve_points": []},
            {"id": 2, "name": "Kennlinie", "version": 3, "fixed_on_seconds": 300,
             "fixed_off_seconds": 420, "recovery_seconds": rng.choice([0, 180]),
             "recovery_samples": rng.choice([1, 3]), "warm_restart_hysteresis_k": D("0.7500"),
             "curve_points": [
                 {"outdoor_c": D(c).quantize(D("0.01")), "on_seconds": rng.choice([0, 240, 600]),
                  "off_seconds": rng.randrange(60, 1500)} for c in curve]},
        ],
        "zones": zones,
    }


NOT_COLUMNS = {
    "id", "setpoints", "schedule", "temperature_sources", "devices", "operating_mode",
}


def focus_on(focus: str, rng: random.Random, configuration: Json) -> None:
    """Bends the first zone towards rules that random settings rarely reach."""
    if focus == "any":
        return
    zone, settings = configuration["zones"][0], configuration["settings"]
    relay = {"id": 50, "device_id": RELAYS[0], "role": "actuator", "thermostat_mode": "controlled",
             "temperature_backup_offset_k": None}
    del configuration["zones"][1:]
    zone |= {"operating_mode": "auto", "temperature_sources": [SENSORS[0]], "devices": [relay]}
    if focus == "pi":
        zone["pi_enabled"] = True
        for setpoint in zone["setpoints"]:
            if setpoint["setpoint_mode_id"] != 1:
                setpoint["temperature_c"] = number(rng, 19, 21, 1)
    else:
        # Not a plain relay: for those an open window has no effect.
        relay |= {"device_id": VALVES[0], "thermostat_mode": "self_regulating"}
        zone |= {"window_temp_drop_detection_enabled": True, "sensor_failure_enabled": False}
        settings |= {"window_temp_drop_threshold_k": D("0.5"),
                     "window_temp_drop_heating_off_minutes": rng.choice([0, 3])}


def _add_zone(session: Session, given: Json) -> None:
    zone = Zone(
        id=given["id"], name=f"zone-{given['id']}", display_name=given["display_name"],
        operating_mode_id=helpers.operating_mode(session, given["operating_mode"]).id,
        sensor_failure_enabled=False)
    session.add(zone)
    session.flush()
    session.add_all(ZoneSetpoint(zone_id=zone.id, **s) for s in given["setpoints"])
    session.add_all(SchedulePoint(zone_id=zone.id, **p) for p in given["schedule"])
    session.add_all(
        ZoneTemperatureSource(zone_id=zone.id, device_id=d, sort_order=i)
        for i, d in enumerate(given["temperature_sources"]))
    session.flush()


def _assign(session: Session, zone_id: int, assignment: Json, order: int) -> None:
    role = helpers.role(session, assignment["role"])
    session.add(ZoneDevice(
        zone_id=zone_id, device_role_id=role.id, sort_order=order,
        **{k: v for k, v in assignment.items() if k != "role"}))


def _apply_membership(session: Session, configuration: Json) -> None:
    """Zones and assignments that appeared or disappeared."""
    wanted = {zone["id"]: zone for zone in configuration["zones"]}
    for zone in session.scalars(select(Zone)).all():
        if zone.id not in wanted:
            session.delete(zone)
    session.flush()
    for zone_id, given in wanted.items():
        if session.get(Zone, zone_id) is None:
            _add_zone(session, given)
        ids = {a["id"] for a in given["devices"]}
        present = session.scalars(select(ZoneDevice).where(ZoneDevice.zone_id == zone_id)).all()
        for row in present:
            if row.id not in ids:
                session.delete(row)
        session.flush()
        for order, assignment in enumerate(given["devices"]):
            if session.get(ZoneDevice, assignment["id"]) is None:
                _assign(session, zone_id, assignment, order)
    session.flush()
    session.expire_all()


def _apply_scalars(session: Session, configuration: Json) -> None:
    settings = session.scalars(select(Setting)).one()
    for name, value in configuration["settings"].items():
        setattr(settings, name, value)
    for given in configuration["zones"]:
        zone = session.get(Zone, given["id"])
        assert zone is not None
        zone.operating_mode_id = helpers.operating_mode(session, given["operating_mode"]).id
        for name, value in given.items():
            if name not in NOT_COLUMNS:
                setattr(zone, name, value)


def _fill(session: Session, configuration: Json) -> None:
    for code in ("web", "system", "mqtt"):
        helpers.source(session, code)
    helpers.create_all_command_outcomes(session)
    helpers.create_settings(session)
    default = session.scalars(select(SensorFailureProfile)).one()
    for given in configuration["profiles"]:
        row = default if given["id"] == 1 else SensorFailureProfile(id=given["id"])
        for name, value in given.items():
            if name not in ("id", "curve_points"):
                setattr(row, name, value)
        session.add(row)
        session.flush()
        session.add_all(
            SensorFailureCurvePoint(profile_id=row.id, **p) for p in given["curve_points"])
    for mode in configuration["modes"][1:]:
        assert helpers.create_mode(session, mode["code"], mode["name"]).id == mode["id"]
    session.scalars(select(SetpointMode).where(SetpointMode.id == 1)).one().name = MODES[1][1]
    for code in ("ok", "veraltet", "keine_quelle"):
        helpers.sensor_status_of(session, code)
    for given in configuration["devices"]:
        device = helpers.create_device(session, given["external_id"])
        assert device.id == given["id"]
        device.display_name = given["display_name"]
        session.add_all(
            DeviceCapabilityLink(
                device_id=device.id, capability_id=helpers.capability(session, code).id)
            for code in given["capabilities"])
    for given in configuration["zones"]:
        _add_zone(session, given)
        for order, assignment in enumerate(given["devices"]):
            _assign(session, given["id"], assignment, order)
    _apply_scalars(session, configuration)
    session.commit()


class House:
    """A crude room: warms up at times, cools down, loses heat through an open window."""

    def __init__(self, rng: random.Random, focus: str) -> None:
        self.focus = focus
        self.rng = rng
        self.values = {d: rng.uniform(17, 22) for d in [*SENSORS, *VALVES, MIXED]}
        self.values[OUTDOOR] = rng.uniform(-8, 14)
        self.trend = 0.0
        self.silent: set[int] = set()
        self.closed = dict.fromkeys(CONTACTS, True)

    def messages(self, at: datetime) -> list[Json]:
        rng = self.rng
        if rng.random() < 0.05:
            self.trend = rng.choice([0, 0, 0.02, 0.05, -0.03, -0.25])
        if self.focus == "pi":
            # Around the setpoints, slowly up and down.
            self.trend = 0.03 if self.values[SENSORS[0]] < 19 else (
                -0.03 if self.values[SENSORS[0]] > 21 else self.trend or 0.03)
        elif self.focus == "window" and rng.random() < 0.15:
            self.trend = rng.choice([0, 0, 0, -0.3, 0.3])
        if rng.random() < 0.02:
            everything = [*self.values, *CONTACTS]
            self.silent = set(rng.choice([[], [], rng.sample(everything, 5), everything]))
        if rng.random() < 0.02:
            contact = rng.choice(CONTACTS)
            self.closed[contact] = not self.closed[contact]
        result = []
        for device in self.values:
            self.values[device] += self.trend + rng.uniform(-0.03, 0.03)
            if device in self.silent or rng.random() < 0.3:
                continue
            value: Any = round(self.values[device], rng.choice([1, 2, 2, 4]))
            if rng.random() < 0.01:
                value = rng.choice(["unavailable", None, True])
            name = "local_temperature" if device in (*VALVES, MIXED) else "temperature"
            payload = {name: value, "linkquality": 80}
            if rng.random() < 0.2:
                payload["last_seen"] = _stamp(rng, at)
            result.append(self.message(device, payload))
        for contact, closed in self.closed.items():
            if contact not in self.silent and rng.random() < 0.4:
                result.append(self.message(contact, {"contact": closed}))
        if rng.random() < 0.02:
            result.append({"type": "mqtt", "topic": f"{BASE_TOPIC}/bridge/state", "payload": "{}"})
        rng.shuffle(result)
        return result

    @staticmethod
    def message(device: int, payload: Json) -> Json:
        return {"type": "mqtt", "topic": f"{BASE_TOPIC}/dev-{device}",
                "payload": json.dumps(payload)}


def _something_else(rng: random.Random, configuration: Json, at: datetime) -> Json | None:
    zone = rng.choice(configuration["zones"])
    zone_id = zone["id"]
    kind = rng.choice([
        "override", "override", "cancel_override", "vacation", "cancel_vacation", "pi_request",
        "device_command", "device_command", "device_command", "relay_confirmed",
        "relay_confirmed", "restart", "restart", "restart", "configuration", "configuration",
        "retention", "removal",
    ])
    event: Json = {"type": kind}
    if kind == "override":
        ends = rng.choice([None, at + rng.randrange(-5, 90) * MINUTE])
        event |= {"zone_id": zone_id, "ends_at": ends}
        if rng.random() < 0.6:
            event["temperature_c"] = rng.choice(
                [number(rng, 5, 28, 1), number(rng, 5, 28, 1), D("21"), D("21.00"), D("35.1"),
                 D("-20.1"), D("2E+1")])
        else:
            event["setpoint_mode_id"] = rng.choice(list(MODES))
    elif kind == "cancel_override":
        event["zone_id"] = zone_id
    elif kind == "vacation":
        first = at.date() + timedelta(days=rng.randrange(-1, 2))
        event |= {"start_date": first, "end_date": first + timedelta(days=rng.randrange(-1, 3)),
                  "setback_temperature_c": rng.choice([D("5.0"), D("16.5"), D("17"), D("40")])}
    elif kind == "pi_request":
        event |= {"zone_id": zone_id,
                  "integral": rng.choice([None, D("0"), D("1.5"), number(rng, 0, 1, 8)])}
    elif kind == "device_command":
        if rng.random() < 0.5:
            command, payload = "switch", rng.choice([
                '{"state": "ON"}', '{"state": "OFF"}', '{"togglex": {"onoff": 1, "channel": 0}}',
                '{"togglex": {"onoff": 0}}', '{"state": "TOGGLE"}', "ON", "[]"])
        else:
            command, payload = "setpoint", rng.choice([
                '{"remote_temperature": 20.5}', '{"external_temperature_input": 19}',
                '{"occupied_heating_setpoint": 21}'])
        device = rng.choice([*RELAYS, *RELAYS, *VALVES, *VALVES, MIXED])
        event |= {"device_id": device, "command": command, "payload": payload,
                  "outcome": rng.choice(["executed", "executed", "failed", "suppressed"])}
    elif kind == "relay_confirmed":
        actuators = [d["id"] for d in zone["devices"] if d["role"] == "actuator"]
        if not actuators:
            return None
        event |= {"zone_id": zone_id, "zone_device_id": rng.choice(actuators),
                  "state": rng.choice([True, False, None])}
    elif kind == "configuration":
        changed = copy.deepcopy(configuration)
        target = next(z for z in changed["zones"] if z["id"] == zone_id)
        name = rng.choice(["control_armed", "control_armed", "sensor_failure_enabled",
                           "pi_enabled", "operating_mode", "window_temp_drop_detection_enabled"])
        if name == "operating_mode":
            target[name] = rng.choice(["auto", "off"])
        else:
            owner = changed["settings"] if name == "control_armed" else target
            owner[name] = not owner[name]
        event["configuration"] = changed
    elif kind == "removal":
        changed = copy.deepcopy(configuration)
        target = next(z for z in changed["zones"] if z["id"] == zone_id)
        if target["devices"] and rng.random() < 0.7:
            target["devices"].remove(rng.choice(target["devices"]))
        elif len(changed["zones"]) > 1:
            changed["zones"].remove(target)
        else:
            return None
        return {"type": "configuration", "configuration": changed}
    return event


def _rows(session: Session, model: Any, after: int | None = None) -> list[Json]:
    statement = select(model).order_by(*model.__table__.primary_key.columns)
    if after is not None:
        statement = statement.where(model.id > after)
    columns = [c.key for c in model.__table__.columns]
    return [{c: getattr(row, c) for c in columns} for row in session.scalars(statement)]


def _attempt(session: Session, event: Json, at: datetime) -> Json | None:
    """Applies an event of the interface. The answer is the rejection, if any."""
    kind = event["type"]
    zone = session.get(Zone, event["zone_id"]) if "zone_id" in event else None
    try:
        if kind == "override":
            assert zone is not None
            if "temperature_c" in event:
                entry = schedule.create_override(
                    session, zone, event["temperature_c"], event["ends_at"], now=at)
            else:
                entry = ZoneOverride(
                    zone_id=zone.id, setpoint_mode_id=event["setpoint_mode_id"], starts_at=at,
                    ends_at=event["ends_at"], source_id=helpers.source(session).id)
                session.add(entry)
            entry.created_at = at  # otherwise the real clock
        elif kind == "cancel_override":
            assert zone is not None
            schedule.cancel_override(session, zone, now=at)
        elif kind == "vacation":
            timezone = session.scalars(select(Setting.timezone)).one()
            vacation = schedule.create_vacation(
                session, start_date=event["start_date"], end_date=event["end_date"],
                setback_temperature_c=event["setback_temperature_c"], timezone_name=timezone,
                now=at)
            vacation.created_at = at
        elif kind == "cancel_vacation":
            schedule.cancel_vacation(session, now=at)
        elif kind == "pi_request":
            value = event["integral"]
            reason = "manuell_reset" if value is None else "manuell_gesetzt"
            integral = D(0) if value is None else pi_intervention.check_value(value)
            session.add(PiManualRequest(
                zone_id=event["zone_id"], reason=reason, integral=integral, requested_at=at))
    except (DomainError, schedule.ScheduleError) as error:
        session.rollback()
        return {"field": error.field, "notice": error.notice}
    except pi_intervention.PiInterventionError as error:
        session.rollback()
        return {"field": error.field, "notice": error.message}
    return None


def _apply(session: Session, event: Json, at: datetime) -> None:
    kind = event["type"]
    if kind == "mqtt":
        ingest.process_message(session, event["topic"], event["payload"].encode(),
                               base=BASE_TOPIC, received_at=at)
    elif kind == "device_command":
        session.add(DeviceCommand(
            sent_at=at, source_id=helpers.source(session, "system").id, zone_name="",
            device_id=event["device_id"], device_name="", command=event["command"],
            payload=event["payload"],
            outcome_id=helpers.command_outcome(session, event["outcome"]).id))
    elif kind == "relay_confirmed":
        _confirm_relay(session, event)
    elif kind == "configuration":
        _apply_membership(session, event["configuration"])
        _apply_scalars(session, event["configuration"])
    elif kind == "retention":
        retention.delete_old_measurements(session, at)
        retention.delete_old_shadow_decisions(session, at)
        retention.delete_old_sensor_failure_source_comparisons(session, at)
        retention.delete_old_device_commands(session, at)


def _confirm_relay(session: Session, event: Json) -> None:
    """What the armed publisher writes after a relay took a command of emergency operation."""
    zone = session.get(Zone, event["zone_id"])
    failure = session.get(ZoneSensorFailureState, event["zone_id"])
    row = session.get(ActuatorEmergencyState, event["zone_device_id"])
    if zone is None or failure is None or row is None:
        return
    switches = [
        assignment.id
        for assignment, _device, kind in shadow_run.zone_actuator_assignments(session, zone)
        if kind == shadow_run.emergency_actuator_plan.KIND_SWITCH
    ]
    if row.zone_device_id in switches and failure.stage in emergency_operation.EMERGENCY_STAGES:
        row.armed_episode_id = row.episode_id
        row.last_successful_command_state = event["state"]


def _publisher_cleanup(session: Session, at: datetime) -> None:
    """The publisher runs after every cycle and drops what it noted once an emergency ended."""
    for failure in session.scalars(select(ZoneSensorFailureState)).all():
        if failure.stage in emergency_operation.EMERGENCY_STAGES:
            continue
        zone = session.get(Zone, failure.zone_id)
        assert zone is not None
        asyncio.run(publishing._send_emergency_actuators(
            session, None, publishing.PublicationState(), BASE_TOPIC, zone, failure, None, at,
            "system", None, None, False, [], None))  # type: ignore[arg-type]


LOGS = {
    "decisions": ShadowDecision, "actuator_intents": ActuatorDecision,
    "source_comparisons": SensorFailureSourceComparison, "audit": AuditEvent,
}


class Recorder:
    """An installation in the database; every event given to it is recorded with what it did."""

    def __init__(self, at: datetime, configuration: Json) -> None:
        self.engine = create_engine("sqlite://", poolclass=StaticPool)
        # Removing a zone or an assignment has to take its rows with it.
        listen(self.engine, "connect",
               lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        _fill(self.session, configuration)
        self.configuration = configuration
        self.given: list[Json] = [
            {"at": at, "type": "configuration", "configuration": configuration}]
        self.steps: list[Json] = []
        self.seen = dict.fromkeys(LOGS, 0)
        # When an override or a vacation begins or ends.
        self.limits: list[datetime] = []

    def record(self, at: datetime, event: Json) -> Json:
        self.given.append({"at": at, **event})
        session, kind = self.session, event["type"]
        step: Json = {}
        failed: list[None] = []
        if kind == "configuration":
            self.configuration = event["configuration"]
        if kind == "restart":
            session.close()
            self.session = session = Session(self.engine)
        elif kind == "cycle":
            forecast = event.get("forecast")
            ingest.advance_zone_state(session, at)
            shadow_run.cycle(
                session, at,
                None if forecast is None else [
                    HourlyForecast(p["time"], None, D(900), p["direct_radiation_w_m2"])
                    for p in forecast],
                on_zone_failure=lambda: failed.append(None))
            _publisher_cleanup(session, at)
        elif (rejection := _attempt(session, event, at)) is not None:
            step["rejected"] = rejection
        else:
            _apply(session, event, at)
        session.commit()
        if kind in ("retention", "configuration"):
            # SQLite gives the ids of the deleted newest rows away again.
            for name, model in LOGS.items():
                self.seen[name] = session.scalar(select(func.max(model.id))) or 0
        if kind in ("override", "cancel_override", "vacation", "cancel_vacation"):
            step["overrides"] = _rows(session, ZoneOverride)
            step["vacations"] = _rows(session, Vacation)
            self.limits = [row[name] for row in [*step["overrides"], *step["vacations"]]
                           for name in ("starts_at", "ends_at") if row[name] is not None]
        if kind == "cycle":
            step["failed_zones"] = len(failed)
            for name, model in LOGS.items():
                step[name] = _rows(session, model, self.seen[name])
                if step[name]:
                    self.seen[name] = step[name][-1]["id"]
            step["audit"] = [
                {"summary": r["summary"], "detail": r["detail"]} for r in step["audit"]
                if r["action"] == "pi.integral_dropped"]
            step["episodes"] = _rows(session, SensorFailureEpisode)
            codes = {s.id: s.code for s in session.scalars(select(SensorStatus))}
            step["zone_state"] = [
                {**row, "sensor_status": codes[row["sensor_status_id"]]}
                for row in _rows(session, ZoneState)]
            step["sensor_failure"] = _rows(session, ZoneSensorFailureState)
            step["actuators"] = _rows(session, ActuatorEmergencyState)
        self.steps.append(plain(step))
        return step

    def case(self) -> Json:
        self.session.close()
        self.engine.dispose()
        return {"kind": "run", "input": self.given, "expected": self.steps}


def _boundaries(configuration: Json, event: Json, at: datetime) -> list[datetime]:
    """The moments at which this event makes a rule change its mind."""
    settings, kind = configuration["settings"], event["type"]
    seconds: list[int] = []
    if kind == "mqtt":
        seconds = [settings["default_sensor_timeout_seconds"]]
    elif kind == "device_command":
        seconds = [int(ECHO_INDEPENDENCE_DELAY.total_seconds()),
                   settings["default_min_on_seconds"], settings["default_min_off_seconds"]]
    elif kind == "cycle":
        seconds = [
            settings["window_temp_drop_heating_off_minutes"] * 60,
            settings["window_temp_drop_max_suspected_minutes"] * 60,
            settings["default_window_resume_delay_seconds"],
            settings["shadow_interval_seconds"] * 2,
            max(settings["shadow_interval_seconds"] * 5, 300),
        ]
    return [at + timedelta(seconds=s) for s in seconds if s > 0]


def run_case(seed: int, rounds: int = 150, timezone: str | None = None) -> Json:
    rng = random.Random(seed)  # noqa: S311 - deterministic sample, not a secret
    timezone = timezone or rng.choice(TIME_ZONES)
    at = near_clock_change(rng, timezone, 2024, 2032) if rng.random() < 0.5 else moment(rng)
    configuration = installation(rng, at, timezone)
    focus = ["any", "any", "pi", "window"][seed % 4]
    focus_on(focus, rng, configuration)
    recorder = Recorder(at, configuration)
    house = House(rng, focus)
    marks: list[datetime] = []

    for _ in range(rounds):
        configuration = recorder.configuration
        pending = house.messages(at)
        if rng.random() < (0.35 if focus == "any" else 0.05):
            pending.append(_something_else(rng, configuration, at) or {"type": "restart"})
        cycle: Json = {"type": "cycle"}
        if rng.random() < 0.3:
            cycle["forecast"] = [
                {"time": at.replace(minute=0, second=0, microsecond=0) + timedelta(hours=h),
                 "direct_radiation_w_m2": rng.choice([None, D("119.9"), D(120), D(400)])}
                for h in range(rng.randrange(0, 8))]
        # Exactly on a boundary: the whole round then happens at that very moment.
        exact = False
        soon = [m for m in marks if at < m < at + timedelta(hours=3)]
        if soon and rng.random() < 0.15:
            at, exact = rng.choice([min(soon), rng.choice(soon)]), True
        for event in [*pending, cycle]:
            soon = [limit for limit in recorder.limits if at < limit < at + timedelta(hours=3)]
            if event is cycle and soon and rng.random() < 0.3:
                at = min(soon)  # exactly when an override or a vacation begins or ends
            elif not exact and rng.random() < 0.9:
                at += timedelta(microseconds=rng.randrange(0, 200_000))
            its_time = at
            if event["type"] == "device_command" and rng.random() < 0.2:
                # From a clock that runs ahead, or reported late.
                its_time += timedelta(seconds=rng.choice([1, 120, 3600, -600, -90_000]))
            recorder.record(its_time, event)
            if rng.random() < (0.3 if event["type"] == "device_command" else 0.03):
                marks += _boundaries(recorder.configuration, event, its_time)
        marks = [m for m in marks if m > at][-40:]
        interval = recorder.configuration["settings"]["shadow_interval_seconds"]
        usual = [interval] * (40 if focus == "any" else 400)
        at += timedelta(seconds=rng.choice(
            [*usual, 20, 300, 300, 1900, 7200, 90_000, 200_000, -600]))
    return {"seed": seed, **recorder.case()}


def build() -> dict[str, str]:
    """The recorded sample: what the hand-written cases and scenarios do not reach."""
    rng = random.Random(1)  # noqa: S311 - deterministic sample, not a secret
    # Only past years: a new release of the time zone data must not change a recorded case.
    drawn = [schedule_case(rng, last_year=2023) for _ in range(120)]
    drawn += [rule(rng) for rule, count in ((emergency_case, 8), (outdoor_case, 40),
                                            (payload_case, 120)) for _ in range(count)]
    drawn.append(run_case(SAMPLE_SEED, rounds=40, timezone="Europe/Berlin"))
    sources = ["thermoctl/domain/schedule.py", "thermoctl/domain/time.py",
               "thermoctl/domain/emergency_cycle.py", "thermoctl/domain/pi_feedforward.py",
               "thermoctl/domain/reading.py", "thermoctl/services/ingest.py",
               "thermoctl/services/shadow_run.py"]
    return case_file("control/random.json", sources, [
        case(f"{c['kind']}-{i}", c["input"], c["expected"]) for i, c in enumerate(drawn)])


def write_part(target: Path, part: int, jobs: int, runs: int, seed: int, scale: float) -> None:
    logging.disable(logging.CRITICAL)
    with (target / f"cases-{part}.jsonl").open("w", encoding="utf-8") as file:
        def write(case: Json) -> None:
            file.write(json.dumps(plain(case), ensure_ascii=False, separators=(",", ":")) + "\n")

        for rule, count in RULES.items():
            rng = random.Random(f"{seed}-{part}-{rule.__name__}")  # noqa: S311 - not a secret
            for _ in range(int(count * scale) // jobs):
                write(rule(rng))
        for index in range(part, runs, jobs):
            write(run_case(seed * 100_000 + index))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path, help="new or empty directory for the cases")
    parser.add_argument("--runs", type=int, default=60, help="simulated installations")
    parser.add_argument("--scale", type=float, default=1.0, help="factor on the single rules")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--seed", type=int, default=1)
    arguments = parser.parse_args()
    target: Path = arguments.target
    target.mkdir(parents=True, exist_ok=True)
    if any(target.iterdir()):
        parser.error(f"{target} is not empty")
    with ProcessPoolExecutor(arguments.jobs) as pool:
        parts = [
            pool.submit(write_part, target, part, arguments.jobs, arguments.runs, arguments.seed,
                        arguments.scale)
            for part in range(arguments.jobs)
        ]
        for part in parts:
            part.result()


if __name__ == "__main__":
    main()
