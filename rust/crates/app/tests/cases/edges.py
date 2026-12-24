"""Three edges the random comparison rarely or never reaches, in Python and in Rust.

    python crates/app/tests/cases/edges.py --rust target/debug/examples/cycle_once [--url ...]

A button press arriving twice, a temporary setpoint beside an absence's override, and cancelled
overrides, absences and vacations. Each states what must hold and compares the two databases.
"""

# A test program of our own on seeded data.
# ruff: noqa: S603, S608

import argparse
import asyncio
import json
import os
import subprocess
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cycle  # noqa: E402
import process  # noqa: E402

from thermoctl.db.engine import session_factory, session_scope  # noqa: E402
from thermoctl.db.models.absence import Absence  # noqa: E402
from thermoctl.db.models.device import (  # noqa: E402
    ControllerBinding,
    Device,
    ZoneDevice,
)
from thermoctl.db.models.lookup import (  # noqa: E402
    ActorSource,
    ControllerCommand,
    DeviceRole,
    Integration,
)
from thermoctl.db.models.override import ZoneOverride  # noqa: E402
from thermoctl.db.models.state import ShadowDecision  # noqa: E402
from thermoctl.db.models.vacation import Vacation  # noqa: E402
from thermoctl.db.models.zone import Zone, ZoneSetpoint  # noqa: E402
from thermoctl.services import publishing  # noqa: E402

NOW = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
HOUR = timedelta(hours=1)


def panel(session):
    device = Device(integration_id=cycle.by_code(session, Integration)["zigbee2mqtt"],
                    external_id="panel", display_name="panel")
    session.add(device)
    session.flush()
    session.add(ZoneDevice(zone_id=session.scalars(select(Zone.id)).one(), device_id=device.id,
                           device_role_id=cycle.by_code(session, DeviceRole)["controller"]))
    session.add(ControllerBinding(device_id=device.id, action_code="up", step_k=Decimal("0.5"),
                                  command_id=cycle.by_code(session, ControllerCommand)
                                  ["setpoint_up"]))


def override(session, temperature, **more):
    session.add(ZoneOverride(
        zone_id=session.scalars(select(Zone.id)).one(), temperature_c=Decimal(temperature),
        starts_at=NOW - HOUR, ends_at=NOW + HOUR, created_at=NOW - HOUR,
        source_id=cycle.by_code(session, ActorSource)["web"], **more))


def absence(session, temperature, cancelled=None):
    row = Absence(source_id=cycle.by_code(session, ActorSource)["web"], starts_at=NOW - HOUR,
                  ends_at=NOW + HOUR, created_at=NOW - HOUR,
                  setback_temperature_c=Decimal(temperature), cancelled_at=cancelled)
    session.add(row)
    session.flush()
    return row.id


def pressed_twice(session):
    panel(session)
    body = json.dumps({"action": "up", "last_seen": NOW.isoformat() + "Z"})
    return [["zigbee2mqtt/panel", body]] * 2


def pressed_twice_holds(session):
    values = [str(r.temperature_c) for r in session.scalars(select(ZoneSetpoint))]
    return values == ["21.5"], values


def temporary(session):
    override(session, "8.0", absence_id=absence(session, "8.0"))
    override(session, "19.0")
    zone = session.scalars(select(Zone.id)).one()
    return [[f"thermoctl/zones/{zone}/command/temporary_setpoint", "22"]]


def temporary_holds(session):
    rows = session.scalars(select(ZoneOverride).order_by(ZoneOverride.id)).all()
    state = [(str(r.temperature_c), r.cancelled_at is None) for r in rows]
    return [open_ for _, open_ in state] == [True, False, True], state


def cancelled(session):
    override(session, "25.0", cancelled_at=NOW - HOUR)
    override(session, "26.0", absence_id=absence(session, "26.0", NOW - HOUR),
             cancelled_at=NOW - HOUR)
    session.add(Vacation(source_id=cycle.by_code(session, ActorSource)["web"],
                         starts_at=NOW - HOUR, ends_at=NOW + HOUR, created_at=NOW - HOUR,
                         setback_temperature_c=Decimal("5.0"), cancelled_at=NOW - HOUR))
    return []


def cancelled_holds(session):
    setpoints = [str(r.setpoint_c) for r in session.scalars(select(ShadowDecision))]
    return setpoints == ["21.00"], setpoints


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rust", required=True)
    parser.add_argument("--url")
    arguments = parser.parse_args()
    directory = tempfile.TemporaryDirectory()
    urls = cycle.urls(arguments, directory.name)
    engines = [cycle.engine_for(url) for url in urls]
    factories = [session_factory(engine) for engine in engines]
    failures = 0
    for seed, holds in ((pressed_twice, pressed_twice_holds), (temporary, temporary_holds),
                        (cancelled, cancelled_holds)):
        for engine, factory in zip(engines, factories, strict=True):
            process.install(engine, True)
            with engine.begin() as connection:
                connection.exec_driver_sql(
                    "UPDATE cluster_claim SET holder_id='diff', expires_at='2100-01-01 00:00:00'")
            with engine.begin() as connection:
                stamp = NOW.strftime("%Y-%m-%d %H:%M:%S.%f")
                connection.exec_driver_sql(
                    f"UPDATE measurement SET measured_at='{stamp}', received_at='{stamp}'")
            with session_scope(factory) as session:
                messages = seed(session)
        for topic, payload in messages:
            if not cycle.python_receive(factories[0], topic, payload, NOW):
                sys.exit(f"{seed.__name__}: Python dropped {topic}")
        with session_scope(factories[0]) as session:
            cycle.python_cycle(session, NOW, None)
            asyncio.run(publishing.cycle(session, cycle.Client(), publishing.PublicationState(),
                                         "thermoctl", NOW, meross_switching_allowed=True,
                                         notices=[]))
        request = {"now": NOW.isoformat() + "Z", "reset": True, "forecast": None,
                   "messages": messages}
        done = subprocess.run([arguments.rust], input=json.dumps(request) + "\n",
                              capture_output=True, text=True, timeout=120,
                              env={**os.environ, "THERMOCTL_DATABASE_URL": urls[1]})
        if not any(line.startswith("@ok [0,") for line in done.stdout.splitlines()):
            sys.exit(f"{seed.__name__}: rust {done.stdout[-400:]} {done.stderr[-400:]}")
        problem = cycle.difference(cycle.dump(engines[0]), cycle.dump(engines[1]))
        answers = []
        for factory in factories:
            with session_scope(factory) as session:
                answers.append(holds(session))
        good = not problem and all(ok for ok, _ in answers)
        failures += not good
        print(f"{'ok  ' if good else 'FAIL'} {seed.__name__}: python={answers[0][1]} "
              f"rust={answers[1][1]} {problem or ''}", flush=True)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
