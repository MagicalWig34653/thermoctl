"""Daily clean-up, Meross reconciliation and notice delivery in Python and in Rust.

    python crates/app/tests/cases/upkeep.py --rust target/debug/examples/upkeep_once \
        --scenarios 10 [--url mysql+pymysql://root:pruefen@127.0.0.1:3306/thermoctl_app]

The webhook is a scripted server on 127.0.0.1; both sides post to it.
"""

# Seeded test data and a test program of our own: no secrets, no outside input.
# ruff: noqa: S106, S311, S603

import argparse
import asyncio
import collections
import json
import os
import random
import subprocess
import sys
import tempfile
import threading
from datetime import timedelta
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cycle  # noqa: E402

from thermoctl.config import Settings  # noqa: E402
from thermoctl.db.base import utcnow  # noqa: E402
from thermoctl.db.engine import session_factory, session_scope  # noqa: E402
from thermoctl.db.models.change_log import ChangeLog, ChangeLogField  # noqa: E402
from thermoctl.db.models.identity import User  # noqa: E402
from thermoctl.db.models.measurement import Measurement  # noqa: E402
from thermoctl.db.models.oauth import (  # noqa: E402
    OAuthAuthorizationCode,
    OAuthAuthorizationRequest,
    OAuthClient,
    OAuthRedirectUri,
    OAuthRefreshToken,
)
from thermoctl.db.models.operations import Setting  # noqa: E402
from thermoctl.db.models.sensor_failure import (  # noqa: E402
    ActuatorDecision,
    SensorFailureSourceComparison,
)
from thermoctl.db.models.state import DeviceCommand, ShadowDecision  # noqa: E402
from thermoctl.domain.fault_notice import FaultNotice  # noqa: E402
from thermoctl.integrations import notification  # noqa: E402
from thermoctl.integrations.meross import MerossDevice  # noqa: E402
from thermoctl.services import meross_discovery, retention  # noqa: E402

cycle.CLOCKED.add(("setting", "notify_last_attempt_at"))

MESSAGES = (
    "Alte Messwerte gelöscht", "Alte Schattenentscheidungen gelöscht",
    "Altes Schaltprotokoll gelöscht", "Schaltprotokoll auf Größengrenze gekürzt",
    "Alte Quellenvergleiche (Notbetrieb) gelöscht", "Alte Notbetriebs-Entscheidungen gelöscht",
    "Abgelaufene OAuth-Zeilen gelöscht", "Alte Einträge des Änderungsprotokolls gelöscht",
)


class Counts:
    """The `anzahl` of every clean-up message Python logs."""

    def __init__(self):
        self.values = []

    def info(self, message, *, extra):
        self.values.append([message, extra["anzahl"]])


def history(session, seed, now, world):
    rng = random.Random(seed * 101)
    setting = session.get(Setting, 1)
    setting.measurement_retention_days = rng.choice([0, 1, 30])
    setting.shadow_decision_retention_days = rng.choice([1, 30])
    setting.command_log_retention_days = rng.choice([1, 400])
    setting.command_log_max_mb = rng.choice([1, 1, 2048])

    def when(days):
        span = rng.choice([days, days, 1, 3 * days])
        if rng.random() < 0.1:
            return now - timedelta(days=days)  # exactly on the limit
        return now - timedelta(seconds=rng.randint(0, 2 * span * 86400))

    many = 11_000 if seed % 5 == 0 else rng.randint(0, 80)
    days = setting.measurement_retention_days or 30
    session.add_all(
        Measurement(device_id=world.sensors[0], capability_id=world.capability["temperature"],
                    measured_at=when(days), received_at=now, value_numeric=Decimal("20.5"))
        for _ in range(many))
    zone = world.zones[0]["id"]
    days = setting.shadow_decision_retention_days
    for _ in range(rng.randint(0, 60)):
        session.add(ShadowDecision(decided_at=when(days), zone_id=zone, setpoint_reason="Plan",
                                   would_heat=True, outcome_code="heizen", reason="weil"))
        session.add(SensorFailureSourceComparison(
            zone_name="z", device_name="d", measured_at=when(days), echo=False, usable=True))
        session.add(ActuatorDecision(
            zone_name="z", device_name="d", decided_at=when(days), action="switch_on",
            reason_code="r", reason="weil", simulated=True, profile_version=1))
    text = "Zustand unverändert – Ventil bleibt geöffnet. " * 40
    big = rng.choice([0, 30, 2500])
    for _ in range(big + rng.randint(0, 40)):
        session.add(DeviceCommand(
            sent_at=when(setting.command_log_retention_days), source_id=world.source["system"],
            zone_name="Küche", device_name="Ventil ä", command="state",
            payload='{"state":"ON"}', outcome_id=min(world.outcome.values()),
            reason=rng.choice([None, text]), error=rng.choice([None, "nicht erreichbar"])))
    user = User(username="u", display_name="U", password_hash="x", is_active=True,
                created_at=now)
    session.add(user)
    session.flush()
    real = now

    def age():
        return real - timedelta(hours=rng.choice([0, 2, 12, 36, 48, 500]))

    clients = []
    for index in range(rng.randint(0, 8)):
        client = OAuthClient(client_id=f"c{index}", name="client", created_at=age(),
                             last_used_at=rng.choice([None, None, real]))
        session.add(client)
        session.flush()
        clients.append(client.id)
        session.add(OAuthRedirectUri(client_id=client.id, uri="http://127.0.0.1/cb"))
    for index in range(rng.randint(0, 10) if clients else 0):
        common = {"client_id": rng.choice(clients[: max(1, len(clients) // 2)]),
                  "redirect_uri": "http://127.0.0.1/cb", "code_challenge": "c",
                  "resource": "r", "expires_at": age() + timedelta(hours=rng.choice([0, 24]))}
        session.add(OAuthAuthorizationRequest(request_hash=f"r{index}", created_at=now, **common))
        session.add(OAuthAuthorizationCode(code_hash=f"a{index}", user_id=user.id, **common))
    previous = None
    for index in range(rng.randint(0, 10) if clients else 0):
        token = OAuthRefreshToken(
            token_hash=f"t{index}", family="f", client_id=rng.choice(clients), user_id=user.id,
            created_at=age(), expires_at=age())
        session.add(token)
        session.flush()
        if previous is not None and rng.random() < 0.4:
            previous.replaced_by_id = token.id
        previous = token
    for _ in range(rng.randint(0, 30)):
        change = ChangeLog(occurred_at=when(365), source_id=world.source["system"],
                           change_type="x", summary="s", revertible=False)
        session.add(change)
        session.flush()
        session.add(ChangeLogField(change_id=change.id, field="f", before_value="1"))


class Hook(BaseHTTPRequestHandler):
    requests: list = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.requests.append([self.path, self.headers.get("Content-Type"),
                              self.headers.get("Authorization"), body.decode()])
        status = int(self.path.rsplit("/", 1)[1])
        self.send_response(status)
        if 300 <= status < 400:
            self.send_header("Location", "/elsewhere/200")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *arguments):
        pass


class Rust:
    def __init__(self, binary, url):
        self.process = subprocess.Popen(
            [binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
            env={**{k: v for k, v in os.environ.items() if not k.startswith("THERMOCTL_")},
                 "THERMOCTL_DATABASE_URL": url})
        self.logs = []

    def ask(self, request):
        self.process.stdin.write(json.dumps(request) + "\n")
        self.process.stdin.flush()
        self.logs = []
        while True:
            line = self.process.stdout.readline()
            if not line:
                sys.exit(f"rust ended at {request['op']}")
            if line.startswith("@"):
                return json.loads(line[1:])
            self.logs.append(json.loads(line))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rust", required=True)
    parser.add_argument("--scenarios", type=int, default=10)
    parser.add_argument("--first", type=int, default=0)
    parser.add_argument("--url")
    arguments = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Hook)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    compared = collections.Counter()
    python_counts = Counts()
    retention.log = python_counts
    with tempfile.TemporaryDirectory() as directory:
        python_url, rust_url = cycle.urls(arguments, directory)
        engines = [cycle.engine_for(python_url), cycle.engine_for(rust_url)]
        factories = [session_factory(engine) for engine in engines]
        rust = Rust(arguments.rust, rust_url)

        def same(seed, what):
            problem = cycle.difference(cycle.dump(engines[0]), cycle.dump(engines[1]))
            if problem:
                sys.exit(f"seed {seed} {what}: {problem}")

        for seed in range(arguments.first, arguments.first + arguments.scenarios):
            rng = random.Random(seed)
            now = utcnow().replace(microsecond=0)
            stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
            for engine, factory in zip(engines, factories, strict=True):
                cycle.empty(engine)
                with session_scope(factory) as session:
                    world = cycle.World(session, seed, now)
                    history(session, seed, now, world)
            same(seed, "seeded")

            before = cycle.dump(engines[0])
            python_counts.values = []
            with session_scope(factories[0]) as session:
                retention.delete_old_measurements(session, now)
                retention.delete_old_shadow_decisions(session, now)
                retention.delete_old_device_commands(session, now)
                retention.trim_device_commands_to_size(session)
                retention.delete_old_sensor_failure_source_comparisons(session, now)
                retention.delete_old_actuator_decisions(session, now)
                retention.delete_expired_oauth(session)
                retention.delete_old_changes(session, now)
            rust.ask({"op": "retention", "now": stamp})
            logged = [[line["message"], line["anzahl"]] for line in rust.logs
                      if line["message"] in MESSAGES]
            if logged != python_counts.values:
                sys.exit(f"seed {seed}: counts python={python_counts.values} rust={logged}")
            same(seed, "retention")
            after = cycle.dump(engines[0])
            for name in before:
                compared["rows deleted"] += len(before[name]) - len(after[name])
            for message, count in logged:
                compared[message] += count

            for step in range(4):
                devices = [
                    {"uuid": f"u{n}", "name": rng.choice(["Steckdose", "Bad", f"P {n}"]),
                     "model": rng.choice(["mss310", " MSS620", "msh300", ""]),
                     "online": rng.random() < 0.6, "channels": rng.choice([1, 2, 6])}
                    for n in rng.sample(range(6), rng.randint(0, 4))]
                seen = now + timedelta(hours=step)
                with session_scope(factories[0]) as session:
                    new = meross_discovery.save_devices(
                        session, [MerossDevice(**d) for d in devices], seen)
                answer = rust.ask({"op": "meross", "now": seen.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                   "devices": devices})
                if answer != new:
                    sys.exit(f"seed {seed}: meross new python={new} rust={answer}")
                same(seed, f"meross {step}")
                compared["meross devices"] += len(devices)

            for step in range(8):
                addresses = [None, f"{base}/env/200", f"{base}/env/500"]
                stored = [None, None, "", f"{base}/db/204", f"{base}/db/302", f"{base}/db/403",
                          "http://127.0.0.1:1/x"]
                env_url, env_token = rng.choice(addresses), rng.choice([None, "from-env"])
                url, token = rng.choice(stored), rng.choice([None, "", "from-db"])
                for factory in factories:
                    with session_scope(factory) as session:
                        row = session.get(Setting, 1)
                        row.notify_webhook, row.notify_webhook_token = url, token
                        row.notify_last_attempt_at = None
                notice = {"key": f"sensor_{step}", "severity": "stoerung",
                          "title": "Fühler ausgefallen", "text": 'Zone "Bad" – kein Wert\n😀'}
                settings = Settings(_env_file=None, database_url=python_url, secret_key="x" * 48,
                                    notify_webhook=env_url, notify_webhook_token=env_token)
                Hook.requests = []
                ok = asyncio.run(notification.deliver(
                    factories[0], settings, FaultNotice(kind="test", **notice)))
                python_requests, Hook.requests = Hook.requests, []
                answer = rust.ask({"op": "notice", "env_url": env_url, "env_token": env_token,
                                   **notice})
                if (answer, Hook.requests) != (ok, python_requests):
                    sys.exit(f"seed {seed} notice {url} {env_url}: python={ok} "
                             f"{python_requests} rust={answer} {Hook.requests}")
                same(seed, f"notice {url} {env_url}")
                attempts = []
                for factory in factories:
                    with session_scope(factory) as session:
                        attempts.append(session.get(Setting, 1).notify_last_attempt_at is None)
                if attempts[0] != attempts[1]:
                    sys.exit(f"seed {seed} notice: attempt recorded {attempts}")
                compared["notices"] += 1
                compared["requests"] += len(python_requests)
                compared["failed"] += not ok
        rust.process.stdin.close()
        rust.process.wait(timeout=30)
    server.shutdown()
    print(f"{arguments.scenarios} scenarios identical: {dict(compared)}")


if __name__ == "__main__":
    main()
