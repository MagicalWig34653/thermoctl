"""The Python side of the Rust cross tests: the real models and the real migrations.

Values travel as canonical text: `None`, `true`/`false`, decimal text as `str(Decimal)`, instants as
`YYYY-MM-DD HH:MM:SS.ffffff`, floats as the hex of their 8 bytes.
"""

import json
import os
import random
import struct
import subprocess
import sys
import time
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    Integer,
    Numeric,
    create_engine,
    select,
    text,
)
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError
from sqlalchemy.orm import Session

from thermoctl.config import Settings
from thermoctl.db import schema_state
from thermoctl.db.base import Base
from thermoctl.db.engine import (
    create_engine_from_settings,
    restart_for_writing,
    session_factory,
    session_scope,
)
from thermoctl.db.models import operations  # noqa: F401 - registers every model

TABLES = [t for t in Base.metadata.sorted_tables]
CLASSES = {m.local_table.name: m.class_ for m in Base.registry.mappers}


def settings(url):
    return Settings(_env_file=None, database_url=url, secret_key="t" * 40)


def engine_for(url):
    return create_engine_from_settings(settings(url))


def migrate(url):
    env = {k: v for k, v in os.environ.items() if not k.startswith("THERMOCTL_")}
    env |= {"THERMOCTL_DATABASE_URL": url, "THERMOCTL_SECRET_KEY": "x" * 48}
    # The migration lock is one per MariaDB server, so parallel tests queue for it.
    env["THERMOCTL_MIGRATION_LOCK_TIMEOUT_SECONDS"] = "900"
    done = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], env=env,
                          capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(done.stderr[-3000:])
    engine = engine_for(url)
    with engine.begin() as connection:
        # The seeded rows would collide with generated ones.
        for table in reversed(TABLES):
            if table.name != "schema_rollback_compatibility":
                connection.execute(table.delete())
                if engine.dialect.name != "sqlite":
                    connection.exec_driver_sql(f"ALTER TABLE `{table.name}` AUTO_INCREMENT = 1")
    engine.dispose()


# --- canonical text ---------------------------------------------------------------------------


def canonical(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S.") + f"{value.microsecond:06d}"
    if isinstance(value, float):
        return struct.pack(">d", value).hex()
    return str(value)


def parsed(column, value):
    if value is None:
        return None
    kind = column.type
    if isinstance(kind, Boolean):
        return value == "true"
    if isinstance(kind, Float):
        return struct.unpack(">d", bytes.fromhex(value))[0]
    if isinstance(kind, Numeric):
        return Decimal(value)
    if isinstance(kind, Integer):
        return int(value)
    if isinstance(kind, Date):
        return date.fromisoformat(value)
    if isinstance(kind, DateTime) or isinstance(getattr(kind, "impl", None), DateTime):
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S.%f")
    return value


def key_of(table):
    return [c.name for c in table.primary_key.columns]


def table_order():
    return [table.name for table in TABLES]


def dump(url):
    """Every table as the ORM reads it, and as the driver returns it."""
    engine = engine_for(url)
    typed, raw = {}, {}
    with Session(engine) as session:
        for table in TABLES:
            cls = CLASSES.get(table.name)
            order = [table.c[name] for name in key_of(table)]
            if cls is None:
                rows = [dict(r._mapping) for r in session.execute(table.select().order_by(*order))]
            else:
                rows = [
                    {c.name: getattr(obj, c.key) for c in table.columns}
                    for obj in session.scalars(select(cls).order_by(*order)).unique()
                ]
            typed[table.name] = [{k: canonical(v) for k, v in row.items()} for row in rows]
        for table in TABLES:
            names = [c.name for c in table.columns]
            if engine.dialect.name == "sqlite":
                columns = ", ".join(f"typeof(`{n}`) || ':' || quote(`{n}`)" for n in names)
            else:
                columns = ", ".join(f"`{n}`" for n in names)
            order = ", ".join(f"`{n}`" for n in key_of(table))
            sql = f"SELECT {columns} FROM `{table.name}` ORDER BY {order}"  # noqa: S608
            raw[table.name] = [
                [repr(v) for v in row] for row in session.connection().exec_driver_sql(sql)
            ]
    engine.dispose()
    return {"typed": typed, "raw": raw}


def insert(url, spec):
    engine = engine_for(url)
    with session_scope(session_factory(engine)) as session:
        for table in TABLES:
            cls = CLASSES.get(table.name)
            for row in spec.get(table.name, []):
                values = {name: parsed(table.c[name], value) for name, value in row.items()}
                if cls is None:
                    session.execute(table.insert().values(**values))
                else:
                    session.add(cls(**values))
                session.flush()
    engine.dispose()


# --- random content ---------------------------------------------------------------------------

INSTANTS = [
    "1970-01-01 00:00:00.000000",
    # Europe/Berlin changes its offset at these UTC instants.
    "2026-03-29 00:59:59.999999",
    "2026-03-29 01:00:00.000000",
    "2026-10-25 00:59:59.500000",
    "2026-10-25 01:00:00.000001",
    "2028-02-29 12:34:56.000007",
    "9999-12-31 23:59:59.999999",
    "2000-01-01 00:00:00.000000",
]
ALPHABET = "abcXYZ019 äöüÄÖÜßé€'\"\\%_;\n\t🔥🏠\u0301中"
ONE_ROW = {"setting", "cluster_claim", "map_layout_default"}
ROWS = 4


def step(rng, low, high, size):
    return str(Decimal(rng.randint(0, int((Decimal(high) - Decimal(low)) / Decimal(size))))
               * Decimal(size) + Decimal(low))


def pick(*values):
    return lambda rng, i: rng.choice(values)


def steps(low, high, size):
    return lambda rng, i: [low, high][i] if i < 2 else step(rng, low, high, size)


def every(low, high, size):
    return lambda rng, i: str([low, high][i] if i < 2 else rng.randrange(low, high + 1, size))


# Columns a CHECK constraint or the meaning of a row restricts.
RULES = {
    ("zone", "solar_gain_factor"): steps("0.00", "1.00", "0.01"),
    ("zone", "pi_gain_per_k"): steps("0.05", "3.00", "0.05"),
    ("zone", "pi_integral_time_minutes"): every(60, 720, 30),
    ("zone", "pi_min_on_seconds"): every(60, 300, 30),
    ("zone", "pi_min_off_seconds"): every(60, 300, 30),
    ("zone", "pi_surplus_decay_factor"): steps("0.00", "1.00", "0.05"),
    ("zone", "pi_integral_separation_k"): steps("0.00", "2.00", "0.10"),
    ("zone", "pi_feedforward_gain"): steps("0.0050", "0.0500", "0.0010"),
    ("zone", "pi_feedforward_smoothing_hours"): every(1, 12, 1),
    ("sensor_failure_profile", "warm_restart_hysteresis_k"): steps("0.0000", "99.9999", "0.0001"),
    ("zone_state", "pi_integral"): steps("0.000000", "1.000000", "0.000001"),
    ("zone_state", "pi_window_duty"): steps("0.000000", "1.000000", "0.000001"),
    ("zone_state", "pi_time_balance_seconds"): steps("-900", "900", "0.000001"),
    ("pi_manual_request", "integral"): steps("0", "1", "0.000001"),
    ("shadow_decision", "pi_integral_before"): steps("0", "1", "0.000001"),
    ("shadow_decision", "pi_integral_after"): steps("0", "1", "0.000001"),
    ("shadow_decision", "pi_raw_duty"): steps("0", "1", "0.000001"),
    ("shadow_decision", "pi_frozen_duty"): steps("0", "1", "0.000001"),
    ("schedule_point", "weekday"): every(1, 7, 1),
    ("schedule_point", "minute_of_day"): every(0, 1439, 1),
    ("setting", "temporary_setpoint_until_next_switch"): pick("0", "1"),
    ("setting", "temporary_setpoint_minutes"): every(5, 1440, 1),
    ("setting", "id"): pick("1"),
    ("cluster_claim", "id"): pick("1"),
    ("map_layout_default", "id"): pick("1"),
    ("sensor_failure_episode", "trigger_kind"): pick("wandfuehler", "alle_quellen"),
    ("sensor_failure_episode", "notification_state"): pick(
        "offen", "melden_laeuft", "gemeldet", "entwarnung_laeuft", "entwarnung_gesendet"),
    ("zone_sensor_failure_state", "stage"): pick(
        "normal", "ersatzquelle", "notbetrieb", "rueckkehrpruefung"),
    ("actuator_emergency_state", "phase"): pick("ein", "aus", None),
    ("actuator_emergency_state", "simulated_phase"): pick("ein", "aus", None),
    ("actuator_emergency_state", "cycle_source"): pick("kennlinie", "festtakt", None),
    ("actuator_emergency_state", "simulated_cycle_source"): pick("kennlinie", "festtakt", None),
    ("actuator_decision", "phase"): pick("ein", "aus", None),
    ("actuator_decision", "cycle_source"): pick("kennlinie", "festtakt", None),
    ("actuator_decision", "action"): pick(
        "normal", "no_write", "switch_on", "switch_off", "handover", "restore"),
    ("dashboard_tile", "kind"): pick("room", "chart", "note", "controller"),
    ("dashboard_tile", "width"): pick("3", "4", "6", "8", "12"),
    ("dashboard_tile", "period_days"): pick("1", "7", "30", "90"),
    ("dashboard_tile", "metric"): pick("rooms", "heating", "issues", "outdoor", None),
    ("dashboard_tile", "destination"): pick("schedule", "solar", "account", None),
}
for _name in ("kind", "width", "period_days", "metric", "destination"):
    RULES[("dashboard_template_tile", _name)] = RULES[("dashboard_tile", _name)]
for _table in ("map_layout", "map_layout_default"):
    RULES[(_table, "view_k")] = lambda rng, i: canonical(rng.choice([0.2, 2.0, 1 / 3, 1.0]))
for _table in ("map_layout", "map_layout_default", "map_layout_node", "map_layout_default_node"):
    for _name in ("x", "y", "view_x", "view_y"):
        RULES[(_table, _name)] = lambda rng, i: canonical(
            rng.choice([100000.0, -100000.0, 0.1, -1 / 3, 12345.678901, 0.0, 1e-7]))
NONNEGATIVE = {"position", "fixed_on_seconds", "recovery_seconds", "recovery_sample_count",
               "on_seconds", "simulated_on_seconds"}
POSITIVE = {"off_seconds", "simulated_off_seconds", "fixed_off_seconds", "recovery_samples"}


def words(rng, length):
    return "".join(rng.choice(ALPHABET) for _ in range(length))


def decimal_value(rng, i, precision, scale):
    limit = Decimal(10) ** (precision - scale)
    unit = Decimal(1).scaleb(-scale)
    top = limit - unit
    if i == 0:
        return str(top)
    if i == 1:
        return str(-top)
    value = Decimal(rng.randrange(int(top / unit))) * unit * rng.choice([1, -1])
    if i == 2 or rng.random() < 0.4:
        # More places than the column keeps, ties included: both databases must round alike.
        fraction = Decimal("0." + rng.choice(["5", "49999", "50001", "05", "95"])) * unit
        longer = value + fraction.copy_sign(value)
        if abs(longer) < top:
            value = longer
    return str(value)


def value_for(rng, table, column, i):
    rule = RULES.get((table.name, column.name))
    if rule:
        return rule(rng, i)
    kind = column.type
    if isinstance(kind, Boolean):
        return rng.choice(["true", "false"])
    if isinstance(kind, Float):
        return canonical(rng.random())
    if isinstance(kind, Numeric):
        return decimal_value(rng, i, kind.precision, kind.scale)
    if isinstance(kind, Integer):
        if column.name in NONNEGATIVE:
            return str(rng.choice([0, 1, 2**31 - 1, rng.randrange(1000)]))
        if column.name in POSITIVE:
            return str(rng.choice([1, 2**31 - 1, rng.randrange(1, 1000)]))
        return str([2**31 - 1, -(2**31)][i] if i < 2 else rng.randrange(-1000, 1000))
    if isinstance(kind, Date):
        return (date(2000, 1, 1) + timedelta(days=rng.randrange(20000))).isoformat()
    if isinstance(kind, DateTime) or isinstance(getattr(kind, "impl", None), DateTime):
        if rng.random() < 0.5:
            return rng.choice(INSTANTS)
        moment = datetime(2000, 1, 1) + timedelta(
            seconds=rng.randrange(2**30), microseconds=rng.randrange(10**6))
        return canonical(moment)
    length = getattr(kind, "length", None)
    unique = column.unique or column.primary_key or any(
        column in list(c.columns) for c in table.constraints
        if type(c).__name__ == "UniqueConstraint")
    prefix = f"{i}-" if unique else ""
    if length is None:  # Text
        body = words(rng, 4000 if i == 0 else rng.randrange(0, 80))
    else:
        room = length - len(prefix)
        body = words(rng, room if i == 0 else rng.randrange(0, min(room, 30) + 1))
    # MariaDB ignores trailing spaces when comparing unique values.
    return prefix + (body.rstrip(" ") if unique else body)


def generate(seed):
    rng = random.Random(seed)  # noqa: S311 - seeded test data
    spec = {}
    for table in TABLES:
        if table.name == "schema_rollback_compatibility":
            continue
        rows = []
        for i in range(1 if table.name in ONE_ROW else ROWS):
            row = {}
            for column in table.columns:
                reference = next(iter(column.foreign_keys), None)
                if reference is not None:
                    target = reference.column.table.name
                    existing = rows if target == table.name else spec[target]
                    keys = [r[reference.column.name] for r in existing]
                    if column.primary_key or not column.nullable:
                        # Distinct per row, so composite keys and uniques do not collide.
                        row[column.name] = keys[i % len(keys)]
                    else:
                        row[column.name] = rng.choice(keys) if keys and i != 1 else None
                elif column.primary_key and isinstance(column.type, Integer):
                    row[column.name] = str(i + 1)
                elif column.nullable and (i == 1 or (i > 1 and rng.random() < 0.25)):
                    row[column.name] = None
                else:
                    row[column.name] = value_for(rng, table, column, i)
            fix(table.name, row, i)
            rows.append(row)
        spec[table.name] = rows
    return spec


def fix(table, row, i):
    """CHECK constraints over several columns."""
    if table == "measurement":
        if i % 2:
            row["value_numeric"], row["value_text"] = None, row["value_text"] or "true"
        else:
            row["value_numeric"] = row["value_numeric"] or "21.5"
            row["value_text"] = None
    if table == "zone_override":
        if i % 2:
            row["setpoint_mode_id"], row["temperature_c"] = None, row["temperature_c"] or "19.5"
        else:
            row["setpoint_mode_id"], row["temperature_c"] = str(i + 1), None
    if table in ("vacation", "absence"):
        row["starts_at"] = "2026-03-29 00:59:59.000000"
        row["ends_at"] = "2026-10-25 01:00:00.000000"
    if table.startswith("map_layout"):
        for group in (("x", "y"), ("view_x", "view_y", "view_k")):
            if group[0] in row and any(row[name] is None for name in group):
                for name in group:
                    row[name] = None


# --- defaults ---------------------------------------------------------------------------------


def minimal(seed):
    """Only what has no default, with valid values: the arguments of `new` in Rust."""
    full = generate(seed)
    spec = {}
    for table in TABLES:
        if table.name not in full:
            continue
        row = {}
        for column in table.columns:
            automatic = column.primary_key and column.autoincrement is not False and len(
                table.primary_key.columns) == 1 and not column.foreign_keys and isinstance(
                    column.type, Integer)
            if column.default is None and column.server_default is None and not column.nullable \
                    and not automatic:
                row[column.name] = full[table.name][0][column.name]
        if table.name == "measurement":
            row["value_numeric"] = "21.5"
        if table.name == "zone_override":
            row["temperature_c"] = "19.5"
        # The one row of these tables has id 1; references point at the first row.
        for column in table.columns:
            if column.foreign_keys and column.name in row:
                row[column.name] = "1"
        spec[table.name] = [row]
    return spec


# --- other operations -------------------------------------------------------------------------


def patch(url, changes):
    """`changes`: [table, key, {column: value}] applied through the ORM unit of work."""
    engine = engine_for(url)
    with session_scope(session_factory(engine)) as session:
        for name, key, values in changes:
            table = Base.metadata.tables[name]
            row = session.get(CLASSES[name], tuple(
                parsed(table.c[c], key[c]) for c in key_of(table)))
            for column, value in values.items():
                setattr(row, column, parsed(table.c[column], value))
    engine.dispose()


def delete(url, name, key):
    engine = engine_for(url)
    table = Base.metadata.tables[name]
    try:
        with session_scope(session_factory(engine)) as session:
            session.delete(session.get(CLASSES[name], tuple(
                parsed(table.c[c], key[c]) for c in key_of(table))))
        result = "ok"
    except IntegrityError:
        result = "integrity"
    except AssertionError:
        # The ORM refuses to blank a key column it knows a relationship for.
        result = "integrity"
    engine.dispose()
    return result


def leader(url, holder, timeout):
    from thermoctl.services import cluster

    engine = engine_for(url)
    with session_scope(session_factory(engine)) as session:
        won = cluster.try_become_leader(session, holder=holder, timeout_seconds=timeout)
    with session_scope(session_factory(engine)) as session:
        leads = cluster.is_leader(session, holder=holder)
    engine.dispose()
    return [won, leads]


def release(url, holder):
    from thermoctl.services import cluster

    engine = engine_for(url)
    with session_scope(session_factory(engine)) as session:
        cluster.release(session, holder=holder)
    engine.dispose()


def retried(factory, work, counters):
    """A request as the app runs it: after a refusal it repeats, holding the write lock."""
    for attempt in range(50):
        session = factory()
        try:
            if attempt:
                restart_for_writing(session)
            result = work(session)
            session.commit()
            return result
        except DBAPIError as error:
            session.rollback()
            message = str(error.orig)
            if "database is locked" not in message and "1020" not in message \
                    and "1213" not in message:
                raise
            counters["retries"] += 1
        finally:
            session.close()
    raise RuntimeError("no progress")


def concurrent(url, rounds, go_file):
    """Writes beside a Rust process: the real setpoint step, dashboard version and claim."""
    from thermoctl.db.models.zone import Zone
    from thermoctl.domain.modes import step_setpoint
    from thermoctl.services import cluster
    from thermoctl.web.ui_api_dashboard import _claim_version
    from thermoctl.web.ui_api_rooms import RoomApiError

    engine = engine_for(url)
    factory = session_factory(engine)
    counters = {"retries": 0, "conflicts": 0, "led": 0, "failures": []}
    with open(go_file + ".ready", "w"):
        pass
    deadline = time.monotonic() + 30
    while not os.path.exists(go_file) and time.monotonic() < deadline:
        time.sleep(0.01)

    def current_version(session):
        return session.execute(
            text("SELECT version FROM dashboard_layout WHERE user_id = 1")).scalar_one()

    for round_number in range(rounds):
        try:
            direction = 1 if round_number % 2 == 0 else -1
            retried(factory, lambda s, d=direction: step_setpoint(s, s.get(Zone, 1), 1, d),
                    counters)
            retried(factory, lambda s: step_setpoint(s, s.get(Zone, 1), 2, 1), counters)
            while True:
                version = retried(factory, current_version, counters)
                try:
                    retried(factory, lambda s, v=version: _claim_version(s, 1, v), counters)
                    break
                except RoomApiError:
                    counters["conflicts"] += 1
            # Writes first: never refused, only waits.
            with session_scope(factory) as session:
                counters["led"] += cluster.try_become_leader(
                    session, holder="python", timeout_seconds=0)
        except Exception as error:  # noqa: BLE001 - reported to the test
            counters["failures"].append(f"{type(error).__name__}: {error}")
            break
    engine.dispose()
    return counters


def operation(url, name, arguments):
    """One rule operation as Python performs it; the outcome as text."""
    from thermoctl.db.models.oauth import OAuthAuthorizationCode
    from thermoctl.domain import modes, oauth
    from thermoctl.services import shadow_run
    from thermoctl.web import ui_api_dashboard, ui_api_map_layout
    from thermoctl.web.ui_api_rooms import RoomApiError

    engine = engine_for(url)
    factory = session_factory(engine)
    try:
        with session_scope(factory) as session:
            if name == "dashboard_claim":
                ui_api_dashboard._claim_version(session, *arguments)
                return "ok"
            if name == "map_claim":
                user, version, view = arguments
                store = ui_api_map_layout._Store(user)
                store.claim(session, version, view and ui_api_map_layout.ViewModel(**view))
                return "ok"
            if name == "claim_code":
                row = session.get(OAuthAuthorizationCode, arguments[0])
                return str(oauth._claim(session, row, "consumed_at")).lower()
            if name == "write_setpoint":
                zone, mode, value = arguments
                modes._write_setpoint(session, zone, mode, Decimal(value))
                return "ok"
            if name == "step_setpoint":
                from thermoctl.db.models.zone import Zone

                zone, mode, direction = arguments
                try:
                    modes.step_setpoint(session, session.get(Zone, zone), mode, direction)
                except modes.DomainError:
                    session.rollback()
                    return "false"
                return "true"
            if name == "take_manual_request":
                taken = shadow_run._claim_manual_request(session, arguments[0])
                return "none" if taken is None else f"{taken[0]} {taken[1]}"
            raise ValueError(name)
    except RoomApiError:
        return "conflict"
    finally:
        engine.dispose()


def columns(url):
    """Column types as MariaDB reports them."""
    engine = engine_for(url)
    with engine.connect() as connection:
        rows = connection.exec_driver_sql(
            "SELECT table_name, column_name, column_type, is_nullable FROM "
            "information_schema.columns WHERE table_schema = DATABASE()")
        out = [list(row) for row in rows]
    engine.dispose()
    return out


def violate(url, spec):
    """`spec`: table and row. The kind of refusal."""
    name, row = spec
    try:
        insert(url, {name: [row]})
    except IntegrityError:
        return "integrity"
    except OperationalError as error:
        # PyMySQL reports a failed CHECK (4025) as an operational error.
        if error.orig.args[0] != 4025:
            raise
        return "integrity"
    return "ok"


def urls(texts):
    from sqlalchemy import make_url

    out = []
    for value in texts:
        url = make_url(value)
        out.append([url.host, url.port, url.username, url.password, url.database,
                    dict(url.query)])
    return out


def schema_check(url):
    engine = create_engine(url)
    try:
        os.chdir(os.path.dirname(os.path.abspath(__file__)) + "/../../../..")
        schema_state.check_schema(engine)
        return "ok"
    except schema_state.SchemaMismatch as error:
        return str(error)
    finally:
        engine.dispose()


def sql(url, statements):
    engine = engine_for(url)
    with engine.begin() as connection:
        for statement in statements:
            connection.exec_driver_sql(statement)
    engine.dispose()


COMMANDS = {
    f.__name__: f
    for f in (table_order, migrate, dump, insert, generate, minimal, patch, delete, leader, release,
              concurrent, operation, violate, columns, urls, schema_check, sql)
}

if __name__ == "__main__":
    command, arguments = sys.argv[1], json.load(sys.stdin)
    json.dump(COMMANDS[command](*arguments), sys.stdout)
