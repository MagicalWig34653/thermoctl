"""The publisher's own lead check and "armed at start" bolt, each without the other safeguards.

    python crates/app/tests/cases/bolts.py --rust target/debug/examples/bolts_once [--url ...]

The way out records every message. It can take so long for the first one that the lead runs out
while the cycle is still publishing.
"""

# A test program of our own on seeded data.
# ruff: noqa: S603, S608

import argparse
import json
import os
import subprocess
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cycle  # noqa: E402
import process  # noqa: E402

from thermoctl.db.engine import session_factory, session_scope  # noqa: E402
from thermoctl.db.models.device import Device, DeviceProperty  # noqa: E402
from thermoctl.db.models.lookup import Integration  # noqa: E402

RELAY = "zigbee2mqtt/relay/set"
LEAD_SECONDS = 8
STALL_MS = 11_000


def install(engine, meross):
    process.install(engine, True)
    if meross:
        with session_scope(session_factory(engine)) as session:
            device = session.query(Device).filter_by(external_id="relay").one()
            device.integration_id = cycle.by_code(session, Integration)["meross"]
            session.add(DeviceProperty(device_id=device.id, name="channels", value_type="numeric",
                                       is_readable=True, is_writable=False,
                                       last_value_number=Decimal(1)))
    now = "CURRENT_TIMESTAMP" if engine.dialect.name == "sqlite" else "now()"
    later = (f"datetime({now}, '+{LEAD_SECONDS} seconds')" if engine.dialect.name == "sqlite"
             else f"{now} + INTERVAL {LEAD_SECONDS} SECOND")
    with engine.begin() as connection:
        connection.exec_driver_sql(
            f"UPDATE cluster_claim SET holder_id='me', expires_at={later}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rust", required=True)
    parser.add_argument("--url")
    arguments = parser.parse_args()
    directory = tempfile.TemporaryDirectory()
    _, url = cycle.urls(arguments, directory.name)
    engine = cycle.engine_for(url)
    failures = 0
    # name, meross, armed at start, stall, the switch command is expected
    cases = [
        ("zigbee: leading", False, True, 0, True),
        ("zigbee: lead runs out mid-cycle", False, True, STALL_MS, False),
        ("meross: leading and armed at start", True, True, 0, True),
        ("meross: disarmed at start", True, False, 0, False),
        ("meross: lead runs out mid-cycle", True, True, STALL_MS, False),
    ]
    for name, meross, armed, stall, expected in cases:
        install(engine, meross)
        done = subprocess.run(
            [arguments.rust, str(armed).lower(), str(stall)], capture_output=True, text=True,
            timeout=120, env={**os.environ, "THERMOCTL_DATABASE_URL": url})
        answer = [line for line in done.stdout.splitlines() if line.startswith("@")]
        if done.returncode or not answer:
            sys.exit(f"{name}: {done.stdout[-500:]} {done.stderr[-500:]}")
        messages, toggles = json.loads(answer[0][1:])
        switched = bool(toggles) if meross else RELAY in messages
        # Without a single message the cycle never got as far as switching.
        good = switched == expected and len(messages) > 1
        failures += not good
        print(f"{'ok  ' if good else 'FAIL'} {name}: {len(messages)} messages, "
              f"switched={switched}", flush=True)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
