"""Event replays through the real ingest and shadow-run services with a controlled clock."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from typing import Any

from common import case, case_file, plain
from database import empty_database
from sqlalchemy import create_engine, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from tests import helpers
from thermoctl.db.base import Base
from thermoctl.db.models.device import DeviceCapabilityLink, ZoneDevice
from thermoctl.db.models.operations import Setting
from thermoctl.db.models.override import ZoneOverride
from thermoctl.db.models.schedule import SchedulePoint
from thermoctl.db.models.sensor_failure import ActuatorEmergencyState, ZoneSensorFailureState
from thermoctl.db.models.state import ShadowDecision, ZoneState
from thermoctl.db.models.zone import SetpointMode, Zone, ZoneSetpoint
from thermoctl.domain import schedule
from thermoctl.services import ingest, shadow_run

BASE_TOPIC = "zigbee2mqtt"
TEMPERATURES = {"comfort": "21.0", "night": "17.0", "frost": "7.0"}
# ISO weekday, local minute of day, mode
DEFAULT_SCHEDULE = [(day, 0, "comfort") for day in range(1, 8)]
SOURCES = ["thermoctl/services/ingest.py", "thermoctl/services/shadow_run.py"]

Event = dict[str, Any]
# Setup deviations per scenario; everything else is shared.
VARIANTS: dict[str, dict[str, Any]] = {
    "frost_open_window_thermostat": {"thermostat_mode": "self_regulating"},
    "sensor_failure_emergency_operation": {"sensor_failure_enabled": True},
}


def _rows(session: Session, model: Any) -> list[dict[str, Any]]:
    columns = [
        c.key for c in model.__table__.columns if c.key not in ("id", "created_at", "updated_at")
    ]
    order = list(model.__table__.primary_key.columns)
    return [
        plain({key: getattr(row, key) for key in columns})
        for row in session.scalars(select(model).order_by(*order))
    ]


def _setup(session: Session, points: list[tuple[int, int, str]], variant: dict[str, Any]) -> None:
    helpers.create_settings(session)  # hysteresis 0.30, minimum on 300 s; creates mode "frost"
    for code in ("ok", "veraltet", "keine_quelle"):
        helpers.sensor_status_of(session, code)
    for code in ("temperature", "contact", "switch"):
        helpers.capability(session, code)
    zone = helpers.create_zone(session, "living")
    modes = {code: helpers.create_mode(session, code) for code in ("comfort", "night")}
    frost = select(SetpointMode).where(SetpointMode.code == "frost")
    modes["frost"] = session.scalars(frost).one()
    for code, temperature in TEMPERATURES.items():
        session.add(
            ZoneSetpoint(
                zone_id=zone.id, setpoint_mode_id=modes[code].id, temperature_c=D(temperature)
            )
        )
    for weekday, minute, mode in points:
        session.add(
            SchedulePoint(
                zone_id=zone.id,
                weekday=weekday,
                minute_of_day=minute,
                setpoint_mode_id=modes[mode].id,
            )
        )
    sensor = helpers.create_device(session, "sensor-a")
    window = helpers.create_device(session, "window-a")
    valve = helpers.create_device(session, "valve-a")
    helpers.zone_mit_fuehler(session, zone, sensor)
    switch = helpers.capability(session, "switch")
    session.add(DeviceCapabilityLink(device_id=valve.id, capability_id=switch.id))
    for device, role in ((window, "window_contact"), (valve, "actuator")):
        session.add(
            ZoneDevice(
                zone_id=zone.id,
                device_id=device.id,
                device_role_id=helpers.role(session, role).id,
                thermostat_mode=variant.get("thermostat_mode", "controlled")
                if role == "actuator"
                else "controlled",
            )
        )
    zone.sensor_failure_enabled = variant.get("sensor_failure_enabled", False)
    session.commit()


def reading(minute: float, temperature: str) -> Event:
    return _mqtt(minute, "sensor-a", {"temperature": float(temperature)})


def contact(minute: float, closed: bool) -> Event:
    return _mqtt(minute, "window-a", {"contact": closed})


def _mqtt(minute: float, device: str, payload: dict[str, Any]) -> Event:
    return {
        "minute": minute,
        "type": "mqtt",
        "topic": f"{BASE_TOPIC}/{device}",
        "payload": json.dumps(payload),
    }


def cycle(minute: float) -> Event:
    return {"minute": minute, "type": "cycle"}


def _replay(
    url: str,
    start: datetime,
    points: list[tuple[int, int, str]],
    events: list[Event],
    variant: dict[str, Any],
) -> tuple[dict[str, Any], list[Event], list[dict[str, Any]]]:
    engine: Engine = create_engine(url)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    session = Session(engine)
    for code in ("web", "system", "mqtt"):
        helpers.source(session, code)
    _setup(session, points, variant)
    stored = {"settings_row": _rows(session, Setting)[0], "zone_row": _rows(session, Zone)[0]}
    given: list[Event] = []
    steps: list[dict[str, Any]] = []
    seen = 0
    try:
        for event in events:
            at = start + timedelta(minutes=event["minute"])
            recorded = {"at": plain(at), **{k: v for k, v in event.items() if k != "minute"}}
            given.append(recorded)
            zone = session.scalars(select(Zone)).one()
            kind = event["type"]
            if kind == "mqtt":
                ingest.process_message(
                    session,
                    event["topic"],
                    event["payload"].encode(),
                    base=BASE_TOPIC,
                    received_at=at,
                )
            elif kind == "cycle":
                ingest.advance_zone_state(session, at)
                shadow_run.cycle(session, at)
            elif kind == "override":
                ends = at + timedelta(minutes=event["duration_minutes"])
                schedule.create_override(session, zone, D(event["temperature_c"]), ends, now=at)
            elif kind == "cancel_override":
                schedule.cancel_override(session, zone, now=at)
            elif kind == "restart":
                session.close()
                engine.dispose()
                engine = create_engine(url)
                session = Session(engine)
            session.commit()
            if kind != "mqtt" and kind != "restart":
                decisions = _rows(session, ShadowDecision)
                steps.append(
                    {
                        "at": plain(at),
                        "type": kind,
                        "new_decisions": decisions[seen:],
                        "zone_state": _rows(session, ZoneState),
                        "overrides": _rows(session, ZoneOverride),
                        "sensor_failure_state": _rows(session, ZoneSensorFailureState),
                        "actuator_emergency_state": _rows(session, ActuatorEmergencyState),
                    }
                )
                seen = len(decisions)
    finally:
        session.close()
        engine.dispose()
    return stored, given, steps


def _scenarios() -> dict[str, tuple[datetime, list[tuple[int, int, str]], list[Event]]]:
    winter = datetime(2026, 1, 14, 6, 0)

    def every(first: int, last: int, step: int, temperature: str) -> list[Event]:
        return [
            e for m in range(first, last + 1, step) for e in (reading(m, temperature), cycle(m))
        ]

    # 2026-03-29 and 2026-10-25 are Sundays (ISO weekday 7); both switch at 01:00 UTC.
    dst_points = [(6, 0, "night"), (7, 150, "comfort"), (7, 195, "night")]
    override = {"type": "override", "temperature_c": "23.0", "duration_minutes": 30}
    scenarios = {
        "dst_spring": (datetime(2026, 3, 29, 0, 0), dst_points, every(0, 150, 15, "19.0")),
        "dst_autumn": (datetime(2026, 10, 24, 23, 30), dst_points, every(0, 210, 15, "19.0")),
        "clock_jump": (
            winter,
            DEFAULT_SCHEDULE,
            [
                reading(0, "19.0"),
                cycle(0),
                reading(10, "22.0"),
                cycle(10),
                cycle(-50),
                reading(-49, "19.0"),
                cycle(-49),
                cycle(11),
                cycle(370),
                reading(371, "19.0"),
                cycle(371),
            ],
        ),
        "sensor_failure": (
            winter,
            DEFAULT_SCHEDULE,
            [
                reading(0, "19.0"),
                cycle(0),
                cycle(10),
                cycle(30),
                cycle(31),
                cycle(60),
                cycle(180),
                reading(181, "19.0"),
                cycle(181),
                cycle(187),
                reading(188, "22.0"),
                cycle(188),
            ],
        ),
        "frost_open_window": (
            winter,
            DEFAULT_SCHEDULE,
            [
                contact(0, True),
                reading(0, "19.0"),
                cycle(0),
                contact(10, False),
                cycle(10),
                reading(20, "9.0"),
                cycle(20),
                reading(30, "6.0"),
                cycle(30),
                reading(40, "7.2"),
                cycle(40),
                reading(50, "8.0"),
                cycle(50),
                contact(60, True),
                cycle(60),
                cycle(61),
                cycle(70),
            ],
        ),
        "minimum_on_off": (
            winter,
            DEFAULT_SCHEDULE,
            [
                e
                for m in range(0, 21)
                for e in (reading(m, "19.0" if m % 2 == 0 else "22.0"), cycle(m))
            ],
        ),
        "start_without_history": (
            winter,
            DEFAULT_SCHEDULE,
            [
                cycle(0),
                reading(1, "20.9"),
                cycle(1),
                reading(2, "20.6"),
                cycle(2),
                reading(3, "21.4"),
                cycle(3),
            ],
        ),
        "user_override": (
            winter,
            DEFAULT_SCHEDULE,
            [
                *every(0, 0, 1, "21.5"),
                {"minute": 5, **override},
                *every(6, 40, 6, "21.5"),
                {"minute": 45, **override},
                *every(46, 52, 6, "21.5"),
                {"minute": 55, "type": "cancel_override"},
                *every(56, 62, 6, "21.5"),
            ],
        ),
        "restart": (
            winter,
            DEFAULT_SCHEDULE,
            [
                *every(0, 2, 1, "19.0"),
                {"minute": 2.5, "type": "restart"},
                reading(3, "22.0"),
                cycle(3),
                cycle(4),
                {"minute": 4.5, "type": "restart"},
                cycle(6),
                cycle(7),
            ],
        ),
    }
    for base, names in (
        ("frost_open_window", ["frost_open_window_thermostat"]),
        ("sensor_failure", ["sensor_failure_emergency_operation"]),
    ):
        for name in names:
            scenarios[name] = scenarios[base]
    return scenarios


def build() -> dict[str, str]:
    files: dict[str, str] = {}
    with empty_database() as url:
        for name, (start, points, events) in _scenarios().items():
            variant = VARIANTS.get(name, {})
            stored, given, steps = _replay(url, start, points, events, variant)
            setup = {
                **variant,
                **stored,
                "timezone": "Europe/Berlin",
                "zone": "living",
                "base_topic": BASE_TOPIC,
                "hysteresis_k": "0.30",
                "min_on_seconds": 300,
                "setpoints_c": TEMPERATURES,
                "schedule": [
                    {"iso_weekday": d, "local_minute": m, "mode": mode} for d, m, mode in points
                ],
                "devices": {
                    "temperature_sensor": "sensor-a",
                    "window_contact": "window-a",
                    "actuator": "valve-a",
                },
                "start": plain(start.replace(tzinfo=UTC)),
            }
            files.update(
                case_file(
                    f"scenarios/{name}.json",
                    SOURCES,
                    [case(name, {"setup": setup, "events": given}, {"steps": steps})],
                )
            )
    return files
