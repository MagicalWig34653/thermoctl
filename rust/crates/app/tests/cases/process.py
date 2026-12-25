"""The control process as a program: the bolts of the dry run, the lead, outages, shutdown.

    python crates/app/tests/cases/process.py --rust target/debug/thermoctl-control \
        [--url mysql+pymysql://root:pruefen@127.0.0.1:3306/thermoctl_app]

Every process talks to a scripted broker on 127.0.0.1. With `--url` the process reaches MariaDB
through a relay of this program, which can be cut or slowed down.
"""

# Test programs of our own on the loopback interface.
# ruff: noqa: S603, S104, S608

import argparse
import hashlib
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy.engine import make_url

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cycle  # noqa: E402

from thermoctl.db.engine import session_factory, session_scope  # noqa: E402
from thermoctl.db.models.device import (  # noqa: E402
    Device,
    DeviceCapabilityLink,
    ZoneDevice,
    ZoneTemperatureSource,  # noqa: E402
)
from thermoctl.db.models.lookup import (  # noqa: E402
    DeviceCapability,
    DeviceRole,
    Integration,
    OperatingMode,
)
from thermoctl.db.models.measurement import Measurement  # noqa: E402
from thermoctl.db.models.operations import (
    ClusterClaim,  # noqa: E402
    Setting,  # noqa: E402
)
from thermoctl.db.models.schedule import SchedulePoint  # noqa: E402
from thermoctl.db.models.state import ShadowDecision  # noqa: E402
from thermoctl.db.models.zone import SetpointMode, Zone, ZoneSetpoint  # noqa: E402

RELAY = "zigbee2mqtt/relay/set"


class Broker:
    """MQTT 3.1.1 as far as the process needs it; records what is published."""

    def __init__(self):
        self.port = 0
        self.published = []  # (time, client, topic, payload)
        self.connects = []
        self.open = set()
        self.subscribed = {}  # client -> (connection, send lock)
        self.listener = None
        self.start()

    def start(self):
        self.listener = socket.socket()
        self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.listener.bind(("127.0.0.1", self.port))
        self.listener.listen()
        self.port = self.listener.getsockname()[1]
        threading.Thread(target=self.accept, args=(self.listener,), daemon=True).start()

    def stop(self):
        for sock in [self.listener, *self.open]:
            shut(sock)
        self.open = set()

    def accept(self, listener):
        while True:
            try:
                connection, _ = listener.accept()
            except OSError:
                return
            self.open.add(connection)
            threading.Thread(target=self.serve, args=(connection,), daemon=True).start()

    def serve(self, connection):
        stream = connection.makefile("rb")
        client = ""
        lock = threading.Lock()

        def send(data):
            with lock:
                connection.sendall(data)

        try:
            while True:
                first = stream.read(1)
                if not first:
                    return
                length, shift = 0, 0
                while True:
                    byte = stream.read(1)[0]
                    length |= (byte & 127) << shift
                    shift += 7
                    if byte < 128:
                        break
                body = stream.read(length)
                kind = first[0] >> 4
                if kind == 1:
                    at = 2 + int.from_bytes(body[:2]) + 4
                    client = body[at + 2: at + 2 + int.from_bytes(body[at: at + 2])].decode()
                    self.connects.append(client)
                    send(b"\x20\x02\x00\x00")
                elif kind == 8:
                    topics, at = 0, 2
                    while at < len(body):
                        at += 2 + int.from_bytes(body[at: at + 2]) + 1
                        topics += 1
                    send(bytes([0x90, 2 + topics]) + body[:2] + bytes(topics))
                    self.subscribed[client] = (connection, lock)
                elif kind == 3:
                    end = 2 + int.from_bytes(body[:2])
                    topic = body[2:end].decode()
                    qos = (first[0] >> 1) & 3
                    if qos:
                        send(b"\x40\x02" + body[end: end + 2])
                        end += 2
                    self.published.append(
                        (time.monotonic(), client, topic, body[end:].decode()))
                elif kind == 12:
                    send(b"\xd0\x00")
                elif kind == 14:
                    return
        except (OSError, IndexError):
            return
        finally:
            self.open.discard(connection)
            shut(connection)

    def inject(self, client, topic, payload, retain=False):
        """A message from the broker to one subscribed client (QoS 0)."""
        connection, lock = self.subscribed[client]
        body = len(topic.encode()).to_bytes(2) + topic.encode() + payload.encode()
        head, length = bytearray([0x30 | retain]), len(body)
        while True:
            length, low = length >> 7, length & 127
            head.append(low | (128 if length else 0))
            if not length:
                break
        with lock:
            connection.sendall(bytes(head) + body)

    def moving(self, since=0.0, client=None):
        return [p for p in self.published
                if p[2] == RELAY and p[0] >= since and client in (None, p[1])]


def shut(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    sock.close()


class Relay:
    """Between the process and MariaDB: `cut` is a lost server, `delay` a slow one."""

    def __init__(self, target):
        self.target, self.delay, self.down, self.open = target, 0.0, False, set()
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen()
        self.port = self.listener.getsockname()[1]
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self):
        while True:
            client, _ = self.listener.accept()
            if self.down:
                shut(client)
                continue
            server = socket.create_connection(self.target)
            self.open |= {client, server}
            for a, b in ((client, server), (server, client)):
                threading.Thread(target=self.pipe, args=(a, b), daemon=True).start()

    def pipe(self, source, sink):
        try:
            while data := source.recv(65536):
                time.sleep(self.delay)
                sink.sendall(data)
        except OSError:
            pass
        shut(source)
        shut(sink)

    def cut(self):
        self.down = True
        for sock in list(self.open):
            shut(sock)
        self.open = set()


def install(engine, armed):
    """One room below its setpoint with a relay: an armed controller has to switch it on."""
    cycle.empty(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "UPDATE cluster_claim SET holder_id='', expires_at='1970-01-01 00:00:00'")
    with session_scope(session_factory(engine)) as session:
        integration = cycle.by_code(session, Integration)["zigbee2mqtt"]
        capability = cycle.by_code(session, DeviceCapability)
        role = cycle.by_code(session, DeviceRole)
        mode = SetpointMode(code="comfort", name="Comfort", sort_order=0, is_builtin=True)
        session.add(mode)
        session.flush()
        ids = {}
        for name, cap in (("sensor", "temperature"), ("relay", "switch")):
            device = Device(integration_id=integration, external_id=name, display_name=name)
            session.add(device)
            session.flush()
            ids[name] = device.id
            session.add(DeviceCapabilityLink(device_id=device.id, capability_id=capability[cap]))
        session.add(Setting(id=1, frost_protection_mode_id=mode.id, timezone="UTC",
                            control_armed=armed, shadow_interval_seconds=1,
                            cluster_takeover_cycles=4, default_min_on_seconds=0,
                            default_min_off_seconds=0, default_sensor_timeout_seconds=86400))
        zone = Zone(name="z", display_name="Raum",
                    operating_mode_id=cycle.by_code(session, OperatingMode)["auto"])
        session.add(zone)
        session.flush()
        session.add(ZoneSetpoint(zone_id=zone.id, setpoint_mode_id=mode.id,
                                 temperature_c=Decimal("21.0")))
        for weekday in range(1, 8):
            session.add(SchedulePoint(zone_id=zone.id, weekday=weekday, minute_of_day=0,
                                      setpoint_mode_id=mode.id))
        session.add(ZoneTemperatureSource(zone_id=zone.id, device_id=ids["sensor"], sort_order=0))
        session.add(ZoneDevice(zone_id=zone.id, device_id=ids["relay"],
                               device_role_id=role["actuator"]))
        now = datetime.now(UTC).replace(tzinfo=None)
        session.add(Measurement(device_id=ids["sensor"], capability_id=capability["temperature"],
                                value_numeric=Decimal("17.0"), measured_at=now, received_at=now))


def sensor_long_gone(engine):
    """The room's sensor has been silent for two days: emergency operation."""
    past = (datetime.now(UTC) - timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S.%f")
    with engine.begin() as connection:
        connection.exec_driver_sql(
            f"UPDATE measurement SET measured_at='{past}', received_at='{past}'")
        connection.exec_driver_sql("UPDATE zone SET sensor_failure_enabled=1")
        connection.exec_driver_sql("UPDATE setting SET default_sensor_timeout_seconds=60")


def external_only(engine, port):
    """The installed room behind an external Zigbee2MQTT on `port`, with its sensor long gone."""
    identity = f"127.0.0.1\0{port}\0zigbee2mqtt"
    prefix = f"z2m-external/{hashlib.sha256(identity.encode()).hexdigest()}/"
    sensor_long_gone(engine)
    with engine.begin() as connection:
        for name in ("sensor", "relay"):
            address = prefix + hashlib.sha256(name.encode()).hexdigest()
            connection.exec_driver_sql(
                f"UPDATE device SET external_id='{address}', is_external_zigbee=1 "
                f"WHERE external_id='{name}'")
    return {
        "THERMOCTL_MQTT_ENABLED": "false", "THERMOCTL_Z2M_EXTERNAL_HOST": "127.0.0.1",
        "THERMOCTL_Z2M_EXTERNAL_PORT": str(port), "THERMOCTL_Z2M_EXTERNAL_USERNAME": "u",
        "THERMOCTL_Z2M_EXTERNAL_CLIENT_ID": "a",
        "THERMOCTL_Z2M_EXTERNAL_DEVICES": '["sensor", "relay"]',
        "THERMOCTL_Z2M_EXTERNAL_ALLOW_SWITCHING": "true",
    }


def arm(engine, armed):
    # The write is the first statement: a read before it could not be upgraded on SQLite.
    with engine.begin() as connection:
        connection.exec_driver_sql(f"UPDATE setting SET control_armed={int(armed)}")


# The relay command is sent when the state changes, so every "nothing is sent" check first makes
# the room warm: a controller that is allowed to would now switch the relay off.
WARM = ("INSERT INTO measurement (device_id, capability_id, value_numeric, measured_at, "
        "received_at) SELECT device_id, capability_id, 25.0, '{now}', '{now}' FROM measurement "
        "ORDER BY id LIMIT 1")


def warm_statement():
    return WARM.format(now=datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S.%f"))


def warm(engine):
    with engine.begin() as connection:
        connection.exec_driver_sql(warm_statement())


def switched_off(broker, since):
    return [m for m in broker.moving(since) if '"OFF"' in m[3]]


def scalar(engine, statement):
    with engine.connect() as connection:
        return connection.exec_driver_sql(statement).scalar()


def holder(engine):
    with session_scope(session_factory(engine)) as session:
        return session.get(ClusterClaim, 1).holder_id


def decisions(engine):
    with session_scope(session_factory(engine)) as session:
        return session.query(ShadowDecision).count()


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def health(port):
    with socket.create_connection(("127.0.0.1", port), timeout=2) as connection:
        return json.loads(connection.makefile().readline())


class Process:
    def __init__(self, binary, url, broker, name, *arguments, settings=None):
        self.health_port = free_port()
        env = {k: v for k, v in os.environ.items() if not k.startswith("THERMOCTL_")}
        env |= {
            "THERMOCTL_DATABASE_URL": url, "THERMOCTL_SECRET_KEY": "x" * 48,
            "THERMOCTL_ENV_FILE": "", "THERMOCTL_INSTANCE_ID": name,
            "THERMOCTL_MQTT_ENABLED": "true", "THERMOCTL_MQTT_HOST": "127.0.0.1",
            "THERMOCTL_MQTT_PORT": str(broker.port), "THERMOCTL_MQTT_CLIENT_ID": name,
            "THERMOCTL_GATEWAY_HEALTH_PORT": str(self.health_port),
            "THERMOCTL_GATEWAY_HEALTH_WINDOW_SECONDS": "1",
            "THERMOCTL_GATEWAY_HEALTH_REQUIRE_LOCAL_ZIGBEE": "false",
        }
        for key, value in (settings or {}).items():
            env.pop(key, None)
            if value is not None:
                env[key] = value
        self.log = tempfile.TemporaryFile(mode="w+")
        self.process = subprocess.Popen([binary, *arguments], env=env, stdout=self.log,
                                        stderr=subprocess.STDOUT)

    def lines(self):
        self.log.seek(0)
        return self.log.read().splitlines()

    def stop(self):
        if self.process.poll() is None:
            self.process.send_signal(signal.SIGTERM)
        try:
            return self.process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.process.kill()
            # The next scenario empties the database: the lock must be gone by then.
            self.process.wait()
            return None


def until(condition, seconds, what):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return
        time.sleep(0.1)
    raise AssertionError(f"not within {seconds} s: {what}")


def check(condition, what):
    if not condition:
        raise AssertionError(what)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rust", required=True)
    parser.add_argument("--url")
    parser.add_argument("--only")
    arguments = parser.parse_args()
    directory = tempfile.TemporaryDirectory()
    _, url = cycle.urls(arguments, directory.name)
    engine = cycle.engine_for(url)
    relay = None
    process_url = url
    if arguments.url:
        parsed = make_url(url)
        relay = Relay((parsed.host, parsed.port))
        process_url = parsed.set(port=relay.port).render_as_string(hide_password=False)
    running = []

    def start(name="a", *extra, armed=True, fresh=True, settings=None):
        if fresh:
            install(engine, armed)
        broker = Broker()
        process = Process(arguments.rust, process_url, broker, name, *extra, settings=settings)
        running.append(process)
        return broker, process

    def switching_on():
        broker, process = start()
        until(lambda: broker.moving(), 10, "armed, leading: the relay is switched")
        check('"ON"' in broker.moving()[0][3], broker.moving()[0][3])
        exact = "true" if arguments.url else "false"
        check(any(f'"exact_columns": {exact}' in line.replace('":', '": ').replace("  ", " ")
                  for line in process.lines()), f"rounding mode at start: {process.lines()[:3]}")
        until(lambda: health(process.health_port)["status"] == "healthy", 15, "healthy")

    def disarmed_at_start_then_armed():
        broker, process = start(armed=False)
        until(lambda: decisions(engine) >= 2, 10, "cycles run")
        arm(engine, True)
        seen = decisions(engine)
        until(lambda: decisions(engine) >= seen + 3, 10, "cycles after arming")
        check(not broker.moving(), f"switched although disarmed at start: {broker.moving()}")

    def warm_room_switches_off():
        broker, process = start()
        until(lambda: broker.moving(), 10, "switching")
        since = time.monotonic()
        warm(engine)
        until(lambda: switched_off(broker, since), 10, "the control for the checks below")

    def disarmed_while_running():
        broker, process = start()
        until(lambda: broker.moving(), 10, "switching")
        arm(engine, False)
        time.sleep(1.5)
        since = time.monotonic()
        warm(engine)
        time.sleep(3)
        check(not broker.moving(since), "switched after disarming")

    def another_instance_leads():
        install(engine, True)
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "UPDATE cluster_claim SET holder_id='other', expires_at='2100-01-01 00:00:00'")
        broker, process = start(fresh=False)
        time.sleep(4)
        check(broker.connects, "connected")
        check(not broker.published, f"a standby published: {broker.published[:3]}")
        check(decisions(engine) == 0, "a standby wrote decisions")

    def lead_lost_while_running():
        broker, process = start()
        until(lambda: broker.moving(), 10, "switching")
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "UPDATE cluster_claim SET holder_id='other', expires_at='2100-01-01 00:00:00'")
        time.sleep(1.5)
        since = time.monotonic()
        warm(engine)
        time.sleep(3)
        check(not broker.moving(since), "switched without the lead")

    def shadow():
        install(engine, True)
        before = cycle.dump(engine)
        broker, process = start("a", "--shadow", fresh=False)
        until(lambda: any("cycle computed" in line for line in process.lines()), 10, "a cycle")
        check(not broker.connects, "--shadow opened a broker connection")
        check(cycle.difference(before, cycle.dump(engine)) is None, "--shadow wrote")

    def refuses():
        for extra in (["--shadwo"], ["--shadow", "x"]):
            broker, process = start("a", *extra)
            check(process.process.wait(timeout=10) != 0 and not broker.connects, str(extra))
        install(engine, True)
        with engine.begin() as connection:
            stamp = connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar()
            connection.exec_driver_sql("UPDATE alembic_version SET version_num='unknown'")
        try:
            broker, process = start(fresh=False)
            check(process.process.wait(timeout=10) != 0 and not broker.connects, "wrong schema")
        finally:
            with engine.begin() as connection:
                connection.exec_driver_sql(f"UPDATE alembic_version SET version_num='{stamp}'")

    def unreadable_setting_at_start():
        install(engine, True)
        with engine.begin() as connection:
            connection.exec_driver_sql("ALTER TABLE setting RENAME TO setting_away")
        try:
            broker, process = start(fresh=False)
            try:
                status = process.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                raise AssertionError("went on although the setting could not be read") from None
            check(status != 0, "exit status 0")
            check(not broker.connects, "connected")
            check(any("cannot start" in line for line in process.lines()), str(process.lines()))
        finally:
            with engine.begin() as connection:
                connection.exec_driver_sql("ALTER TABLE setting_away RENAME TO setting")

    def no_setting_row_at_start():
        install(engine, True)
        with engine.begin() as connection:
            connection.exec_driver_sql("DELETE FROM setting")
        broker, process = start(fresh=False)
        until(lambda: broker.connects, 10, "a missing row is disarmed, not an error")
        time.sleep(2)
        check(process.process.poll() is None, "ended")
        check(not broker.moving(), "switched without a setting row")

    def nothing_to_control_takes_no_lead():
        alone = {"THERMOCTL_MQTT_ENABLED": "false", "THERMOCTL_GATEWAY_HEALTH_PORT": None}
        broker, process = start(settings=alone)
        time.sleep(4)
        check(process.process.poll() is None, f"ended: {process.lines()}")
        check(holder(engine) == "", f"took the lead: {holder(engine)}")
        check(decisions(engine) == 0, "computed cycles")
        check(process.stop() == 0, f"exit status {process.process.returncode}")
        # A Meross account saved in the interface is something to control. Its cloud is a closed
        # port on the loopback interface.
        install(engine, True)
        with engine.begin() as connection:
            connection.exec_driver_sql(
                f"UPDATE setting SET meross_api_base='http://127.0.0.1:{free_port()}', "
                "meross_email='a@example.invalid', meross_password='x'")
        broker, process = start(fresh=False, settings=alone)
        until(lambda: holder(engine) == "a", 10, "a stored Meross account: takes the lead")

    def command_collisions():
        if not relay:
            return "needs --url"
        broker, process = start()
        until(lambda: "a" in broker.subscribed, 10, "subscribed")
        topic = f"thermoctl/zones/{scalar(engine, 'SELECT id FROM zone')}/command/operating_mode"
        savepoint = "SAVEPOINT sa_savepoint_1 does not exist"
        modes = ["off", "auto"]

        def current():
            return scalar(engine, "SELECT code FROM operating_mode JOIN zone "
                                  "ON zone.operating_mode_id=operating_mode.id")

        def hits():
            return scalar(engine, "SELECT COUNT(*) FROM collision_hits")

        def refuse(errno, message, times):
            with engine.begin() as connection:
                for statement in (
                    "DROP TRIGGER IF EXISTS collide", "DROP TABLE IF EXISTS collision_hits",
                    # Not transactional: the count survives the rollback.
                    "CREATE TABLE collision_hits (n INT) ENGINE=MyISAM",
                    "CREATE TRIGGER collide BEFORE UPDATE ON zone FOR EACH ROW BEGIN "
                    "INSERT INTO collision_hits VALUES (1); "
                    f"IF (SELECT COUNT(*) FROM collision_hits) <= {times} THEN "
                    f"SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO={errno}, "
                    f"MESSAGE_TEXT='{message}'; END IF; END",
                ):
                    connection.exec_driver_sql(statement)

        try:
            for number, errno in enumerate((1020, 1062, 1205, 1213, 1451, 1452, 1305)):
                wanted = modes[number % 2]
                refuse(errno, savepoint, 1)
                broker.inject("a", topic, wanted)
                until(lambda: current() == wanted, 10, f"{errno}: applied by the second attempt")  # noqa: B023
                check(hits() == 2, f"{errno}: {hits()} attempts")
            before = current()
            other = "off" if before == "auto" else "auto"
            refuse(1213, "deadlock", 2)
            broker.inject("a", topic, other)
            until(lambda: hits() >= 2, 10, "two attempts")
            time.sleep(1)
            check(hits() == 2 and current() == before, f"retried more than once: {hits()}")
            refuse(1305, "FUNCTION nothing does not exist", 1)
            broker.inject("a", topic, other)
            until(lambda: hits() >= 1, 10, "one attempt")
            time.sleep(1)
            check(hits() == 1, "a missing function is not a collision")
        finally:
            with engine.begin() as connection:
                connection.exec_driver_sql("DROP TRIGGER IF EXISTS collide")
                connection.exec_driver_sql("DROP TABLE IF EXISTS collision_hits")

    def commanded(standby=False, armed=True):
        """A running instance without a cycle for half a minute, so that everything it sends
        after a message is the answer to that message."""
        install(engine, armed)
        with engine.begin() as connection:
            connection.exec_driver_sql("UPDATE setting SET shadow_interval_seconds=30")
            if standby:
                connection.exec_driver_sql(
                    "UPDATE cluster_claim SET holder_id='other', expires_at='2100-01-01 00:00:00'")
        broker, process = start(fresh=False)
        until(lambda: "a" in broker.subscribed, 10, "subscribed")
        time.sleep(1)
        zone = scalar(engine, "SELECT id FROM zone")
        return broker, process, zone

    def mode_of_zone():
        return scalar(engine, "SELECT code FROM operating_mode JOIN zone "
                              "ON zone.operating_mode_id=operating_mode.id")

    def answers(broker, zone):
        return [p for p in broker.published if p[2].startswith(f"thermoctl/zones/{zone}/state")]

    def command_as_leader():
        broker, process, zone = commanded()
        check(not answers(broker, zone), "a state before the command")
        broker.inject("a", f"thermoctl/zones/{zone}/command/operating_mode", "off")
        until(lambda: mode_of_zone() == "off", 10, "applied")
        until(lambda: answers(broker, zone), 10, "the state is reported at once")

    def command_stored_by_the_broker():
        # As in Python: a stored command comes again at every connect and is not carried out.
        broker, process, zone = commanded()
        before = mode_of_zone()
        topic = f"thermoctl/zones/{zone}/command/operating_mode"
        broker.inject("a", topic, "off" if before != "off" else "auto", retain=True)
        time.sleep(2)
        check(mode_of_zone() == before, "a stored command was carried out")

    def command_as_standby():
        # As in Python (`app._command_transaction`): both instances apply a command to the
        # database, only the leading one answers.
        broker, process, zone = commanded(standby=True)
        broker.inject("a", f"thermoctl/zones/{zone}/command/operating_mode", "off")
        until(lambda: mode_of_zone() == "off", 10, "applied")
        time.sleep(2)
        check(not broker.published, f"a standby published: {broker.published[:3]}")

    def command_while_disarmed():
        broker, process, zone = commanded(armed=False)
        broker.inject("a", f"thermoctl/zones/{zone}/command/temporary_setpoint", "25.0")
        until(lambda: answers(broker, zone), 10, "applied and answered")
        time.sleep(2)
        check(not broker.moving(), f"switched while disarmed: {broker.moving()}")

    def report_while_disarmed():
        broker, process = start(armed=False)
        until(lambda: "a" in broker.subscribed, 10, "subscribed")
        broker.inject("a", "zigbee2mqtt/sensor", '{"temperature": 15.5}')
        until(lambda: scalar(engine, "SELECT COUNT(*) FROM measurement "
                                     "WHERE value_numeric=15.5") == 1, 10, "stored")
        seen = decisions(engine)
        until(lambda: decisions(engine) >= seen + 2, 10, "cycles with the new value")
        check(not broker.moving(), f"switched while disarmed: {broker.moving()}")

    def coordinator_answer():
        broker, process = start(settings={
            "THERMOCTL_GATEWAY_HEALTH_REQUIRE_LOCAL_ZIGBEE": "true"})
        until(lambda: "a" in broker.subscribed, 10, "subscribed")
        broker.inject("a", "zigbee2mqtt/bridge/state", '{"state": "online"}')

        def requests():
            return [json.loads(p[3]) for p in broker.published
                    if p[2] == "zigbee2mqtt/bridge/request/health_check"]

        def coordinator():
            return health(process.health_port)["checks"]["coordinator"]

        until(requests, 25, "the coordinator is asked")
        check(coordinator() is False, "confirmed without an answer")
        response = "zigbee2mqtt/bridge/response/health_check"
        answer = {"status": "ok", "data": {"healthy": True}, "transaction": "somebody else's"}
        broker.inject("a", response, json.dumps(answer))
        time.sleep(1)
        check(coordinator() is False, "confirmed by an answer to another question")
        answer["transaction"] = requests()[-1]["transaction"]
        broker.inject("a", response, json.dumps(answer))
        until(coordinator, 5, "confirmed by the answer")

    def failed_zone_is_not_healthy():
        broker, process = start()

        def cycles():
            return health(process.health_port)["checks"]["cycles"]

        until(lambda: broker.moving(), 10, "switching, so the health port is open")
        until(cycles, 15, "cycles count as good")
        refusal = ("BEGIN SELECT RAISE(ABORT, 'refused'); END" if engine.dialect.name == "sqlite"
                   else "FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='refused'")
        try:
            with engine.begin() as connection:
                connection.exec_driver_sql(
                    f"CREATE TRIGGER refuse BEFORE INSERT ON shadow_decision {refusal}")
            until(lambda: not cycles(), 10, "a cycle with a failed zone counted as good")
            time.sleep(3)
            check(not cycles(), "a cycle with a failed zone counted as good")
        finally:
            with engine.begin() as connection:
                connection.exec_driver_sql("DROP TRIGGER IF EXISTS refuse")
        until(cycles, 15, "good again")

    def emergency_notice_is_sent_once():
        install(engine, True)
        sensor_long_gone(engine)
        broker, process = start(fresh=False)

        def state():
            return scalar(engine, "SELECT notification_state FROM sensor_failure_episode")

        def notices():
            return [line for line in process.lines() if '"key":"notbetrieb:' in line]

        until(notices, 20, "the notice is delivered")
        until(lambda: state() == "gemeldet", 10, f"the episode is not finished: {state()}")
        seen = decisions(engine)
        until(lambda: decisions(engine) >= seen + 3, 10, "further cycles")
        check(len(notices()) == 1, f"repeated: {len(notices())} notices")

    def meross_account_changed():
        # Two closed doors on the loopback interface stand for the Meross cloud of two
        # accounts: who knocks is all that matters.
        clouds, knocks = [], [[], []]

        def knock(listener, seen):
            while True:
                try:
                    connection, _ = listener.accept()
                except OSError:
                    return
                seen.append(time.monotonic())
                shut(connection)

        for seen in knocks:
            listener = socket.socket()
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            clouds.append(listener)
            threading.Thread(target=knock, args=(listener, seen), daemon=True).start()

        def account(number):
            port = clouds[number].getsockname()[1]
            with engine.begin() as connection:
                connection.exec_driver_sql(
                    f"UPDATE setting SET meross_api_base='http://127.0.0.1:{port}', "
                    f"meross_email='{number}@example.invalid', meross_password='x'")

        install(engine, True)
        account(0)
        try:
            start(fresh=False, settings={"THERMOCTL_MQTT_ENABLED": "false"})
            until(lambda: knocks[0], 10, "reconciled at start")
            time.sleep(2)
            check(not knocks[1], "asked the second account before it was saved")
            account(1)
            until(lambda: knocks[1], 10, "a changed account is reconciled at once")
        finally:
            for listener in clouds:
                shut(listener)

    def schema_warnings():
        install(engine, True)
        stamp = scalar(engine, "SELECT version_num FROM alembic_version")

        def warned(statements, text):
            with engine.begin() as connection:
                for statement in statements:
                    connection.exec_driver_sql(statement)
            broker, process = start(fresh=False)
            until(lambda: broker.connects, 10, "starts")
            found = [line for line in process.lines() if '"WARNING"' in line and text in line]
            check(found, f"no warning: {process.lines()[:4]}")
            process.stop()

        try:
            warned(["DELETE FROM alembic_version"], "not created by Alembic")
            warned(["INSERT INTO alembic_version (version_num) VALUES ('later')",
                    "INSERT INTO schema_rollback_compatibility (revision, previous_revision) "
                    f"VALUES ('later', '{stamp}')"], "rollback")
        finally:
            with engine.begin() as connection:
                connection.exec_driver_sql("DELETE FROM schema_rollback_compatibility "
                                           "WHERE revision='later'")
                connection.exec_driver_sql("DELETE FROM alembic_version")
                connection.exec_driver_sql(
                    f"INSERT INTO alembic_version (version_num) VALUES ('{stamp}')")

    def emergency_on_external_zigbee_only():
        install(engine, True)
        broker = Broker()
        settings = external_only(engine, broker.port)
        # One cycle only, so that nothing a later cycle writes hides what the first one lost.
        with engine.begin() as connection:
            connection.exec_driver_sql("UPDATE setting SET shadow_interval_seconds=8")
        process = Process(arguments.rust, process_url, broker, "a", settings=settings)
        running.append(process)
        until(lambda: broker.moving(), 30, "emergency operation switches the relay")
        time.sleep(1)
        check(len(broker.moving()) == 1, f"more than one command: {broker.moving()}")
        stage = scalar(engine, "SELECT stage FROM zone_sensor_failure_state")
        check(stage == "notbetrieb", f"stage {stage}")
        # Written after the command left: only the commit that ends the publication keeps it.
        kept = scalar(engine, "SELECT COUNT(*) FROM device_command")
        check(kept == 1, f"{kept} commands on record")
        phase = scalar(engine, "SELECT phase FROM actuator_emergency_state")
        check(phase is not None, "the phase that began is not stored")

    def no_broker_at_all():
        # Without a broker connection the last commit of the cycle carries everything.
        broker, process = start(settings={"THERMOCTL_MQTT_ENABLED": "false"})
        until(lambda: decisions(engine) >= 1, 10, "the cycle is stored")

    def orderly_shutdown():
        broker, process = start()
        until(lambda: broker.moving(), 10, "switching")
        started = time.monotonic()
        check(process.stop() == 0, f"exit status {process.process.returncode}")
        check(time.monotonic() - started < 10, "too slow")
        check(holder(engine) == "", f"claim not released: {holder(engine)}")

    def takeover_after_kill():
        broker, first = start("a")
        until(lambda: broker.moving(client="a"), 10, "the first switches")
        second = Process(arguments.rust, process_url, broker, "b")
        running.append(second)
        time.sleep(4)
        check(not [p for p in broker.published if p[1] == "b"], "the standby published")
        first.process.kill()
        first.process.wait()
        killed = time.monotonic()
        until(lambda: broker.moving(killed, client="b"), 15, "the second takes over")
        print(f"    takeover after {broker.moving(killed, client='b')[0][0] - killed:.1f} s")
        check(holder(engine) == "b", holder(engine))

    def broker_outage():
        broker, process = start()
        until(lambda: broker.moving(), 10, "switching")
        broker.stop()
        time.sleep(3)
        check(process.process.poll() is None, "ended")
        check(health(process.health_port)["checks"]["broker"] is False, "health")
        broker.start()
        back = time.monotonic()
        until(lambda: health(process.health_port)["checks"]["broker"], 30, "reconnected")
        warm(engine)
        until(lambda: switched_off(broker, back), 30, "switching again")

    def database_outage():
        broker, process = start()
        until(lambda: broker.moving(), 10, "switching")
        if relay:
            relay.cut()
        else:
            lock = engine.raw_connection()
            lock.execute("BEGIN EXCLUSIVE")
            lock.execute(warm_statement())
        time.sleep(2)
        since = time.monotonic()
        time.sleep(10)
        check(not broker.moving(since), "switched without a database")
        check(process.process.poll() is None, "ended")
        if relay:
            warm(engine)
            time.sleep(1)
            check(not broker.moving(since), "switched without a database")
            relay.down = False
        else:
            lock.commit()
            lock.close()
        back = time.monotonic()
        until(lambda: switched_off(broker, back), 40, "switching again")

    def slow_database():
        if not relay:
            return "needs --url"
        broker, process = start()
        until(lambda: broker.moving(), 10, "switching")
        # A lead long enough for a cycle of slow round trips; one that runs out is refused.
        with engine.begin() as connection:
            connection.exec_driver_sql("UPDATE setting SET cluster_takeover_cycles=600")
        time.sleep(2)
        relay.delay = 0.01
        since = time.monotonic()
        try:
            warm(engine)
            until(lambda: switched_off(broker, since), 60, "switching with a slow server")
            answered = time.monotonic()
            health(process.health_port)
            check(time.monotonic() - answered < 1, "the health port stalls")
        finally:
            relay.delay = 0.0

    scenarios = [switching_on, warm_room_switches_off, disarmed_at_start_then_armed,
                 disarmed_while_running,
                 another_instance_leads, lead_lost_while_running, shadow, refuses,
                 unreadable_setting_at_start, no_setting_row_at_start,
                 nothing_to_control_takes_no_lead, command_collisions, command_as_leader,
                 command_stored_by_the_broker, command_as_standby, command_while_disarmed,
                 report_while_disarmed,
                 coordinator_answer, orderly_shutdown, takeover_after_kill, broker_outage,
                 database_outage,
                 slow_database, emergency_on_external_zigbee_only, no_broker_at_all,
                 meross_account_changed, schema_warnings,
                 failed_zone_is_not_healthy, emergency_notice_is_sent_once]
    failures = 0
    for scenario in scenarios:
        if arguments.only and scenario.__name__ not in arguments.only.split(","):
            continue
        try:
            skipped = scenario()
            name = scenario.__name__
            print(f"skip {name}: {skipped}" if skipped else f"ok   {name}", flush=True)
        except AssertionError as error:
            failures += 1
            print(f"FAIL {scenario.__name__}: {str(error)[:600]}", flush=True)
            for process in running:
                print("     " + "\n     ".join(process.lines()[-8:]))
        finally:
            for process in running:
                process.stop()
            running.clear()
            if relay:
                relay.down, relay.delay = False, 0.0
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
