"""Rust, then Python, then Rust again on one database, each killed with SIGKILL while it publishes.

    python crates/app/tests/cases/handover.py --rust target/debug/thermoctl-control [--url ...]

Before each step the room is made warm or cold, so that the instance in charge has to send a
switch command of its own.
"""

# Test programs of our own on the loopback interface.
# ruff: noqa: S603, S608

import argparse
import os
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cycle  # noqa: E402
import process  # noqa: E402


def measure(engine, value):
    with engine.begin() as connection:
        connection.exec_driver_sql(process.warm_statement().replace(" 25.0,", f" {value},"))


class Python(process.Process):
    """The service as it is shipped, with the environment the Rust process gets."""

    def __init__(self, url, broker, name):
        self.health_port = process.free_port()
        env = {k: v for k, v in os.environ.items() if not k.startswith("THERMOCTL_")}
        env |= {
            "THERMOCTL_DATABASE_URL": url, "THERMOCTL_SECRET_KEY": "x" * 48,
            "THERMOCTL_ENV_FILE": "", "THERMOCTL_INSTANCE_ID": name,
            "THERMOCTL_MQTT_ENABLED": "true", "THERMOCTL_MQTT_HOST": "127.0.0.1",
            "THERMOCTL_MQTT_PORT": str(broker.port), "THERMOCTL_MQTT_CLIENT_ID": name,
        }
        self.log = tempfile.TemporaryFile(mode="w+")
        self.process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "thermoctl.app:create_app", "--factory",
             "--host", "127.0.0.1", "--port", str(process.free_port())],
            env=env, stdout=self.log, stderr=subprocess.STDOUT)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rust", required=True)
    parser.add_argument("--url")
    arguments = parser.parse_args()
    directory = tempfile.TemporaryDirectory()
    _, url = cycle.urls(arguments, directory.name)
    engine = cycle.engine_for(url)
    process.install(engine, True)
    broker = process.Broker()
    steps = [("rust-1", None, '"ON"'), ("python", 25.0, '"OFF"'), ("rust-2", 17.0, '"ON"')]
    for name, temperature, expected in steps:
        if temperature is not None:
            time.sleep(1.1)  # measurements are ordered by their time
            measure(engine, temperature)
        started = time.monotonic()
        instance = (Python(url, broker, name) if name == "python"
                    else process.Process(arguments.rust, url, broker, name))
        try:
            process.until(lambda: broker.moving(started, client=name), 40,  # noqa: B023
                          f"{name} switches")
            command = broker.moving(started, client=name)[0]
            process.check(expected in command[3], f"{name} sent {command[3]}")
            others = [m for m in broker.moving(started) if m[1] != name]
            process.check(not others, f"somebody else switched: {others}")
            process.check(process.holder(engine) == name, f"lead is {process.holder(engine)}")
            # Killed as soon as the next cycle starts to publish.
            seen = len(broker.published)
            process.until(lambda: len(broker.published) > seen, 20,  # noqa: B023
                          f"{name} publishes again")
            instance.process.kill()
            instance.process.wait()
            errors = [line for line in instance.lines()
                      if '"ERROR"' in line or " ERROR " in line or "Traceback" in line]
            process.check(not errors, f"{name} logged: {errors[:2]}")
            print(f"ok   {name}: took over after {command[0] - started:.1f} s, sent {expected}, "
                  f"killed at {datetime.now(UTC):%H:%M:%S}", flush=True)
        except AssertionError as error:
            print(f"FAIL {name}: {error}\n     " + "\n     ".join(instance.lines()[-8:]))
            sys.exit(1)
        finally:
            if instance.process.poll() is None:
                instance.process.kill()


if __name__ == "__main__":
    main()
