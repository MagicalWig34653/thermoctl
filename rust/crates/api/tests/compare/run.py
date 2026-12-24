"""The REST interface of Python and Rust, side by side on copies of one database.

Both services get the same requests; status, headers, body and every row of the database must
agree. Run from the repository root with the Python of the development environment:

    python rust/crates/api/tests/compare/run.py --serve rust/target/debug/examples/serve

`--mariadb mysql+pymysql://root:...@127.0.0.1:PORT` compares on MariaDB instead of SQLite;
the databases `rest_seed`, `rest_python` and `rest_rust` of that server are overwritten.
"""

# A test harness: fixed test secret, its own subprocesses, queries over its own table names.
# ruff: noqa: S105, S107, S311, S603, S607, S608
from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import http.client
import json
import os
import random
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, inspect, text

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
SECRET = "compare-only-not-a-secret-0123456789abcdef"
# Python writes its own clock, Rust its own: moments this close count as equal.
TOLERANCE = timedelta(seconds=90)


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


class Server:
    def __init__(
        self,
        command: list[str],
        port: int,
        url: str,
        log: Path,
        extra: dict[str, str] | None = None,
    ) -> None:
        environment = dict(
            os.environ,
            PYTHONPATH=str(ROOT),
            THERMOCTL_SECRET_KEY=SECRET,
            THERMOCTL_DATABASE_URL=url,
            THERMOCTL_INSTANCE_ID="compare",
            **(extra or {}),
        )
        self.port = port
        self.log = log
        with log.open("wb") as output:
            self.process = subprocess.Popen(
                command, cwd=ROOT, env=environment, stdout=output, stderr=output
            )
        deadline = time.monotonic() + 60
        while True:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=1).close()
                return
            except OSError:
                if self.process.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError(f"no server: {log.read_text(errors='replace')}") from None
                time.sleep(0.1)

    def request(
        self, method: str, path: str, body: bytes | None, headers: dict[str, str]
    ) -> tuple[int, dict[str, str], bytes]:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            connection.putrequest(method, path, skip_accept_encoding=True, skip_host=True)
            connection.putheader("Host", "compare.invalid")
            for name, value in headers.items():
                connection.putheader(name, value)
            if body is not None:
                connection.putheader("Content-Length", str(len(body)))
            connection.endheaders(body)
            try:
                response = connection.getresponse()
            except TimeoutError:
                print(f"no answer: {self.process.args[:3]} {method} {path} {body!r}", flush=True)
                raise
            data = response.read()
            found = {name.lower(): value for name, value in response.getheaders()}
            return response.status, found, data
        finally:
            connection.close()

    def stop(self) -> None:
        self.process.send_signal(signal.SIGTERM)
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()


class Databases:
    """A seeded database and two equal copies of it."""

    def __init__(self, directory: Path, mariadb: str | None) -> None:
        self.directory = directory
        self.mariadb = mariadb
        self.tokens_file = directory / "tokens.json"
        if mariadb:
            server = create_engine(mariadb + "/mysql", isolation_level="AUTOCOMMIT")
            with server.connect() as connection:
                for name in ("rest_seed", "rest_python", "rest_rust"):
                    connection.execute(text(f"DROP DATABASE IF EXISTS {name}"))
                    connection.execute(
                        text(f"CREATE DATABASE {name} CHARACTER SET utf8mb4")
                    )
            server.dispose()
            self.seed_url = f"{mariadb}/rest_seed"
            self.urls = (f"{mariadb}/rest_python", f"{mariadb}/rest_rust")
        else:
            self.seed_url = f"sqlite:///{directory}/seed.db"
            self.urls = (f"sqlite:///{directory}/python.db", f"sqlite:///{directory}/rust.db")
        self.seed()
        self.tokens: dict[str, str] = json.loads(self.tokens_file.read_text())
        self.engines = [create_engine(url) for url in self.urls]
        inspector = inspect(self.engines[0])
        self.tables = {
            table: [column["name"] for column in inspector.get_columns(table)]
            for table in inspector.get_table_names()
        }

    def seed(self) -> None:
        environment = dict(
            os.environ,
            PYTHONPATH=str(ROOT),
            THERMOCTL_SECRET_KEY=SECRET,
            THERMOCTL_DATABASE_URL=self.seed_url,
        )
        for command in (
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            [sys.executable, str(HERE / "seed.py"), self.seed_url, str(self.tokens_file)],
        ):
            finished = subprocess.run(
                command, cwd=ROOT, env=environment, capture_output=True, text=True
            )
            if finished.returncode:
                raise RuntimeError(finished.stderr[-4000:])
        self.reset()

    def reset(self) -> None:
        if not self.mariadb:
            # The backup API, not a file copy: the servers keep their connections open.
            with contextlib.closing(sqlite3.connect(self.directory / "seed.db")) as seeded:
                for name in ("python.db", "rust.db"):
                    with contextlib.closing(sqlite3.connect(self.directory / name)) as copy:
                        seeded.backup(copy)
            return
        from sqlalchemy.engine import make_url

        url = make_url(self.mariadb)
        options = [f"-h{url.host}", f"-P{url.port}", f"-u{url.username}"]
        environment = dict(os.environ, MYSQL_PWD=url.password or "")
        dump = subprocess.run(
            ["mariadb-dump", *options, "rest_seed"],
            check=True,
            capture_output=True,
            env=environment,
        ).stdout
        for name in ("rest_python", "rest_rust"):
            subprocess.run(["mariadb", *options, name], input=dump, check=True, env=environment)

    def change(self, statement: str, **values: Any) -> None:
        """The same direct write to both copies: a situation no request produces."""
        for engine in self.engines:
            with engine.begin() as connection:
                connection.execute(text(statement), values)

    def snapshot(self, side: int) -> dict[str, list[tuple[Any, ...]]]:
        rows: dict[str, list[tuple[Any, ...]]] = {}
        with self.engines[side].connect() as connection:
            for table, columns in self.tables.items():
                names = ", ".join(f"`{column}`" for column in columns)
                order = ", ".join(str(index + 1) for index in range(len(columns)))
                if "id" in columns:
                    order = "`id`"
                found = connection.execute(text(f"SELECT {names} FROM `{table}` ORDER BY {order}"))
                rows[table] = [tuple(row) for row in found]
        return rows


def moment(value: str) -> datetime | None:
    if len(value) < 19 or value[4:5] != "-" or value[10:11] not in ("T", " "):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def same(python: Any, rust: Any) -> bool:
    """Equal, with moments of the two runs allowed to differ by the time between them."""
    if type(python) is not type(rust):
        return False
    if isinstance(python, dict):
        return python.keys() == rust.keys() and all(same(python[k], rust[k]) for k in python)
    if isinstance(python, list | tuple):
        return len(python) == len(rust) and all(map(same, python, rust, strict=True))
    if isinstance(python, datetime):
        return abs(python - rust) <= TOLERANCE
    if isinstance(python, str) and python != rust:
        left, right = moment(python), moment(rust)
        if left is None or right is None:
            return False
        shape = (len(python) > 19 and python[19] == ".", python.endswith("Z"))
        other = (len(rust) > 19 and rust[19] == ".", rust.endswith("Z"))
        return shape[1] == other[1] and abs(left - right) <= TOLERANCE
    return bool(python == rust)


class Comparison:
    def __init__(self, databases: Databases, serve: Path, sending: bool = False) -> None:
        self.databases = databases
        self.count = 0
        self.statuses: dict[int, int] = {}
        self.differences: list[str] = []
        directory = databases.directory
        ports = (free_port(), free_port())
        self.python = Server(
            [
                sys.executable, "-m", "uvicorn", "thermoctl.app:create_app", "--factory",
                "--port", str(ports[0]), "--log-level", "critical",
            ],
            ports[0],
            databases.urls[0],
            directory / "python.log",
        )
        _, _, health = self.python.request("GET", "/healthz", None, {})
        version = json.loads(health)["version"]
        self.rust = Server(
            [str(serve.resolve()), str(ports[1]), version],
            ports[1],
            databases.urls[1],
            directory / "rust.log",
            {"SERVE_SENDING_ALLOWED": "1"} if sending else None,
        )

    def stop(self) -> None:
        self.python.stop()
        self.rust.stop()

    def headers(self, token: str | None, content_type: str | None) -> dict[str, str]:
        headers = {"X-Request-ID": "compare-1"}
        if token is not None:
            plain = self.databases.tokens.get(token)
            headers["Authorization"] = f"Bearer {plain}" if plain else token
        if content_type is not None:
            headers["Content-Type"] = content_type
        return headers

    def send(
        self,
        method: str,
        path: str,
        body: Any = None,
        token: str | None = "admin",
        content_type: str | None = "application/json",
        rows: bool = True,
    ) -> int:
        if body is not None and not isinstance(body, bytes):
            body = json.dumps(body).encode() if not isinstance(body, str) else body.encode()
        headers = self.headers(token, content_type if body is not None else None)
        answers = [
            server.request(method, path, body, headers) for server in (self.python, self.rust)
        ]
        self.count += 1
        self.statuses[answers[0][0]] = self.statuses.get(answers[0][0], 0) + 1
        label = f"{method} {path} [{token}] {body[:300] if body else ''}"
        problems = []
        (status, found, data), (rust_status, rust_found, rust_data) = answers
        if status != rust_status:
            problems.append(f"status {status} != {rust_status}: {data[:400]} / {rust_data[:400]}")
        for name in ("content-type", "allow", "location", "x-request-id", "www-authenticate"):
            if found.get(name) != rust_found.get(name):
                problems.append(f"header {name}: {found.get(name)} != {rust_found.get(name)}")
        if status == rust_status and method != "HEAD":
            if found.get("content-type") == "application/json":
                if not same(json.loads(data), json.loads(rust_data)):
                    problems.append(f"body {data[:600]} != {rust_data[:600]}")
            elif data != rust_data:
                problems.append(f"body {data[:200]} != {rust_data[:200]}")
        if rows:
            left, right = self.databases.snapshot(0), self.databases.snapshot(1)
            for table in left:
                if not same(left[table], right[table]):
                    only_left = [row for row in left[table] if row not in right[table]]
                    only_right = [row for row in right[table] if row not in left[table]]
                    problems.append(f"table {table}: {only_left[-3:]} != {only_right[-3:]}")
        if problems:
            self.differences.append(label + "\n    " + "\n    ".join(problems))
        return status

    def restart_from_seed(self) -> None:
        for engine in self.databases.engines:
            engine.dispose()
        self.databases.reset()


ZONE = {"name": "neu", "display_name": "Neu", "operating_mode_id": 1}
POINT = {"weekday": 2, "minute_of_day": 600, "mode_id": 1}
OVERRIDE = {"temperature_c": "21.5"}
PARAMETER_NAMES = [
    "hysteresis_k", "min_on_seconds", "min_off_seconds", "sensor_timeout_seconds",
    "temperature_offset_k", "window_resume_delay_seconds", "solar_setback_max_k",
    "valve_protection_enabled", "valve_protection_interval_days",
    "valve_protection_duration_minutes", "pi_enabled", "pi_gain_per_k",
    "pi_integral_time_minutes", "pi_min_on_seconds", "pi_min_off_seconds",
    "pi_surplus_decay_factor", "pi_integral_separation_k", "pi_feedforward_enabled",
    "pi_pulse_guard_enabled", "pi_feedforward_gain", "pi_feedforward_smoothing_hours",
]
PARAMETERS = {
    "hysteresis_k": "0.5", "min_on_seconds": 600, "min_off_seconds": None,
    "sensor_timeout_seconds": 900, "temperature_offset_k": "-0.5",
    "window_resume_delay_seconds": 0, "solar_setback_max_k": "1.5",
    "valve_protection_enabled": True, "valve_protection_interval_days": 14,
    "valve_protection_duration_minutes": 20, "pi_enabled": False, "pi_gain_per_k": "0.50",
    "pi_integral_time_minutes": 240, "pi_min_on_seconds": 90, "pi_min_off_seconds": 120,
    "pi_surplus_decay_factor": "0.50", "pi_integral_separation_k": "0.5",
    "pi_feedforward_enabled": True, "pi_pulse_guard_enabled": True,
    "pi_feedforward_gain": "0.030", "pi_feedforward_smoothing_hours": 6,
}
ARM = {"armed": True, "reason": "compared"}
CONTROL = {
    "timezone": "Europe/Berlin", "polling_interval_seconds": 30,
    "shadow_interval_seconds": 60, "default_hysteresis_k": "0.3",
    "default_min_on_seconds": 300, "default_min_off_seconds": 300,
    "default_sensor_timeout_seconds": 1800, "default_window_resume_delay_seconds": 120,
    "stuck_reading_hours": 12, "measurement_retention_days": 30,
    "shadow_decision_retention_days": 365, "command_log_retention_days": 1095,
    "command_log_max_mb": 2048, "session_lifetime_seconds": 1209600,
    "default_solar_setback_max_k": "2", "solar_setback_lookahead_hours": 3,
    "assumed_relay_lifetime_operations": 500000,
}
LOCATION = {"enabled": True, "latitude": "12.5", "longitude": "-45,25"}
CURVE = [
    {"outdoor_c": "-5", "on_seconds": 900, "off_seconds": 900},
    {"outdoor_c": "15.00", "on_seconds": 0, "off_seconds": 1800},
    {"outdoor_c": 5, "on_seconds": 600, "off_seconds": 1200},
]
FAILURE_DEFAULTS = {
    "profile_name": "Winter", "fixed_on_seconds": 900, "fixed_off_seconds": 1800,
    "recovery_seconds": 600, "recovery_samples": 3, "warm_restart_hysteresis_k": "0.5",
    "curve_points": CURVE, "emergency_setpoint_c": "18.5",
}
ZONE_FAILURE: dict[str, Any] = {
    "enabled": True, "profile_id": 1, "emergency_setpoint_c": "17.5",
    "backup_offsets": {"2": "-1.5"},
}

# Around every bound and step of the parameters.
EDGES: list[Any] = [
    0, 1, "0.00009", "0.0001", "0.00015", "0.3", "0.30000", "5.0", "5.0001", 29, 30, 30.7,
    59, 60, 90, 100, 150, 300, 330, 720, 750, 3600, 3650, 3651, 7200, 7201, 86400, 86401,
    5256000, 5256001, "-10.0", "-10.01", "0.123", "10.04", "0.05", "0.07", "3.00", "3.05",
    "1.00", "1.05", "2.0", "2.1", "0.005", "0.0055", "0.050", "0.051", 12, 13, -1, "0.5", "1e1",
    "nan", None, True, "x",
]


def day(offset: int) -> str:
    return (date.today() + timedelta(days=offset)).isoformat()


def vacation() -> dict[str, Any]:
    return {"start_date": day(2), "end_date": day(9), "setback_temperature_c": "15.0"}


# Everything a field can be given that it may not expect.
ODD: list[Any] = [
    None, True, False, 0, 1, 2, 3, 7, 8, -1, 1439, 1440, 10**30, -(10**30), 0.5, 1.0, 1.5, 21.55,
    -20.0, -20.1, 35.0, 35.1, 1e400, 1e-7, "", " ", "0", "1", " 1 ", "1.0", "1.5", "+2", "1_0",
    "21", "21.5", "21.50", "21.55", "-20", "35.00", "36", "NaN", "Infinity", "1e1", "1e400",
    "abc", "true", "yes", "off", "ä" * 3, "x" * 65, "x" * 129, "wohnen", "bad", "Bad", [], [1],
    [1, 1], [2, 3], [99], ["a"], [None], {}, {"a": 1}, "2027-01-02", "2027-13-01",
    "2027-02-30", "2027-01-02T00:00:00", "2027-01-02T01:00:00", 86400, 1735689600000,
]

# method, path, a good body (or None)
ROUTES: list[tuple[str, str, Any]] = [
    ("GET", "/api/v1/zones", None),
    ("GET", "/api/v1/zones/{zone}", None),
    ("POST", "/api/v1/zones", dict(ZONE, sort_order=3, solar_gain_factor="0.5",
                                   temperature_source_device_ids=[1],
                                   fault_notifications_enabled=False)),
    ("PUT", "/api/v1/zones/{zone}", dict(ZONE, name="umbenannt", sort_order=2,
                                         temperature_source_device_ids=[1, 2])),
    ("DELETE", "/api/v1/zones/{zone}", None),
    ("GET", "/api/v1/modes", None),
    ("POST", "/api/v1/modes", {"code": "extra", "name": "Extra", "sort_order": 9}),
    ("GET", "/api/v1/zones/{zone}/setpoints", None),
    ("PUT", "/api/v1/zones/{zone}/setpoints",
     {"setpoints": [{"mode_id": 1, "temperature_c": "21.0"},
                    {"mode_id": 2, "temperature_c": None}]}),
    ("GET", "/api/v1/zones/{zone}/schedule", None),
    ("POST", "/api/v1/zones/{zone}/schedule", POINT),
    ("DELETE", "/api/v1/zones/{zone}/schedule/{point}", None),
    ("POST", "/api/v1/zones/{zone}/boost", None),
    ("GET", "/api/v1/zones/{zone}/state", None),
    ("GET", "/api/v1/me", None),
    ("POST", "/api/v1/zones/{zone}/override", OVERRIDE),
    ("DELETE", "/api/v1/zones/{zone}/override", None),
    ("GET", "/api/v1/vacation", None),
    ("POST", "/api/v1/vacation", vacation()),
    ("DELETE", "/api/v1/vacation", None),
    ("GET", "/api/v1/zones/{zone}/parameters", None),
    ("PUT", "/api/v1/zones/{zone}/parameters", PARAMETERS),
    ("PUT", "/api/v1/zones/{zone}/parameters/hysteresis_k", {"value": "0.4"}),
    ("PUT", "/api/v1/zones/{zone}/parameters/min_on_seconds", {"value": 420.5}),
    ("PUT", "/api/v1/zones/{zone}/parameters/pi_enabled", {"value": 1}),
    ("PUT", "/api/v1/zones/{zone}/parameters/unknown", {"value": 1}),
    ("PUT", "/api/v1/zones/{zone}/schedule/{point}", {"weekday": 3, "minute_of_day": 75}),
    ("GET", "/api/v1/control", None),
    ("PUT", "/api/v1/control/armed", ARM),
    ("PUT", "/api/v1/control/defaults", CONTROL),
    ("PUT", "/api/v1/control/solar-location", LOCATION),
    ("GET", "/api/v1/control/sensor-failure-defaults", None),
    ("PUT", "/api/v1/control/sensor-failure-defaults", FAILURE_DEFAULTS),
    ("GET", "/api/v1/zones/{zone}/sensor-failure", None),
    ("PUT", "/api/v1/zones/{zone}/sensor-failure", ZONE_FAILURE),
    ("GET", "/api/v1/devices", None),
    ("GET", "/api/v1/device-commands", None),
    ("GET", "/api/v1/zones/{zone}/pi-state", None),
    ("POST", "/api/v1/zones/{zone}/pi-state/reset", None),
    ("PUT", "/api/v1/zones/{zone}/pi-state/integral", {"value": "0.4"}),
    ("GET", "/api/v1/zones/{zone}/emergency-state", None),
    ("GET", "/api/v1/health", None),
    ("POST", "/api/v1/control-probe",
     {"output": 2, "person": "Techniker", "grant_id": "0" * 32}),
    ("GET", "/api/v1/control-probe", None),
    ("GET", "/openapi.json", None),
    ("GET", "/healthz", None),
]

TOKENS = [
    "admin", "other", "tenant", "scoped", "none", "nobody", "reader", "kiosk", "oauth",
    "expired", "revoked", None, "Bearer wrong", "Basic abc", "Bearer", "",
]
ZONE_IDS = ["1", "2", "3", "4", "5", "99", "0", "-1", "abc", "%201", "1.0", "1.5", "1_0", "%2B1",
            "99999999999999999999", "%C3%A4"]
FIELD_NAMES = [
    "name", "display_name", "operating_mode_id", "sort_order", "temperature_source_device_ids",
    "solar_gain_factor", "fault_notifications_enabled", "code", "setpoints", "mode_id",
    "temperature_c", "weekday", "minute_of_day", "duration_minutes", "until_next_switch",
    "start_date", "end_date", "setback_temperature_c", "extra", "temperature_source_device_id",
    "value", *PARAMETER_NAMES, *CONTROL, *FAILURE_DEFAULTS, "armed", "reason", "enabled",
    "latitude", "longitude", "profile_id", "backup_offsets", "value",
]
RAW = [
    b"", b" ", b"{", b"{bad", b'{"a":1,}', b"[1,]", b'{"a" 1}', b'"abc', b'"a\\x"', b'"\\u12g4"',
    b'"a\tb"', b"{} x", b"tru", b"-", b"01", b"1.", b"[1]", b"null", b"3", b'"text"', b"NaN",
    b'{"name": NaN}', b'"\\ud800"', b"[" * 100000, b"1" * 5000, b'"\xff"', b"\xc3\xa4",
    b"\xef\xbb\xbf[1]", b'{"name":"a","name":2}',
]
CONTENT_TYPES = [
    "application/json", None, "text/plain", "application/json; charset=utf-8",
    "application/problem+json", "APPLICATION/JSON", "application/xml",
]


def path_of(template: str, zone: str, point: str) -> str:
    return template.replace("{zone}", zone).replace("{point}", point)


def fixed(comparison: Comparison) -> None:
    """Every route: the good case, every caller, every field with every odd value."""
    good = lambda template: path_of(template, "1", "1")  # noqa: E731
    for method, template, body in ROUTES:
        for token in TOKENS:
            comparison.send(method, good(template), body, token)
        comparison.restart_from_seed()
        for zone in ZONE_IDS:
            if "{zone}" in template:
                comparison.send(method, path_of(template, zone, "1"), body)
                comparison.send(method, path_of(template, zone, "1"), body, "scoped")
        for point in ZONE_IDS:
            if "{point}" in template:
                comparison.send(method, path_of(template, "1", point), body)
        comparison.restart_from_seed()
        for other in ("GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"):
            if other != method:
                comparison.send(other, good(template), None, rows=False)
        comparison.send(method, good(template) + "/", body)
        comparison.send(method, good(template) + "?x=1&zone=%C3%A4", body)
        comparison.restart_from_seed()
        if not isinstance(body, dict):
            continue
        for raw in RAW:
            comparison.send(method, good(template), raw)
        for content_type in CONTENT_TYPES:
            comparison.send(method, good(template), body, content_type=content_type)
            comparison.send(method, good(template), body, None, content_type=content_type)
        comparison.restart_from_seed()
        for name in [*body, "extra"]:
            without = {key: value for key, value in body.items() if key != name}
            comparison.send(method, good(template), without)
            for value in ODD:
                comparison.send(method, good(template), dict(body, **{name: value}))
            comparison.restart_from_seed()
        if "setpoints" in body:
            for name in ("mode_id", "temperature_c"):
                for value in ODD:
                    entry = {"mode_id": 1, "temperature_c": "20.0"}
                    entry[name] = value
                    comparison.send(method, good(template), {"setpoints": [entry]})
            comparison.restart_from_seed()
    states(comparison)
    parameter_states(comparison)
    plant_states(comparison)
    log_states(comparison)
    monitoring_states(comparison)


def states(comparison: Comparison) -> None:
    """Refusals that depend on what is stored."""
    send = comparison.send
    comparison.restart_from_seed()
    for zone in ("1", "2", "3", "4"):
        send("POST", f"/api/v1/zones/{zone}/boost")
        send("POST", f"/api/v1/zones/{zone}/override", OVERRIDE)
        send("POST", f"/api/v1/zones/{zone}/override",
             {"temperature_c": 19, "duration_minutes": 45})
        send("POST", f"/api/v1/zones/{zone}/override",
             {"temperature_c": "21.50", "until_next_switch": True, "duration_minutes": 5})
        send("POST", f"/api/v1/zones/{zone}/override",
             {"temperature_c": 19, "duration_minutes": 10**15})
        send("DELETE", f"/api/v1/zones/{zone}/override")
        send("DELETE", f"/api/v1/zones/{zone}/override")
    send("POST", "/api/v1/zones/1/schedule", POINT)
    send("POST", "/api/v1/zones/1/schedule", POINT)
    send("POST", "/api/v1/zones/1/schedule", dict(POINT, mode_id=99))
    for point in range(1, 20):
        send("DELETE", f"/api/v1/zones/2/schedule/{point}")
    send("POST", "/api/v1/zones/1/boost")
    send("GET", "/api/v1/vacation")
    send("POST", "/api/v1/vacation", vacation())
    send("GET", "/api/v1/vacation")
    send("POST", "/api/v1/vacation", vacation())
    send("DELETE", "/api/v1/vacation")
    send("DELETE", "/api/v1/vacation")
    for start, end in ((0, 0), (-5, -1), (5, 4), (400, 500)):
        send("POST", "/api/v1/vacation",
             {"start_date": day(start), "end_date": day(end), "setback_temperature_c": "4"})
        send("DELETE", "/api/v1/vacation")
    for start, end in (("9999-12-31", "9999-12-31"), ("0001-01-01", "0001-01-02"),
                       ("2027-03-28", "2027-03-28"), ("2027-10-31", "2027-10-31")):
        send("POST", "/api/v1/vacation",
             {"start_date": start, "end_date": end, "setback_temperature_c": "15.00"})
        send("DELETE", "/api/v1/vacation")
    for name in ("bad", "wohnen", "frei"):
        send("POST", "/api/v1/zones", dict(ZONE, name=name))
        send("PUT", "/api/v1/zones/1", dict(ZONE, name=name, display_name="Bad"))
    send("POST", "/api/v1/zones", dict(ZONE, name="kaputt", operating_mode_id=99))
    for ids in ([1], [2], [3], [4], [5], [6], [7], [8], [1, 2], [2, 1], [], None):
        send("PUT", "/api/v1/zones/1",
             dict(ZONE, name="bad", temperature_source_device_ids=ids))
    for code in ("tag", " neu ", "", "x" * 33):
        send("POST", "/api/v1/modes", {"code": code, "name": "N"})
        send("POST", "/api/v1/modes", {"code": "c2", "name": code})


def parameter_states(comparison: Comparison, quick: bool = False) -> None:
    """Every parameter at its edges, PI and the timing of emergency operation."""
    send = comparison.send
    for zone in ("1",) if quick else ("1", "2", "3", "4"):
        comparison.restart_from_seed()
        base = f"/api/v1/zones/{zone}/parameters"
        send("PUT", base, {})
        send("PUT", base, PARAMETERS)
        send("PUT", base, PARAMETERS)
        send("PUT", base, dict(PARAMETERS, pi_enabled=True))
        send("PUT", f"{base}/pi_enabled", {"value": 1})
        send("GET", base)
        for name in PARAMETER_NAMES:
            for value in EDGES[::7] if quick else EDGES:
                send("PUT", f"{base}/{name}", {"value": value})
            send("GET", base)
        # Values long phases of emergency operation no longer cover.
        send("PUT", f"{base}/min_on_seconds", {"value": 7200})
        send("PUT", base, dict(PARAMETERS, min_off_seconds=7200))
        send("PUT", base, {"hysteresis_k": None, "valve_protection_interval_days": 1,
                           "valve_protection_duration_minutes": 1441})
    comparison.restart_from_seed()
    for weekday in (1, 2, 7):
        for minute in (0, 360, 600, 1320, 1439):
            for point in range(1, 8):
                send("PUT", f"/api/v1/zones/1/schedule/{point}",
                     {"weekday": weekday, "minute_of_day": minute})


PLANT_EDGES: list[Any] = [
    -1, 0, 1, 4, 5, 9, 10, 12, 13, 29, 30, 59, 60, 168, 169, 299, 300, 999, 1000, 3600, 3601,
    3650, 3651, 7200, 7201, 1048576, 1048577, 10**7, 10**7 + 1, 31536000, 31536001,
    2147483647, 2147483648, "0.0001", "0.00005", "5", "5.5", "10.05", "12.34", "30", "30.5",
    "99.99", "100", "999.99", "1000", "-999.99", "18.50000000000000000000000000000001", "",
    " ", "  Europe/Berlin ", "x" * 65, "91", "-90", "180", "-180.001", "1e1", " 7 ",
]


def plant_states(comparison: Comparison, quick: bool = False) -> None:
    """Every field of the plant's settings and of emergency operation at its edges."""
    send = comparison.send
    edges = PLANT_EDGES[::5] if quick else PLANT_EDGES
    control = "/api/v1/control"
    defaults = f"{control}/sensor-failure-defaults"
    comparison.restart_from_seed()
    for body in (ARM, ARM, {"armed": True}, {"armed": True, "reason": "  "},
                 {"armed": False}, {"armed": False}, dict(ARM, reason=" r "),
                 {"armed": False, "reason": "back"}):
        send("PUT", f"{control}/armed", body)
    for name in CONTROL:
        for value in edges:
            send("PUT", f"{control}/defaults", dict(CONTROL, **{name: value}))
    for name in ("latitude", "longitude"):
        for value in [*edges, "nan", "inf", "12,5", "1,2,3"]:
            send("PUT", f"{control}/solar-location", dict(LOCATION, **{name: value}))
        send("PUT", f"{control}/solar-location", {"enabled": False, name: ""})
    comparison.restart_from_seed()
    send("GET", defaults)
    for name in FAILURE_DEFAULTS:
        for value in edges:
            send("PUT", defaults, dict(FAILURE_DEFAULTS, **{name: value}))
        send("GET", defaults)
    for name in ("outdoor_c", "on_seconds", "off_seconds"):
        for index in range(len(CURVE)):
            for value in edges:
                points = [dict(point) for point in CURVE]
                points[index][name] = value
                send("PUT", defaults, dict(FAILURE_DEFAULTS, curve_points=points))
    for points in ([], CURVE[:1], CURVE[:2], CURVE[1:], [*CURVE, CURVE[0]], [CURVE[1]] * 2,
                   [*CURVE, {"outdoor_c": 20, "on_seconds": 0, "off_seconds": 60}], [{}], [1]):
        send("PUT", defaults, dict(FAILURE_DEFAULTS, curve_points=points))
        send("GET", defaults)
    send("PUT", defaults, dict(FAILURE_DEFAULTS, profile_name=None))
    send("PUT", defaults, dict(FAILURE_DEFAULTS, profile_name=""))
    for zone in ("1", "2", "3", "4"):
        base = f"/api/v1/zones/{zone}/sensor-failure"
        send("GET", base)
        for offsets in (None, {}, {"1": 1}, {"2": None}, {"2": "0.5", "3": "1"}, {"99": 1},
                        {"3": "99.99"}, {"3": "-100"}, {"3": "0.005"}, {"abc": "x"},
                        {"02": 1, "2": 2}, {"100000000000": 1}, [], 3):
            send("PUT", base, dict(ZONE_FAILURE, backup_offsets=offsets))
            send("GET", base)
        for profile in (None, 0, 1, 99):
            for setpoint in (None, "5", "17.25", 30, "4.5"):
                send("PUT", base, {"enabled": True, "profile_id": profile,
                                   "emergency_setpoint_c": setpoint})
        send("PUT", base, {"enabled": False})
        send("PUT", base, {"enabled": False})
        # Phases too short for the minimum times of the zone.
        send("PUT", f"/api/v1/zones/{zone}/parameters", {"min_on_seconds": 7000})
        send("PUT", base, {"enabled": True})
    send("PUT", defaults, dict(FAILURE_DEFAULTS, fixed_on_seconds=60))
    send("PUT", f"{control}/defaults", dict(CONTROL, default_min_on_seconds=3600))
    send("PUT", f"{control}/defaults", dict(CONTROL, shadow_interval_seconds=3600))


COMMAND_QUERIES: dict[str, list[str]] = {
    "zone": ["Bad", "bad", "Wohnzimmer%20%E2%80%9ES%C3%BCd%E2%80%9C",
             "Wohnzimmer+%E2%80%9ES%C3%BCd%E2%80%9C", "Gel%C3%B6scht", "", "x", "%ff"],
    "outcome": ["executed", "failed", "suppressed", "uebergabe", "absenkung_beginn", "", "x"],
    "limit": ["1", "2", "5", "100", "500", "501", "0", "-1", "abc", "", "1.0", "%201", "1_0",
              "99999999999999999999"],
    "from_at": ["2000-01-01", "2000-01-01T00:00:00Z", "2099-01-01T00:00:00", "", "abc",
                "2026-13-01", "9999-12-31T23:59:00-05:00", "0001-01-01T00:30:00%2B02:00",
                "1700000000", "1700000000000"],
}
COMMAND_QUERIES["to_at"] = COMMAND_QUERIES["from_at"]


def shifted(minutes: int) -> str:
    moment = datetime.now(UTC) + timedelta(minutes=minutes)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def command_query(chance: random.Random) -> str:
    parts = []
    for _ in range(chance.choice([0, 1, 1, 2, 3])):
        name = chance.choice(sorted(COMMAND_QUERIES))
        value = chance.choice(COMMAND_QUERIES[name])
        if name in ("from_at", "to_at") and chance.random() < 0.5:
            value = shifted(chance.randrange(-320, 10))
        parts.append(f"{name}={value}")
    return "?" + "&".join(parts) if parts else ""


def log_states(comparison: Comparison, quick: bool = False) -> None:
    """The command log under its filters, the device list and manual changes of PI."""
    send = comparison.send
    comparison.restart_from_seed()
    commands = "/api/v1/device-commands"
    for token in ("admin", "tenant", "scoped", "reader", "nobody", "none"):
        send("GET", "/api/v1/devices", token=token)
        send("GET", commands, token=token)
        for name, values in COMMAND_QUERIES.items():
            for value in values[::3] if quick else values:
                send("GET", f"{commands}?{name}={value}", token=token)
        for minutes in (-305, -250, -240, -200, -150, -100, -40, 0):
            send("GET", f"{commands}?from_at={shifted(minutes)}", token=token)
            send("GET", f"{commands}?to_at={shifted(minutes)}&limit=4", token=token)
    send("GET", f"{commands}?limit=1&limit=3&zone=x&zone=Bad")
    send("GET", f"{commands}?limit=0&from_at=9999-12-31T23:59:00-05:00")
    for zone in ("1", "2", "3"):
        base = f"/api/v1/zones/{zone}/pi-state"
        send("GET", base)
        send("POST", f"{base}/reset")
        send("PUT", f"{base}/integral", {"value": 0.5})
        send("PUT", f"/api/v1/zones/{zone}/parameters/pi_enabled", {"value": 1})
        send("POST", f"{base}/reset")
        for value in (0, 1, -0.0, 0.5, "0.25", " 0.1 ", "0_1", 1.0000001, "1.0000001",
                      "0.0000005", "0.0000015", 1e-7, -1e-7, 2, "nan", "inf", "-inf", 1e400,
                      None, True, "", "x", [], {}, [1]):
            send("PUT", f"{base}/integral", {"value": value})
        send("PUT", f"{base}/integral", {})
        send("PUT", f"{base}/integral", b'{"value": NaN}')
        send("POST", f"{base}/reset")
        send("GET", base)
        for token in ("tenant", "scoped", "reader", "none"):
            send("GET", base, token=token)
            send("POST", f"{base}/reset", token=token)
            send("PUT", f"{base}/integral", {"value": "0.3"}, token=token)


def monitoring_states(comparison: Comparison) -> None:
    """Emergency state and health over situations written directly into both copies."""
    send = comparison.send
    change = comparison.databases.change
    comparison.restart_from_seed()
    for method, path in (("GET", "/openapi.json"), ("HEAD", "/openapi.json"),
                         ("GET", "/openapi.json/")):
        send(method, path, token=None, rows=False)

    def look() -> None:
        for token in ("admin", "tenant", "scoped", "reader", "none"):
            send("GET", "/api/v1/health", token=token, rows=False)
            send("GET", "/api/v1/zones/2/emergency-state", token=token, rows=False)
        for zone in ("1", "3", "4"):
            send("GET", f"/api/v1/zones/{zone}/emergency-state")

    look()
    for stage in ("notbetrieb", "rueckkehrpruefung", "normal"):
        change("UPDATE zone_sensor_failure_state SET stage = :stage, recovery_sample_count = 1",
               stage=stage)
        look()
        cycles = (("ein", "kennlinie", 630), ("aus", "festtakt", 690), (None, None, 0))
        for phase, source, on in cycles:
            change("UPDATE actuator_emergency_state SET phase = :phase, cycle_source = :source,"
                   " on_seconds = :on, off_seconds = 1170, handover_result = :result",
                   phase=phase, source=source, on=on, result=source)
            look()
    # A thermostat beside a floor switch, then the switch alone.
    change("UPDATE zone_sensor_failure_state SET stage = 'notbetrieb'")
    change("INSERT INTO zone_device (zone_id, device_id, device_role_id, sort_order,"
           " thermostat_mode) SELECT 2, device_id, device_role_id, 5, 'controlled'"
           " FROM zone_device WHERE zone_id = 1 AND device_id = 2")
    change("INSERT INTO actuator_emergency_state (zone_device_id, episode_id, profile_version,"
           " phase, on_seconds, off_seconds, cycle_source)"
           " SELECT id, 1, 1, 'ein', 900, 1800, 'kennlinie' FROM zone_device"
           " WHERE zone_id = 2 AND device_id = 2")
    look()
    change("UPDATE zone_device SET thermostat_mode = 'reading_only' WHERE device_id = 3")
    look()
    for source in (3, None):
        change("UPDATE zone_sensor_failure_state SET stage = 'ersatzquelle',"
               " active_source_device_id = :source", source=source)
        look()
    change("UPDATE setting SET outdoor_temperature_source_device_id = 1, control_armed = 1")
    look()
    for age, value in ((timedelta(days=1), "-3.5"), (timedelta(minutes=2), "4.125"),
                       (-timedelta(hours=1), "9")):
        moment = datetime.now(UTC).replace(tzinfo=None, microsecond=0) - age
        change("INSERT INTO measurement (device_id, capability_id, measured_at, received_at,"
               " value_numeric) SELECT 1, id, :at, :at, :value FROM device_capability"
               " WHERE code = 'temperature'", at=moment, value=value)
        look()
    change("UPDATE device SET is_enabled = 0 WHERE id = 3")
    change("UPDATE device SET is_group = 1 WHERE id = 4")
    look()
    change("UPDATE device_command SET outcome_id = (SELECT id FROM command_outcome"
           " WHERE code = 'executed') WHERE id = 2")
    look()


def probe_states(databases: Databases, serve: Path, quick: bool = False) -> Comparison:
    """The output test with both bolts open. Nothing here reaches a device: no broker is
    configured, and a probe is a row the publication cycle would read."""
    databases.reset()
    far = datetime(2099, 1, 1)
    armed = ("UPDATE setting SET control_armed = 1",)

    def arm() -> None:
        for statement in armed:
            databases.change(statement)
        databases.change("UPDATE cluster_claim SET holder_id = 'compare', expires_at = :at", at=far)

    arm()
    comparison = Comparison(databases, serve, sending=True)
    send = comparison.send
    change = databases.change
    body = {"output": 2, "person": "Techniker", "grant_id": "0" * 32}
    probe = "/api/v1/control-probe"

    def again() -> None:
        comparison.restart_from_seed()
        arm()

    def attempt(**fields: Any) -> None:
        send("POST", probe, dict(body, **fields))
        send("GET", probe)

    def past(**values: timedelta) -> None:
        for column, age in values.items():
            moment = datetime.now(UTC).replace(tzinfo=None, microsecond=0) - age
            change(f"UPDATE control_probe SET {column} = :at", at=moment)  # noqa: S608

    try:
        send("GET", probe)
        for output in (1, 3, 6, 99, 10**30):
            attempt(output=output)
        attempt()
        attempt()
        attempt(output=6)
        past(started_at=timedelta(minutes=14), ends_at=timedelta(minutes=9))
        attempt()
        past(started_at=timedelta(minutes=20), ends_at=timedelta(minutes=11))
        attempt()
        again()
        attempt(person="P" * 200, grant_id="f" * 32)
        past(started_at=timedelta(minutes=20), ends_at=timedelta(minutes=12))
        change("UPDATE control_probe SET returned_heating = 1")
        attempt()
        again()
        attempt()
        past(started_at=timedelta(minutes=20), ends_at=timedelta(minutes=11))
        change("UPDATE setting SET default_min_off_seconds = 800")
        attempt()
        for statement in (
            "UPDATE setting SET default_min_off_seconds = 3000",
            "UPDATE zone SET min_off_seconds = 1, min_on_seconds = 301 WHERE id = 1",
            "UPDATE zone SET min_on_seconds = 300 WHERE id = 1",
            "UPDATE zone SET pi_min_on_seconds = 300 WHERE id = 1",
            "UPDATE shadow_decision SET would_heat = 1 WHERE id = 90",
            "UPDATE shadow_decision SET outcome_code = 'notbetrieb_rueckkehr_start'"
            " WHERE id = 90",
            "UPDATE zone_sensor_failure_state SET zone_id = 1, stage = 'notbetrieb'",
            "DELETE FROM shadow_decision",
            "UPDATE zone_device SET thermostat_mode = 'reading_only' WHERE device_id = 2",
            "INSERT INTO zone_device (zone_id, device_id, device_role_id, sort_order,"
            " thermostat_mode) SELECT 4, device_id, device_role_id, 1, 'controlled'"
            " FROM zone_device WHERE zone_id = 1 AND device_id = 2",
            "UPDATE cluster_claim SET holder_id = 'somebody'",
            "UPDATE cluster_claim SET expires_at = '2000-01-01 00:00:00'",
            "DELETE FROM cluster_claim",
            "UPDATE setting SET control_armed = 0",
        ):
            again()
            change(statement)
            attempt()
        again()
        for token in TOKENS:
            send("POST", probe, body, token)
            send("GET", probe, token=token)
        for name in () if quick else ("output", "person", "grant_id", "extra"):
            send("POST", probe, {key: value for key, value in body.items() if key != name})
            for value in [*ODD, "a\x01", "a\x7f", "a\x9f", "a\xa0", "A" * 32, "0" * 31,
                          "0" * 33, "g" * 32, "0" * 32 + "\n"]:
                attempt(**{name: value})
    finally:
        comparison.stop()
    return comparison


def generated(comparison: Comparison, number: int, seed: int) -> None:
    chance = random.Random(seed)
    for index in range(number):
        if index % 250 == 0:
            comparison.restart_from_seed()
        method, template, good = chance.choice(ROUTES)
        zone = chance.choice(["1", "2", "3", "4", "1", "2", chance.choice(ZONE_IDS)])
        point = str(chance.randrange(1, 40))
        token: str | None = "admin"
        if chance.random() < 0.2:
            token = chance.choice(TOKENS)
        content_type = "application/json"
        body: Any = good
        if isinstance(good, dict):
            body = dict(good)
            for _ in range(chance.choice([0, 1, 1, 1, 2, 3])):
                what = chance.random()
                if what < 0.15 and body:
                    del body[chance.choice(sorted(body))]
                elif what < 0.7 and body:
                    body[chance.choice(sorted(body))] = chance.choice(ODD)
                else:
                    body[chance.choice(FIELD_NAMES)] = chance.choice(ODD)
            if "setpoints" in body and chance.random() < 0.6:
                body["setpoints"] = [
                    {
                        "mode_id": chance.choice([1, 2, 3, 4, 99, "1", None]),
                        "temperature_c": chance.choice([*ODD, "19.5", "22.0", 18]),
                    }
                    for _ in range(chance.randrange(0, 4))
                ]
            if template.endswith("/schedule") and chance.random() < 0.6:
                body = {
                    "weekday": chance.randrange(1, 8),
                    "minute_of_day": chance.choice([360, 600, 1320, chance.randrange(1440)]),
                    "mode_id": chance.randrange(1, 4),
                }
            if template.endswith("/parameters") and chance.random() < 0.5:
                body = dict(PARAMETERS)
                for _ in range(chance.choice([1, 1, 2, 3])):
                    body[chance.choice(PARAMETER_NAMES)] = chance.choice(EDGES)
            if "/parameters/" in template and chance.random() < 0.8:
                template = "/api/v1/zones/{zone}/parameters/" + chance.choice(PARAMETER_NAMES)
                body = {"value": chance.choice(EDGES)}
            if template.startswith("/api/v1/control") or template.endswith("/sensor-failure"):
                if chance.random() < 0.6:
                    body = dict(good)
                    for _ in range(chance.choice([0, 1, 1, 2])):
                        body[chance.choice(sorted(good))] = chance.choice(PLANT_EDGES)
            if chance.random() < 0.05:
                body = chance.choice(RAW)
            if chance.random() < 0.05:
                content_type = chance.choice(CONTENT_TYPES)
        if chance.random() < 0.03:
            method = chance.choice(["GET", "POST", "PUT", "DELETE", "PATCH"])
        path = path_of(template, zone, point)
        if template.endswith("/device-commands"):
            path += command_query(chance)
        if template.endswith("/pi-state/integral") and chance.random() < 0.6:
            body = {"value": chance.choice([*ODD, "0.3", 0.000001, "0.9999999"])}
        comparison.send(method, path, body, token, content_type)
        if len(comparison.differences) > 20:
            return


def concurrent_writers(comparison: Comparison) -> list[str]:
    """Writers at once on one database: Python against Rust, and Rust against Rust."""
    databases = comparison.databases
    comparison.restart_from_seed()
    ports = (free_port(), free_port())
    shared = databases.urls[0]
    directory = databases.directory
    version = json.loads(comparison.python.request("GET", "/healthz", None, {})[2])["version"]
    rust = [
        Server(
            [comparison.rust.process.args[0], str(port), version],  # type: ignore[index]
            port,
            shared,
            directory / f"shared{port}.log",
        )
        for port in ports
    ]
    failures: list[str] = []
    headers = comparison.headers("admin", "application/json")

    def race(pair: list[Server], requests: list[tuple[str, str, Any]]) -> list[int]:
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            jobs = [
                (server, pool.submit(
                    server.request, method, path,
                    None if body is None else json.dumps(body).encode(), headers,
                ))
                for index, (method, path, body) in enumerate(requests)
                for server in [pair[index % 2]]
            ]
            statuses = []
            for server, job in jobs:
                status = job.result()[0]
                # Python on SQLite answers a lost race with 409 or 500 and stores nothing;
                # Rust takes the write lock first and must not fail at all.
                if server is comparison.python and status in (409, 500):
                    status = 0
                statuses.append(status)
            return statuses

    def count(query: str) -> int:
        with databases.engines[0].connect() as connection:
            return int(connection.execute(text(query)).scalar_one())

    try:
        for name, pair in (
            ("python/rust", [comparison.python, rust[0]]),
            ("rust/rust", [rust[0], rust[1]]),
        ):
            for turn in range(10):
                slot = 700 + turn + (100 if name == "rust/rust" else 0)
                point = {"weekday": 3, "minute_of_day": slot, "mode_id": 1}
                statuses = race(pair, [("POST", "/api/v1/zones/1/schedule", point)] * 8)
                rows = count(
                    "SELECT COUNT(*) FROM schedule_point WHERE zone_id = 1 AND weekday = 3 "
                    f"AND minute_of_day = {slot}"
                )
                if statuses.count(201) != 1 or set(statuses) - {0, 201, 422} or rows != 1:
                    failures.append(f"{name} schedule point {slot}: {statuses}, {rows} rows")

                before = count("SELECT COUNT(*) FROM zone_override")
                statuses = race(pair, [("POST", "/api/v1/zones/1/override", OVERRIDE)] * 6)
                rows = count("SELECT COUNT(*) FROM zone_override") - before
                if set(statuses) - {0, 201} or rows != statuses.count(201) or not rows:
                    failures.append(f"{name} override: {statuses}, {rows} rows")
                statuses = race(pair, [("DELETE", "/api/v1/zones/1/override", None)] * 6)
                if set(statuses) - {0, 204}:
                    failures.append(f"{name} cancel: {statuses}")

                values = [f"{18 + index / 2:.1f}" for index in range(8)]
                statuses = race(pair, [
                    ("PUT", "/api/v1/zones/4/setpoints",
                     {"setpoints": [{"mode_id": 1, "temperature_c": value}]})
                    for value in values
                ])
                rows = count(
                    "SELECT COUNT(*) FROM zone_setpoint "
                    "WHERE zone_id = 4 AND setpoint_mode_id = 1"
                )
                with databases.engines[0].connect() as connection:
                    stored = connection.execute(text(
                        "SELECT temperature_c FROM zone_setpoint "
                        "WHERE zone_id = 4 AND setpoint_mode_id = 1"
                    )).scalar_one()
                written = {Decimal(value) for value in values}
                if set(statuses) - {0, 200} or rows != 1 or Decimal(str(stored)) not in written:
                    failures.append(f"{name} setpoint: {statuses}, {rows} rows, {stored}")
                race(pair, [
                    ("PUT", "/api/v1/zones/4/setpoints",
                     {"setpoints": [{"mode_id": 1, "temperature_c": None}]})
                ] * 4)
    finally:
        for server in rust:
            server.stop()
    if failures:
        for log in directory.glob("*.log"):
            found = [line for line in log.read_text(errors="replace").splitlines()
                     if line.startswith("api:")]
            failures.extend(f"{log.name}: {line}" for line in found[:5])
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serve", type=Path, required=True)
    parser.add_argument("--mariadb")
    parser.add_argument("--generated", type=int, default=20000)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--quick", action="store_true", help="states, writers, 300 requests")
    arguments = parser.parse_args()
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="rest-compare-") as directory:
        databases = Databases(Path(directory), arguments.mariadb)
        comparison = Comparison(databases, arguments.serve)
        try:
            if arguments.quick:
                states(comparison)
                parameter_states(comparison, quick=True)
                plant_states(comparison, quick=True)
                log_states(comparison, quick=True)
                monitoring_states(comparison)
                generated(comparison, 300, arguments.seed)
            else:
                fixed(comparison)
                print(f"fixed: {comparison.count} requests", flush=True)
                generated(comparison, arguments.generated, arguments.seed)
            compared = comparison.count
            failures = concurrent_writers(comparison)
        finally:
            comparison.stop()
        # Its own pair of servers: both start with the switching bolt open.
        probes = probe_states(databases, arguments.serve, arguments.quick)
        compared += probes.count
        comparison.differences += probes.differences
        for status, number in probes.statuses.items():
            comparison.statuses[status] = comparison.statuses.get(status, 0) + number
    for difference in comparison.differences[:20]:
        print(difference)
    for failure in failures:
        print("writers:", failure)
    print(
        f"{compared} requests compared, {len(comparison.differences)} differences, "
        f"{len(failures)} failures of concurrent writers, statuses "
        f"{dict(sorted(comparison.statuses.items()))}, {time.monotonic() - started:.0f} s"
    )
    return 1 if comparison.differences or failures else 0


if __name__ == "__main__":
    sys.exit(main())
